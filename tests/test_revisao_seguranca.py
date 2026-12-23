"""Aprovação do revisor de segurança presa ao commit (scripts/revisao_seguranca.py)."""

from __future__ import annotations

import json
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


# ---------- bloqueio posterior à aprovação (issue #183) ----------


def _bloqueio(sha: str = SHA, assoc: str = "MEMBER") -> dict[str, str]:
    return {
        "body": f"P1 reproduzível\nrevisao-seguranca: bloqueado @ {sha}\n",
        "author_association": assoc,
    }


def test_bloqueio_no_mesmo_sha_depois_da_aprovacao_reprova() -> None:
    r = rs.avaliar(["seguranca"], SHA, [_aprovacao(), _bloqueio()], True, [])
    assert not r.ok and "bloqueio" in r.motivo
    assert rs.ultimo_aprovado([_aprovacao(), _bloqueio()]) is None


def test_bloqueio_sem_aprovacao_anterior_reprova_pelo_bloqueio() -> None:
    r = rs.avaliar(["seguranca"], SHA, [_bloqueio()], True, [])
    assert not r.ok and "bloqueio" in r.motivo


def test_bloqueio_de_quem_nao_e_da_equipe_nao_vale() -> None:
    assert rs.avaliar(["seguranca"], SHA, [_aprovacao(), _bloqueio(assoc="NONE")], True, []).ok


def test_prosa_de_bloqueio_nao_muda_o_estado() -> None:
    prosa = {"body": "bloqueado: P1 no parser Digest", "author_association": "OWNER"}
    assert rs.avaliar(["seguranca"], SHA, [_aprovacao(), prosa], True, []).ok


def test_nova_aprovacao_depois_do_bloqueio_libera() -> None:
    novo = "c" * 40
    comentarios = [_aprovacao(), _bloqueio(), _aprovacao(novo)]
    assert rs.avaliar(["seguranca"], novo, comentarios, True, []).ok


def test_ordem_dentro_do_mesmo_comentario() -> None:
    corpo = f"revisao-seguranca: aprovado @ {SHA}\nrevisao-seguranca: bloqueado @ {SHA}\n"
    assert rs.ultimo_estado([{"body": corpo, "author_association": "OWNER"}]) == rs.Estado(
        "bloqueado", SHA
    )


def _estado(corpo: str, assoc: str = "MEMBER") -> dict[str, str]:
    return {"body": corpo, "author_association": assoc}


@pytest.mark.parametrize("fim", ["\r\n", "\r"])
def test_bloqueio_com_fim_de_linha_crlf_vale(fim: str) -> None:
    bloqueio = _estado(f"P1{fim}revisao-seguranca: bloqueado @ {SHA}{fim}mais{fim}")
    r = rs.avaliar(["seguranca"], SHA, [_aprovacao(), bloqueio], True, [])
    assert not r.ok and "bloqueio" in r.motivo


@pytest.mark.parametrize("fim", ["\r\n", "\r"])
def test_aprovacao_com_fim_de_linha_crlf_vale(fim: str) -> None:
    aprovacao = _estado(f"ok{fim}revisao-seguranca: aprovado @ {SHA}{fim}")
    assert rs.avaliar(["seguranca"], SHA, [aprovacao], True, []).ok


@pytest.mark.parametrize(
    "linha",
    [
        f"`revisao-seguranca: bloqueado @ {SHA}`",
        f"    revisao-seguranca: bloqueado @ {SHA}",
        f"- revisao-seguranca: bloqueado @ {SHA}",
        f"> revisao-seguranca: bloqueado @ {SHA}",
        f"REVISAO-SEGURANCA: BLOQUEADO @ {SHA.upper()}",
        f"Resultado: revisao-seguranca: bloqueado @ {SHA}.",
        "revisao-seguranca: bloqueado @ <sha revisado>",
        "revisao-seguranca: bloqueado",
        f"revisao-seguranca:bloqueado @{SHA}",
    ],
)
def test_bloqueio_tolerante_ao_formato_reprova(linha: str) -> None:
    r = rs.avaliar(["seguranca"], SHA, [_aprovacao(), _estado(linha)], True, [])
    assert not r.ok and "bloqueio" in r.motivo


