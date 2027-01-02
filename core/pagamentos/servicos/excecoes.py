"""O que uma pessoa vê, assume e resolve. Autorizar quem age é de quem chama, antes."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection

from contracts.pedido import PedidoRef
from core.base.api import conta_da_transacao
from core.efeitos.api import registrar_alerta
from core.pagamentos.dominio.modelos import (
    PODEM_RECEBER,
    DecisaoDaPessoa,
    Excecao,
    MotivoDaExcecao,
    Situacao,
)
from core.pagamentos.infra import repositorio as repo
from core.pagamentos.servicos import estorno
from core.pagamentos.servicos.cobranca import marcar_vista, travar_cobranca
from core.pagamentos.servicos.comum import MODULO, PortasDaCobranca, utc


def listar_excecoes(
    tx: Connection, *, limite: int, apos: UUID | None = None
) -> tuple[Excecao, ...]:
    """As que esperam uma pessoa, da mais antiga à mais nova."""
    if limite < 1:
        raise ValueError("limite precisa ser positivo")
    linhas = repo.excecoes_abertas(tx, conta_da_transacao(tx), limite, apos)
    return tuple(_excecao(linha) for linha in linhas)


def assumir_excecao(tx: Connection, id_: UUID, *, pessoa: str) -> bool:
    """A pessoa passa a ser a responsável. O prazo não muda. `False`: já não está aberta."""
    return repo.assumir_excecao(tx, conta_da_transacao(tx), id_, pessoa)


def resolver_excecao(
    tx: Connection,
    id_: UUID,
    *,
    pessoa: str,
    decisao: DecisaoDaPessoa,
    visto: str | None,
    portas: PortasDaCobranca,
    agora: datetime,
) -> bool:
    """Registra o que a pessoa viu no provedor. `False`: não está aberta, ou não se resolve assim.

    `visto` é o de `Excecao`, como a pessoa o leu. Se o fato mudou desde então, nada se resolve:
    liste de novo e mostre o atual.

    Dinheiro a devolver não se resolve por palavra: fecha quando o provedor mostra a devolução
    inteira. `nao_existe` encerra a cobrança que nunca foi lida; o pedido vence na varredura.
    """
    conta, agora = conta_da_transacao(tx), utc(agora)
    linha = repo.ler_excecao(tx, conta, id_)
    if linha is None or linha.resolvida_em is not None:
        return False
    motivo = MotivoDaExcecao(linha.motivo)
    cobranca = None
    if linha.cobranca_id is not None:
        cobranca = travar_cobranca(tx, linha.cobranca_id, portas)
    linha = repo.ler_excecao(tx, conta, id_, travar=True)
    if linha is None or linha.resolvida_em is not None:
        return False
    if motivo is MotivoDaExcecao.DEVOLUCAO or linha.visto != visto:
        return False
    nao_existe = decisao is DecisaoDaPessoa.NAO_EXISTE
    if nao_existe and cobranca is not None and cobranca.id_externo is not None:
        return False
    if cobranca is not None:
        marcar_vista(tx, cobranca)
        estorno.entregar_a_pessoa(tx, cobranca, portas, agora)
        if nao_existe and cobranca.situacao in (*PODEM_RECEBER, Situacao.SEM_DESFECHO):
            repo.mudar_cobranca(
                tx,
                conta,
                cobranca.id,
                situacao=Situacao.FECHADA.value,
                fechada_em=agora,
                sem_solucao_desde=None,
            )
            repo.reler_ja(tx, conta, [cobranca.id], agora)
            portas.ao_mudar(tx, PedidoRef(tenant_id=conta, id=cobranca.pedido_id), agora)
    if motivo is MotivoDaExcecao.PROVEDOR_SEM_LISTA and linha.restauracao_id is not None:
        for lista in repo.conferencias_por_ler(tx, conta, linha.restauracao_id):
            if (lista.provedor, lista.recebedor) == (linha.provedor, linha.recebedor):
                repo.concluir_conferencia(
                    tx, conta, lista.id, ate=lista.ate, agora=agora, provada=False
                )
    repo.resolver_excecao(tx, conta, id_, por=pessoa, decisao=decisao.value, agora=agora)
    return True


def alertar_excecoes_vencidas(tx: Connection, *, agora: datetime, limite: int) -> int:
    """Um segundo alerta para a que passou do prazo sem ninguém resolver."""
    vencidas = repo.vencer_excecoes(tx, conta_da_transacao(tx), utc(agora), limite)
    for id_ in vencidas:
        registrar_alerta(tx, modulo=MODULO, motivo="excecao_atrasada", referencia=id_)
    return len(vencidas)


def _excecao(linha: Any) -> Excecao:
    return Excecao(
        id=linha.id,
        motivo=MotivoDaExcecao(linha.motivo),
        cobranca=linha.cobranca_id,
        provedor=linha.provedor,
        recebedor=linha.recebedor,
        id_externo=linha.id_externo,
        aberta_em=linha.aberta_em,
        prazo=linha.prazo,
        responsavel=linha.responsavel,
        visto=linha.visto,
    )
