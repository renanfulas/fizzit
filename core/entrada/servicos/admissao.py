"""Admissão pré-conta e quarentena cifrada com limites (ADR-57, ADR-59, ADR-71, ADR-82).

`Entrada` faz a parte da borda que vem antes da conta:

1. `preparar(requisicao)`, sem transação: tamanho e formato dos campos alegados, autenticação da
   origem, cotas de taxa por origem autenticada e por célula, e rota pela porta de consulta.
2. `gravar(tx, preparado)`, na transação que o `bootstrap/` abriu com `preparado.conta`:
   deduplicação durável por namespace autenticado e id do evento; rota conhecida segue para a
   admissão normal (`entregar`); conta desconhecida vai cifrada para a quarentena, dentro do
   backlog.

A `api` nunca abre, confirma nem desfaz transação (ADR-82). Nada aqui loga: o que a operação
precisa sai em alertas agregados (`drenar_alertas`), sem corpo, credencial nem id de evento.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import Connection

from contracts.rotas import DiretorioDeRotas, OrigemAutenticada, RotaResolvida
from core.base.api import conta_da_transacao, novo_id
from core.entrada.dominio.conta import conta_da_quarentena, conta_reservada
from core.entrada.dominio.cotas import Alertas, Cotas
from core.entrada.dominio.envelope import (
    campos_excedem_tamanho,
    campos_validos,
    desempacotar,
    empacotar,
)
from core.entrada.dominio.modelos import (
    Admitida,
    AlertaAgregado,
    Autenticador,
    CifraDaQuarentena,
    Duplicada,
    EmQuarentena,
    EventoAdmitido,
    ItemDaQuarentena,
    LimitesDaEntrada,
    MotivoDeRecusa,
    Preparado,
    Recusada,
    RegistroDeDescarte,
    RequisicaoDeEntrada,
)
from core.entrada.infra import repositorio

Entregar = Callable[[Connection, EventoAdmitido], None]
"""O passo seguinte da admissão normal (o envelope da C0.6), na transação da conta da rota."""

LOTE_DE_DESCARTE = 1000
"""Itens vencidos apagados por chamada de `descartar_vencidas`."""

# Nome do método de comando do cadastro de vínculos: o objeto que o tem não entra no core.
_COMANDO_DO_CADASTRO = "vin" + "cular"


class ContaDaTransacaoDivergente(Exception):
    """A transação recebida não é da conta esperada pela operação. Nada foi gravado."""


class _SoConsulta:
    """Visão só de consulta da porta de rotas: guarda o `resolver` e nada mais (ADR-81, ADR-88)."""

    __slots__ = ("_resolver",)

    def __init__(self, diretorio: DiretorioDeRotas) -> None:
        self._resolver = diretorio.resolver

    def resolver(self, origem: OrigemAutenticada) -> object:
        return self._resolver(origem)

    def __repr__(self) -> str:
        return "_SoConsulta()"


def _origem_conferida(origem: object) -> OrigemAutenticada | None:
    if type(origem) is not OrigemAutenticada:
        return None
    try:
        return OrigemAutenticada.model_validate(origem.model_dump())
    except ValidationError:
        return None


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
        self._cifra = cifra
        self._limites = limites
        self._relogio = relogio
        self._entregar = entregar
        self._cotas = Cotas(
            por_origem=limites.taxa_por_origem,
            por_celula=limites.taxa_por_celula,
            janela=limites.janela,
        )
        self._alertas = Alertas(celula)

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

    def _exigir_conta(self, tx: Connection, esperada: str) -> str:
        conta = conta_da_transacao(tx)
        if conta != esperada:
            raise ContaDaTransacaoDivergente("a transação não é da conta esperada")
        return conta

    # -- borda ------------------------------------------------------------------------------

    def preparar(self, requisicao: RequisicaoDeEntrada) -> Preparado | Recusada:
        """Limita, autentica e roteia, sem transação; `Recusada` não persiste nada."""
        if type(requisicao) is not RequisicaoDeEntrada:
            raise TypeError("requisicao precisa ser RequisicaoDeEntrada")
        # 1. Tamanho antes de qualquer trabalho caro, inclusive a autenticação.
        if len(requisicao.corpo) > self._limites.tamanho_maximo or campos_excedem_tamanho(
            requisicao.namespace, requisicao.conexao, requisicao.id_evento
        ):
            return self._recusar("tamanho", None)
        if not campos_validos(requisicao.namespace, requisicao.conexao, requisicao.id_evento):
            return self._recusar("invalida", None)
        # 2. Autenticação: só `OrigemAutenticada` exata e válida passa.
        try:
            alegada: object = self._autenticador.autenticar(requisicao)
        except ValidationError:
            alegada = None
        origem = _origem_conferida(alegada)
        if origem is None:
            return self._recusar("nao_autenticada", None)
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
            id_evento=requisicao.id_evento,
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
        conta = self._exigir_conta(tx, preparado.conta)
        if preparado.rota is not None:
            return self._admitir(tx, conta, preparado, preparado.rota)
        return self._guardar_na_quarentena(tx, conta, preparado)

    def _admitir(
        self, tx: Connection, conta: str, preparado: Preparado, rota: RotaResolvida
    ) -> Admitida | Duplicada:
        origem = preparado.origem
        if not repositorio.registrar_evento(
            tx,
            conta,
            novo_id(),
            origem.namespace,
            origem.conexao,
            preparado.id_evento,
            preparado.recebido_em,
        ):
            return Duplicada()
        evento = EventoAdmitido(
            rota=rota,
            id_evento=preparado.id_evento,
            corpo=preparado.corpo,
            recebido_em=preparado.recebido_em,
            atrasado=self._agora() - preparado.recebido_em > self._limites.frescor,
        )
        self._entregar(tx, evento)
        return Admitida()

    def _guardar_na_quarentena(
        self, tx: Connection, conta: str, preparado: Preparado
    ) -> Duplicada | EmQuarentena | Recusada:
        if conta != self.conta_da_quarentena:
            raise ContaDaTransacaoDivergente("quarentena só na conta reservada da célula")
        origem = preparado.origem
        repositorio.travar_quarentena(tx)
        if repositorio.existe_na_quarentena(tx, conta, origem.namespace, preparado.id_evento):
            return Duplicada()
        limites = self._limites
        if (
            repositorio.contar_backlog(
                tx, conta, limites.backlog_por_origem, origem.namespace, origem.conexao
            )
            >= limites.backlog_por_origem
        ):
            return self._recusar_backlog("backlog_origem", preparado)
        if repositorio.contar_backlog(tx, conta, limites.backlog_por_celula) >= (
            limites.backlog_por_celula
        ):
            return self._recusar_backlog("backlog_celula", preparado)
        cifrado = self._cifra.cifrar(empacotar(origem, preparado.id_evento, preparado.corpo))
        if not repositorio.inserir_na_quarentena(
            tx,
            conta,
            novo_id(),
            origem.namespace,
            origem.conexao,
            preparado.id_evento,
            cifrado,
            preparado.recebido_em,
            preparado.recebido_em + limites.retencao,
        ):
            return Duplicada()
        self._alertas.anotar("quarentena", origem)
        return EmQuarentena()

    def _recusar_backlog(self, motivo: MotivoDeRecusa, preparado: Preparado) -> Recusada:
        if preparado.janela is not None:
            self._cotas.devolver(preparado.origem, preparado.janela)
        return self._recusar(motivo, preparado.origem)

    # -- quarentena (operador e jobs) -------------------------------------------------------

    def listar_quarentena(
        self, tx: Connection, origem: OrigemAutenticada
    ) -> list[ItemDaQuarentena]:
        """Itens da origem na quarentena, do mais antigo ao mais novo (até o backlog por origem)."""
        conta = self._exigir_conta(tx, self.conta_da_quarentena)
        conferida = _origem_conferida(origem)
        if conferida is None:
            raise TypeError("origem precisa ser OrigemAutenticada")
        linhas = repositorio.listar_da_origem(
            tx, conta, conferida.namespace, conferida.conexao, self._limites.backlog_por_origem
        )
        return [
            ItemDaQuarentena(
                id=linha["id"],
                origem=OrigemAutenticada(
                    namespace=str(linha["namespace"]), conexao=str(linha["conexao"])
                ),
                id_evento=str(linha["id_evento"]),
                recebido_em=linha["recebido_em"].astimezone(UTC),
                conteudo_cifrado=bytes(linha["conteudo_cifrado"]),
            )
            for linha in linhas
        ]

    def preparar_reprocesso(self, item: ItemDaQuarentena) -> Preparado | None:
        """Decifra e resolve a rota do item; `None` se a conta segue desconhecida.

        O `Preparado` volta por `gravar`, a admissão normal, sem passar pela taxa da borda.
        """
        if type(item) is not ItemDaQuarentena:
            raise TypeError("item precisa sair de listar_quarentena")
        rota = self._rota(item.origem)
        if rota is None:
            return None
        corpo = desempacotar(
            self._cifra.decifrar(item.conteudo_cifrado), item.origem, item.id_evento
        )
        return Preparado(
            conta=rota.tenant_id,
            origem=item.origem,
            id_evento=item.id_evento,
            corpo=corpo,
            recebido_em=item.recebido_em,
            rota=rota,
            janela=None,
        )

    def apagar_da_quarentena(self, tx: Connection, item: ItemDaQuarentena) -> bool:
        """Apaga a cópia; chame só depois que a admissão do reprocesso confirmou."""
        if type(item) is not ItemDaQuarentena:
            raise TypeError("item precisa sair de listar_quarentena")
        conta = self._exigir_conta(tx, self.conta_da_quarentena)
        return repositorio.apagar(tx, conta, item.id)

    def descartar_vencidas(
        self, tx: Connection, *, lote: int = LOTE_DE_DESCARTE
    ) -> list[RegistroDeDescarte]:
        """Apaga o que passou da retenção (`expira_em <= agora`) e registra sem conteúdo."""
        if isinstance(lote, bool) or not isinstance(lote, int) or lote < 1:
            raise ValueError("lote precisa ser inteiro positivo")
        conta = self._exigir_conta(tx, self.conta_da_quarentena)
        agora = self._agora()
        registros = []
        for linha in repositorio.descartar_vencidas(tx, conta, agora, lote):
            origem = OrigemAutenticada(
                namespace=str(linha["namespace"]), conexao=str(linha["conexao"])
            )
            registros.append(
                RegistroDeDescarte(
                    origem=origem,
                    id_evento=str(linha["id_evento"]),
                    recebido_em=linha["recebido_em"].astimezone(UTC),
                    descartado_em=agora,
                )
            )
            self._alertas.anotar("descarte", origem)
        return registros

    def drenar_alertas(self) -> list[AlertaAgregado]:
        """Alertas agregados desde a drenagem anterior, um por `(motivo, origem)`."""
        return self._alertas.drenar()
