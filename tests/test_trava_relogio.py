"""Trava dos testes de relógio sob `pytest-xdist` (`scripts/trava_relogio.py`).

Prova a detecção (o teste lê `perf_counter`, direto ou por ajudante do próprio módulo) e a
exclusão entre processos: o escritor espera o leitor de outro worker soltar.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import trava_relogio  # noqa: E402


def test_detecta_perf_counter_direto_e_por_ajudante_do_modulo(tmp_path: Path) -> None:
    arquivo = tmp_path / "modulo_de_prova.py"
    arquivo.write_text(
        textwrap.dedent(
            """
            import time
            from time import perf_counter

            def _mede(f):
                inicio = time.perf_counter()
                f()
                assert time.perf_counter() - inicio < 1.0

            def test_direto():
                inicio = perf_counter()
                assert perf_counter() - inicio < 1.0

            def test_por_ajudante():
                _mede(lambda: None)

            def test_sem_relogio():
                assert sorted([2, 1]) == [1, 2]
            """
        ),
        encoding="utf-8",
    )
    spec = importlib.util.spec_from_file_location("modulo_de_prova", arquivo)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    assert trava_relogio.mede_relogio(modulo.test_direto, modulo)
    assert trava_relogio.mede_relogio(modulo.test_por_ajudante, modulo)
    assert not trava_relogio.mede_relogio(modulo.test_sem_relogio, modulo)


def test_marcador_relogio_vem_do_conftest_da_raiz(request: pytest.FixtureRequest) -> None:
    assert request.node.get_closest_marker("relogio") is None


def test_escritor_espera_o_leitor_de_outro_processo(tmp_path: Path) -> None:
    caminho = tmp_path / "trava"
    filho = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; sys.path.insert(0, sys.argv[1]); import trava_relogio as t; "
            "from pathlib import Path; "
            "trava = t.TravaDeRelogio(Path(sys.argv[2]), 1, 2); trava.leitor_entra(); "
            "print('leitor', flush=True); sys.stdin.readline(); trava.leitor_sai(); trava.fechar()",
            str(RAIZ / "scripts"),
            str(caminho),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert filho.stdout is not None and filho.stdin is not None
    try:
        assert filho.stdout.readline().strip() == "leitor"
        escritor = trava_relogio.TravaDeRelogio(caminho, 0, 2)
        entrou = threading.Event()

        def entrar() -> None:
            escritor.escritor_entra()
            entrou.set()

        linha = threading.Thread(target=entrar, daemon=True)
        linha.start()
        assert not entrou.wait(0.5), "escritor entrou com leitor de outro worker ativo"
        filho.stdin.write("\n")
        filho.stdin.flush()
        assert entrou.wait(10), "escritor não entrou depois que o leitor saiu"
        escritor.escritor_sai()
        escritor.fechar()
    finally:
        filho.kill()
        filho.wait()


def test_escritor_reentrante_solta_uma_vez(tmp_path: Path) -> None:
    trava = trava_relogio.TravaDeRelogio(tmp_path / "trava", 0, 1)
    trava.escritor_entra()
    trava.escritor_entra()
    assert trava.escritor
    trava.escritor_sai()
    assert not trava.escritor
    trava.leitor_entra()
    trava.leitor_sai()
    trava.fechar()
