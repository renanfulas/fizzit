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

Id do evento (issue #54, ADR-98): gravado cifrado com a chave da conta e deduplicado pelo índice
cego em todas as versões vivas (`VersoesDoIndice`).

Mensagem venenosa (achado A1 do #69; ADR-100, item 1(a)): se o `entregar` levanta
`MensagemInvalida` (do contrato `contracts.interpretacao`: o interpretador do conector falhou), o
registro do evento e o envelope são desfeitos por ponto de salvamento (ADR-99), sai o alerta
agregado `interpretacao` (sem corpo nem id, nem o `resumo_para_log` do erro) e a cota da origem
fica consumida. Na borda, a mensagem vira item da quarentena **na própria conta**
(`servicos/quarentena_da_conta.py`): `EmQuarentena(motivo="interpretacao")`, com ACK depois do
commit, ou `Recusada` (429 ou 503) se a cópia não persiste. No reprocesso de um item `sem_rota`
(rota que passou a existir), o mesmo: a cópia vai para a conta e o recibo leva o id do item da
célula, que só então pode ser apagado (issue #88, B1). No reprocesso de um item `interpretacao`,
o resultado é `Recusada("interpretacao")` e a cópia fica. Outra exceção (`MemoryError`, erro de
banco) sobe ao ponto de entrada. Interpretador lento (A4): sai o alerta `interpretacao_lenta`
quando a duração da interpretação passa de `TEMPO_LIMITE_DO_INTERPRETADOR` (devolvida pelo
`entregar` ou, quando a interpretação falha, anotada por ele em `evento.medida`, issue #81) ou
quando a entrega inteira (com o banco) passa de `LimitesDaEntrada.teto_da_interpretacao`; no
máximo um alerta por evento.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from pydantic import ValidationError
from sqlalchemy import Connection

from contracts.interpretacao import TEMPO_LIMITE_DO_INTERPRETADOR, MensagemInvalida
from contracts.rotas import DiretorioDeRotas, OrigemAutenticada, RotaResolvida
from core.base.api import (
    ChaveDaConta,
    exigir_chave_da_transacao,
    novo_id,
    ponto_de_salvamento,
)
from core.entrada.dominio.conta import conta_da_quarentena, conta_reservada
from core.entrada.dominio.cotas import Alertas, Cotas, CotasDaConta
from core.entrada.dominio.envelope import (
    campos_excedem_tamanho,
    campos_validos,
    origem_conferida,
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
    MedidaDaInterpretacao,
    MotivoDeRecusa,
    Preparado,
    QuarentenaVencida,
    Recusada,
    RegistroDeDescarte,
    ReprocessoNaoConfirmado,
    RequisicaoDeEntrada,
    VersoesDoIndice,
)
from core.entrada.infra import repositorio
from core.entrada.infra.id_evento import cifrar_id, indices
from core.entrada.infra.resumo import resumo_do_corpo
from core.entrada.servicos.quarentena import (
    LOTE_DE_DESCARTE,
    Quarentena,
    exigir_conta,
    repetido,
)
from core.entrada.servicos.quarentena_da_conta import (
    LIMITE_DE_LISTAGEM,
    LimitesPorConta,
    QuarentenaDaConta,
)

__all__ = [
    "LIMITE_DE_LISTAGEM",
    "LOTE_DE_DESCARTE",
    "ContaDaTransacaoDivergente",
    "Entrada",
    "Entregar",
    "LimitesPorConta",
]

Entregar = Callable[[Connection, EventoAdmitido], timedelta | None]
"""O passo seguinte da admissão normal (o envelope da C0.6), na transação da conta da rota.

Devolve a duração da interpretação (comparada com `TEMPO_LIMITE_DO_INTERPRETADOR`) ou `None`."""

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


_TABELA_DO_EVENTO = b"core.entrada_evento"


class Entrada:
    """Admissão pré-conta de uma célula. Thread-safe: cotas e alertas ficam sob trava.

    `chaves(conta)` devolve a chave da conta sem I/O (roda com a transação aberta), inclusive a da
    pseudo-conta da quarentena: cifra o id do evento e dá a chave do índice cego (ADR-98).
    `versoes_do_indice` lista as versões vivas do índice (a primeira é a de escrita); o
    `bootstrap/` passa a mesma às `Envelopes`. `cronometro` é relógio monotônico em segundos
    (padrão `time.perf_counter`), só para medir a entrega (A4).

    `limites_da_conta(conta)` devolve, sem I/O, os `LimitesDaQuarentenaDaConta` da conta: backlog,
    taxa e retenção da quarentena de interpretação (ADR-100). Sem ele (ou se ele falha ou devolve
    outro tipo), a mensagem venenosa não tem onde ficar: `Recusada("quarentena_indisponivel")`
    (503), nunca 200.
    """

    def __init__(
        self,
        *,
        celula: str,
        diretorio: DiretorioDeRotas,
        autenticador: Autenticador,
        cifra: CifraDaQuarentena,
        chaves: Callable[[str], ChaveDaConta],
        limites: LimitesDaEntrada,
        relogio: Callable[[], datetime],
        entregar: Entregar,
        versoes_do_indice: VersoesDoIndice | None = None,
        cronometro: Callable[[], float] = time.perf_counter,
        limites_da_conta: LimitesPorConta | None = None,
    ) -> None:
        if hasattr(diretorio, _COMANDO_DO_CADASTRO):
            raise TypeError("a entrada recebe só a porta de consulta das rotas, sem cadastro")
        if not callable(getattr(diretorio, "resolver", None)):
            raise TypeError("a porta de rotas precisa de resolver")
        if type(limites) is not LimitesDaEntrada:
            raise TypeError("limites precisa ser LimitesDaEntrada")
        if not callable(chaves):
            raise TypeError("chaves precisa ser chamável")
        if limites_da_conta is not None and not callable(limites_da_conta):
            raise TypeError("limites_da_conta precisa ser chamável ou None")
        versoes = VersoesDoIndice() if versoes_do_indice is None else versoes_do_indice
        if type(versoes) is not VersoesDoIndice:
            raise TypeError("versoes_do_indice precisa ser VersoesDoIndice")
        self.conta_da_quarentena = conta_da_quarentena(celula)
        self._celula = celula
        self._diretorio = _SoConsulta(diretorio)
        self._autenticador = autenticador
        self._chaves = chaves
        self._versoes = versoes
        self._limites = limites
        self._relogio = relogio
        self._entregar = entregar
        self._cronometro = cronometro
        self._cotas = Cotas(
            por_origem=limites.taxa_por_origem,
            por_celula=limites.taxa_por_celula,
            janela=limites.janela,
        )
        self._alertas = Alertas(celula)
        self._quarentena = Quarentena(
            conta=self.conta_da_quarentena,
            cifra=cifra,
            chaves=chaves,
            versoes=versoes,
            limites=limites,
            agora=self._agora,
            rota=self._rota,
            devolver_cota=self._cotas.devolver,
            alertas=self._alertas,
        )
        self._da_conta = QuarentenaDaConta(
            chaves=chaves,
            limites_da_conta=limites_da_conta,
            cotas=CotasDaConta(janela=limites.janela),
            agora=self._agora,
            rota=self._rota,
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
    ) -> Admitida | Duplicada | EmQuarentena | Recusada:
        if conta != rota.tenant_id:
            raise ContaDaTransacaoDivergente("a conta do preparado não é a da rota")
        chave = self._chaves(conta)
        exigir_chave_da_transacao(tx, chave)
        origem = preparado.origem
        resumo = resumo_do_corpo(chave, preparado.corpo)
        ids = indices(chave, origem.namespace, preparado.id_evento, self._versoes)
        ident = novo_id()
        medida = MedidaDaInterpretacao()
        evento = EventoAdmitido(
            rota=rota,
            id_evento=preparado.id_evento,
            corpo=preparado.corpo,
            recebido_em=preparado.recebido_em,
            atrasado=self._agora() - preparado.recebido_em > self._limites.frescor,
            medida=medida,
        )
        invalida = False
        lenta = False
        inicio = self._cronometro()
        try:
            # Ponto de salvamento (ADR-99): mensagem venenosa desfaz o registro do evento e o
            # envelope, sem abortar a transação do ponto de entrada.
            with ponto_de_salvamento(tx):
                anterior = repositorio.registrar_evento(
                    tx,
                    conta,
                    ident,
                    origem.namespace,
                    origem.conexao,
                    cifrar_id(chave, preparado.id_evento, tabela=_TABELA_DO_EVENTO, linha=ident),
                    ids,
                    resumo,
                    preparado.recebido_em,
                )
                if anterior is not None:
                    return repetido(
                        self._alertas,
                        anterior,
                        resumo,
                        origem,
                        quarentena_id=preparado.quarentena_id,
                    )
                interpretacao = self._entregar(tx, evento)
                lenta = (
                    type(interpretacao) is timedelta
                    and interpretacao > TEMPO_LIMITE_DO_INTERPRETADOR
                )
        except MensagemInvalida:
            # A exceção é descartada aqui, sem eco: o alerta é agregado, sem corpo nem id.
            invalida = True
        finally:
            duracao = self._cronometro() - inicio
            # A medida do evento cobre a interpretação que falhou: a `MensagemInvalida` não traz
            # a duração (issue #81). Um alerta por evento, no máximo.
            medida_lenta = (
                medida.duracao is not None and medida.duracao > TEMPO_LIMITE_DO_INTERPRETADOR
            )
            if (
                lenta
                or medida_lenta
                or timedelta(seconds=duracao) > self._limites.teto_da_interpretacao
            ):
                self._alertas.anotar("interpretacao_lenta", origem)
        if invalida:
            # A cota da origem não é devolvida: a repetição da mensagem venenosa conta contra ela.
            # O alerta agregado sai sempre, em memória (fora da transação, que pode ser desfeita).
            recusada = self._recusar("interpretacao", origem)
            if preparado.motivo_da_quarentena == "interpretacao":
                # Reprocesso de um item que já está na quarentena da conta: a cópia fica (#78);
                # nada mais.
                return recusada
            # Borda, ou reprocesso de um item `sem_rota` cuja rota passou a existir (issue #88,
            # B1): a cópia vai para a quarentena da própria conta (ADR-100), com a chave e os
            # limites da conta. Só `EmQuarentena` ou `Duplicada` dão ACK; no reprocesso, eles
            # levam o `quarentena_id` do item da célula, que só então pode ser apagado. Se a cópia
            # não persiste, a recusa é 429 ou 503 e o item da célula fica.
            return self._da_conta.guardar(tx, conta, chave, preparado, ids, resumo)
        return Admitida(quarentena_id=preparado.quarentena_id)

    # -- quarentena (operador e jobs): delega a `servicos/quarentena.py` -------------------

    def listar_quarentena(
        self, tx: Connection, origem: OrigemAutenticada
    ) -> list[ItemDaQuarentena]:
        """Itens da origem ainda no prazo, do mais antigo ao mais novo (até o backlog da origem)."""
        return self._quarentena.listar(tx, origem)

    def listar_quarentena_da_conta(
        self, tx: Connection, origem: OrigemAutenticada, *, limite: int = LIMITE_DE_LISTAGEM
    ) -> list[ItemDaQuarentena]:
        """Itens `interpretacao` da origem na conta da transação, ainda no prazo, do mais antigo
        ao mais novo (ADR-100). Só o operador lê; a leitura auditada é pendência do #46."""
        return self._da_conta.listar(tx, origem, limite)

    def preparar_reprocesso(self, item: ItemDaQuarentena) -> Preparado | None:
        """Decifra e resolve a rota do item; `None` se a conta segue desconhecida (ou, no item
        `interpretacao`, se a rota já não leva à conta dele) ou se o item passou do prazo. O
        `Preparado` volta por `gravar`, sem passar pela taxa da borda."""
        if type(item) is not ItemDaQuarentena:
            raise TypeError("item precisa sair de listar_quarentena")
        if item.motivo == "interpretacao":
            return self._da_conta.preparar_reprocesso(item)
        return self._quarentena.preparar_reprocesso(item)

    def apagar_da_quarentena(
        self, tx: Connection, item: ItemDaQuarentena, *, resultado: object
    ) -> bool:
        """Apaga a cópia; chame só depois que a admissão do reprocesso **confirmou**.

        `resultado` é o que `gravar` devolveu no reprocesso **deste** item. Só `Admitida` ou
        `Duplicada` (a cópia já está durável na conta) cujo `quarentena_id` é o `item.id` liberam o
        apagamento; no item `sem_rota`, também `EmQuarentena(motivo="interpretacao")` com esse
        `quarentena_id`: a interpretação recusou a mensagem e a cópia já está durável na
        quarentena da conta (issue #88, B1). Qualquer outro resultado levanta
        `ReprocessoNaoConfirmado` e a cópia fica, porque ela seria a única:
        `Recusada("interpretacao")` de uma mensagem venenosa (revisão de segurança do gate, M1),
        recibo montado à mão, recibo da borda (`quarentena_id` vazio) ou recibo do reprocesso de
        outro item, num laço de lote com defeito (issue #78).
        """
        tipo = type(resultado)
        if tipo not in (Admitida, Duplicada, EmQuarentena):
            raise ReprocessoNaoConfirmado("o reprocesso não admitiu o item; a cópia fica")
        if type(item) is not ItemDaQuarentena:
            raise TypeError("item precisa sair de listar_quarentena")
        if tipo is EmQuarentena and (
            item.motivo != "sem_rota" or getattr(resultado, "motivo", None) != "interpretacao"
        ):
            # Só o item da célula sai por uma cópia gravada na quarentena da conta (#88, B1).
            raise ReprocessoNaoConfirmado("o reprocesso não admitiu o item; a cópia fica")
        quarentena_id = getattr(resultado, "quarentena_id", None)
        if quarentena_id is None or quarentena_id != item.id:
            raise ReprocessoNaoConfirmado("o resultado é de outro reprocesso; a cópia fica")
        if item.motivo == "interpretacao":
            return self._da_conta.apagar(tx, item)
        return self._quarentena.apagar(tx, item)

    def descartar_vencidas(
        self, tx: Connection, *, lote: int = LOTE_DE_DESCARTE
    ) -> list[RegistroDeDescarte]:
        """Apaga o que passou da retenção (`expira_em <= agora`) e registra sem conteúdo."""
        return self._quarentena.descartar_vencidas(tx, lote)

    def descartar_vencidas_da_conta(
        self, tx: Connection, *, lote: int = LOTE_DE_DESCARTE
    ) -> list[RegistroDeDescarte]:
        """Apaga os itens `interpretacao` vencidos da conta da transação (retenção da conta,
        ADR-100), registra sem conteúdo e grava o alerta durável `descarte` de cada um."""
        return self._da_conta.descartar_vencidas(tx, lote)

    def drenar_alertas(self) -> list[AlertaAgregado]:
        """Alertas agregados da admissão e da quarentena desde a drenagem anterior, um por
        `(motivo, origem)`."""
        return self._alertas.drenar()
