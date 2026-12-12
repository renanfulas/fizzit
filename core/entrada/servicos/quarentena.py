"""Quarentena cifrada da célula, com backlog, prazo e descarte (ADR-57, ADR-71, ADR-82).

`Quarentena` guarda, lista, prepara o reprocesso, apaga e descarta os eventos de conta
desconhecida, sempre na transação da pseudo-conta reservada da célula. A fachada `Entrada`
(`servicos/admissao.py`) a monta e delega; quem chama de fora usa só `core.entrada.api`.

O id do evento fica cifrado com a chave da pseudo-conta e a deduplicação usa o índice cego com a
chave de índice dela, em todas as versões vivas (ADR-97, ADR-98; issue #54).

Também ficam aqui as duas regras que a admissão na conta reusa: `exigir_conta` (a transação é da
conta esperada) e `repetido` (repetição do evento, com alerta `colisao` se o conteúdo mudou).

Nada aqui abre, confirma ou desfaz transação, nem loga: o que a operação precisa sai pelos alertas
agregados que a `Entrada` drena.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Connection

from contracts.rotas import OrigemAutenticada, RotaResolvida
from core.base.api import (
    ChaveDaConta,
    CifraIlegivel,
    conta_da_transacao,
    exigir_chave_da_transacao,
    novo_id,
)
from core.entrada.dominio.cotas import Alertas
from core.entrada.dominio.envelope import (
    ConteudoDivergente,
    desempacotar,
    empacotar,
    origem_conferida,
)
from core.entrada.dominio.modelos import (
    CifraDaQuarentena,
    ContaDaTransacaoDivergente,
    Duplicada,
    EmQuarentena,
    ItemDaQuarentena,
    LimitesDaEntrada,
    MotivoDeRecusa,
    Preparado,
    Recusada,
    RegistroDeDescarte,
    VersoesDoIndice,
)
from core.entrada.infra import repositorio
from core.entrada.infra.id_evento import cifrar_id, decifrar_id, indices
from core.entrada.infra.resumo import resumo_do_corpo

LOTE_DE_DESCARTE = 1000
"""Itens vencidos apagados por chamada de `descartar_vencidas`."""

_TABELA = b"core.entrada_quarentena"
_TABELA_DO_DESCARTE = b"core.entrada_quarentena_descarte"


def exigir_conta(tx: Connection, esperada: str) -> str:
    """A conta da transação, se for `esperada`; senão `ContaDaTransacaoDivergente`."""
    conta = conta_da_transacao(tx)
    if conta != esperada:
        raise ContaDaTransacaoDivergente("a transação não é da conta esperada")
    return conta


def repetido(
    alertas: Alertas,
    anterior: bytes,
    resumo: bytes,
    origem: OrigemAutenticada,
    *,
    quarentena_id: UUID | None = None,
) -> Duplicada:
    """Repetição do evento: ACK sem efeito; conteúdo outro dá alerta. No reprocesso, o recibo leva
    o id do item da quarentena (issue #78) só se o conteúdo é o mesmo: na colisão a cópia da
    quarentena é a única com aquele conteúdo e não pode ser apagada (B2 da revisão)."""
    if anterior != resumo:
        alertas.anotar("colisao", origem)
        return Duplicada()
    return Duplicada(quarentena_id=quarentena_id)


class Quarentena:
    """A quarentena da pseudo-conta `conta` de uma célula.

    Recebe da `Entrada` o relógio UTC, a rota já conferida, a devolução de cota (quando o backlog
    recusa), os alertas agregados (os mesmos da admissão), a fonte das chaves (a da pseudo-conta
    cifra o id do evento e dá a chave do índice cego) e as versões vivas do índice.
    """

    def __init__(
        self,
        *,
        conta: str,
        cifra: CifraDaQuarentena,
        chaves: Callable[[str], ChaveDaConta],
        versoes: VersoesDoIndice,
        limites: LimitesDaEntrada,
        agora: Callable[[], datetime],
        rota: Callable[[OrigemAutenticada], RotaResolvida | None],
        devolver_cota: Callable[[OrigemAutenticada, int], None],
        alertas: Alertas,
    ) -> None:
        self.conta = conta
        self._cifra = cifra
        self._chaves = chaves
        self._versoes = versoes
        self._limites = limites
        self._agora = agora
        self._rota = rota
        self._devolver_cota = devolver_cota
        self._alertas = alertas

    def __repr__(self) -> str:
        return "Quarentena(<oculta>)"

    def _chave(self, tx: Connection) -> ChaveDaConta:
        chave = self._chaves(self.conta)
        exigir_chave_da_transacao(tx, chave)
        return chave

    def _recusar(self, motivo: MotivoDeRecusa, preparado: Preparado) -> Recusada:
        if preparado.janela is not None:
            self._devolver_cota(preparado.origem, preparado.janela)
        self._alertas.anotar(motivo, preparado.origem)
        return Recusada(motivo)

    def guardar(
        self, tx: Connection, conta: str, preparado: Preparado
    ) -> Duplicada | EmQuarentena | Recusada:
        """Deduplica, confere o backlog e grava cifrado, na transação da pseudo-conta."""
        if conta != self.conta:
            raise ContaDaTransacaoDivergente("quarentena só na conta reservada da célula")
        chave = self._chave(tx)
        origem = preparado.origem
        ids = indices(chave, origem.namespace, preparado.id_evento, self._versoes)
        repositorio.travar_quarentena(tx, conta)
        # Resumo com a chave da pseudo-conta: a linha mora nela (issue #46, item 10).
        resumo = resumo_do_corpo(chave, preparado.corpo)
        anterior = repositorio.resumo_na_quarentena(tx, conta, origem.namespace, ids.vivos)
        if anterior is not None:
            return repetido(self._alertas, anterior, resumo, origem)
        limites = self._limites
        if (
            repositorio.contar_backlog(
                tx, conta, limites.backlog_por_origem, origem.namespace, origem.conexao
            )
            >= limites.backlog_por_origem
        ):
            return self._recusar("backlog_origem", preparado)
        if repositorio.contar_backlog(tx, conta, limites.backlog_por_celula) >= (
            limites.backlog_por_celula
        ):
            return self._recusar("backlog_celula", preparado)
        cifrado = self._cifra.cifrar(empacotar(origem, preparado.id_evento, preparado.corpo))
        ident = novo_id()
        if not repositorio.inserir_na_quarentena(
            tx,
            conta,
            ident,
            origem.namespace,
            origem.conexao,
            cifrar_id(chave, preparado.id_evento, tabela=_TABELA, linha=ident),
            ids.escrita,
            cifrado,
            resumo,
            preparado.recebido_em,
            preparado.recebido_em + limites.retencao,
        ):
            return Duplicada()
        self._alertas.anotar("quarentena", origem)
        return EmQuarentena()

    def listar(self, tx: Connection, origem: OrigemAutenticada) -> list[ItemDaQuarentena]:
        """Itens da origem ainda no prazo, do mais antigo ao mais novo (até o backlog da origem).

        Item cujo id do evento não abre fica de fora, com o alerta `conteudo_divergente`.
        """
        conta = exigir_conta(tx, self.conta)
        conferida = origem_conferida(origem)
        if conferida is None:
            raise TypeError("origem precisa ser OrigemAutenticada")
        chave = self._chave(tx)
        linhas = repositorio.listar_da_origem(
            tx,
            conta,
            conferida.namespace,
            conferida.conexao,
            self._agora(),
            self._limites.backlog_por_origem,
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
                )
            )
        return itens

    def preparar_reprocesso(self, item: ItemDaQuarentena) -> Preparado | None:
        """Decifra e resolve a rota do item; `None` se a conta segue desconhecida ou se o item
        passou do prazo (o descarte o apaga).

        O `Preparado` volta por `gravar`, a admissão normal, sem passar pela taxa da borda; `gravar`
        confere o prazo de novo. Cifrado que não abre ou não é da linha levanta
        `CifraIlegivel` ou `ConteudoDivergente` e anota o alerta `conteudo_divergente`.
        """
        if type(item) is not ItemDaQuarentena:
            raise TypeError("item precisa sair de listar_quarentena")
        if self._agora() >= item.expira_em:
            return None
        rota = self._rota(item.origem)
        if rota is None:
            return None
        try:
            corpo = desempacotar(
                self._cifra.decifrar(item.conteudo_cifrado), item.origem, item.id_evento
            )
        except (CifraIlegivel, ConteudoDivergente):
            self._alertas.anotar("conteudo_divergente", item.origem)
            raise
        return Preparado(
            conta=rota.tenant_id,
            origem=item.origem,
            id_evento=item.id_evento,
            corpo=corpo,
            recebido_em=item.recebido_em,
            rota=rota,
            janela=None,
            expira_em=item.expira_em,
            quarentena_id=item.id,
            motivo_da_quarentena="sem_rota",
        )

    def apagar(self, tx: Connection, item: ItemDaQuarentena) -> bool:
        """Apaga a cópia; chame só depois que a admissão do reprocesso confirmou."""
        if type(item) is not ItemDaQuarentena:
            raise TypeError("item precisa sair de listar_quarentena")
        conta = exigir_conta(tx, self.conta)
        return repositorio.apagar(tx, conta, item.id)

    def descartar_vencidas(self, tx: Connection, lote: int) -> list[RegistroDeDescarte]:
        """Apaga o que passou da retenção (`expira_em <= agora`) e registra sem conteúdo.

        O id do evento é recifrado para a linha do registro. Se não abrir, o registro guarda o
        índice e o cifrado como estavam, fica fora da lista devolvida e sai `conteudo_divergente`.
        """
        if isinstance(lote, bool) or not isinstance(lote, int) or lote < 1:
            raise ValueError("lote precisa ser inteiro positivo")
        conta = exigir_conta(tx, self.conta)
        chave = self._chave(tx)
        agora = self._agora()
        registros = []
        for linha in repositorio.apagar_vencidas(tx, conta, agora, lote):
            origem = OrigemAutenticada(
                namespace=str(linha["namespace"]), conexao=str(linha["conexao"])
            )
            ident = novo_id()
            cifrado = bytes(linha["id_evento_cifrado"])
            try:
                id_evento: str | None = decifrar_id(
                    chave, cifrado, tabela=_TABELA, linha=linha["id"]
                )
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
            )
            if id_evento is None:
                self._alertas.anotar("conteudo_divergente", origem)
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
            self._alertas.anotar("descarte", origem)
        return registros
