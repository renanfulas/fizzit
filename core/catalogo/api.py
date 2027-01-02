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

A sincronia de uma origem (planilha) usa `publicar_se_mudou`, que não está nas portas do contrato.
Só as `VERSOES_COM_ITENS` últimas versões guardam os itens; a trilha guarda todas (ADR-132).

A pausa pela equipe (ADR-143, ADR-144) cumpre `contracts.disponibilidade`: item pausado sai como
esgotado em `obter` e `buscar`, qualquer que seja a versão publicada. Ela confere o crachá de quem
propõe e confirma; a validade da lista e os apps vêm da porta `LeituraDaConfiguracaoDePausa`.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime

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
from contracts.disponibilidade import (
    AlteracaoAplicada,
    AlteracaoNegada,
    ComandoDeDisponibilidade,
    PausasDaLoja,
    PedidoDeAlteracao,
    ReciboDaAlteracao,
    RevisaoDaAlteracao,
    RevisaoProposta,
)
from core.base.api import conta_da_transacao
from core.catalogo.dominio import listagem
from core.catalogo.dominio.pausa import ConfiguracaoDaPausa
from core.catalogo.infra import repositorio
from core.catalogo.infra.repositorio import Escopo
from core.catalogo.servicos import pausa
from core.catalogo.servicos.pausa import LeituraDaConfiguracaoDePausa, agregado_da_lista
from core.observabilidade.api import SpanSeguro, iniciar_span
from core.organizacao.api import marcas_da_loja

__all__ = [
    "VERSOES_COM_ITENS",
    "ConfiguracaoDaPausa",
    "LeituraDaConfiguracaoDePausa",
    "SemMudanca",
    "agregado_da_lista",
    "buscar",
    "confirmar_alteracao",
    "listas_pendentes",
    "obter",
    "pausas_da_loja",
    "propor_alteracao",
    "publicar",
    "publicar_se_mudou",
    "registrar_envio_da_lista",
    "ultima_alteracao_aplicada",
    "versao_vigente",
    "voltar",
]

VERSOES_COM_ITENS = 30
"""Quantas versões, contando a vigente, ainda podem ser consultadas ou voltar a valer."""


@dataclass(frozen=True)
class SemMudanca:
    """A origem continua igual à última que publicou. `versao` é a vigente, que pode ser outra
    (volta ou publicação avulsa depois da sincronia)."""

    versao: int | None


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
        return _gravar_carga(tx, span, escopo, carga, atual, autor, None)


def versao_vigente(tx: Connection, escopo: EscopoDoCatalogo) -> int | None:
    """Versão que está valendo, ou `None` se o escopo não tem catálogo."""
    interno = _escopo(tx, escopo)
    return None if interno is None else repositorio.ler_vigente(tx, interno)


def publicar_se_mudou(
    tx: Connection,
    carga: CargaDeCatalogo,
    *,
    esperada: int | None,
    autor: AutorDaPublicacao,
    forcar: bool = False,
) -> CatalogoPublicado | SemMudanca | VersaoObsoleta:
    """Publica a carga da origem só se ela mudou desde a última que esta função publicou.

    A comparação é com essa última, e não com a vigente: a volta feita por uma pessoa continua
    valendo enquanto a origem não muda. `forcar` publica mesmo sem mudança. `esperada` é a
    vigente de antes de ler a origem: se outra publicação ou volta aconteceu no meio, o que se leu
    pode ser velho e a resposta é `VersaoObsoleta`. Levanta `EscopoDesconhecido`.
    """
    with _span("catalogo.publicar", carga.escopo) as span:
        escopo = _escopo_ligado(tx, carga.escopo)
        atual = repositorio.ler_vigente(tx, escopo, travar=True)
        if atual != esperada:
            return VersaoObsoleta(escopo=carga.escopo, atual=atual)
        resumo = listagem.resumo_da_carga(carga)
        if not forcar and repositorio.ultimo_resumo(tx, escopo) == resumo:
            return SemMudanca(versao=atual)
        return _gravar_carga(tx, span, escopo, carga, atual, autor, resumo)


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
        recibo = _registrar(tx, interno, escopo, versao, itens, autor, para, None)
        repositorio.copiar_itens(tx, interno, de=para, para=versao)
        repositorio.apagar_itens_ate(tx, interno, versao - VERSOES_COM_ITENS)
        _marcar(span, recibo)
        return recibo


def obter(
    tx: Connection, escopo: EscopoDoCatalogo, ids: Sequence[str], *, travar: bool = False
) -> ItensConsultados | SemCatalogo:
    """Itens pelos ids, na ordem pedida e sem repetição, da versão vigente.

    `ValueError` para id fora do formato, lista vazia ou mais de `LIMITE_DE_IDS` distintos; a
    mensagem não repete o id, que pode ter vindo do modelo. A transação de venda pode segurar
    a versão com `travar=True`; consultas de tool continuam em leitura, sem trava.
    """
    pedidos = _ids_validos(ids)
    interno = _escopo(tx, escopo)
    versao = None if interno is None else repositorio.ler_vigente(tx, interno, travar=travar)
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


