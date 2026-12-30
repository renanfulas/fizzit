"""Ataques à página pública de pagamento, na ordem de "F2 · Segurança da página pública" (C2.11).

Cada teste ataca pelo HTTP ou com a credencial do banco da página, contra Postgres.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from bootstrap.pagina.configuracao import ConfiguracaoDaPagina
from bootstrap.pagina.preparo import PapelLargo, conferir_papel, preparar_pagina
from bootstrap.pagina.servir import servir
from bootstrap.tests.apoio_pagina import (
    ENDERECO,
    FORMULARIO,
    VISITANTE,
    Resposta,
    Site,
    dados_da_configuracao,
)
from bootstrap.tests.conftest import PAPEL_DA_PAGINA
from contracts.pedido import AcaoDoPedido, EstadoDoPedido
from core.base.api import criar_engine, transacao
from core.conftest import DONO
from core.kernel import api
from core.kernel.dominio.link import resumo_do_link
from core.kernel.tests.apoio_link import NOME_CADASTRAL, SEGREDO_DO_LINK, CenaDoLink
from core.kernel.tests.apoio_pagamentos import EMAIL, aplicado
from core.observabilidade.api import usar_provedor

pytestmark = pytest.mark.banco

A, E = AcaoDoPedido, EstadoDoPedido
SEM_PERMISSAO = "42501"
FabricaDeSites = Callable[..., Site]


@pytest.fixture
def cena(engine_paralelo: Engine) -> CenaDoLink:
    return CenaDoLink.nova(engine_paralelo)


@pytest.fixture
def novo_site(cena: CenaDoLink, engine_pagina: Engine) -> Iterator[FabricaDeSites]:
    yield lambda **mudancas: Site(cena, engine_pagina, mudancas)


@pytest.fixture
def site(novo_site: FabricaDeSites) -> Site:
    return novo_site()


def _toques(cena: CenaDoLink) -> int:
    return len(cena.linhas("confirmacao"))


# --- 1. O POST aceita só referência, revisão, versão e e-mail ------------------------------------


@pytest.mark.parametrize(
    "a_mais",
    [
        [("total", "1")],
        [("valor", "1")],
        [("item", "outro")],
        [("loja", "outra")],
        [("recebedor", "OUTRA PESSOA")],
        [("revisao", "2")],
        [("email", "um@example.com"), ("email", "dois@example.com")],
    ],
)
def test_1_campo_a_mais_ou_repetido_e_recusado_e_nada_se_grava(
    cena: CenaDoLink, site: Site, a_mais: list[tuple[str, str]]
) -> None:
    link = cena.link(cena.rascunho())
    antes = cena.linhas("pagina")
    resposta = site.tocar(link, [("revisao", "1"), ("versao", "1"), *a_mais])
    assert resposta.status == 400
    assert _toques(cena) == 0 and cena.linhas("pagina") == antes
    assert site.tocar(link).status == 303, "sem o campo a mais, o mesmo toque vale"


@pytest.mark.parametrize("ruim", ["", "0", "-1", "1.0", "1 ", "+1", "٣", "9" * 30, "1;2"])
def test_1_revisao_e_versao_sao_numeros(cena: CenaDoLink, site: Site, ruim: str) -> None:
    link = cena.link(cena.rascunho())
    assert site.tocar(link, {"revisao": ruim, "versao": "1"}).status == 400
    assert site.tocar(link, {"revisao": "1", "versao": ruim}).status == 400
    assert _toques(cena) == 0


def test_1_valor_item_e_loja_saem_do_banco(cena: CenaDoLink, site: Site) -> None:
    r = cena.rascunho()
    link = cena.link(r)
    resposta = site.abrir(f"{link}?total=1&item=Falso&loja=Falsa&recebedor=Falso")
    assert "Fals" not in resposta.texto
    centavos = r.total().centavos
    assert f"R$ {centavos // 100},{centavos % 100:02d}" in resposta.texto
    for linha in cena.pagina(link).linhas:
        assert linha.nome in resposta.texto


def test_1_revisao_que_a_pessoa_nao_viu_nao_se_confirma(cena: CenaDoLink, site: Site) -> None:
    r = cena.rascunho()
    link = cena.link(r)
    cena.cena.kernel.comandos.revisar(r.pedir("rev-2", versao_esperada=1))
    resposta = site.tocar(link)
    assert resposta.status == 409 and "mudou" in resposta.texto
    assert _toques(cena) == 0


# --- 2. Processo separado, sem a chave da conta e com papel restrito -----------------------------


def _todas_as_tabelas(admin: Engine) -> list[str]:
    with admin.connect() as con:
        return list(
            con.execute(
                text("SELECT table_name FROM information_schema.tables WHERE table_schema = 'core'")
            ).scalars()
        )


def _negado(engine: Engine, conta: str, sql: str) -> bool:
    try:
        with transacao(engine, conta) as tx:
            tx.execute(text(sql))
    except DBAPIError as erro:
        return getattr(erro.orig, "sqlstate", None) == SEM_PERMISSAO
    return False


def test_2_papel_da_pagina_nao_le_conversa_contato_nem_outbox(
    cena: CenaDoLink, engine_pagina: Engine, engine_admin: Engine
) -> None:
    tabelas = _todas_as_tabelas(engine_admin)
    dela = {"kernel_pagina", "kernel_confirmacao"}
    for prefixo in ("conversas_", "contatos_", "efeitos_", "entrada_", "kernel_", "pagamentos_"):
        assert any(t.startswith(prefixo) for t in tabelas), f"nenhuma tabela {prefixo}*"
    alcancadas = [
        (tabela, comando)
        for tabela in sorted(set(tabelas) - dela)
        for comando, sql in (
            ("ler", f"SELECT count(*) FROM core.{tabela}"),
            ("gravar", f"INSERT INTO core.{tabela} DEFAULT VALUES"),
            ("apagar", f"DELETE FROM core.{tabela}"),
        )
        if not _negado(engine_pagina, cena.conta, sql)
    ]
    assert alcancadas == []


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT selado FROM core.kernel_confirmacao",
        "SELECT * FROM core.kernel_confirmacao",
        "UPDATE core.kernel_confirmacao SET resposta = 'feito'",
        "DELETE FROM core.kernel_confirmacao",
        "INSERT INTO core.kernel_confirmacao (tenant_id, id, resumo, revisao, versao, criada_em, "
        "resposta, respondida_em) VALUES (core.base_conta_atual(), gen_random_uuid(), "
        "repeat('0', 64), 1, 1, now(), 'feito', now())",
        "UPDATE core.kernel_pagina SET conteudo = '{}'",
        "DELETE FROM core.kernel_pagina",
        "INSERT INTO core.kernel_pagina SELECT * FROM core.kernel_pagina",
        "TRUNCATE core.kernel_pagina",
        "CREATE TABLE core.nova (a int)",
        f'SET LOCAL ROLE "{DONO}"',
    ],
)
def test_2_papel_da_pagina_so_le_a_linha_pronta_e_deixa_o_toque(
    cena: CenaDoLink, engine_pagina: Engine, sql: str
) -> None:
    cena.tocar(cena.link(cena.rascunho()))
    assert _negado(engine_pagina, cena.conta, sql)


def test_2_uma_conta_nao_ve_nem_grava_na_outra(
    cena: CenaDoLink, engine_paralelo: Engine, engine_pagina: Engine
) -> None:
    outra = CenaDoLink.nova(engine_paralelo)
    links = [c.link(c.rascunho()) for c in (cena, outra)]
    outra.tocar(links[1])
    with transacao(engine_pagina, cena.conta) as tx:
        vistas = set(tx.execute(text("SELECT tenant_id FROM core.kernel_pagina")).scalars())
        assert vistas == {cena.conta}
        assert not tx.execute(text("SELECT count(*) FROM core.kernel_confirmacao")).scalar_one()
    with pytest.raises(DBAPIError) as recusa, transacao(engine_pagina, cena.conta) as tx:
        tx.execute(
            text(
                "INSERT INTO core.kernel_confirmacao "
                "(tenant_id, id, resumo, revisao, versao, selado, criada_em) VALUES "
                "(:outra, gen_random_uuid(), repeat('0', 64), 1, 1, '\\x00', now())"
            ),
            {"outra": outra.conta},
        )
    assert "row-level security" in str(recusa.value.orig)


def test_2_email_chega_selado_e_so_o_atendimento_o_abre(cena: CenaDoLink, site: Site) -> None:
    cena.cena.kernel.exigir_email()
    r = cena.rascunho()
    link = cena.link(r)
    resposta = site.tocar(link, {"revisao": "1", "versao": "1", "email": EMAIL})
    assert resposta.status == 303
    [linha] = cena.linhas("confirmacao")
    assert EMAIL not in str(linha) and EMAIL.encode() not in bytes(linha.selado)
    assert link.encode() not in bytes(linha.selado)
    cena.atender()
    assert cena.cena.kernel.email_gravado(r.pedido) == EMAIL
    assert EMAIL not in site.abrir(link).texto


def test_2_processo_recusa_papel_que_alcanca_mais_que_as_duas_tabelas(
    engine_app: Engine, engine_pagina: Engine, engine_admin: Engine
) -> None:
    with engine_pagina.connect() as con:
        conferir_papel(con)
    for largo in (engine_app, engine_admin):
        with largo.connect() as con, pytest.raises(PapelLargo):
            conferir_papel(con)

    def com(concede: str, tira: str) -> None:
        with engine_admin.connect() as admin:
            admin.execute(text(f"{concede} TO {PAPEL_DA_PAGINA}"))
            try:
                with engine_pagina.connect() as con, pytest.raises(PapelLargo):
                    conferir_papel(con)
            finally:
                admin.execute(text(f"{tira} FROM {PAPEL_DA_PAGINA}"))

    for direito, onde in (
        ("SELECT (selado)", "core.kernel_confirmacao"),
        ("UPDATE (resposta)", "core.kernel_confirmacao"),
        ("INSERT", "core.efeitos_operacao"),
        ("SELECT (tenant_id)", "core.conversas_turno"),
    ):
        com(f"GRANT {direito} ON {onde}", f"REVOKE {direito} ON {onde}")


def test_2_preparo_nao_aceita_o_papel_do_atendimento(engine_admin: Engine, papel_app: str) -> None:
    with engine_admin.connect() as con:
        con.execute(text(f'SET ROLE "{DONO}"'))
        try:
            with pytest.raises(PapelLargo):
                preparar_pagina(con, papel=papel_app)
        finally:
            con.execute(text("RESET ROLE"))


@pytest.mark.parametrize(
    "a_mais",
    [
        {"MASTER_KEY_REF": "file:chave"},
        {"FIZZIT_COFRE_DEV": "cofre.json"},
        {"DATABASE_URL": "postgresql://fizzit_app:troque-aqui@localhost/x_test"},
        {"DATABASE_MIGRATIONS_URL": "postgresql://fizzit_owner:troque-aqui@localhost/x_test"},
        {"CONTROL_PLANE_DATABASE_URL": "postgresql://fizzit_control:troque-aqui@localhost/x_test"},
        {"APP_ENV": "production"},
        {"APP_ENV": ""},
    ],
)
def test_2_processo_nao_sobe_com_a_chave_da_conta_nem_fora_de_desenvolvimento(
    a_mais: dict[str, str],
) -> None:
    [nome] = a_mais
    with pytest.raises(SystemExit, match=nome):
        servir({"APP_ENV": "development"} | a_mais)


# --- 3. O navegador ------------------------------------------------------------------------------


def _todas_as_respostas(cena: CenaDoLink, novo_site: FabricaDeSites) -> dict[str, Resposta]:
    site = novo_site()
    link = cena.link(cena.rascunho())
    return {
        "página": site.abrir(link),
        "prévia sem corpo": site.pedir("HEAD", f"/p/{link}"),
        "link errado": site.abrir("nada"),
        "outro caminho": site.pedir("GET", "/"),
        "método errado": site.pedir("DELETE", f"/p/{link}"),
        "campo a mais": site.tocar(link, {"revisao": "1", "versao": "1", "x": "1"}),
        "revisão velha": site.tocar(link, {"revisao": "1", "versao": "9"}),
        "corpo grande": site.tocar(link, {"email": "x" * 9000}),
        "limite": novo_site(visitas_por_ip=0).abrir(link),
        "toque": site.tocar(link),
        "esperando": site.abrir(link),
    }


def test_3_cabecalhos_em_toda_resposta_inclusive_nas_de_erro(
    cena: CenaDoLink, novo_site: FabricaDeSites
) -> None:
    respostas = _todas_as_respostas(cena, novo_site)
    assert {r.status for r in respostas.values()} >= {200, 303, 400, 404, 405, 409, 413, 429}
    for nome, resposta in respostas.items():
        c = resposta.cabecalhos
        politica = dict(
            parte.strip().split(" ", 1) for parte in c["Content-Security-Policy"].split(";")
        )
        assert politica["default-src"] == "'none'", nome
        assert politica["frame-ancestors"] == "'none'" and c["X-Frame-Options"] == "DENY", nome
        assert politica["base-uri"] == "'none'" and politica["form-action"] == "'self'", nome
        for onde in ("script-src", "style-src"):
            assert re.fullmatch(r"'sha256-[A-Za-z0-9+/=]+'", politica[onde]), nome
        assert c["Cache-Control"] == "no-store", nome
        assert c["Referrer-Policy"] == "no-referrer", nome
        assert "noindex" in c["X-Robots-Tag"], nome
        assert c["X-Content-Type-Options"] == "nosniff", nome
        assert c["Strict-Transport-Security"].startswith("max-age="), nome
        assert "aiohttp" not in c["Server"].lower(), nome


def test_3_nada_de_terceiros_e_todo_codigo_da_pagina_esta_na_politica(
    cena: CenaDoLink, site: Site
) -> None:
    _, link = cena.com_pix()
    resposta = site.abrir(link)
    assert not re.search(r"(?i)\b(src|href|action|srcset)\s*=|url\(|@import|//", resposta.texto)
    assert not re.search(r"(?i)\son[a-z]+\s*=|\sstyle\s*=", resposta.texto)
    assert len(re.findall("<script", resposta.texto)) == 1


def test_3_codigo_malicioso_no_catalogo_sai_como_texto(
    cena: CenaDoLink, site: Site, engine_admin: Engine
) -> None:
    ataque = "\"'><script>alert(1)</script><img src=x onerror=alert(1)>"
    link = cena.link(cena.rascunho())
    with engine_admin.connect() as con:
        for campo in ("{loja}", "{recebedor}", "{linhas,0,nome}", "{linhas,0,variacao}"):
            con.execute(
                text(
                    "UPDATE core.kernel_pagina SET conteudo = "
                    "jsonb_set(conteudo, CAST(:campo AS text[]), to_jsonb(CAST(:a AS text)))"
                    " WHERE resumo = :r"
                ),
                {"campo": campo, "a": ataque, "r": resumo_do_link(link)},
            )
    texto = site.abrir(link).texto
    assert "<script>alert" not in texto and "<img" not in texto
    assert texto.count("&lt;script&gt;alert(1)&lt;/script&gt;") >= 4


def test_3_parametro_nao_redireciona(cena: CenaDoLink, site: Site) -> None:
    link = cena.link(cena.rascunho())
    fora = "?volta=https://mau.example.com&next=//mau.example.com&url=https://mau.example.com"
    assert "Location" not in site.abrir(link + fora).cabecalhos
    toque = site.tocar(link + fora)
    assert (toque.status, toque.cabecalhos["Location"]) == (303, f"/p/{link}")
    for caminho in ("/%2F%2Fmau.example.com", "/p//mau.example.com", "/p/%2F%2Fmau.example.com"):
        assert "Location" not in site.pedir("GET", caminho).cabecalhos


def test_3_sem_https_ou_por_outro_endereco_nada_se_mostra(cena: CenaDoLink, site: Site) -> None:
    link = cena.link(cena.rascunho())
    recusadas = [
        site.abrir(link, sem=["X-Forwarded-Proto"]),
        site.abrir(link, cabecalhos=[("X-Forwarded-Proto", "http")]),
        site.abrir(link, cabecalhos=[("Host", "mau.example.com")]),
        site.tocar(link, cabecalhos=[("X-Forwarded-Proto", "http")]),
    ]
    assert {(r.status, "Torta" in r.texto) for r in recusadas} == {(404, False)}
    assert all("Location" not in r.cabecalhos for r in recusadas)
    assert _toques(cena) == 0


def test_3_quem_nao_e_o_proxy_nao_diz_que_veio_por_https(
    cena: CenaDoLink, novo_site: FabricaDeSites
) -> None:
    link = cena.link(cena.rascunho())
    assert novo_site(proxies=["192.0.2.1/32"]).abrir(link).status == 404


def test_3_previa_so_mostra_a_loja(cena: CenaDoLink, site: Site) -> None:
    link = cena.link(cena.rascunho())
    texto = site.abrir(link, cabecalhos=[("User-Agent", "WhatsApp/2.24")]).texto
    cabeca = texto.split("</head>")[0]
    pagina = cena.pagina(link)
    assert f"<title>{pagina.loja}</title>" in cabeca
    assert f'property="og:title" content="{pagina.loja}"' in cabeca
    proibidos = ["R$", NOME_CADASTRAL, link, *(x.nome for x in pagina.linhas)]
    assert [p for p in proibidos if p in cabeca] == []


def test_3_link_nao_vai_a_trace_nem_ao_corpo(cena: CenaDoLink, site: Site) -> None:
    link = cena.link(cena.rascunho())
    exportador = InMemorySpanExporter()
    provedor = TracerProvider()
    provedor.add_span_processor(SimpleSpanProcessor(exportador))
    with usar_provedor(provedor):
        respostas = [site.abrir(link), site.tocar(link), site.abrir(link), site.abrir(link[:-1])]
    spans = exportador.get_finished_spans()
    assert len(spans) == 4 and {(s.attributes or {})["http.route"] for s in spans} == {"/p/{link}"}
    pedaco = link[7:30]
    assert pedaco not in "".join(s.to_json() for s in spans)
    assert pedaco not in "".join(r.texto for r in respostas)


# --- 4. Limites ----------------------------------------------------------------------------------


def test_4_limite_por_ip_soma_todas_as_lojas(
    cena: CenaDoLink, novo_site: FabricaDeSites, engine_paralelo: Engine
) -> None:
    outra = CenaDoLink.nova(engine_paralelo)
    outra.selo = cena.selo
    links = [cena.link(cena.rascunho()), outra.link(outra.rascunho())]
    site = novo_site(visitas_por_ip=3)
    vistas = [site.abrir(links[i % 2]).status for i in range(5)]
    assert vistas == [200, 200, 200, 429, 429]
    assert site.abrir(links[0], ip="203.0.113.99").status == 200
    cena.cena.passar(site.pagina.limites.janela)
    assert site.abrir(links[0]).status == 200


def test_4_quem_visita_nao_escolhe_o_proprio_ip(
    cena: CenaDoLink, novo_site: FabricaDeSites
) -> None:
    link = cena.link(cena.rascunho())
    site = novo_site(visitas_por_ip=2)
    vistas = [
        site.abrir(link, cabecalhos=[("X-Forwarded-For", f"198.51.100.{n}")]).status
        for n in range(4)
    ]
    assert vistas == [200, 200, 429, 429]
    ipv6 = novo_site(visitas_por_ip=2)
    assert [ipv6.abrir(link, ip=f"2001:db8:1:2::{n}").status for n in range(1, 5)] == [
        200,
        200,
        429,
        429,
    ], "quem tem uma rede IPv6 tem um limite só"


def test_4_limite_por_link_vale_de_qualquer_ip(cena: CenaDoLink, novo_site: FabricaDeSites) -> None:
    link = cena.link(cena.rascunho())
    site = novo_site(visitas_por_link=2)
    assert [site.abrir(link, ip=f"203.0.113.{n}").status for n in range(1, 5)] == [
        200,
        200,
        429,
        429,
    ]
    assert int(site.abrir(link).cabecalhos["Retry-After"]) > 0


def test_4_limite_nao_esconde_o_pix_de_quem_ja_confirmou(
    cena: CenaDoLink, novo_site: FabricaDeSites
) -> None:
    _, confirmado = cena.com_pix(1)
    novo = cena.link(cena.rascunho(2))
    site = novo_site(visitas_por_ip=1, visitas_por_link=1)
    site.abrir(novo)
    assert site.abrir(novo).status == 429
    pagamento = cena.pagina(confirmado).pagamento
    assert pagamento is not None and pagamento.pix is not None
    for _ in range(3):
        resposta = site.abrir(confirmado)
        assert resposta.status == 200 and pagamento.pix in resposta.texto


def test_4_quem_ja_confirmou_nao_gasta_o_limite_do_vizinho_de_ip(
    cena: CenaDoLink, novo_site: FabricaDeSites
) -> None:
    _, confirmado = cena.com_pix(1)
    novo = cena.link(cena.rascunho(2))
    site = novo_site(visitas_por_ip=1)
    for _ in range(5):
        site.abrir(confirmado)
    assert site.abrir(novo).status == 200


def test_4_quem_acabou_de_tocar_ve_a_resposta_mesmo_no_limite(
    cena: CenaDoLink, novo_site: FabricaDeSites
) -> None:
    link = cena.link(cena.rascunho())
    site = novo_site(visitas_por_ip=2)
    assert [site.abrir(link).status, site.tocar(link).status] == [200, 303]
    assert [site.abrir(link).status for _ in range(3)] == [200] * 3


def test_4_visita_nao_gasta_o_limite_da_loja_nem_chama_o_provedor(
    cena: CenaDoLink, site: Site
) -> None:
    cena.cena.kernel.limitar(cliente=1, loja=1)
    r = cena.rascunho()
    link = cena.link(r)
    for _ in range(10):
        site.abrir(link)
    cena.cena.ciclos()
    assert (_toques(cena), cena.cena.falso.cobrancas_criadas()) == (0, 0)
    assert "limite_da_loja" not in cena.alertas()
    site.tocar(link)
    cena.atender()
    assert r.atual().estado is E.AGUARDANDO_ACEITE


def test_4_toques_repetidos_param_no_limite_do_link(
    cena: CenaDoLink, novo_site: FabricaDeSites
) -> None:
    """Cada toque respondido deixa gravar outro: sem limite, um link encheria a tabela."""
    link = cena.link(cena.rascunho(mostrar=False))
    site = novo_site(toques_por_link=3)
    vistos = []
    for n in range(5):
        vistos.append(site.tocar(link, ip=f"203.0.113.{n + 1}").status)
        cena.atender()
    assert vistos == [303, 303, 303, 429, 429] and _toques(cena) == 3


def test_4_toque_que_nada_grava_nao_gasta_o_limite(
    cena: CenaDoLink, novo_site: FabricaDeSites
) -> None:
    link = cena.link(cena.rascunho())
    site = novo_site(toques_por_link=1)
    for _ in range(3):
        assert site.tocar(link, {"revisao": "1", "versao": "9"}).status == 409
    assert [site.tocar(link).status, site.tocar(link).status] == [303, 303]
    assert _toques(cena) == 1


def test_4_teto_do_corpo_com_e_sem_tamanho_declarado(cena: CenaDoLink, site: Site) -> None:
    link = cena.link(cena.rascunho())
    grande = urlencode({"revisao": "1", "versao": "1", "email": "x" * 5000}).encode()

    async def aos_pedacos() -> Any:
        for inicio in range(0, len(grande), 500):
            yield grande[inicio : inicio + 500]

    tipo = [("Content-Type", FORMULARIO)]
    for corpo in (grande, aos_pedacos()):
        assert site.pedir("POST", f"/p/{link}", corpo=corpo, cabecalhos=tipo).status == 413
    assert _toques(cena) == 0


def test_4_bloqueio_em_serie_alerta_uma_vez_por_janela(
    cena: CenaDoLink, novo_site: FabricaDeSites
) -> None:
    link = cena.link(cena.rascunho())
    site = novo_site(visitas_por_ip=1, bloqueios_ate_alertar=3)
    for _ in range(3):
        site.abrir(link)
    assert site.motivos() == []
    for _ in range(5):
        site.abrir(link)
    assert site.motivos() == ["bloqueio_em_serie"]
    assert VISITANTE not in str(site.alertas) and link[7:30] not in str(site.alertas)
    cena.cena.passar(site.pagina.limites.janela)
    for _ in range(4):
        site.abrir(link)
    assert site.motivos() == ["bloqueio_em_serie"] * 2


# --- 5. A mesma resposta -------------------------------------------------------------------------


@pytest.mark.parametrize("apertado", [False, True])
def test_5_link_errado_revogado_ou_de_outra_conta_tem_a_mesma_resposta(
    cena: CenaDoLink, novo_site: FabricaDeSites, engine_paralelo: Engine, apertado: bool
) -> None:
    outra = CenaDoLink.nova(engine_paralelo)
    revogado, vencido = cena.link(r := cena.rascunho(1)), cena.link(cena.rascunho(2))
    with cena.cena.abrir() as tx:
        assert api.revogar_link(tx, r.pedido, agora=cena.cena.kernel.agora())
    corpo = revogado[7:]
    alheio = outra.referencias.emitir(outra.conta)
    ruins = {
        "revogado": revogado,
        "vencido": vencido,
        "de outra conta, nunca gravado": alheio,
        "alterado": f"fzlink1{'A' if corpo[0] != 'A' else 'B'}{corpo[1:]}",
        "conta trocada": f"fzlink1{alheio[7:31]}{corpo[24:]}",
        "inventado": "fzlink1" + "A" * 96,
        "curto": "x",
        "com caractere estranho": "fzlink1%00%0d%0a",
    }
    cena.cena.passar(2 * cena.politica.validade)  # type: ignore[union-attr]
    vistas = {}
    for nome, link in ruins.items():
        site = novo_site(visitas_por_link=1, visitas_por_ip=1) if apertado else novo_site()
        if apertado:
            site.abrir(link)
        vistas[nome] = (site.abrir(link).comparavel(), site.tocar(link).comparavel())
    primeira = vistas["inventado"]
    assert primeira[0][0] == primeira[1][0] == (429 if apertado else 404)
    assert {nome: v for nome, v in vistas.items() if v != primeira} == {}
    assert _toques(cena) == 0


# --- 6. "Pago" só depois de conferido ------------------------------------------------------------


def test_6_voltar_do_banco_ou_dizer_que_pagou_nao_prova_nada(cena: CenaDoLink, site: Site) -> None:
    r, link = cena.com_pix()
    volta = "?status=approved&pago=1&payment_id=1&collection_status=approved"
    assert "Pagamento recebido" not in site.abrir(link + volta).texto
    assert site.tocar(link, {"revisao": "1", "versao": "1", "pago": "1"}).status == 400
    site.tocar(link + volta, {"revisao": "1", "versao": str(r.atual().versao)})
    cena.cena.falso.pagar(cena.cena.cobranca(r).id_externo)
    assert "Pagamento recebido" not in site.abrir(link).texto, "ninguém conferiu ainda"
    cena.cena.ciclos()
    assert "Pagamento recebido" in site.abrir(link).texto


def test_6_pago_com_outro_valor_fica_em_conferencia(cena: CenaDoLink, site: Site) -> None:
    r, link = cena.com_pix()
    cena.cena.falso.pagar(cena.cena.cobranca(r).id_externo, centavos=1)
    cena.cena.ciclos()
    texto = site.abrir(link).texto
    assert "Pagamento recebido" not in texto and "em conferência" in texto


# --- 7. Quem recebe e o endereço -----------------------------------------------------------------


def test_7_nome_de_quem_recebe_e_o_do_cadastro(cena: CenaDoLink, site: Site) -> None:
    _, link = cena.com_pix()
    texto = site.abrir(link + "?recebedor=OUTRA").texto
    assert NOME_CADASTRAL in texto and "OUTRA" not in texto
    assert "app do seu banco" in texto, "diz ao cliente para comparar"


@pytest.mark.parametrize(
    "endereco",
    [
        "http://pagar.example.com",
        "https://pagar.example.com/loja",
        "https://pagar.example.com?x=1",
        "https://pagar.example.com#x",
        "https://pessoa" + "@pagar.example.com",
        "https://pagar.example.com\n.mau.example.com",
        "pagar.example.com",
        "",
        None,
    ],
)
def test_7_endereco_publico_e_fixo_https_e_sem_valor_padrao(endereco: str | None) -> None:
    dados = dados_da_configuracao()
    assert ConfiguracaoDaPagina.model_validate(dados).endereco_publico == ENDERECO
    if endereco is None:
        del dados["endereco_publico"]
    else:
        dados["endereco_publico"] = endereco
    with pytest.raises(ValueError):
        ConfiguracaoDaPagina.model_validate(dados)


# --- O processo de verdade -----------------------------------------------------------------------


def _livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_processo_separado_atende_so_com_o_papel_restrito_e_nada_do_link_sai_no_log(
    cena: CenaDoLink, engine_pagina: Engine, tmp_path: Path
) -> None:
    """Sobe `python -m bootstrap.pagina servir`, que só recebe o que a página pode ter."""
    cena.cena.kernel.ir_para(datetime.now(UTC))  # o processo usa o relógio de verdade
    cena.cena.kernel.exigir_email()
    link = cena.link(cena.rascunho())
    porta = _livre()
    base = f"http://127.0.0.1:{porta}"
    configuracao = tmp_path / "pagina.json"
    configuracao.write_text(
        json.dumps(
            dados_da_configuracao(
                endereco_publico=base,
                porta=porta,
                proxies=[],
                selo_publico=bytes(cena.selo.publico).hex(),
            )
        ),
        encoding="utf-8",
    )
    do_sistema = (
        "PATH",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LD_LIBRARY_PATH",
    )
    ambiente = {nome: os.environ[nome] for nome in do_sistema if nome in os.environ} | {
        "APP_ENV": "development",
        "FIZZIT_PAGINA_CONFIG": str(configuracao),
        "FIZZIT_PAGINA_DATABASE_URL": engine_pagina.url.render_as_string(hide_password=False),
        "FIZZIT_LINK_SEGREDO": SEGREDO_DO_LINK.hex(),
        "FIZZIT_ALERTA_DESTINO": "log",
        "PYTHONPATH": str(Path(__file__).resolve().parents[2]),
        "PYTHONIOENCODING": "utf-8",
    }
    saida = tmp_path / "saida.txt"
    with saida.open("wb") as destino:
        processo = subprocess.Popen(
            [sys.executable, "-m", "bootstrap.pagina", "servir"],
            env=ambiente,
            stdout=destino,
            stderr=subprocess.STDOUT,
        )
        try:
            url = f"{base}/p/{link}"
            for _ in range(120):
                assert processo.poll() is None, saida.read_text("utf-8", errors="replace")
                with suppress(urllib.error.URLError, ConnectionError):
                    with urllib.request.urlopen(url, timeout=10) as aberta:
                        texto = aberta.read().decode()
                    break
                time.sleep(0.5)
            else:
                pytest.fail("o processo da página não subiu")
            assert "Confirmar e pagar" in texto and _toques(cena) == 0
            corpo = urlencode({"revisao": "1", "versao": "1", "email": EMAIL}).encode()
            with urllib.request.urlopen(url, data=corpo, timeout=10) as depois:
                assert "Estamos confirmando" in depois.read().decode()
            with pytest.raises(urllib.error.HTTPError):
                urllib.request.urlopen(url, data=corpo + b"&valor=1", timeout=10)
        finally:
            processo.terminate()
            processo.wait(timeout=30)
    assert _toques(cena) == 1
    escrito = saida.read_text("utf-8", errors="replace")
    assert link[7:20] not in escrito and EMAIL not in escrito
    [feito] = cena.atender()
    assert feito.resposta.value == "feito"


def test_banco_fora_responde_sem_detalhe_e_alerta(cena: CenaDoLink, site: Site) -> None:
    link = cena.link(cena.rascunho())
    fora = site.engine.url.set(port=1)
    quebrado = Site(cena, criar_engine(fora, connect_args={"connect_timeout": 1}))
    resposta = quebrado.abrir(link)
    assert resposta.status == 503 and "psycopg" not in resposta.texto
    quebrado.abrir(link)
    assert quebrado.motivos() == ["pagina_falhando"], "uma vez por janela"


def test_todo_pedido_confirmado_pela_pagina_segue_ate_uma_cobranca_so(
    cena: CenaDoLink, site: Site
) -> None:
    r = cena.rascunho()
    link = cena.link(r)
    assert [site.tocar(link).status for _ in range(3)] == [303] * 3
    assert _toques(cena) == 1
    cena.atender()
    aplicado(r.fazer(A.ACEITAR))
    cena.cena.ciclos(3)
    assert site.tocar(link, {"revisao": "1", "versao": str(r.atual().versao)}).status == 409
    assert cena.cena.falso.cobrancas_criadas() == 1
