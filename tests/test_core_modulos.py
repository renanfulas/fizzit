"""Módulos e camadas do core (ADR-78).

A lista de módulos e a ordem das camadas vêm do contrato de camadas do `pyproject.toml`,
fonte única.
O `import-linter` aplica a ordem; estes testes cobrem o que ele não expressa: pastas não declaradas,
importação de outro módulo fora da `api`, domínio com dependência de infraestrutura e tabelas.
"""

from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]

# Bibliotecas de banco, web, HTTP e SDK de provedor que a regra de negócio pura não importa.
PROIBIDAS_NO_DOMINIO = {
    "aiohttp",
    "anthropic",
    "asyncpg",
    "fastapi",
    "httpx",
    "openai",
    "psycopg",
    "psycopg2",
    "pydantic_ai",
    "redis",
    "requests",
    "sqlalchemy",
    "starlette",
    "uvicorn",
}
PASTAS_IGNORADAS = {"__pycache__", "tests"}


def camadas_declaradas(raiz: Path = RAIZ) -> list[list[str]]:
    config = tomllib.loads((raiz / "pyproject.toml").read_text(encoding="utf-8"))
    for contrato in config["tool"]["importlinter"]["contracts"]:
        if contrato.get("type") == "layers" and contrato.get("containers") == ["core"]:
            return [
                [nome.strip() for nome in re.split(r"[|:]", camada)]
                for camada in contrato["layers"]
            ]
    raise AssertionError("contrato de camadas do core não encontrado no pyproject.toml")


def modulos_declarados(raiz: Path = RAIZ) -> set[str]:
    return {modulo for camada in camadas_declaradas(raiz) for modulo in camada}


def pastas_do_core(raiz: Path) -> set[str]:
    return {
        pasta.name
        for pasta in (raiz / "core").iterdir()
        if pasta.is_dir() and pasta.name not in PASTAS_IGNORADAS
    }


def importacoes(arquivo: Path, raiz: Path) -> list[tuple[int, str]]:
    """Devolve (linha, módulo absoluto) de cada importação, resolvendo as relativas."""
    # O pacote de `core/kernel/servicos/x.py` e de `core/kernel/servicos/__init__.py` é o mesmo.
    pacote = list(arquivo.relative_to(raiz).with_suffix("").parts)[:-1]
    arvore = ast.parse(arquivo.read_text(encoding="utf-8"), filename=str(arquivo))
    achados: list[tuple[int, str]] = []
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            achados.extend((no.lineno, alias.name) for alias in no.names)
        elif isinstance(no, ast.ImportFrom):
            if no.level:
                base = pacote[: len(pacote) - (no.level - 1)] if no.level > 1 else pacote
                origem = ".".join([*base, *(no.module.split(".") if no.module else [])])
            else:
                origem = no.module or ""
            # `from core import x` e `from core.x import y` podem trazer submódulos.
            if origem == "core" or (len(origem.split(".")) == 2 and origem.startswith("core.")):
                achados.extend((no.lineno, f"{origem}.{alias.name}") for alias in no.names)
            else:
                achados.append((no.lineno, origem))
    return achados


def arquivos_do_modulo(raiz: Path, modulo: str, sufixo: str = "*.py") -> list[Path]:
    return sorted((raiz / "core" / modulo).rglob(sufixo))


def importacoes_fora_da_api(raiz: Path) -> list[str]:
    modulos = modulos_declarados(raiz)
    achados = []
    for modulo in sorted(pastas_do_core(raiz) & modulos):
        for arquivo in arquivos_do_modulo(raiz, modulo):
            for linha, alvo in importacoes(arquivo, raiz):
                partes = alvo.split(".")
                if len(partes) < 2 or partes[0] != "core" or partes[1] == modulo:
                    continue
                if partes[1] in modulos and (len(partes) < 3 or partes[2] != "api"):
                    relativo = arquivo.relative_to(raiz).as_posix()
                    achados.append(f"{relativo}:{linha}: {alvo}")
    return achados


