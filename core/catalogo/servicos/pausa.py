"""Propor, confirmar e consultar a pausa, na transação recebida (ADR-82, ADR-143, ADR-145).

Quem escreve trava o ponteiro do catálogo do escopo antes de conferir qualquer coisa: a
autorização, a versão das pausas e a lista lidas depois disso são as que valem no efeito, e a venda
que segura o catálogo (`obter(..., travar=True)`) não cruza com a pausa.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import Connection

from contracts.canal import DeliveryStatus
from contracts.catalogo import EscopoDoCatalogo
from contracts.disponibilidade import (
    AcaoDeDisponibilidade,
    AlteracaoAplicada,
    AlteracaoNegada,
    ChaveDePropostaReutilizada,
    ComandoDeDisponibilidade,
    ItemDaRevisao,
    PausasDaLoja,
    PedidoDeAlteracao,
    ReciboDaAlteracao,
    RevisaoDaAlteracao,
    RevisaoProposta,
)
from contracts.disponibilidade import MotivoDaRecusaDaAlteracao as Motivo
from core.autorizacao import api as autorizacao
from core.catalogo.dominio import pausa as regras
from core.catalogo.dominio.pausa import ConfiguracaoDaPausa
from core.catalogo.infra import pausa as repositorio
from core.catalogo.infra import repositorio as catalogo
from core.catalogo.infra.repositorio import Escopo
from core.efeitos import api as efeitos

type LeituraDaConfiguracaoDePausa = Callable[
    [Connection, EscopoDoCatalogo], ConfiguracaoDaPausa | None
]
"""A validade da lista e os apps publicados pela loja; `None` se ela não publicou."""

_AGREGADO = "pausa_lista"
_ESPACO_DAS_LISTAS = uuid.uuid5(uuid.NAMESPACE_URL, "fizzit:catalogo:pausa_lista")


def agregado_da_lista(escopo: EscopoDoCatalogo, revisao: int) -> efeitos.RefAgregado:
    """O agregado da operação que leva a lista: único por conta, marca, loja e número."""
    nome = f"{escopo.tenant_id}:{escopo.marca.id}:{escopo.loja.id}:{revisao}"
    return efeitos.RefAgregado(tipo=_AGREGADO, id=uuid.uuid5(_ESPACO_DAS_LISTAS, nome))


def propor(
    tx: Connection,
    interno: Escopo | None,
    pedido: PedidoDeAlteracao,
    *,
    agora: datetime,
    configuracao: LeituraDaConfiguracaoDePausa,
) -> RevisaoProposta | AlteracaoNegada:
    vigente = None if interno is None else catalogo.ler_vigente(tx, interno, travar=True)
    pessoa = _id(pedido.pessoa)
    if interno is None or pessoa is None or not _autorizada(tx, pessoa, interno):
        return AlteracaoNegada(motivo=Motivo.NAO_AUTORIZADO)
    anterior = repositorio.ler_por_chave(tx, interno.conta, pedido.chave)
    if anterior is not None:
        if not _mesmo_pedido(pedido, anterior.revisao):
            raise ChaveDePropostaReutilizada("chave usada com outro pedido")
        return RevisaoProposta(revisao=anterior.revisao, repetido=True)
    publicada = configuracao(tx, pedido.escopo)
    if publicada is None:
        return AlteracaoNegada(motivo=Motivo.CONFIGURACAO_AUSENTE)
    if vigente is None:
        return AlteracaoNegada(motivo=Motivo.SEM_CATALOGO)
    itens = catalogo.ler_itens(tx, interno, vigente, pedido.itens, publicado=True)
    pausados = {p.item: p for p in repositorio.pausas(tx, interno)[1]}
    fora = tuple(i for i in pedido.itens if i not in itens and i not in pausados)
    if fora:
        return AlteracaoNegada(motivo=Motivo.ITEM_DESCONHECIDO, itens=fora)
    numero, versao = repositorio.numerar_lista(tx, interno)
    textos = {i: itens.get(i) or pausados[i] for i in pedido.itens}
    lista = RevisaoDaAlteracao(
        escopo=pedido.escopo,
        pessoa=pedido.pessoa,
        revisao=numero,
        acao=pedido.acao,
        itens=tuple(
            ItemDaRevisao(item=i, nome=t.nome, grupo=t.grupo, variacao=t.variacao)
            for i, t in textos.items()
        ),
        apps=publicada.apps,
        versao_esperada=versao,
        criada_em=agora,
        valida_ate=agora + publicada.validade_da_lista,
    )
    # Sob a trava, a mesma chave no mesmo escopo já teria sido lida acima: conflito é outro escopo.
    if not repositorio.inserir_lista(tx, interno, lista, chave=pedido.chave, pessoa=pessoa):
        raise ChaveDePropostaReutilizada("chave usada com outro pedido")
    return RevisaoProposta(revisao=lista, repetido=False)


def confirmar(
    tx: Connection,
    interno: Escopo | None,
    comando: ComandoDeDisponibilidade,
    *,
    agora: datetime,
) -> AlteracaoAplicada | AlteracaoNegada:
    vigente = None if interno is None else catalogo.ler_vigente(tx, interno, travar=True)
    pessoa = _id(comando.pessoa)
    if interno is None or pessoa is None or not _autorizada(tx, pessoa, interno):
        return AlteracaoNegada(motivo=Motivo.NAO_AUTORIZADO)
    gravada = repositorio.ler_lista(tx, interno, comando.revisao)
    if gravada is None or gravada.pessoa != pessoa or vigente is None:
        return AlteracaoNegada(motivo=Motivo.NAO_ENCONTRADA)
    lista = gravada.revisao
    if regras.diverge(comando, lista):
        return AlteracaoNegada(motivo=Motivo.COMANDO_DIVERGENTE)
    if gravada.recibo is not None:
        return _aplicada(tx, interno, vigente, lista, gravada.recibo, repetido=True)
    if repositorio.ultima_lista_da_pessoa(tx, interno, pessoa) != lista.revisao:
        return AlteracaoNegada(motivo=Motivo.REVISAO_OBSOLETA)
    if comando.dita_em is not None and not _mostrada_antes(tx, gravada, comando.dita_em):
        return AlteracaoNegada(motivo=Motivo.LISTA_NAO_MOSTRADA)
    if agora >= comando.valida_ate:
        return AlteracaoNegada(motivo=Motivo.VENCIDA)
    if repositorio.pausas(tx, interno)[0] != lista.versao_esperada:
        return AlteracaoNegada(motivo=Motivo.VERSAO_OBSOLETA)
    ids = tuple(i.item for i in lista.itens)
    if lista.acao is AcaoDeDisponibilidade.PAUSAR:
        repositorio.pausar(tx, interno, lista.itens, pessoa=pessoa, em=agora)
    else:
        repositorio.voltar(tx, interno, ids)
    recibo = ReciboDaAlteracao(
        escopo=lista.escopo,
        pessoa=lista.pessoa,
        revisao=lista.revisao,
        acao=lista.acao,
        itens=ids,
        via=comando.via,
        versao=repositorio.avancar_versao(tx, interno),
        aplicado_em=agora,
    )
    repositorio.inserir_recibo(tx, interno, recibo)
    return _aplicada(tx, interno, vigente, lista, recibo, repetido=False)


def registrar_envio(
    tx: Connection,
    interno: Escopo | None,
    revisao: int,
    operacao: uuid.UUID,
    *,
    agora: datetime,
) -> bool:
    if interno is None:
        return False
    catalogo.ler_vigente(tx, interno, travar=True)
    gravada = repositorio.ler_lista(tx, interno, revisao)
    if gravada is None or not _efetivado(tx, operacao) or not _leva(tx, operacao, gravada.revisao):
        return False
    # O primeiro envio que valeu fica: um reenvio não empurra a hora para depois do "sim".
    if gravada.envio_operacao is None or not _efetivado(tx, gravada.envio_operacao):
        repositorio.registrar_envio(tx, interno, revisao, operacao, agora)
    return True


def pausas(tx: Connection, interno: Escopo | None, escopo: EscopoDoCatalogo) -> PausasDaLoja:
    versao, itens = (0, ()) if interno is None else repositorio.pausas(tx, interno)
    return PausasDaLoja(escopo=escopo, versao=versao, itens=itens)


def pendentes(
    tx: Connection, conta: str, pessoa: str, *, agora: datetime
) -> tuple[RevisaoDaAlteracao, ...]:
    ident = _id(pessoa)
    if ident is None:
        return ()
    return tuple(
        g.revisao
        for g in repositorio.listas_mais_novas(tx, conta, ident)
        if g.recibo is None and agora < g.revisao.valida_ate
    )


def ultima_aplicada(tx: Connection, conta: str, pessoa: str) -> ReciboDaAlteracao | None:
    ident = _id(pessoa)
    return None if ident is None else repositorio.ultimo_recibo(tx, conta, ident)


def _autorizada(tx: Connection, pessoa: uuid.UUID, interno: Escopo) -> bool:
    return autorizacao.acessar(
        tx,
        pessoa,
        autorizacao.Acao.ALTERAR_DISPONIBILIDADE,
        autorizacao.Escopo.loja(interno.loja),
        na_marca=interno.marca,
    ).permitido


def _mesmo_pedido(pedido: PedidoDeAlteracao, lista: RevisaoDaAlteracao) -> bool:
    return (
        pedido.escopo == lista.escopo
        and pedido.pessoa == lista.pessoa
        and pedido.acao is lista.acao
        and pedido.itens == tuple(i.item for i in lista.itens)
    )


def _mostrada_antes(tx: Connection, gravada: repositorio.ListaGravada, dita_em: datetime) -> bool:
    """O envio ainda vale agora e foi dado como efetivado antes de a pessoa responder."""
    return (
        gravada.envio_operacao is not None
        and gravada.enviada_em is not None
        and gravada.enviada_em < dita_em
        and _efetivado(tx, gravada.envio_operacao)
    )


def _leva(tx: Connection, operacao: uuid.UUID, lista: RevisaoDaAlteracao) -> bool:
    """A operação foi registrada para esta lista, e não para outra mensagem da conta."""
    envio = efeitos.situacao(tx, operacao)
    return (
        envio is not None
        and envio.agregado == agregado_da_lista(lista.escopo, lista.revisao)
        and envio.revisao == lista.revisao
    )


def _efetivado(tx: Connection, operacao: uuid.UUID) -> bool:
    envio = efeitos.situacao(tx, operacao)
    return (
        envio is not None
        and envio.estado is efeitos.EstadoDaOperacao.ACEITA
        and envio.status_de_entrega != DeliveryStatus.FALHOU.value
    )


def _aplicada(
    tx: Connection,
    interno: Escopo,
    vigente: int,
    lista: RevisaoDaAlteracao,
    recibo: ReciboDaAlteracao,
    *,
    repetido: bool,
) -> AlteracaoAplicada:
    ids = tuple(i.item for i in lista.itens)
    return regras.aplicada(
        lista,
        recibo,
        {p.item for p in repositorio.pausas(tx, interno)[1]},
        catalogo.ler_itens(tx, interno, vigente, ids, publicado=True),
        repetido=repetido,
    )


def _id(valor: str) -> uuid.UUID | None:
    """Só a forma canônica: dois textos diferentes nunca são a mesma pessoa."""
    try:
        ident = uuid.UUID(valor)
    except ValueError:
        return None
    return ident if str(ident) == valor else None
