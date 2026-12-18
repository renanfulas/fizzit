"""Documentação viva: os docs precisam acompanhar o estado do código (ver docs/MAPA.md)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))

import check_docs  # noqa: E402


def test_mapa_bate_com_o_codigo() -> None:
    assert check_docs.verificar_mapa() == []


def test_pastas_com_regras_tem_agents_md() -> None:
    assert check_docs.verificar_agents() == []


def test_adrs_citadas_existem_e_sao_sequenciais() -> None:
    assert check_docs.verificar_adrs() == []


def test_links_relativos_existem() -> None:
    assert check_docs.verificar_links() == []


DECISOES_FICTICIAS = """\
| ADR | Título | Situação |
| --- | --- | --- |
| ADR-01 | Primeira decisão | Aceita |
| ADR-02 | Segunda decisão | Aceita |
"""

# Cópias de trabalho locais de agentes: não fazem parte da árvore que o CI verifica (#140).
WORKTREES_LOCAIS = [".claude/worktrees/agente-0001", ".codex/worktrees/agente-0001"]


def escrever(raiz: Path, caminho: str, texto: str) -> None:
    arquivo = raiz / caminho
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(texto, encoding="utf-8")


def relativos(arquivos: list[Path], raiz: Path) -> set[str]:
    return {arquivo.relative_to(raiz).as_posix() for arquivo in arquivos}


@pytest.fixture
def arvore_temporaria(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Árvore mínima de docs, com o verificador apontado para ela e não para o repositório."""
    escrever(tmp_path, "docs/decisoes.md", DECISOES_FICTICIAS)
    monkeypatch.setattr(check_docs, "RAIZ", tmp_path)
    monkeypatch.setattr(check_docs, "DECISOES", tmp_path / "docs" / "decisoes.md")
    return tmp_path


@pytest.mark.parametrize("worktree", WORKTREES_LOCAIS)
def test_adr_inexistente_em_worktree_local_nao_contamina_a_validacao(
    arvore_temporaria: Path, worktree: str
) -> None:
    escrever(arvore_temporaria, "docs/plano.md", "Vale a ADR-01.\n")
    escrever(arvore_temporaria, f"{worktree}/docs/plano.md", "Cita a ADR-108, só da worktree.\n")
    escrever(arvore_temporaria, f"{worktree}/.claude/agents/x.md", "Cita a ADR-109.\n")
    assert check_docs.verificar_adrs() == []


@pytest.mark.parametrize("worktree", WORKTREES_LOCAIS)
def test_link_quebrado_em_worktree_local_nao_contamina_a_validacao(
    arvore_temporaria: Path, worktree: str
) -> None:
    escrever(arvore_temporaria, "docs/plano.md", "[decisões](decisoes.md)\n")
    escrever(arvore_temporaria, f"{worktree}/docs/plano.md", "[some](nao-existe.md)\n")
    assert check_docs.verificar_links() == []


def test_adr_inexistente_em_documentacao_normal_continua_falhando(
    arvore_temporaria: Path,
) -> None:
    escrever(arvore_temporaria, "docs/plano.md", "Cita a ADR-108, que não existe.\n")
    assert check_docs.verificar_adrs() == ["docs/plano.md: cita ADR-108, que não existe"]


def test_link_quebrado_em_documentacao_normal_continua_falhando(arvore_temporaria: Path) -> None:
    escrever(arvore_temporaria, "docs/plano.md", "[some](nao-existe.md)\n")
    assert check_docs.verificar_links() == ["docs/plano.md: link quebrado para nao-existe.md"]


@pytest.mark.parametrize(
    "caminho",
    [
        ".claude/agents/dev.md",
        ".claude/outra-pasta.md",
        ".codex/LIDER.md",
        ".codex/agents/worktrees.md",
        ".claude/agents/worktrees/dev.md",
        ".claude/worktrees.md",
        "docs/worktrees/nota.md",
        "worktrees/nota.md",
    ],
)
def test_md_fora_de_worktrees_locais_continua_verificado(
    arvore_temporaria: Path, caminho: str
) -> None:
    """A exclusão vale só para `.claude/worktrees/` e `.codex/worktrees/` na raiz, não por nome."""
    escrever(arvore_temporaria, caminho, "Cita a ADR-108, que não existe.\n")
    assert check_docs.verificar_adrs() == [f"{caminho}: cita ADR-108, que não existe"]


def test_lista_de_docs_exclui_worktrees_e_mantem_a_configuracao_real(
    arvore_temporaria: Path,
) -> None:
    for caminho in (
        "README.md",
        ".claude/agents/dev.md",
        ".codex/LIDER.md",
        ".claude/worktrees/agente-0001/README.md",
        ".codex/worktrees/agente-0001/README.md",
        ".git/COMMIT_EDITMSG.md",
        "node_modules/pacote/README.md",
    ):
        escrever(arvore_temporaria, caminho, "texto\n")
    assert relativos(check_docs._arquivos_md(), arvore_temporaria) == {
        "README.md",
        "docs/decisoes.md",
        ".claude/agents/dev.md",
        ".codex/LIDER.md",
    }


@pytest.mark.parametrize(
    ("arquivos", "excecao", "falha"),
    [
        (["core/kernel.py"], False, True),
        (["core/kernel.py", "docs/MAPA.md"], False, False),
        (["connectors/mercadopago/client.py", "connectors/mercadopago/README.md"], False, False),
        (["core/kernel.py"], True, False),
        (["tests/test_x.py"], False, False),
        (["docs/plano.md"], False, False),
        (["contracts/payment.py", "docs/MAPA.md"], False, True),
        (["contracts/payment.py", "contracts/CHANGELOG.md"], False, False),
    ],
)
def test_regra_de_pr(
    arquivos: list[str], excecao: bool, falha: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCS_EXCEPTION", "1" if excecao else "0")
    assert bool(check_docs.verificar_pr(arquivos)) is falha