def dominio_impuro(raiz: Path) -> list[str]:
    achados = []
    for arquivo in sorted((raiz / "core").glob("*/dominio/**/*.py")):
        for linha, alvo in importacoes(arquivo, raiz):
            partes = alvo.split(".")
            proibida = partes[0] in PROIBIDAS_NO_DOMINIO
            camada_externa = (
                len(partes) >= 3 and partes[0] == "core" and partes[2] in {"infra", "servicos"}
            )
            if proibida or camada_externa:
                achados.append(f"{arquivo.relative_to(raiz).as_posix()}:{linha}: {alvo}")
    return achados


CREATE_TABLE = re.compile(
    r"create\s+(?:unlogged\s+)?table\s+(?:if\s+not\s+exists\s+)?(?:\"?core\"?\.)?\"?(\w+)",
    re.IGNORECASE,
)


def tabelas_sem_prefixo(raiz: Path) -> list[str]:
    modulos = modulos_declarados(raiz)
    achados = []
    for arquivo in sorted((raiz / "migrations" / "core").glob("*.sql")):
        for tabela in CREATE_TABLE.findall(arquivo.read_text(encoding="utf-8")):
            if tabela.split("_", 1)[0].lower() not in modulos or "_" not in tabela:
                achados.append(f"{arquivo.relative_to(raiz).as_posix()}: {tabela}")
    return achados


REFERENCIA_A_TABELA = re.compile(r"\bcore\.([a-z]+)_\w+")


def tabelas_de_outro_modulo(raiz: Path) -> list[str]:
    modulos = modulos_declarados(raiz)
    achados = []
    for modulo in sorted(pastas_do_core(raiz) & modulos):
        for sufixo in ("*.py", "*.sql"):
            for arquivo in arquivos_do_modulo(raiz, modulo, sufixo):
                texto = arquivo.read_text(encoding="utf-8")
                for numero, linha in enumerate(texto.splitlines(), start=1):
                    for dono in REFERENCIA_A_TABELA.findall(linha):
                        if dono in modulos and dono != modulo:
                            relativo = arquivo.relative_to(raiz).as_posix()
                            achados.append(f"{relativo}:{numero}: tabela de `{dono}`")
    return achados


# --- Repositório real -------------------------------------------------------------------------


def test_pastas_do_core_sao_exatamente_os_modulos_declarados() -> None:
    pastas = pastas_do_core(RAIZ)
    declarados = modulos_declarados()
    assert pastas == declarados, (
        f"Pastas sem declaração na ADR-78: {sorted(pastas - declarados)}; "
        f"módulos declarados sem pasta: {sorted(declarados - pastas)}"
    )


def test_todo_modulo_tem_api_publica() -> None:
    sem_api = sorted(
        m for m in modulos_declarados() if not (RAIZ / "core" / m / "api.py").is_file()
    )
    assert not sem_api, f"Módulos sem api.py: {sem_api}"


def test_modulo_so_importa_a_api_de_outro_modulo() -> None:
    achados = importacoes_fora_da_api(RAIZ)
    assert not achados, "Importação de outro módulo fora da api:\n" + "\n".join(achados)


def test_dominio_nao_depende_de_infraestrutura() -> None:
    achados = dominio_impuro(RAIZ)
    assert not achados, "Domínio com dependência de infraestrutura:\n" + "\n".join(achados)


def test_tabelas_do_core_tem_prefixo_do_modulo_dono() -> None:
    achados = tabelas_sem_prefixo(RAIZ)
    assert not achados, "Tabelas sem prefixo de módulo:\n" + "\n".join(achados)


def test_modulo_nao_cita_tabela_de_outro_modulo() -> None:
    achados = tabelas_de_outro_modulo(RAIZ)
    assert not achados, "Módulo citando tabela de outro:\n" + "\n".join(achados)


