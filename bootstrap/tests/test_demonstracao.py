"""Gerador de conta de demonstração (C0.12): determinismo, idempotência e dado fictício."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import Engine, text

from bootstrap.demonstracao import CofreEmArquivo, gerar
from cli.main import main
from contracts.fakes.conta import id_de_conta_ficticio

if TYPE_CHECKING:
    from banco_teste import BancoIsolado

RAIZ = Path(__file__).resolve().parents[2]
CONTA = id_de_conta_ficticio(100)


def _scanner() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "scanner_de_dados", RAIZ / "tests" / "test_sem_dados_sensiveis.py"
    )
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    sys.modules["scanner_de_dados"] = modulo
    spec.loader.exec_module(modulo)
    return modulo


TABELAS = (
    "organizacao_empresa",
    "organizacao_marca",
    "organizacao_loja",
    "organizacao_local_estoque",
    "organizacao_loja_marca",
    "organizacao_local_estoque_loja",
    "contatos_contato",
)


def _contagens(engine: Engine, conta: str) -> dict[str, int]:
    from core.base.api import transacao

    with transacao(engine, conta, somente_leitura=True) as tx:
        return {
            t: int(tx.execute(text(f"SELECT count(*) FROM core.{t}")).scalar_one()) for t in TABELAS
        }


def _nomes(engine: Engine, conta: str) -> list[str]:
    from core.base.api import transacao

    with transacao(engine, conta, somente_leitura=True) as tx:
        linhas = []
        for tabela in ("organizacao_empresa", "organizacao_marca", "organizacao_loja"):
            linhas += [r[0] for r in tx.execute(text(f"SELECT nome FROM core.{tabela}"))]
        return sorted(linhas)


@pytest.mark.banco
def test_gera_conta_completa_e_repetir_nao_muda(engine_app: Engine, tmp_path: Path) -> None:
    cofre = CofreEmArquivo(tmp_path / "cofre.json")
    primeira = gerar(engine_app, CONTA, 7, cofre)
    assert primeira.criada
    antes, nomes = _contagens(engine_app, CONTA), _nomes(engine_app, CONTA)
    assert antes["organizacao_empresa"] == 2 and antes["organizacao_loja"] == 3
    assert antes["contatos_contato"] == 5 and antes["organizacao_loja_marca"] == 3
    segunda = gerar(engine_app, CONTA, 7, CofreEmArquivo(tmp_path / "cofre.json"))
    assert not segunda.criada
    assert _contagens(engine_app, CONTA) == antes
    assert _nomes(engine_app, CONTA) == nomes


@pytest.mark.banco
def test_mesma_semente_gera_os_mesmos_nomes_em_outra_conta(
    engine_app: Engine, tmp_path: Path
) -> None:
    gerar(engine_app, "conta-aaaaaaaaaaaaaaaag", 3, CofreEmArquivo(tmp_path / "a.json"))
    gerar(engine_app, "conta-bbbbbbbbbbbbbbbbr", 3, CofreEmArquivo(tmp_path / "b.json"))
    assert _nomes(engine_app, "conta-aaaaaaaaaaaaaaaag") == _nomes(
        engine_app, "conta-bbbbbbbbbbbbbbbbr"
    )
    assert _contagens(engine_app, "conta-aaaaaaaaaaaaaaaag")["contatos_contato"] == 5


@pytest.mark.banco
def test_gerador_respeita_a_rls(engine_app: Engine, tmp_path: Path) -> None:
    gerar(engine_app, CONTA, 11, CofreEmArquivo(tmp_path / "c.json"))
    assert all(v == 0 for v in _contagens(engine_app, id_de_conta_ficticio(101)).values())


@pytest.mark.banco
def test_saida_do_gerador_passa_no_scanner_de_dados_sensiveis(
    engine_app: Engine, tmp_path: Path
) -> None:
    from bootstrap.demonstracao import mestra_de_demonstracao
    from core.base.api import chave_da_conta, transacao
    from core.contatos import api as contatos

    cofre = CofreEmArquivo(tmp_path / "d.json")
    conta = id_de_conta_ficticio(102)
    gerar(engine_app, conta, 5, cofre)
    chave = chave_da_conta(cofre, mestra_de_demonstracao(5), conta)
    linhas = list(_nomes(engine_app, conta))
    with transacao(engine_app, conta, somente_leitura=True) as tx:
        ids = [r[0] for r in tx.execute(text("SELECT id FROM core.contatos_contato"))]
        for i in ids:
            dado = contatos.ler_contato(tx, chave, i)
            assert dado is not None
            linhas += [dado.telefone, dado.nome or "", dado.email or "", dado.endereco or ""]
    assert len(ids) == 5
    achados_da_linha = _scanner().achados_da_linha
    for linha in linhas:
        assert not achados_da_linha(linha, "bootstrap/tests/saida.txt"), linha


@pytest.mark.banco
def test_comando_demo_e_idempotente(
    engine_app: Engine,
    banco_isolado: BancoIsolado,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    url = banco_isolado.app_url
    args = [
        "demo",
        "--conta",
        id_de_conta_ficticio(103),
        "--semente",
        "9",
        "--url",
        url,
        "--cofre",
        str(tmp_path / "e.json"),
    ]
    assert main(args) == 0
    assert "5 contatos" in capsys.readouterr().out
    assert main(args) == 0
    assert "já gerada" in capsys.readouterr().out


def test_quantidade_de_contatos_fora_do_intervalo(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        gerar(None, CONTA, 1, CofreEmArquivo(tmp_path / "x.json"), contatos_quantidade=0)  # type: ignore[arg-type]
