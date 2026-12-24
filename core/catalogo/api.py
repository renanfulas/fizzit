"""Interface pública do módulo `catalogo`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Catálogo publicado de uma loja vendendo por uma marca, com preço e disponibilidade na mesma versão
(ADR-64, ADR-80, ADR-120). As funções têm as garantias das portas `PublicacaoDeCatalogo`
(`publicar`, `voltar`) e `ConsultaDeCatalogo` (`obter`, `buscar`) de `contracts.catalogo`, mas
recebem a transação aberta pelo ponto de entrada e nunca confirmam, desfazem nem abrem outra
(ADR-82). O adaptador que cumpre a porta abre uma transação curta por chamada e fica no
`bootstrap/`; o da consulta usa `somente_leitura=True` e não alcança `publicar` (ADR-88, ADR-89).

A transação precisa ser da conta do escopo: outra conta levanta `ContaDivergente`. Autorizar quem
publica é de quem chama, antes.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from contextlib import AbstractContextManager

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import Connection

from contracts.catalogo import (
    LIMITE_DA_PAGINA,
    LIMITE_DE_IDS,
    AutorDaPublicacao,
    CargaDeCatalogo,
    CatalogoPublicado,
    EscopoDesconhecido,
    EscopoDoCatalogo,
    FiltroDeCatalogo,
    ItensConsultados,
    PaginaDeCatalogo,
    SemCatalogo,
    VersaoInexistente,
    VersaoObsoleta,
)
from contracts.conta import ContaDivergente, IdOpaco
from core.base.api import conta_da_transacao
from core.catalogo.dominio import listagem
from core.catalogo.infra import repositorio
from core.catalogo.infra.repositorio import Escopo
from core.observabilidade.api import SpanSeguro, iniciar_span
from core.organizacao.api import marcas_da_loja

__all__ = ["buscar", "obter", "publicar", "voltar"]

_IDS: TypeAdapter[tuple[str, ...]] = TypeAdapter(tuple[IdOpaco, ...])


def publicar(
    tx: Connection, carga: CargaDeCatalogo, *, esperada: int | None, autor: AutorDaPublicacao
) -> CatalogoPublicado | VersaoObsoleta:
    """Troca o catálogo do escopo pela carga; vale quando quem chamou confirmar a transação.

    Só publica se `esperada` é a vigente (`None`: ainda não há catálogo). Publicações do mesmo
    escopo se enfileiram na linha do ponteiro até o fim da transação. Número de cartão em nome,
    grupo, variação, categoria ou descrição é redigido antes de gravar. Levanta
    `EscopoDesconhecido`.
    """
    with _span("catalogo.publicar", carga.escopo) as span:
        escopo = _escopo_ligado(tx, carga.escopo)
        atual = repositorio.ler_vigente(tx, escopo, travar=True)
        if atual != esperada:
            return VersaoObsoleta(escopo=carga.escopo, atual=atual)
        versao = repositorio.avancar(tx, escopo, atual)
        if versao is None:
            return VersaoObsoleta(escopo=carga.escopo, atual=repositorio.ler_vigente(tx, escopo))
        recibo = _registrar(tx, escopo, carga.escopo, versao, len(carga.itens), autor, None)
        repositorio.inserir_itens(tx, escopo, versao, carga.itens)
        _marcar(span, recibo)
        return recibo


def voltar(
    tx: Connection,
    escopo: EscopoDoCatalogo,
    *,
    para: int,
    esperada: int | None,
    autor: AutorDaPublicacao,
) -> CatalogoPublicado | VersaoObsoleta | VersaoInexistente:
    """Publica de novo o conteúdo inteiro da versão `para`, como versão nova.

    Mesmas garantias de `publicar`. A versão obsoleta responde antes da inexistente. Levanta
    `EscopoDesconhecido`.
    """
    with _span("catalogo.voltar", escopo) as span:
        interno = _escopo_ligado(tx, escopo)
        atual = repositorio.ler_vigente(tx, interno, travar=True)
        if atual != esperada:
            return VersaoObsoleta(escopo=escopo, atual=atual)
        # Montada antes da consulta: `para` fora da faixa do contrato levanta `ValueError` aqui.
        inexistente = VersaoInexistente(escopo=escopo, versao=para)
        itens = repositorio.contar_itens(tx, interno, para)
        if itens is None:
            return inexistente
        versao = repositorio.avancar(tx, interno, atual)
        if versao is None:
            return VersaoObsoleta(escopo=escopo, atual=repositorio.ler_vigente(tx, interno))
        recibo = _registrar(tx, interno, escopo, versao, itens, autor, para)
        repositorio.copiar_itens(tx, interno, de=para, para=versao)
        _marcar(span, recibo)
        return recibo


def obter(
    tx: Connection, escopo: EscopoDoCatalogo, ids: Sequence[str]
) -> ItensConsultados | SemCatalogo:
    """Itens pelos ids, na ordem pedida e sem repetição, da versão vigente.

    `ValueError` para id fora do formato, lista vazia ou mais de `LIMITE_DE_IDS` distintos; a
    mensagem não repete o id, que pode ter vindo do modelo.
    """
    pedidos = _ids_validos(ids)
    interno = _escopo(tx, escopo)
    versao = None if interno is None else repositorio.ler_vigente(tx, interno)
    if interno is None or versao is None:
        return SemCatalogo(escopo=escopo)
    achados = repositorio.ler_itens(tx, interno, versao, pedidos)
    return ItensConsultados(
        escopo=escopo,
        versao=versao,
        itens=tuple(achados[i] for i in pedidos if i in achados),
        nao_encontrados=tuple(i for i in pedidos if i not in achados),
    )


def buscar(
    tx: Connection, escopo: EscopoDoCatalogo, filtro: FiltroDeCatalogo, cursor: str | None = None
) -> PaginaDeCatalogo | SemCatalogo | VersaoObsoleta:
    """Uma página dos itens que atendem ao filtro, por nome, esgotados incluídos e marcados.

    Cursor de versão anterior dá `VersaoObsoleta`; de outro escopo ou filtro levanta
    `CursorInvalido`.
    """
    consulta = listagem.resumo_da_consulta(escopo, filtro)
    base, apos = (None, 0) if cursor is None else listagem.abrir_cursor(cursor, consulta)
    interno = _escopo(tx, escopo)
    versao = None if interno is None else repositorio.ler_vigente(tx, interno)
    if interno is None or versao is None:
        return SemCatalogo(escopo=escopo)
    if base is not None and base != versao:
        return VersaoObsoleta(escopo=escopo, atual=versao)
    palavras = listagem.palavras(filtro.termo)
    if palavras is None:
        return PaginaDeCatalogo(escopo=escopo, versao=versao, itens=())
    achados = repositorio.listar(
        tx,
        interno,
        versao,
        palavras=palavras,
        grupo=filtro.grupo,
        categoria=filtro.categoria,
        apos=apos,
        limite=LIMITE_DA_PAGINA + 1,
    )
    pagina = achados[:LIMITE_DA_PAGINA]
    ha_mais = len(achados) > LIMITE_DA_PAGINA
    return PaginaDeCatalogo(
        escopo=escopo,
        versao=versao,
        itens=tuple(item for _, item in pagina),
        proxima=listagem.fechar_cursor(consulta, versao, pagina[-1][0]) if ha_mais else None,
    )


def _ids_validos(ids: Sequence[str]) -> tuple[str, ...]:
    try:
        pedidos = tuple(dict.fromkeys(_IDS.validate_python(tuple(ids))))
    except ValidationError:
        pedidos = ()
    if not 1 <= len(pedidos) <= LIMITE_DE_IDS:
        raise ValueError(f"peça de 1 a {LIMITE_DE_IDS} ids, no formato do contrato")
    return pedidos


def _escopo(tx: Connection, escopo: EscopoDoCatalogo) -> Escopo | None:
    """Escopo com os ids do cadastro; `None` se algum não tem a forma de um id do core."""
    conta = conta_da_transacao(tx)
    if escopo.tenant_id != conta:
        raise ContaDivergente(conta, escopo.tenant_id)
    marca, loja = _id_do_cadastro(escopo.marca.id), _id_do_cadastro(escopo.loja.id)
    return None if marca is None or loja is None else Escopo(conta, marca, loja)


def _escopo_ligado(tx: Connection, escopo: EscopoDoCatalogo) -> Escopo:
    interno = _escopo(tx, escopo)
    if interno is None or interno.marca not in marcas_da_loja(tx, interno.loja):
        raise EscopoDesconhecido("marca ou loja desconhecida")
    return interno


def _id_do_cadastro(valor: str) -> uuid.UUID | None:
    """Só a forma canônica: dois textos diferentes nunca dão o mesmo escopo."""
    try:
        ident = uuid.UUID(valor)
    except ValueError:
        return None
    return ident if str(ident) == valor else None


def _registrar(
    tx: Connection,
    interno: Escopo,
    escopo: EscopoDoCatalogo,
    versao: int,
    itens: int,
    autor: AutorDaPublicacao,
    restaura: int | None,
) -> CatalogoPublicado:
    em = repositorio.inserir_publicacao(
        tx, interno, versao, itens=itens, autor=autor, restaura=restaura
    )
    return CatalogoPublicado(
        escopo=escopo, versao=versao, itens=itens, autor=autor, publicado_em=em, restaura=restaura
    )


def _span(nome: str, escopo: EscopoDoCatalogo) -> AbstractContextManager[SpanSeguro]:
    return iniciar_span(
        nome,
        {
            "fizzit.modulo": "catalogo",
            "fizzit.operacao": "publicar",
            "fizzit.tenant": escopo.tenant_id,
            "fizzit.loja_id": escopo.loja.id,
        },
    )


def _marcar(span: SpanSeguro, recibo: CatalogoPublicado) -> None:
    span.definir_atributos({"fizzit.versao": recibo.versao, "fizzit.itens": recibo.itens})
