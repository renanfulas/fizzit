"""Banco isolado por execução para os testes `banco` (ADR-83).

A fixture `banco_isolado` cria, na primeira vez que um teste `banco` pede, um banco próprio desta
execução (ou deste worker do `pytest-xdist`) no servidor de `FIZZIT_TEST_ADMIN_DATABASE_URL`, e o
apaga no fim da sessão, mesmo com falha. As fixtures de `core/conftest.py`,
`controle/tests/conftest.py` e `tests/test_banco_rls_prova_minima.py` usam as URLs devolvidas por
ela em vez das variáveis. Detalhes e varredura de órfãos: `scripts/banco_teste.py`.

Com `pytest -n <workers>`, o teste que mede tempo de parede (marcador `relogio`, posto aqui em todo
teste que lê `perf_counter`, direto ou por ajudante do próprio módulo) roda sozinho: os outros
workers esperam por ele. Detalhes em `scripts/trava_relogio.py`.
"""

from __future__ import annotations

import os
import sys
import tempfile
import uuid
from collections.abc import Generator, Iterator
from pathlib import Path
from typing import NoReturn

import psycopg
import pytest
from psycopg import errors

sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))

import banco_teste  # noqa: E402
import trava_relogio  # noqa: E402

CHAVE_TRAVA = "fizzit_trava_relogio"
_CAMINHO = pytest.StashKey[Path]()
_trava: trava_relogio.TravaDeRelogio | None = None


def pytest_configure(config: pytest.Config) -> None:
    global _trava
    entrada = getattr(config, "workerinput", None)
    if entrada is None:
        if config.getoption("numprocesses", None):
            nome = f"fizzit-relogio-{uuid.uuid4().hex}.trava"
            config.stash[_CAMINHO] = Path(tempfile.gettempdir()) / nome
        return
    caminho = entrada.get(CHAVE_TRAVA)
    total = int(entrada.get("workercount", 1))
    if caminho and total > 1:
        indice = int(str(entrada["workerid"]).removeprefix("gw"))
        _trava = trava_relogio.TravaDeRelogio(Path(caminho), indice, total)


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node: object) -> None:
    """Hook do xdist no controlador: passa a cada worker o arquivo de trava da execução."""
    config: pytest.Config = node.config  # type: ignore[attr-defined]
    caminho = config.stash.get(_CAMINHO, None)
    if caminho is not None:
        node.workerinput[CHAVE_TRAVA] = str(caminho)  # type: ignore[attr-defined]


def pytest_unconfigure(config: pytest.Config) -> None:
    global _trava
    if _trava is not None:
        _trava.fechar()
        _trava = None
    caminho = config.stash.get(_CAMINHO, None)
    if caminho is not None:
        caminho.unlink(missing_ok=True)


def _eh_relogio(item: pytest.Item | None) -> bool:
    return item is not None and item.get_closest_marker("relogio") is not None


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        funcao = getattr(item, "function", None)
        if funcao is not None and trava_relogio.mede_relogio(funcao, getattr(item, "module", None)):
            item.add_marker(pytest.mark.relogio)
    if getattr(config, "workerinput", None) is not None:
        # No worker, os de relógio vão para o fim (ordem estável): cada um esvazia a execução, e
        # no fim só esperam uns pelos outros. Todo worker reordena igual, como o xdist exige.
        items.sort(key=_eh_relogio)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(
    item: pytest.Item, nextitem: pytest.Item | None
) -> Generator[None, object, object]:
    if _trava is None:
        return (yield)
    relogio = _eh_relogio(item)
    if relogio:
        _trava.escritor_entra()  # não faz nada se já for o escritor
    else:
        _trava.leitor_entra()
    try:
        return (yield)
    finally:
        if not relogio:
            _trava.leitor_sai()
        elif not _eh_relogio(nextitem):
            # Testes de relógio seguidos no mesmo worker esvaziam a execução uma vez só.
            _trava.escritor_sai()


def _recusar(mensagem: str) -> NoReturn:
    if os.environ.get("CI") == "true":
        pytest.fail(f"{mensagem} (ADR-83)")
    pytest.skip(mensagem)


@pytest.fixture(scope="session")
def banco_isolado() -> Iterator[banco_teste.BancoIsolado]:
    """Banco próprio da execução; `app_url` e `admin_url` apontam para ele."""
    app_url = os.environ.get(banco_teste.VARIAVEL_APP, "")
    admin_url = os.environ.get(banco_teste.VARIAVEL_ADMIN, "")
    variaveis = ((banco_teste.VARIAVEL_APP, app_url), (banco_teste.VARIAVEL_ADMIN, admin_url))
    for nome, valor in variaveis:
        if not valor:
            _recusar(f"{nome} ausente: teste de banco pulado localmente")
    try:
        sufixo = banco_teste.sufixo_da_execucao(os.environ.get("PYTEST_XDIST_WORKER"))
        banco = banco_teste.BancoIsolado.criar(app_url, admin_url, sufixo)
    except (errors.ObjectInUse, banco_teste.BancoEmUso):
        pytest.fail(
            f"o banco isolado de {banco_teste.VARIAVEL_ISOLAMENTO} está em uso por outra execução"
        )
    except banco_teste.ConfiguracaoInvalida as erro:
        _recusar(str(erro))
    except psycopg.OperationalError as erro:
        _recusar(f"banco não responde: {erro}")
    try:
        yield banco
    finally:
        banco.remover()
