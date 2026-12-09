"""Admissão pré-conta: a fachada `Entrada` (ADR-57, ADR-59, ADR-71, ADR-82).

`Entrada` faz a parte da borda que vem antes da conta:

1. `preparar(requisicao)`, sem transação: tamanho e formato dos campos alegados e da credencial,
   autenticação da origem e do id do evento, cotas de taxa por origem autenticada e por célula, e
   rota pela porta de consulta.
2. `gravar(tx, preparado)`, na transação que o `bootstrap/` abriu com `preparado.conta`:
   deduplicação durável por namespace autenticado e id do evento autenticado; rota conhecida segue
   para a admissão normal (`entregar`); conta desconhecida vai para a quarentena
   (`servicos/quarentena.py`), que a `Entrada` monta e para a qual delega listagem, reprocesso,
   apagamento e descarte.

A `api` nunca abre, confirma nem desfaz transação (ADR-82). Nada aqui loga: o que a operação
precisa sai em alertas agregados (`drenar_alertas`), sem corpo, credencial nem id de evento.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import Connection

from contracts.rotas import DiretorioDeRotas, OrigemAutenticada, RotaResolvida
from core.base.api import novo_id
from core.entrada.dominio.conta import conta_da_quarentena, conta_reservada
from core.entrada.dominio.cotas import Alertas, Cotas
from core.entrada.dominio.envelope import (
    campos_excedem_tamanho,
    campos_validos,
    origem_conferida,
    resumo_do_corpo,
)
from core.entrada.dominio.modelos import (
    MAXIMO_CREDENCIAL,
    Admitida,
    AlertaAgregado,
    Autenticador,
    CifraDaQuarentena,
    ContaDaTransacaoDivergente,
    Duplicada,
    EmQuarentena,
    EventoAdmitido,
    EventoAutenticado,
    ItemDaQuarentena,
    LimitesDaEntrada,
    MotivoDeRecusa,
    Preparado,
    QuarentenaVencida,
    Recusada,
    RegistroDeDescarte,
    RequisicaoDeEntrada,
)
from core.entrada.infra import repositorio
from core.entrada.servicos.quarentena import (
    LOTE_DE_DESCARTE,
    Quarentena,
    exigir_conta,
    repetido,
)

__all__ = ["LOTE_DE_DESCARTE", "ContaDaTransacaoDivergente", "Entrada", "Entregar"]

Entregar = Callable[[Connection, EventoAdmitido], None]
"""O passo seguinte da admissão normal (o envelope da C0.6), na transação da conta da rota."""

# Nome do método de comando do cadastro de vínculos: o objeto que o tem não entra no core.
_COMANDO_DO_CADASTRO = "vin" + "cular"


class _SoConsulta:
    """Visão só de consulta da porta de rotas: guarda o `resolver` e nada mais (ADR-81, ADR-88)."""

    __slots__ = ("_resolver",)

    def __init__(self, diretorio: DiretorioDeRotas) -> None:
        self._resolver = diretorio.resolver

    def resolver(self, origem: OrigemAutenticada) -> object:
        return self._resolver(origem)

    def __repr__(self) -> str:
        return "_SoConsulta()"


class Entrada:
    """Admissão pré-conta de uma célula. Thread-safe: cotas e alertas ficam sob trava."""

    def __init__(
        self,
        *,
        celula: str,
        diretorio: DiretorioDeRotas,
        autenticador: Autenticador,
        cifra: CifraDaQuarentena,
        limites: LimitesDaEntrada,
        relogio: Callable[[], datetime],
        entregar: Entregar,
    ) -> None:
        if hasattr(diretorio, _COMANDO_DO_CADASTRO):
            raise TypeError("a entrada recebe só a porta de consulta das rotas, sem cadastro")
        if not callable(getattr(diretorio, "resolver", None)):
            raise TypeError("a porta de rotas precisa de resolver")
        if type(limites) is not LimitesDaEntrada:
            raise TypeError("limites precisa ser LimitesDaEntrada")
        self.conta_da_quarentena = conta_da_quarentena(celula)
        self._celula = celula
        self._diretorio = _SoConsulta(diretorio)
        self._autenticador = autenticador
        self._limites = limites
        self._relogio = relogio
        self._entregar = entregar
        self._cotas = Cotas(
            por_origem=limites.taxa_por_origem,
            por_celula=limites.taxa_por_celula,
            janela=limites.janela,
        )
        self._alertas = Alertas(celula)
        self._quarentena = Quarentena(
            conta=self.conta_da_quarentena,
            cifra=cifra,
            limites=limites,
            agora=self._agora,
            rota=self._rota,
            devolver_cota=self._cotas.devolver,
            alertas=self._alertas,
        )

    def __repr__(self) -> str:
        return f"Entrada(celula={self._celula!r})"

    # -- apoio ------------------------------------------------------------------------------

    def _agora(self) -> datetime:
        agora = self._relogio()
        if not isinstance(agora, datetime) or agora.utcoffset() is None:
            raise ValueError("o relógio precisa devolver data com fuso (UTC)")
        return agora.astimezone(UTC)

    def _recusar(self, motivo: MotivoDeRecusa, origem: OrigemAutenticada | None) -> Recusada:
        self._alertas.anotar(motivo, origem)
        return Recusada(motivo)

    # -- borda ------------------------------------------------------------------------------

    def preparar(self, requisicao: RequisicaoDeEntrada) -> Preparado | Recusada:
        """Limita, autentica e roteia, sem transação; `Recusada` não persiste nada."""
        if type(requisicao) is not RequisicaoDeEntrada:
            raise TypeError("requisicao precisa ser RequisicaoDeEntrada")
        # 1. Tamanho antes de qualquer trabalho caro, inclusive a autenticação.
        if (
            len(requisicao.corpo) > self._limites.tamanho_maximo
            or len(requisicao.credencial) > MAXIMO_CREDENCIAL
            or campos_excedem_tamanho(
                requisicao.namespace, requisicao.conexao, requisicao.id_evento
            )
        ):
            return self._recusar("tamanho", None)
        if not campos_validos(requisicao.namespace, requisicao.conexao, requisicao.id_evento):
            return self._recusar("invalida", None)
        # 2. Autenticação: só `EventoAutenticado` exato, com origem e id do evento válidos, passa.
        #    Daqui em diante o id do evento é o autenticado, nunca o alegado na requisição.
        try:
            autenticado: object = self._autenticador.autenticar(requisicao)
        except ValidationError:
            autenticado = None
        if type(autenticado) is not EventoAutenticado:
            return self._recusar("nao_autenticada", None)
        origem = origem_conferida(autenticado.origem)
        if origem is None:
            return self._recusar("nao_autenticada", None)
        id_evento = autenticado.id_evento
        if (
            not isinstance(id_evento, str)
            or campos_excedem_tamanho(origem.namespace, origem.conexao, id_evento)
            or not campos_validos(origem.namespace, origem.conexao, id_evento)
        ):
            return self._recusar("invalida", None)
        # 3. Cotas por origem autenticada e por célula; recusa não consome.
        agora = self._agora()
        motivo, janela = self._cotas.consumir(origem, agora)
        if motivo == "taxa_origem":
            return self._recusar("taxa_origem", origem)
        if motivo == "taxa_celula":
            return self._recusar("taxa_celula", origem)
        # 4. Rota pela cópia local da célula; sem rota válida, a quarentena.
        rota = self._rota(origem)
        return Preparado(
            conta=rota.tenant_id if rota is not None else self.conta_da_quarentena,
            origem=origem,
            id_evento=id_evento,
            corpo=requisicao.corpo,
            recebido_em=agora,
            rota=rota,
            janela=janela,
        )

    def _rota(self, origem: OrigemAutenticada) -> RotaResolvida | None:
        rota = self._diretorio.resolver(origem)
        if (
            type(rota) is RotaResolvida
            and rota.origem == origem
            and not conta_reservada(rota.tenant_id)
        ):
            return rota
        return None

    def gravar(
        self, tx: Connection, preparado: Preparado
    ) -> Admitida | Duplicada | EmQuarentena | Recusada:
        """Deduplica e grava na transação de `preparado.conta`; não confirma nada (ADR-82)."""
        if type(preparado) is not Preparado:
            raise TypeError("preparado precisa sair de preparar ou preparar_reprocesso")
        conta = exigir_conta(tx, preparado.conta)
        if preparado.expira_em is not None and self._agora() >= preparado.expira_em:
            raise QuarentenaVencida("o item passou do prazo da quarentena")
        if preparado.rota is not None:
            return self._admitir(tx, conta, preparado, preparado.rota)
        return self._quarentena.guardar(tx, conta, preparado)

    def _admitir(
        self, tx: Connection, conta: str, preparado: Preparado, rota: RotaResolvida
    ) -> Admitida | Duplicada:
        if conta != rota.tenant_id:
            raise ContaDaTransacaoDivergente("a conta do preparado não é a da rota")
        origem = preparado.origem
        resumo = resumo_do_corpo(preparado.corpo)
        anterior = repositorio.registrar_evento(
            tx,
            conta,
            novo_id(),
            origem.namespace,
            origem.conexao,
            preparado.id_evento,
            resumo,
            preparado.recebido_em,
        )
        if anterior is not None:
            return repetido(self._alertas, anterior, resumo, origem)
        evento = EventoAdmitido(
            rota=rota,
            id_evento=preparado.id_evento,
            corpo=preparado.corpo,
            recebido_em=preparado.recebido_em,
            atrasado=self._agora() - preparado.recebido_em > self._limites.frescor,
        )
        self._entregar(tx, evento)
        return Admitida()

    # -- quarentena (operador e jobs): delega a `servicos/quarentena.py` -------------------

    def listar_quarentena(
        self, tx: Connection, origem: OrigemAutenticada
    ) -> list[ItemDaQuarentena]:
        """Itens da origem ainda no prazo, do mais antigo ao mais novo (até o backlog da origem)."""
        return self._quarentena.listar(tx, origem)

    def preparar_reprocesso(self, item: ItemDaQuarentena) -> Preparado | None:
        """Decifra e resolve a rota do item; `None` se a conta segue desconhecida ou se o item
        passou do prazo. O `Preparado` volta por `gravar`, sem passar pela taxa da borda."""
        return self._quarentena.preparar_reprocesso(item)

    def apagar_da_quarentena(self, tx: Connection, item: ItemDaQuarentena) -> bool:
        """Apaga a cópia; chame só depois que a admissão do reprocesso confirmou."""
        return self._quarentena.apagar(tx, item)

    def descartar_vencidas(
        self, tx: Connection, *, lote: int = LOTE_DE_DESCARTE
    ) -> list[RegistroDeDescarte]:
        """Apaga o que passou da retenção (`expira_em <= agora`) e registra sem conteúdo."""
        return self._quarentena.descartar_vencidas(tx, lote)

    def drenar_alertas(self) -> list[AlertaAgregado]:
        """Alertas agregados da admissão e da quarentena desde a drenagem anterior, um por
        `(motivo, origem)`."""
        return self._alertas.drenar()
