"""Quarentena de interpretação na própria conta (ADR-100, item 1(a); issue #69, A1).

A mensagem autenticada, dentro dos limites e com rota conhecida, que o interpretador do conector
recusa ("venenosa") vira item de `core.entrada_quarentena` com `tenant_id` da conta da rota e
`motivo` `interpretacao`: corpo e id do evento cifrados com a chave da conta (ADR-11, ADR-98),
deduplicação pelo índice cego com a chave de índice da conta. O item não é a quarentena da ADR-57
(já tem conta): só reaproveita a tabela e o serviço (deduplicação, backlog, prazo, descarte sem
conteúdo, reprocesso pelo operador com o protocolo do #78).

- Backlog e taxa por conta e por namespace, separados do orçamento da célula (ADR-06, ADR-71),
  com limites configurados por conta (`LimitesDaQuarentenaDaConta`); retenção da conta (ADR-49,
  ADR-39), não o prazo curto da quarentena sem conta.
- Gravado o item, o alerta durável `interpretacao` nasce na mesma transação
  (`core.efeitos.api.registrar_alerta`, módulo `entrada`, #72), com referência ao id do item e sem
  corpo nem id do evento. Se a cópia não persiste (taxa, backlog, limites ausentes ou erro do
  banco), nada fica: a resposta é `Recusada` (429 ou 503, nunca 200) e o alerta agregado do motivo
  sai em memória, fora da transação.
- No vencimento, `descartar_vencidas` apaga o item, deixa o registro sem conteúdo e grava o
  alerta durável `descarte`.
- Repetição do mesmo evento com outro conteúdo (colisão): 200 (`Duplicada`), o corpo novo não é
  gravado e o alerta durável `colisao` referencia o item guardado (issue #88, B4).

Nada aqui abre, confirma ou desfaz transação, nem loga. A `Entrada` (`servicos/admissao.py`) monta
este serviço e delega; quem chama de fora usa só `core.entrada.api`.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Connection
from sqlalchemy.exc import SQLAlchemyError

from contracts.rotas import OrigemAutenticada, RotaResolvida
from core.base.api import (
    ChaveDaConta,
    CifraIlegivel,
    conta_da_transacao,
    exigir_chave_da_transacao,
    novo_id,
    ponto_de_salvamento,
)
from core.efeitos.api import registrar_alerta
from core.entrada.dominio.conta import conta_reservada
from core.entrada.dominio.cotas import Alertas, CotasDaConta
from core.entrada.dominio.envelope import (
    ConteudoDivergente,
    desempacotar,
    empacotar,
    origem_conferida,
)
from core.entrada.dominio.modelos import (
    MODULO_DO_ALERTA,
    ContaDaTransacaoDivergente,
    Duplicada,
    EmQuarentena,
    ItemDaQuarentena,
    LimitesDaQuarentenaDaConta,
    MotivoDeRecusa,
    MotivoDoAlertaDuravel,
    Preparado,
    Recusada,
    RegistroDeDescarte,
)
from core.entrada.infra import repositorio
from core.entrada.infra.cifra import cifrar_conteudo_da_conta, decifrar_conteudo_da_conta
from core.entrada.infra.id_evento import IdDoEvento, cifrar_id, decifrar_id
from core.entrada.servicos.quarentena import exigir_conta, repetido

MOTIVO = "interpretacao"
"""Valor da coluna `motivo` dos itens deste serviço."""

LIMITE_DE_LISTAGEM = 1000
"""Itens por chamada de `listar` (do mais antigo ao mais novo)."""

_TABELA = b"core.entrada_quarentena"
_TABELA_DO_DESCARTE = b"core.entrada_quarentena_descarte"

LimitesPorConta = Callable[[str], LimitesDaQuarentenaDaConta]
"""Limites da quarentena de interpretação da conta, sem I/O (roda com a transação aberta)."""


def _conta_real(tx: Connection) -> str:
    conta = conta_da_transacao(tx)
    if conta_reservada(conta):
        raise ContaDaTransacaoDivergente("a quarentena de interpretação é da conta, não da célula")
    return conta


class QuarentenaDaConta:
    """Itens `interpretacao` das contas de uma célula, cada um na transação da própria conta."""

    def __init__(
        self,
        *,
        chaves: Callable[[str], ChaveDaConta],
        limites_da_conta: LimitesPorConta | None,
        cotas: CotasDaConta,
        agora: Callable[[], datetime],
        rota: Callable[[OrigemAutenticada], RotaResolvida | None],
        alertas: Alertas,
    ) -> None:
        self._chaves = chaves
        self._limites_da_conta = limites_da_conta
        self._cotas = cotas
        self._agora = agora
        self._rota = rota
        self._alertas = alertas

    def __repr__(self) -> str:
        return "QuarentenaDaConta(<oculta>)"

    def _limites(self, conta: str) -> LimitesDaQuarentenaDaConta | None:
        if self._limites_da_conta is None:
            return None
        try:
            limites: object = self._limites_da_conta(conta)
        except Exception:  # noqa: BLE001 - configuração ausente ou com erro: a cópia não persiste
            return None
        return limites if type(limites) is LimitesDaQuarentenaDaConta else None

    def _recusar(self, motivo: MotivoDeRecusa, origem: OrigemAutenticada) -> Recusada:
        self._alertas.anotar(motivo, origem)
        return Recusada(motivo)

    def _chave(self, tx: Connection, conta: str) -> ChaveDaConta:
        chave = self._chaves(conta)
        exigir_chave_da_transacao(tx, chave)
        return chave

    # -- gravação (borda) -------------------------------------------------------------------

    def guardar(
        self,
        tx: Connection,
        conta: str,
        chave: ChaveDaConta,
        preparado: Preparado,
        ids: IdDoEvento,
        resumo: bytes,
    ) -> Duplicada | EmQuarentena | Recusada:
        """Guarda a mensagem que a interpretação recusou na quarentena da conta da transação.

        Chamada pela `Entrada` na transação da conta da rota, depois que o registro do evento foi
        desfeito. Repetição do mesmo evento dá `Duplicada` (ACK sem item novo; conteúdo outro dá
        `colisao`), conferida **antes** dos limites da conta: sem eles, ou com o backlog cheio, a
        repetição ainda tem ACK (issue #88, B3). A cópia roda num ponto de salvamento (ADR-99):
        erro do banco desfaz só ela e vira `Recusada("quarentena_indisponivel")`, sem cadeia nem
        eco.
        """
        origem = preparado.origem
        consumida: list[int] = []
        try:
            with ponto_de_salvamento(tx):
                return self._gravar(tx, conta, chave, preparado, ids, resumo, consumida)
        except SQLAlchemyError:
            pass
        # Fora do `except`: a exceção do banco não fica no contexto de nada que sai daqui.
        for indice in consumida:
            self._cotas.devolver(conta, origem.namespace, indice)
        return self._recusar("quarentena_indisponivel", origem)

    def _repetido(
        self,
        tx: Connection,
        anterior: tuple[UUID, bytes],
        resumo: bytes,
        preparado: Preparado,
    ) -> Duplicada:
        """Repetição de um evento já guardado na quarentena da conta: ACK sem item novo.

        Conteúdo outro (colisão, issue #88 B4): o corpo novo **não** é gravado (o item guardado
        segue como referência e a premissa de id único por namespace falhou), sai o alerta
        agregado `colisao` e, na mesma transação, o alerta durável `colisao` com referência ao id
        do item guardado, sem corpo nem id do evento; enquanto esse alerta espera entrega, outra
        colisão do mesmo item não grava mais um (#231). O recibo sai sem `quarentena_id`: no
        reprocesso, a cópia da célula divergente não pode ser apagada (B2 da revisão do gate).
        """
        item_id, resumo_anterior = anterior
        if resumo_anterior != resumo:
            registrar_alerta(
                tx,
                modulo=MODULO_DO_ALERTA,
                motivo=MotivoDoAlertaDuravel.COLISAO.value,
                referencia=item_id,
                enquanto_pendente=True,  # sob a trava da quarentena da conta
            )
        return repetido(
            self._alertas,
            resumo_anterior,
            resumo,
            preparado.origem,
            quarentena_id=preparado.quarentena_id,
        )

    def _gravar(
        self,
        tx: Connection,
        conta: str,
        chave: ChaveDaConta,
        preparado: Preparado,
        ids: IdDoEvento,
        resumo: bytes,
        consumida: list[int],
    ) -> Duplicada | EmQuarentena | Recusada:
        origem = preparado.origem
        repositorio.travar_quarentena_da_conta(tx, conta)
        anterior = repositorio.item_na_quarentena(tx, conta, origem.namespace, ids.vivos)
        if anterior is not None:
            # Deduplicação antes dos limites (issue #88, B3): a repetição de um item já guardado
            # tem ACK mesmo se a configuração da conta sumiu ou o backlog encheu.
            return self._repetido(tx, anterior, resumo, preparado)
        limites = self._limites(conta)
        if limites is None:
            return self._recusar("quarentena_indisponivel", origem)
        por_namespace = limites.backlog_por_namespace
        if repositorio.contar_backlog(tx, conta, por_namespace, origem.namespace) >= por_namespace:
            return self._recusar("backlog_namespace", origem)
        if repositorio.contar_backlog(tx, conta, limites.backlog_por_conta) >= (
            limites.backlog_por_conta
        ):
            return self._recusar("backlog_conta", origem)
        motivo, indice = self._cotas.consumir(
            conta,
            origem.namespace,
            self._agora(),
            por_conta=limites.taxa_por_conta,
            por_namespace=limites.taxa_por_namespace,
        )
        if motivo is not None:
            return self._recusar(motivo, origem)
        consumida.append(indice)
        ident = novo_id()
        conteudo = cifrar_conteudo_da_conta(
            chave, empacotar(origem, preparado.id_evento, preparado.corpo), linha=ident
        )
        if not repositorio.inserir_na_quarentena(
            tx,
            conta,
            ident,
            origem.namespace,
            origem.conexao,
            cifrar_id(chave, preparado.id_evento, tabela=_TABELA, linha=ident),
            ids.escrita,
            conteudo,
            resumo,
            preparado.recebido_em,
            preparado.recebido_em + limites.retencao,
            motivo=MOTIVO,
        ):
            # Outra gravação do mesmo evento venceu (o índice de escrita já estava lá).
            consumida.clear()
            self._cotas.devolver(conta, origem.namespace, indice)
            return Duplicada()
        registrar_alerta(
            tx,
            modulo=MODULO_DO_ALERTA,
            motivo=MotivoDoAlertaDuravel.INTERPRETACAO.value,
            referencia=ident,
        )
        return EmQuarentena(motivo="interpretacao", quarentena_id=preparado.quarentena_id)

    # -- operador e jobs --------------------------------------------------------------------

    def listar(
        self, tx: Connection, origem: OrigemAutenticada, limite: int
    ) -> list[ItemDaQuarentena]:
        """Itens `interpretacao` da origem na conta da transação, ainda no prazo.

        Item cujo id do evento não abre fica de fora, com o alerta `conteudo_divergente`.
        """
        if isinstance(limite, bool) or not isinstance(limite, int) or limite < 1:
            raise ValueError("limite precisa ser inteiro positivo")
        conferida = origem_conferida(origem)
        if conferida is None:
            raise TypeError("origem precisa ser OrigemAutenticada")
        conta = _conta_real(tx)
        chave = self._chave(tx, conta)
        linhas = repositorio.listar_da_origem(
            tx,
            conta,
            conferida.namespace,
            conferida.conexao,
            self._agora(),
            limite,
            motivo=MOTIVO,
        )
        itens: list[ItemDaQuarentena] = []
        for linha in linhas:
            origem_da_linha = OrigemAutenticada(
                namespace=str(linha["namespace"]), conexao=str(linha["conexao"])
            )
            try:
                id_evento = decifrar_id(
                    chave, bytes(linha["id_evento_cifrado"]), tabela=_TABELA, linha=linha["id"]
                )
            except CifraIlegivel:
                self._alertas.anotar("conteudo_divergente", origem_da_linha)
                continue
            itens.append(
                ItemDaQuarentena(
                    id=linha["id"],
                    origem=origem_da_linha,
                    id_evento=id_evento,
                    recebido_em=linha["recebido_em"].astimezone(UTC),
                    expira_em=linha["expira_em"].astimezone(UTC),
                    conteudo_cifrado=bytes(linha["conteudo_cifrado"]),
                    motivo="interpretacao",
                    conta=conta,
                )
            )
        return itens

    def preparar_reprocesso(self, item: ItemDaQuarentena) -> Preparado | None:
        """Decifra com a chave da conta do item e resolve a rota; `None` se o item venceu ou se a
        rota da origem já não leva à conta do item (a cópia fica até o operador ou o descarte).

        Cifrado que não abre ou não é da linha levanta `CifraIlegivel` ou `ConteudoDivergente` e
        anota `conteudo_divergente`.
        """
        conta = item.conta
        if conta is None or conta_reservada(conta):
            raise TypeError("item de interpretação precisa da conta")
        if self._agora() >= item.expira_em:
            return None
        rota = self._rota(item.origem)
        if rota is None or rota.tenant_id != conta:
            return None
        chave = self._chaves(conta)
        try:
            corpo = desempacotar(
                decifrar_conteudo_da_conta(chave, item.conteudo_cifrado, linha=item.id),
                item.origem,
                item.id_evento,
            )
        except (CifraIlegivel, ConteudoDivergente):
            self._alertas.anotar("conteudo_divergente", item.origem)
            raise
        return Preparado(
            conta=conta,
            origem=item.origem,
            id_evento=item.id_evento,
            corpo=corpo,
            recebido_em=item.recebido_em,
            rota=rota,
            janela=None,
            expira_em=item.expira_em,
            quarentena_id=item.id,
            motivo_da_quarentena="interpretacao",
        )

    def apagar(self, tx: Connection, item: ItemDaQuarentena) -> bool:
        """Apaga a cópia na conta do item; a `Entrada` já conferiu o resultado do reprocesso."""
        if item.conta is None or conta_reservada(item.conta):
            raise TypeError("item de interpretação precisa da conta")
        conta = exigir_conta(tx, item.conta)
        return repositorio.apagar(tx, conta, item.id)

    def descartar_vencidas(self, tx: Connection, lote: int) -> list[RegistroDeDescarte]:
        chave = self._chave(tx, _conta_real(tx))
        return descartar_vencidas(tx, chave, agora=self._agora(), lote=lote, alertas=self._alertas)


def descartar_vencidas(
    tx: Connection, chave: ChaveDaConta, *, agora: datetime, lote: int, alertas: Alertas
) -> list[RegistroDeDescarte]:
    """Apaga os itens vencidos da conta da transação e registra sem conteúdo, com o alerta
    durável `descarte` (referência ao id do item) por registro novo. A retenção agendada a chama
    direto: só precisa da chave da conta."""
    if isinstance(lote, bool) or not isinstance(lote, int) or lote < 1:
        raise ValueError("lote precisa ser inteiro positivo")
    conta = _conta_real(tx)
    registros: list[RegistroDeDescarte] = []
    for linha in repositorio.apagar_vencidas(tx, conta, agora, lote, motivo=MOTIVO):
        origem = OrigemAutenticada(namespace=str(linha["namespace"]), conexao=str(linha["conexao"]))
        ident = novo_id()
        cifrado = bytes(linha["id_evento_cifrado"])
        try:
            id_evento: str | None = decifrar_id(chave, cifrado, tabela=_TABELA, linha=linha["id"])
        except CifraIlegivel:
            id_evento = None
        recebido_em = linha["recebido_em"].astimezone(UTC)
        novo = repositorio.registrar_descarte(
            tx,
            conta,
            ident,
            origem.namespace,
            origem.conexao,
            cifrado
            if id_evento is None
            else cifrar_id(chave, id_evento, tabela=_TABELA_DO_DESCARTE, linha=ident),
            str(linha["id_evento_indice"]),
            recebido_em,
            agora,
            motivo=MOTIVO,
        )
        if novo:
            registrar_alerta(
                tx,
                modulo=MODULO_DO_ALERTA,
                motivo=MotivoDoAlertaDuravel.DESCARTE.value,
                referencia=linha["id"],
            )
        if id_evento is None:
            alertas.anotar("conteudo_divergente", origem)
            continue
        if not novo:
            continue
        registros.append(
            RegistroDeDescarte(
                origem=origem,
                id_evento=id_evento,
                recebido_em=recebido_em,
                descartado_em=agora,
            )
        )
        alertas.anotar("descarte", origem)
    return registros