def test_core_agents_lista_os_modulos_declarados() -> None:
    texto = (RAIZ / "core" / "AGENTS.md").read_text(encoding="utf-8")
    ausentes = sorted(m for m in modulos_declarados() if f"`{m}`" not in texto)
    assert not ausentes, f"core/AGENTS.md não descreve os módulos: {ausentes}"


# --- As verificações reprovam violações de verdade ---------------------------------------------


@pytest.fixture
def core_temporario(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text(
        (RAIZ / "pyproject.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    for modulo in modulos_declarados():
        escrever(tmp_path, f"core/{modulo}/__init__.py", "")
        escrever(tmp_path, f"core/{modulo}/api.py", "")
    escrever(tmp_path, "core/__init__.py", "")
    return tmp_path


def escrever(raiz: Path, caminho: str, conteudo: str) -> None:
    arquivo = raiz / caminho
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(conteudo, encoding="utf-8")


@pytest.mark.parametrize(
    ("arquivo", "codigo", "violacoes"),
    [
        ("core/kernel/servicos/confirmar.py", "from core.recursos.api import reservar\n", 0),
        ("core/kernel/servicos/confirmar.py", "from core.recursos import api\n", 0),
        ("core/kernel/servicos/confirmar.py", "from core.recursos.infra import sql\n", 1),
        ("core/kernel/servicos/confirmar.py", "import core.recursos.dominio.reserva\n", 1),
        ("core/kernel/servicos/confirmar.py", "from core.recursos import dominio\n", 1),
        ("core/kernel/servicos/confirmar.py", "from ...recursos.infra import sql\n", 1),
        ("core/kernel/servicos/confirmar.py", "from ..dominio import rascunho\n", 0),
        ("core/kernel/servicos/confirmar.py", "from core.kernel.infra import sql\n", 0),
        ("core/kernel/servicos/confirmar.py", "from core import recursos\n", 1),
        # O saneador de texto livre mora em `base` e pode ser importado pela api (ADR-106).
        ("core/kernel/servicos/log.py", "from core.base.api import sanear_texto\n", 0),
        ("core/efeitos/infra/log.py", "from core.base.api import sanear_texto\n", 0),
        ("core/observabilidade/api.py", "from core.base.api import sanear_texto\n", 0),
        ("core/conversas/servicos/log.py", "from core.base.api import sanear_texto\n", 0),
        (
            "core/kernel/servicos/log.py",
            "from core.base.dominio.saneamento import sanear_texto\n",
            1,
        ),
    ],
)
def test_importacao_fora_da_api_e_detectada(
    core_temporario: Path, arquivo: str, codigo: str, violacoes: int
) -> None:
    escrever(core_temporario, arquivo, codigo)
    assert len(importacoes_fora_da_api(core_temporario)) == violacoes


@pytest.mark.parametrize(
    ("codigo", "violacoes"),
    [
        ("from dataclasses import dataclass\nfrom pydantic import BaseModel\n", 0),
        ("import sqlalchemy\n", 1),
        ("from fastapi import APIRouter\n", 1),
        ("def chamar():\n    import httpx\n", 1),
        ("from core.kernel.infra import sql\n", 1),
        ("from ..servicos import confirmar\n", 1),
    ],
)
def test_dominio_impuro_e_detectado(core_temporario: Path, codigo: str, violacoes: int) -> None:
    escrever(core_temporario, "core/kernel/dominio/rascunho.py", codigo)
    assert len(dominio_impuro(core_temporario)) == violacoes


@pytest.mark.parametrize(
    ("sql", "violacoes"),
    [
        ("create table core.kernel_rascunho (tenant_id uuid not null);", 0),
        ("CREATE TABLE IF NOT EXISTS core.efeitos_outbox (id uuid);", 0),
        ("create table core.rascunho (id uuid);", 1),
        ("create table core.desconhecido_itens (id uuid);", 1),
    ],
)
def test_tabela_sem_prefixo_e_detectada(core_temporario: Path, sql: str, violacoes: int) -> None:
    escrever(core_temporario, "migrations/core/202701010000_claude_teste.sql", sql)
    assert len(tabelas_sem_prefixo(core_temporario)) == violacoes


@pytest.mark.parametrize(
    ("codigo", "violacoes"),
    [
        ('CONSULTA = "select * from core.kernel_rascunho"\n', 0),
        ('CONSULTA = "select * from core.pagamentos_cobranca"\n', 1),
    ],
)
def test_tabela_de_outro_modulo_e_detectada(
    core_temporario: Path, codigo: str, violacoes: int
) -> None:
    escrever(core_temporario, "core/kernel/infra/sql.py", codigo)
    assert len(tabelas_de_outro_modulo(core_temporario)) == violacoes


def test_pasta_nao_declarada_e_detectada(core_temporario: Path) -> None:
    escrever(core_temporario, "core/utilidades/__init__.py", "")
    assert pastas_do_core(core_temporario) - modulos_declarados(core_temporario) == {"utilidades"}


# --- Transação só no ponto de entrada (ADR-82) -------------------------------------------------

CONTROLE_DE_TRANSACAO = re.compile(r"\.(commit|rollback)\s*\(|\bbegin\s*\(")


def fontes_fora_da_base(raiz: Path) -> list[Path]:
    """Arquivos do core sujeitos à regra de transação: tudo, menos `core/base/` e os testes."""
    return [
        arquivo
        for arquivo in sorted((raiz / "core").rglob("*.py"))
        if arquivo.relative_to(raiz).parts[1:2] != ("base",)
        and "tests" not in arquivo.relative_to(raiz).parts
    ]


def controle_de_transacao_fora_da_base(raiz: Path) -> list[str]:
    achados = []
    for arquivo in fontes_fora_da_base(raiz):
        for numero, linha in enumerate(arquivo.read_text(encoding="utf-8").splitlines(), start=1):
            if CONTROLE_DE_TRANSACAO.search(linha.split("#", 1)[0]):
                achados.append(f"{arquivo.relative_to(raiz).as_posix()}:{numero}")
    return achados


def nome_citado(no: ast.Attribute | ast.Name | ast.alias | ast.Call) -> str | None:
    """Nome que o nó cita: atributo, nome solto, nome importado ou texto de `getattr`."""
    if isinstance(no, ast.Attribute):
        return no.attr
    if isinstance(no, ast.Name):
        return no.id
    if isinstance(no, ast.alias):
        return no.name.rsplit(".", 1)[-1]
    if isinstance(no.func, ast.Name) and no.func.id == "getattr" and len(no.args) > 1:
        texto = no.args[1]
        return str(texto.value) if isinstance(texto, ast.Constant) else None
    return None


def linhas_com_begin_nested(arvore: ast.AST) -> set[int]:
    """Linhas que citam `begin_nested` como atributo, nome, import ou texto de `getattr`."""
    return {
        no.lineno
        for no in ast.walk(arvore)
        if isinstance(no, ast.Attribute | ast.Name | ast.alias | ast.Call)
        and nome_citado(no) == "begin_nested"
    }


def begin_nested_fora_da_base(raiz: Path) -> list[str]:
    """SAVEPOINT direto (`begin_nested` do SQLAlchemy) fora de `core/base/` (ADR-99).

    Usa a árvore sintática, e não busca de texto, para não acusar comentário, docstring nem texto.
    """
    achados: list[str] = []
    for arquivo in fontes_fora_da_base(raiz):
        arvore = ast.parse(arquivo.read_text(encoding="utf-8"), filename=str(arquivo))
        relativo = arquivo.relative_to(raiz).as_posix()
        achados.extend(f"{relativo}:{linha}" for linha in sorted(linhas_com_begin_nested(arvore)))
    return achados


def test_core_so_controla_transacao_em_base() -> None:
    achados = controle_de_transacao_fora_da_base(RAIZ)
    assert not achados, "Commit, rollback ou begin fora de core/base:\n" + "\n".join(achados)


@pytest.mark.parametrize(
    ("arquivo", "codigo", "violacoes"),
    [
        ("core/kernel/servicos/confirmar.py", "def f(tx):\n    tx.execute('select 1')\n", 0),
        ("core/kernel/servicos/confirmar.py", "def f(tx):\n    tx.commit()\n", 1),
        ("core/recursos/infra/sql.py", "def f(sessao):\n    sessao.rollback()\n", 1),
        ("core/efeitos/infra/sql.py", "async def f(s):\n    async with s.begin():\n  ...\n", 1),
        ("core/base/sessao.py", "def f(tx):\n    tx.commit()\n", 0),
        ("core/kernel/servicos/confirmar.py", "def f(tx):\n    pass  # nunca tx.commit()\n", 0),
    ],
)
def test_controle_de_transacao_fora_da_base_e_detectado(
    core_temporario: Path, arquivo: str, codigo: str, violacoes: int
) -> None:
    escrever(core_temporario, arquivo, codigo)
    assert len(controle_de_transacao_fora_da_base(core_temporario)) == violacoes


# --- SAVEPOINT só por `ponto_de_salvamento` (ADR-99) -------------------------------------------


def test_core_so_abre_savepoint_pela_base() -> None:
    achados = begin_nested_fora_da_base(RAIZ)
    assert not achados, (
        "begin_nested fora de core/base: abra o SAVEPOINT por "
        "core.base.api.ponto_de_salvamento (ADR-99):\n" + "\n".join(achados)
    )


@pytest.mark.parametrize(
    ("arquivo", "codigo", "violacoes"),
    [
        # Usos que a ADR-99 proíbe fora de core/base: a chamada, a referência, o import e o getattr.
        (
            "core/kernel/servicos/confirmar.py",
            "def f(tx):\n    with tx.begin_nested():\n        pass\n",
            1,
        ),
        (
            "core/efeitos/infra/despacho.py",
            "async def f(s):\n    async with s.begin_nested():\n        pass\n",
            1,
        ),
        ("core/recursos/infra/sql.py", "def f(tx):\n    abrir = tx.begin_nested\n    abrir()\n", 1),
        ("core/recursos/infra/sql.py", "from sqlalchemy import begin_nested\n", 1),
        ("core/recursos/infra/sql.py", "def f(tx):\n    getattr(tx, 'begin_nested')()\n", 1),
        (
            "core/kernel/servicos/confirmar.py",
            "def f(tx):\n    tx.begin_nested()\n    tx.begin_nested()\n",
            2,
        ),
        # A porta da base é o caminho permitido.
        (
            "core/efeitos/infra/despacho.py",
            "from core.base.api import ponto_de_salvamento\n\n\n"
            "def f(tx):\n    with ponto_de_salvamento(tx):\n        pass\n",
            0,
        ),
        # Dentro de core/base o SAVEPOINT é direto.
        ("core/base/infra/sessao.py", "def f(tx):\n    with tx.begin_nested():\n        pass\n", 0),
        ("core/base/sessao.py", "def f(tx):\n    tx.begin_nested()\n", 0),
        # Comentário, docstring e texto não são chamada.
        (
            "core/kernel/servicos/confirmar.py",
            "def f(tx):\n    pass  # nunca tx.begin_nested()\n",
            0,
        ),
        (
            "core/kernel/servicos/confirmar.py",
            'def f(tx):\n    """Evita tx.begin_nested()."""\n',
            0,
        ),
        (
            "core/kernel/servicos/confirmar.py",
            "AVISO = 'use ponto_de_salvamento, não begin_nested'\n",
            0,
        ),
        # Teste do módulo fica fora da varredura, como no controle de commit e rollback.
        ("core/kernel/tests/test_confirmar.py", "def test(tx):\n    tx.begin_nested()\n", 0),
    ],
)
def test_begin_nested_fora_da_base_e_detectado(
    core_temporario: Path, arquivo: str, codigo: str, violacoes: int
) -> None:
    escrever(core_temporario, arquivo, codigo)
    assert len(begin_nested_fora_da_base(core_temporario)) == violacoes