def test_bloqueio_sem_sha_nao_quebra_a_mensagem() -> None:
    r = rs.avaliar(
        ["seguranca"], SHA, [_aprovacao(), _estado("revisao-seguranca: bloqueado")], True, []
    )
    assert not r.ok and "sem sha" in r.motivo


@pytest.mark.parametrize(
    "linha",
    [
        f"`revisao-seguranca: aprovado @ {SHA}`",
        f"    revisao-seguranca: aprovado @ {SHA}",
        f"revisao-seguranca: aprovado @ {SHA.upper()}",
        "revisao-seguranca: aprovado @ <sha>",
    ],
)
def test_aprovacao_continua_estrita(linha: str) -> None:
    assert not rs.avaliar(["seguranca"], SHA, [_estado(linha)], True, []).ok


def test_bloqueio_de_quem_nao_e_da_equipe_continua_ignorado_na_forma_tolerante() -> None:
    comentarios = [_aprovacao(), _estado("`revisao-seguranca: bloqueado`", assoc="NONE")]
    assert rs.avaliar(["seguranca"], SHA, comentarios, True, []).ok


def test_nova_aprovacao_estrita_depois_de_bloqueio_tolerante_libera() -> None:
    novo = "c" * 40
    comentarios = [_aprovacao(), _estado("`revisao-seguranca: bloqueado`"), _aprovacao(novo)]
    assert rs.avaliar(["seguranca"], novo, comentarios, True, []).ok


def test_workflow_reexecuta_tambem_quando_a_edicao_tira_a_linha() -> None:
    """Edição que apaga a linha de estado traz o corpo antigo em `changes.body.from`."""
    wf = (RAIZ / ".github" / "workflows" / "revisao-seguranca.yml").read_text(encoding="utf-8")
    assert "github.event.changes.body.from" in wf
    assert "gh run watch" in wf  # espera o check em andamento antes do rerun
    assert "exit 1" in wf.split("reexecuta-ao-comentar:")[1]  # falha visível, não só aviso


def test_ciclo_completo_pelo_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Aprovação no head, bloqueio no mesmo head, correção e nova aprovação no head novo."""

    def vcs(*args: str) -> str:
        r = subprocess.run(
            ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=True,
        )
        return r.stdout.strip()

    def commit(arquivo: str, texto: str) -> str:
        (tmp_path / arquivo).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / arquivo).write_text(texto, encoding="utf-8")
        vcs("add", "-A")
        vcs("commit", "-m", arquivo)
        return vcs("rev-parse", "HEAD")

    def gate(head: str, comentarios: list[dict[str, str]]) -> int:
        arquivo = tmp_path / "comentarios.json"
        arquivo.write_text(json.dumps(comentarios), encoding="utf-8")
        return rs.main(
            [
                "--base",
                "main",
                "--head",
                head,
                "--rotulos",
                '["seguranca"]',
                "--comentarios",
                str(arquivo),
            ]
        )

    vcs("init", "-b", "main")
    commit("README.md", "base")
    vcs("checkout", "-b", "pr")
    revisado = commit("core/a.py", "v1")
    monkeypatch.chdir(tmp_path)
    comentarios = [_aprovacao(revisado)]
    assert gate(revisado, comentarios) == 0
    comentarios.append(_bloqueio(revisado))
    assert gate(revisado, comentarios) == 1
    corrigido = commit("core/a.py", "v2")
    assert gate(corrigido, comentarios) == 1
    comentarios.append(_aprovacao(corrigido))
    assert gate(corrigido, comentarios) == 0
