"""Aprovação do revisor de segurança presa ao commit (scripts/revisao_seguranca.py)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))

import revisao_seguranca as rs  # noqa: E402

SHA = "a" * 40


def _aprovacao(sha: str = SHA, assoc: str = "MEMBER") -> dict[str, str]:
    return {"body": f"ok\nrevisao-seguranca: aprovado @ {sha}\n", "author_association": assoc}


def test_pr_sem_rotulo_nao_exige_nada() -> None:
    assert rs.avaliar([], "b" * 40, [], False, ["core/x.py"]).ok


def test_sem_comentario_reprova() -> None:
    assert not rs.avaliar(["seguranca"], SHA, [], False, []).ok


def test_comentario_de_quem_nao_e_da_equipe_nao_vale() -> None:
    assert not rs.avaliar(["seguranca"], SHA, [_aprovacao(assoc="NONE")], True, []).ok


def test_head_igual_ao_aprovado_passa_inclusive_com_sha_curto() -> None:
    assert rs.avaliar(["seguranca"], SHA, [_aprovacao(SHA[:7])], True, []).ok


@pytest.mark.parametrize(
    "arquivo",
    [
        "core/x.py",
        "contracts/y.py",
        "controle/z.py",
        "migrations/core/1.sql",
    ],
)
def test_commit_sensivel_depois_da_aprovacao_reprova(arquivo: str) -> None:
    r = rs.avaliar(["seguranca"], "b" * 40, [_aprovacao()], True, ["docs/MAPA.md", arquivo])
    assert not r.ok and arquivo in r.motivo


def test_so_docs_depois_da_aprovacao_passa() -> None:
    assert rs.avaliar(["seguranca"], "b" * 40, [_aprovacao()], True, ["docs/MAPA.md"]).ok


def test_historico_reescrito_reprova() -> None:
    assert not rs.avaliar(["seguranca"], "b" * 40, [_aprovacao()], False, []).ok


def test_vale_o_ultimo_comentario() -> None:
    novo = "c" * 40
    assert rs.ultimo_aprovado([_aprovacao(), _aprovacao(novo)]) == novo


def test_formato_diferente_nao_conta() -> None:
    c = {"body": "revisao-seguranca: reprovado @ " + SHA, "author_association": "OWNER"}
    assert rs.ultimo_aprovado([c]) is None


def test_carrega_json_lines_e_array() -> None:
    assert rs.carregar_comentarios('{"body": "a"}\n{"body": "b"}\n') == [
        {"body": "a"},
        {"body": "b"},
    ]
    assert rs.carregar_comentarios('[{"body": "a"}]') == [{"body": "a"}]


def test_historico_ignora_merge_de_main_e_commit_ja_na_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def vcs(*args: str) -> str:
        r = subprocess.run(
            ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=True,
        )
        return r.stdout.strip()

    def commit(arquivo: str) -> None:
        (tmp_path / arquivo).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / arquivo).write_text(arquivo, encoding="utf-8")
        vcs("add", "-A")
        vcs("commit", "-m", arquivo)

    vcs("init", "-b", "main")
    commit("README.md")
    vcs("checkout", "-b", "pr")
    commit("core/a.py")
    aprovado = vcs("rev-parse", "HEAD")
    commit("docs/MAPA.md")
    vcs("checkout", "main")
    commit("core/da_main.py")
    vcs("checkout", "pr")
    vcs("merge", "main", "--no-edit")
    monkeypatch.chdir(tmp_path)
    head = vcs("rev-parse", "HEAD")
    assert rs.eh_ancestral(aprovado, head)
    arquivos = rs.arquivos_depois(aprovado, head, "main")
    assert arquivos == ["docs/MAPA.md"]
    assert rs.avaliar(["seguranca"], head, [_aprovacao(aprovado)], True, arquivos).ok
    commit("controle/novo.py")
    head = vcs("rev-parse", "HEAD")
    arquivos = rs.arquivos_depois(aprovado, head, "main")
    assert not rs.avaliar(["seguranca"], head, [_aprovacao(aprovado)], True, arquivos).ok
