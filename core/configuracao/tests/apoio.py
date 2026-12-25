"""Apoio dos testes de configuração: escopo no banco e candidata em cada estado."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Engine

from contracts.catalogo import EscopoDoCatalogo
from contracts.fakes.catalogo import AUTOR_FICTICIO, escopo_ficticio
from contracts.fakes.informacoes import HORARIO_FICTICIO
from contracts.fakes.pack import PackFalso
from core.base.api import transacao
from core.configuracao import api
from core.configuracao.api import ConfiguracaoDoCopiloto, TipoDeVerificacao
from core.organizacao import api as organizacao

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
TABELAS = (
    "configuracao_vigente",
    "configuracao_publicacao",
    "configuracao_verificacao",
    "configuracao_candidata",
)


def configuracao_ficticia(**mudancas: Any) -> ConfiguracaoDoCopiloto:
    campos: dict[str, Any] = {
        "provedor": "fake",
        "regiao": "sao-paulo",
        "retencao_no_provedor_em_dias": 0,
        "modelo": "modelo-ficticio-2026-01-01",
        "maximo_de_tokens": 500,
        "prazo_em_segundos": 5,
        "maximo_de_chamadas": 4,
        "instrucoes": "Interprete a fala e proponha ids e intenções.",
        "pack": api.fixar_pack(PackFalso().manifesto),
        "ferramentas": api.fixar_ferramentas(PackFalso().manifesto),
        "informacoes": (HORARIO_FICTICIO,),
        "retencao_da_decisao_em_dias": 30,
    }
    return ConfiguracaoDoCopiloto(**{**campos, **mudancas})


def novo_escopo(engine: Engine, conta: str = A) -> EscopoDoCatalogo:
    with transacao(engine, conta) as tx:
        marca = organizacao.criar_marca(tx, "Marca")
        empresa = organizacao.criar_empresa(tx, "Empresa XXXX")
        loja = organizacao.criar_loja(tx, empresa, "Loja", "America/Sao_Paulo")
        organizacao.ligar_marca_a_loja(tx, loja, marca)
    return escopo_ficticio(conta, str(loja), str(marca))


def registrar(engine: Engine, escopo: EscopoDoCatalogo, **mudancas: Any) -> uuid.UUID:
    with transacao(engine, escopo.tenant_id) as tx:
        return api.registrar_candidata(
            tx, escopo, configuracao_ficticia(**mudancas), autor=AUTOR_FICTICIO
        )


def verificar(
    engine: Engine,
    escopo: EscopoDoCatalogo,
    candidata: uuid.UUID,
    tipo: TipoDeVerificacao,
    *,
    aprovada: bool = True,
    evidencia: str = "ensaio-0001",
) -> None:
    with transacao(engine, escopo.tenant_id) as tx:
        api.registrar_verificacao(
            tx,
            escopo,
            candidata,
            tipo,
            aprovada=aprovada,
            evidencia=evidencia,
            autor=AUTOR_FICTICIO,
        )


def aprovada(engine: Engine, escopo: EscopoDoCatalogo, **mudancas: Any) -> uuid.UUID:
    candidata = registrar(engine, escopo, **mudancas)
    for tipo in TipoDeVerificacao:
        verificar(engine, escopo, candidata, tipo)
    return candidata


def publicar(
    engine: Engine, escopo: EscopoDoCatalogo, candidata: uuid.UUID, esperada: int | None
) -> api.ConfiguracaoPublicada:
    with transacao(engine, escopo.tenant_id) as tx:
        return api.publicar(tx, escopo, candidata, esperada=esperada, autor=AUTOR_FICTICIO)


def vigente(engine: Engine, escopo: EscopoDoCatalogo) -> api.ConfiguracaoPublicada | None:
    with transacao(engine, escopo.tenant_id, somente_leitura=True) as tx:
        return api.obter(tx, escopo)
