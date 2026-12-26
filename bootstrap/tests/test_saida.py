"""O que o processo escreve: nada de texto vindo de biblioteca, aviso ou exceção (ADR-112)."""

from __future__ import annotations

import io
import logging
import sys
import threading
import warnings
from collections.abc import Iterator

import pytest

from bootstrap.atendimento import saida
from connectors.anthropic import MedidaDaChamada
from contracts.provedor_de_modelo import CodigoDaFalhaDoModelo

TEXTO = "texto-ficticio-do-cliente"


@pytest.fixture
def escrito(monkeypatch: pytest.MonkeyPatch) -> Iterator[io.StringIO]:
    raiz = logging.getLogger()
    monkeypatch.setattr(raiz, "handlers", [])
    monkeypatch.setattr(raiz, "level", raiz.level)
    for gancho, onde in (("excepthook", sys), ("unraisablehook", sys), ("excepthook", threading)):
        monkeypatch.setattr(onde, gancho, getattr(onde, gancho))
    fluxo = io.StringIO()
    saida.instalar(fluxo)
    yield fluxo
    logging.captureWarnings(False)


def test_log_de_biblioteca_sai_so_com_o_tipo(escrito: io.StringIO) -> None:
    biblioteca = logging.getLogger("biblioteca.de.fora")
    try:
        raise ValueError(TEXTO)
    except ValueError:
        biblioteca.exception("corpo %s", TEXTO)
    biblioteca.warning(TEXTO)

    assert "erro=ValueError" in escrito.getvalue()
    assert "erro=nenhum" in escrito.getvalue()
    assert TEXTO not in escrito.getvalue()


def test_aviso_do_python_nao_leva_a_mensagem(escrito: io.StringIO) -> None:
    warnings.warn(TEXTO, stacklevel=1)

    assert "py.warnings" in escrito.getvalue()
    assert TEXTO not in escrito.getvalue()


def test_excecao_solta_em_thread_sai_so_com_tipo_e_lugar(escrito: io.StringIO) -> None:
    def cair() -> None:
        raise ValueError(TEXTO)

    thread = threading.Thread(target=cair)
    thread.start()
    thread.join()

    assert "exceção não tratada: ValueError em test_saida.py:" in escrito.getvalue()
    assert TEXTO not in escrito.getvalue()


def test_excecao_solta_na_thread_principal(escrito: io.StringIO) -> None:
    sys.excepthook(ValueError, ValueError(TEXTO), None)

    assert "exceção não tratada: ValueError em ?" in escrito.getvalue()
    assert TEXTO not in escrito.getvalue()


def test_linhas_do_fizzit_saem_inteiras(escrito: io.StringIO) -> None:
    saida.falha("varredura", "conta-aaaaaaaaaaaaaaaag", "OperationalError")
    saida.avisos({"aceito": 2})

    assert (
        "varredura da conta conta-aaaaaaaaaaaaaaaag falhou: OperationalError" in escrito.getvalue()
    )
    assert "avisos desde a partida: {'aceito': 2}" in escrito.getvalue()


def test_chamada_ao_modelo_sai_com_tempo_tokens_e_cache(escrito: io.StringIO) -> None:
    conta = "conta-aaaaaaaaaaaaaaaag"
    saida.chamada_ao_modelo(
        conta,
        MedidaDaChamada(
            modelo="claude-sonnet-5-6",
            falha=None,
            segundos=1.2345,
            entrada=100,
            cache_gravado=0,
            cache_lido=2500,
            saida=20,
        ),
    )
    saida.chamada_ao_modelo(
        conta,
        MedidaDaChamada(
            modelo="claude-sonnet-5-6", falha=CodigoDaFalhaDoModelo.TEMPO_ESGOTADO, segundos=20
        ),
    )

    assert (
        f"chamada ao modelo: conta={conta} modelo=claude-sonnet-5-6 resultado=ok ms=1234 "
        "entrada=100 cache_gravado=0 cache_lido=2500 saida=20\n"
    ) in escrito.getvalue()
    assert (
        "resultado=tempo_esgotado ms=20000 entrada=- cache_gravado=- cache_lido=- saida=-\n"
    ) in escrito.getvalue()
