"""As contagens, a configuração e o preparo da página pública (C2.11)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from ipaddress import ip_network
from pathlib import Path

import pytest
from sqlalchemy import Engine

import bootstrap.pagina
from bootstrap.atendimento.alertas import AlertaExterno
from bootstrap.pagina.configuracao import ConfiguracaoDaPagina, endereco_do_link
from bootstrap.pagina.limites import Contagem, Serie, Vagas, ip_do_visitante
from bootstrap.pagina.preparo import conferir_papel
from bootstrap.pagina.servir import montar, preparar
from bootstrap.tests.apoio_pagina import ENDERECO, dados_da_configuracao

AGORA = datetime(2027, 1, 15, 12, tzinfo=UTC)
JANELA = timedelta(minutes=10)
PROXY = (ip_network("127.0.0.1/32"), ip_network("10.0.0.0/8"))


def test_janela_recomeca_e_devolver_desfaz() -> None:
    contagem = Contagem(2, JANELA)
    assert [contagem.usar("a", AGORA) for _ in range(3)] == [True, True, False]
    contagem.devolver("a")
    contagem.devolver("a")
    assert contagem.usar("a", AGORA)
    assert not contagem.usar("a", AGORA + JANELA - timedelta(seconds=1))
    assert contagem.usar("a", AGORA + JANELA)


def test_memoria_tem_teto_e_quem_segue_batendo_nao_e_esquecido() -> None:
    contagem = Contagem(1, JANELA, maximo=3)
    contagem.usar("insistente", AGORA)
    for n in range(50):
        contagem.usar(f"outra-{n}", AGORA)
        assert not contagem.usar("insistente", AGORA)
    assert len(contagem._vistas) == 3


def test_fila_tem_teto_no_total_e_por_chave() -> None:
    vagas = Vagas(3, 2)
    assert [vagas.entrar("a") for _ in range(3)] == [True, True, False]
    assert [vagas.entrar("b"), vagas.entrar("c")] == [True, False]
    vagas.sair("a")
    assert vagas.entrar("c") and not vagas.entrar("a")


def test_alerta_que_nao_chegou_sai_de_novo() -> None:
    entregues: list[AlertaExterno] = []
    fora = True

    def coletor(alerta: AlertaExterno) -> None:
        if fora:
            raise RuntimeError("destino fora")
        entregues.append(alerta)

    serie = Serie("motivo", 1, JANELA, coletor)
    primeira = serie.registrar(AGORA)
    assert primeira is not None and serie.registrar(AGORA) is None
    with pytest.raises(RuntimeError):
        primeira()
    fora = False
    segunda = serie.registrar(AGORA)
    assert segunda is not None
    segunda()
    assert len(entregues) == 1 and serie.registrar(AGORA) is None


@pytest.mark.parametrize(
    ("direto", "encaminhado", "esperado"),
    [
        ("203.0.113.1", ["198.51.100.7"], "203.0.113.1"),
        ("127.0.0.1", ["198.51.100.7, 203.0.113.1"], "203.0.113.1"),
        ("127.0.0.1", ["198.51.100.7", "203.0.113.1, 10.0.0.2"], "203.0.113.1"),
        ("127.0.0.1", ["203.0.113.1, lixo"], "127.0.0.1"),
        ("127.0.0.1", [], "127.0.0.1"),
        ("::ffff:127.0.0.1", ["203.0.113.1"], "203.0.113.1"),
        ("127.0.0.1", ["2001:db8:1:2:3::4"], "2001:db8:1:2::/64"),
        (None, ["203.0.113.1"], "?"),
    ],
)
def test_ip_do_visitante(direto: str | None, encaminhado: list[str], esperado: str) -> None:
    assert ip_do_visitante(direto, encaminhado, PROXY) == esperado


def test_nenhum_campo_da_configuracao_tem_valor_padrao() -> None:
    completa = dados_da_configuracao()
    ConfiguracaoDaPagina.model_validate(completa)
    for campo in completa:
        with pytest.raises(ValueError):
            ConfiguracaoDaPagina.model_validate({k: v for k, v in completa.items() if k != campo})
    for campo in completa["limites"]:
        limites = {k: v for k, v in completa["limites"].items() if k != campo}
        with pytest.raises(ValueError):
            ConfiguracaoDaPagina.model_validate(completa | {"limites": limites})


def test_exemplo_vale_depois_de_trocar_o_selo() -> None:
    exemplo = Path(bootstrap.pagina.__file__).with_name("pagina.exemplo.json")
    dados = json.loads(exemplo.read_text(encoding="utf-8"))
    with pytest.raises(ValueError):
        ConfiguracaoDaPagina.model_validate(dados)
    ConfiguracaoDaPagina.model_validate(dados | {"selo_publico": "00" * 32})


def test_endereco_do_link_e_o_que_a_rota_atende() -> None:
    assert endereco_do_link(ENDERECO, "fzlink1x") == f"{ENDERECO}/p/fzlink1x"


@pytest.mark.parametrize(
    ("mudanca", "mensagem"),
    [
        ({"FIZZIT_PAGINA_CONFIG": ""}, "FIZZIT_PAGINA_CONFIG"),
        ({"FIZZIT_LINK_SEGREDO": "00" * 31}, "segredo do link"),
        ({"FIZZIT_LINK_SEGREDO": "não é hexa"}, "segredo do link"),
        ({"FIZZIT_ALERTA_DESTINO": ""}, "FIZZIT_ALERTA_DESTINO"),
        ({"FIZZIT_PAGINA_DATABASE_URL": ""}, "FIZZIT_PAGINA_DATABASE_URL"),
    ],
)
def test_partida_diz_o_que_falta_sem_mostrar_valor(
    tmp_path: Path, mudanca: dict[str, str], mensagem: str
) -> None:
    arquivo = tmp_path / "pagina.json"
    arquivo.write_text(json.dumps(dados_da_configuracao()), encoding="utf-8")
    ambiente = {
        "APP_ENV": "development",
        "FIZZIT_PAGINA_CONFIG": str(arquivo),
        "FIZZIT_LINK_SEGREDO": "00" * 32,
        "FIZZIT_ALERTA_DESTINO": "log",
        "FIZZIT_PAGINA_DATABASE_URL": "postgresql://fizzit_pagina:troque-aqui@localhost:1/x_test",
    } | mudanca
    with pytest.raises(SystemExit, match=mensagem) as recusa:
        montar(ambiente)
    assert "troque-aqui" not in str(recusa.value) and "00" * 31 not in str(recusa.value)


@pytest.mark.banco
def test_preparar_repete_sem_mudar_nada(engine_pagina: Engine, engine_admin: Engine) -> None:
    def url(engine: Engine) -> str:
        return engine.url.render_as_string(hide_password=False)

    ambiente = {
        "APP_ENV": "development",
        "FIZZIT_PAGINA_DATABASE_URL": url(engine_pagina),
        "DATABASE_MIGRATIONS_URL": url(engine_admin),
    }
    for _ in range(2):
        preparar(ambiente)
    with engine_pagina.connect() as con:
        conferir_papel(con)
    with pytest.raises(SystemExit, match="não existe"):
        preparar(
            ambiente | {"FIZZIT_PAGINA_DATABASE_URL": "postgresql://ninguem:x@localhost/x_test"}
        )
