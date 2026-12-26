"""Da origem ao catálogo publicado (ADR-64, ADR-120, ADR-132).

Ponto de entrada: lê a origem fora de qualquer transação (ADR-89) e publica numa transação curta.
"""

from __future__ import annotations

from sqlalchemy import Engine

from contracts.catalogo import (
    AutorDaPublicacao,
    CargaRecusada,
    CatalogoPublicado,
    EscopoDoCatalogo,
    FonteDeCatalogo,
    VersaoObsoleta,
)
from core.base.api import transacao
from core.catalogo import api as catalogo

AUTOR_DA_SINCRONIA = AutorDaPublicacao(tipo="rotina", id="sincronia-do-catalogo")


def sincronizar_catalogo(
    engine: Engine,
    escopo: EscopoDoCatalogo,
    fonte: FonteDeCatalogo,
    *,
    autor: AutorDaPublicacao = AUTOR_DA_SINCRONIA,
    forcar: bool = False,
) -> CatalogoPublicado | catalogo.SemMudanca | VersaoObsoleta | CargaRecusada:
    """Publica o que a origem diz, se mudou. Carga recusada não toca no catálogo publicado.

    Levanta `FonteIndisponivel` e `EscopoDesconhecido`.
    """
    with transacao(engine, escopo.tenant_id, somente_leitura=True) as tx:
        esperada = catalogo.versao_vigente(tx, escopo)
    carga = fonte.ler()
    if isinstance(carga, CargaRecusada):
        return carga
    if carga.escopo != escopo:
        raise ValueError("a origem devolveu a carga de outro escopo")
    with transacao(engine, escopo.tenant_id) as tx:
        return catalogo.publicar_se_mudou(tx, carga, esperada=esperada, autor=autor, forcar=forcar)
