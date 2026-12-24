"""Apoio dos testes de catálogo: escopos no banco e o par de portas sobre a `api` (ADR-83).

`CatalogoNoBanco` faz o que o adaptador do `bootstrap/` fará: abre uma transação curta por chamada,
na conta do escopo, e a consulta só em leitura. A `api` nunca confirma (ADR-82).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import Connection, Engine, text

from contracts.catalogo import (
    AutorDaPublicacao,
    CargaDeCatalogo,
    CatalogoPublicado,
    EscopoDoCatalogo,
    FiltroDeCatalogo,
    ItensConsultados,
    PaginaDeCatalogo,
    SemCatalogo,
    VersaoInexistente,
    VersaoObsoleta,
)
from contracts.fakes.catalogo import EscoposDeTeste, escopo_ficticio
from core.base.api import criar_engine, transacao
from core.catalogo import api
from core.organizacao import api as organizacao

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
TABELAS = ("catalogo_vigente", "catalogo_publicacao", "catalogo_item")


class PublicacaoNoBanco:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def publicar(
        self, carga: CargaDeCatalogo, *, esperada: int | None, autor: AutorDaPublicacao
    ) -> CatalogoPublicado | VersaoObsoleta:
        with transacao(self._engine, carga.escopo.tenant_id) as tx:
            return api.publicar(tx, carga, esperada=esperada, autor=autor)

    def voltar(
        self,
        escopo: EscopoDoCatalogo,
        *,
        para: int,
        esperada: int | None,
        autor: AutorDaPublicacao,
    ) -> CatalogoPublicado | VersaoObsoleta | VersaoInexistente:
        with transacao(self._engine, escopo.tenant_id) as tx:
            return api.voltar(tx, escopo, para=para, esperada=esperada, autor=autor)


class ConsultaNoBanco:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def obter(self, escopo: EscopoDoCatalogo, ids: Sequence[str]) -> ItensConsultados | SemCatalogo:
        with transacao(self._engine, escopo.tenant_id, somente_leitura=True) as tx:
            return api.obter(tx, escopo, ids)

    def buscar(
        self, escopo: EscopoDoCatalogo, filtro: FiltroDeCatalogo, cursor: str | None = None
    ) -> PaginaDeCatalogo | SemCatalogo | VersaoObsoleta:
        with transacao(self._engine, escopo.tenant_id, somente_leitura=True) as tx:
            return api.buscar(tx, escopo, filtro, cursor)


class CatalogoNoBanco:
    """`ImplementacaoDeCatalogo` dos casos de contrato, contra Postgres."""

    def __init__(self, engine: Engine) -> None:
        self.consulta = ConsultaNoBanco(engine)
        self.publicacao = PublicacaoNoBanco(engine)


def outro_engine(engine: Engine) -> Engine:
    """Segunda conexão ao mesmo banco, para disputar a trava."""
    url = engine.url.render_as_string(hide_password=False)
    return criar_engine(url, pool_size=1, max_overflow=0, pool_timeout=3)


def loja_da_marca(tx: Connection, marca: uuid.UUID) -> uuid.UUID:
    """Loja nova, ligada à marca."""
    empresa = organizacao.criar_empresa(tx, "Empresa XXXX")
    loja = organizacao.criar_loja(tx, empresa, "Loja", "America/Sao_Paulo")
    organizacao.ligar_marca_a_loja(tx, loja, marca)
    return loja


def novos_escopos(engine: Engine) -> EscoposDeTeste:
    """Escopos novos a cada chamada: ninguém publicou neles."""
    with transacao(engine, A) as tx:
        marca = organizacao.criar_marca(tx, "Marca")
        norte, sul = loja_da_marca(tx, marca), loja_da_marca(tx, marca)
    with transacao(engine, B) as tx:
        outra_marca = organizacao.criar_marca(tx, "Marca")
        outra = loja_da_marca(tx, outra_marca)
    return EscoposDeTeste(
        norte=escopo_ficticio(A, str(norte), str(marca)),
        sul=escopo_ficticio(A, str(sul), str(marca)),
        outra_conta=escopo_ficticio(B, str(outra), str(outra_marca)),
        desconhecido=escopo_ficticio(A, str(uuid.uuid4()), str(marca)),
    )


def linhas(engine: Engine, conta: str, loja: str) -> dict[str, int]:
    """Quantas linhas a conta vê em cada tabela do módulo, para a loja."""
    with transacao(engine, conta, somente_leitura=True) as tx:
        return {
            tabela: int(
                tx.execute(
                    text(f"SELECT count(*) FROM core.{tabela} WHERE loja_id = CAST(:l AS uuid)"),
                    {"l": loja},
                ).scalar_one()
            )
            for tabela in TABELAS
        }