# --- Pausa pela equipe ---------------------------------------------------------------------------


def propor_alteracao(
    tx: Connection,
    pedido: PedidoDeAlteracao,
    *,
    agora: datetime,
    configuracao: LeituraDaConfiguracaoDePausa,
) -> RevisaoProposta | AlteracaoNegada:
    """Grava a lista que a pessoa vai ver. Garantias de `ComandosDeDisponibilidade.propor`.

    Levanta `ChaveDePropostaReutilizada`; a transação de quem chama se desfaz.
    """
    with _span_da_pausa("gravar", pedido.escopo) as span:
        interno = _escopo(tx, pedido.escopo)
        saida = pausa.propor(tx, interno, pedido, agora=agora, configuracao=configuracao)
        _resultado(span, saida)
        return saida


def confirmar_alteracao(
    tx: Connection, comando: ComandoDeDisponibilidade, *, agora: datetime
) -> AlteracaoAplicada | AlteracaoNegada:
    """Aplica a lista inteira, ou nada. Garantias de `ComandosDeDisponibilidade.confirmar`.

    A recusa também grava a auditoria: confirme a transação antes de responder.
    """
    with _span_da_pausa("confirmar", comando.escopo) as span:
        saida = pausa.confirmar(tx, _escopo(tx, comando.escopo), comando, agora=agora)
        _resultado(span, saida)
        return saida


def registrar_envio_da_lista(
    tx: Connection,
    escopo: EscopoDoCatalogo,
    revisao: int,
    operacao: uuid.UUID,
    *,
    agora: datetime,
) -> bool:
    """Marca a lista como vista: sem isso, um "sim" não a confirma (ADR-144).

    Chame quando o envio dela for efetivado, com a operação da outbox que o fez e a hora em que o
    core soube. A operação é registrada com `agregado=agregado_da_lista(escopo, revisao)` e
    `revisao` igual à da lista: outra operação, ou envio enfileirado, recusado, sem resultado ou com
    entrega falha, não conta, e a resposta é `False`. Quem chama garante que o destinatário é a
    pessoa da lista.
    """
    return pausa.registrar_envio(tx, _escopo(tx, escopo), revisao, operacao, agora=agora)


def pausas_da_loja(tx: Connection, escopo: EscopoDoCatalogo) -> PausasDaLoja:
    """O que está pausado agora no escopo."""
    return pausa.pausas(tx, _escopo(tx, escopo), escopo)


def listas_pendentes(
    tx: Connection, pessoa: str, *, agora: datetime
) -> tuple[RevisaoDaAlteracao, ...]:
    """As listas da pessoa ainda confirmáveis, uma por escopo, na conta da transação."""
    return pausa.pendentes(tx, conta_da_transacao(tx), pessoa, agora=agora)


def ultima_alteracao_aplicada(tx: Connection, pessoa: str) -> ReciboDaAlteracao | None:
    """O recibo mais recente da pessoa na conta da transação."""
    return pausa.ultima_aplicada(tx, conta_da_transacao(tx), pessoa)


def _span_da_pausa(operacao: str, escopo: EscopoDoCatalogo) -> AbstractContextManager[SpanSeguro]:
    return iniciar_span(
        "catalogo.pausa",
        {
            "fizzit.modulo": "catalogo",
            "fizzit.operacao": operacao,
            "fizzit.tenant": escopo.tenant_id,
            "fizzit.loja_id": escopo.loja.id,
        },
    )


def _resultado(span: SpanSeguro, saida: object) -> None:
    if isinstance(saida, AlteracaoNegada):
        resultado = "recusado"
    else:
        resultado = "repetido" if getattr(saida, "repetido", False) else "ok"
    span.definir_atributos({"fizzit.resultado": resultado})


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
    resumo: bytes | None,
) -> CatalogoPublicado:
    em = repositorio.inserir_publicacao(
        tx, interno, versao, itens=itens, autor=autor, restaura=restaura, resumo=resumo
    )
    return CatalogoPublicado(
        escopo=escopo, versao=versao, itens=itens, autor=autor, publicado_em=em, restaura=restaura
    )


def _gravar_carga(
    tx: Connection,
    span: SpanSeguro,
    interno: Escopo,
    carga: CargaDeCatalogo,
    atual: int | None,
    autor: AutorDaPublicacao,
    resumo: bytes | None,
) -> CatalogoPublicado | VersaoObsoleta:
    versao = repositorio.avancar(tx, interno, atual)
    if versao is None:
        return VersaoObsoleta(escopo=carga.escopo, atual=repositorio.ler_vigente(tx, interno))
    recibo = _registrar(tx, interno, carga.escopo, versao, len(carga.itens), autor, None, resumo)
    repositorio.inserir_itens(tx, interno, versao, carga.itens)
    repositorio.apagar_itens_ate(tx, interno, versao - VERSOES_COM_ITENS)
    _marcar(span, recibo)
    return recibo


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
