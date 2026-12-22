"""Texto livre não chega a log, trace nem erro (ADR-112).

Reconhecer todo dado pessoal num texto não tem fim; não deixar o texto sair é verificável. Por isso
a trava não procura palavra nem formato: ela lê a árvore do código de produção e proíbe os caminhos
de saída. Quem precisa registrar algo usa `core.observabilidade.api.iniciar_span`, com atributo por
lista de permissão e o id no lugar do texto. O `cli` fala com quem opera e pode usar `print`.

O que reprova, com o motivo em cada achado:

- módulo que escreve log, aviso ou traceback, e o OpenTelemetry fora do ponto de montagem;
- `print`, `breakpoint` e os canais de saída do processo, inclusive com outro nome ou por `getattr`;
- o conteúdo de uma exceção, capturada ou recebida como parâmetro: a mensagem do provedor, do banco
  ou do Pydantic traz o que o cliente escreveu. Sai o tipo e o atributo de `ATRIBUTOS_LIBERADOS`;
  atributo novo entra lá, à vista da revisão;
- motor do SQLAlchemy fora de `core/base/infra/sessao.py` e `echo`: sem `hide_parameters`, o erro do
  banco mostra os valores.

O que ela não vê: a mensagem que o próprio código monta ao levantar um erro
(`raise X(f"... {valor}")`), porque a árvore não diz se `valor` é nome de campo ou texto de cliente,
e a exceção que ninguém captura, que o Python imprime ao encerrar o processo. A primeira é da
revisão; a segunda, de quem monta o processo (C0.9). Ela protege contra esquecimento, não contra
quem quer burlar: escrita direta no descritor 2 e exceção escondida numa lista passam.
"""

from __future__ import annotations

import ast
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]

PASTAS = ("contracts", "core", "bootstrap", "controle", "connectors", "packs", "learning")
LIBERADAS = {"cli"}
# O módulo que registra, e os dois kits que só os testes importam (contrato no pyproject.toml).
FORA_DA_TRAVA = ("core/observabilidade/", "contracts/fakes/", "connectors/_testing/")

MODULOS_DE_SAIDA = frozenset(
    {
        "cgitb",
        "faulthandler",
        "logging",
        "loguru",
        "pdb",
        "rich",
        "sentry_sdk",
        "structlog",
        "syslog",
        "traceback",
        "warnings",
    }
)
MONTAGEM_DO_TRACE = "bootstrap/observabilidade.py"
SAIDAS_DO_PROCESSO = frozenset(
    {
        "breakpoint",
        "builtins.breakpoint",
        "builtins.print",
        "os.write",
        "print",
        "sys.__excepthook__",
        "sys.__stderr__",
        "sys.__stdout__",
        "sys.displayhook",
        "sys.exc_info",
        "sys.excepthook",
        "sys.exception",
        "sys.last_exc",
        "sys.last_value",
        "sys.stderr",
        "sys.stdout",
        "sys.unraisablehook",
    }
)
CRIAM_MOTOR = frozenset(
    {"create_async_engine", "create_engine", "create_mock_engine", "engine_from_config"}
)
DONO_DO_MOTOR = "core/base/infra/sessao.py"
VIRAM_TEXTO = frozenset({"ascii", "format", "repr", "str"})
# O que se pode ler de uma exceção: código de vocabulário fechado, número ou booleano. Nunca `args`,
# `msg`, `orig`, `doc`, `params` nem `errors()` com a entrada.
ATRIBUTOS_LIBERADOS = frozenset(
    {"campo", "close", "code", "codigo", "definitiva", "definitivo", "status"}
)

Achado = tuple[int, str]


def apelidos(arvore: ast.AST) -> dict[str, str]:
    """Nome usado no arquivo -> nome completo importado (`import sys as s` dá `s` -> `sys`)."""
    nomes: dict[str, str] = {}
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            for alias in no.names:
                nomes[alias.asname or alias.name.split(".")[0]] = (
                    alias.name if alias.asname else alias.name.split(".")[0]
                )
        elif isinstance(no, ast.ImportFrom) and no.module and not no.level:
            for alias in no.names:
                nomes[alias.asname or alias.name] = f"{no.module}.{alias.name}"
    return nomes


def nome_completo(no: ast.AST, nomes: dict[str, str]) -> str | None:
    """`s.stderr`, `getattr(s, "stderr")` e `stderr` importado dão todos `sys.stderr`."""
    if isinstance(no, ast.Name):
        return nomes.get(no.id, no.id)
    if isinstance(no, ast.Attribute):
        dono, atributo = nome_completo(no.value, nomes), no.attr
    elif (
        isinstance(no, ast.Call)
        and isinstance(no.func, ast.Name)
        and no.func.id == "getattr"
        and len(no.args) > 1
        and isinstance(no.args[1], ast.Constant)
    ):
        dono, atributo = nome_completo(no.args[0], nomes), str(no.args[1].value)
    else:
        return None
    return f"{dono}.{atributo}" if dono else None


def modulos_importados(no: ast.AST, nomes: dict[str, str]) -> list[str]:
    if isinstance(no, ast.Import):
        return [alias.name for alias in no.names]
    if isinstance(no, ast.ImportFrom) and no.module and not no.level:
        return [no.module]
    if (
        isinstance(no, ast.Call)
        and no.args
        and isinstance(no.args[0], ast.Constant)
        and nome_completo(no.func, nomes) in {"__import__", "importlib.import_module"}
    ):
        return [str(no.args[0].value)]
    return []


def nomes_citados(no: ast.AST, nomes: dict[str, str]) -> list[tuple[int, str]]:
    if isinstance(no, ast.ImportFrom) and no.module and not no.level:
        return [(no.lineno, f"{no.module}.{alias.name}") for alias in no.names]
    if isinstance(no, ast.Name | ast.Attribute | ast.Call):
        nome = nome_completo(no, nomes)
        return [(no.lineno, nome)] if nome else []
    return []


def saidas_proibidas(arvore: ast.AST, relativo: str) -> Iterator[Achado]:
    nomes = apelidos(arvore)
    for no in ast.walk(arvore):
        for modulo in modulos_importados(no, nomes):
            pacote = modulo.split(".")[0]
            if pacote in MODULOS_DE_SAIDA:
                yield no.lineno, f"importa {pacote}"  # type: ignore[attr-defined]
            if pacote == "opentelemetry" and relativo != MONTAGEM_DO_TRACE:
                yield no.lineno, "usa o OpenTelemetry direto"  # type: ignore[attr-defined]
        for linha, nome in nomes_citados(no, nomes):
            if nome in SAIDAS_DO_PROCESSO:
                yield linha, f"usa {nome}"
            partes = nome.split(".")
            cria_motor = partes[0] == "sqlalchemy" and partes[-1] in CRIAM_MOTOR
            if cria_motor and relativo != DONO_DO_MOTOR:
                yield linha, f"cria o motor do banco fora de {DONO_DO_MOTOR}"
        if isinstance(no, ast.Call):
            for argumento in no.keywords:
                desligado = isinstance(argumento.value, ast.Constant) and not argumento.value.value
                if argumento.arg in {"echo", "echo_pool"} and not desligado:
                    yield no.lineno, f"liga {argumento.arg} do banco"
        if isinstance(no, ast.Attribute) and no.attr == "echo" and isinstance(no.ctx, ast.Store):
            yield no.lineno, "liga echo do banco"


def vira_texto(funcao: ast.expr) -> bool:
    if isinstance(funcao, ast.Attribute):
        return funcao.attr == "format"
    return isinstance(funcao, ast.Name) and funcao.id in VIRAM_TEXTO


def tipo_de_excecao(anotacao: ast.expr | None) -> bool:
    """`Exception`, `BaseException` ou nome que termina em `Error`, sozinho ou numa união."""
    return anotacao is not None and any(
        nome.endswith(("Exception", "Error"))
        for no in ast.walk(anotacao)
        for nome in [getattr(no, "id", None) or getattr(no, "attr", None) or ""]
    )


def excecoes_no_escopo(arvore: ast.AST) -> Iterator[tuple[str, list[ast.stmt]]]:
    """Cada exceção que o código tem na mão: o nome dela e os comandos em que vale."""
    for no in ast.walk(arvore):
        if isinstance(no, ast.ExceptHandler) and no.name:
            yield no.name, no.body
        elif isinstance(no, ast.FunctionDef | ast.AsyncFunctionDef):
            for parametro in (*no.args.posonlyargs, *no.args.args, *no.args.kwonlyargs):
                if tipo_de_excecao(parametro.annotation):
                    yield parametro.arg, no.body


def erros_sem_a_entrada(no: ast.AST) -> bool:
    """`erro.errors(include_input=False)`, a forma do Pydantic que não devolve o valor recebido."""
    return isinstance(no, ast.Call) and any(
        argumento.arg == "include_input"
        and isinstance(argumento.value, ast.Constant)
        and argumento.value.value is False
        for argumento in no.keywords
    )


def usos_da_excecao(erro: str, corpo: list[ast.stmt]) -> Iterator[Achado]:
    def e_o_erro(no: ast.AST) -> bool:
        return isinstance(no, ast.Name) and no.id == erro

    nos = [filho for comando in corpo for filho in ast.walk(comando)]
    liberados = {id(no.func) for no in nos if isinstance(no, ast.Call) and erros_sem_a_entrada(no)}
    for no in nos:
        if isinstance(no, ast.FormattedValue) and e_o_erro(no.value):
            yield no.lineno, "põe a exceção numa f-string"
        elif isinstance(no, ast.Attribute) and e_o_erro(no.value):
            sem_a_entrada = no.attr == "errors" and id(no) in liberados
            if no.attr not in ATRIBUTOS_LIBERADOS and not sem_a_entrada:
                yield no.lineno, f"lê {no.attr} da exceção"
        elif isinstance(no, ast.BinOp) and isinstance(no.op, ast.Mod):
            valores = no.right.elts if isinstance(no.right, ast.Tuple) else [no.right]
            if any(e_o_erro(valor) for valor in valores):
                yield no.lineno, "formata a exceção com %"
        elif isinstance(no, ast.Raise) and isinstance(no.exc, ast.Call):
            if any(e_o_erro(valor) for valor in no.exc.args):
                yield no.lineno, "passa a exceção como mensagem de outra"
        elif isinstance(no, ast.Assign | ast.AnnAssign | ast.NamedExpr):
            if no.value is not None and e_o_erro(no.value):
                yield no.lineno, "copia a exceção para outra variável"
        elif isinstance(no, ast.Call):
            valores = [*no.args, *(argumento.value for argumento in no.keywords)]
            if not any(e_o_erro(valor) for valor in valores):
                continue
            if vira_texto(no.func):
                yield no.lineno, "transforma a exceção em texto"
            if isinstance(no.func, ast.Name) and no.func.id == "getattr" and len(no.args) > 1:
                atributo = str(getattr(no.args[1], "value", "atributo dinâmico"))
                if atributo not in ATRIBUTOS_LIBERADOS:
                    yield no.lineno, f"lê {atributo} da exceção"


def excecao_como_texto(arvore: ast.AST) -> Iterator[Achado]:
    """O conteúdo de uma exceção virando texto. O tipo e os atributos liberados podem sair."""
    for erro, corpo in excecoes_no_escopo(arvore):
        yield from usos_da_excecao(erro, corpo)


def fontes(raiz: Path) -> list[Path]:
    return [
        arquivo
        for pasta in PASTAS
        for arquivo in sorted((raiz / pasta).rglob("*.py"))
        if "tests" not in arquivo.relative_to(raiz).parts
        and arquivo.name != "conftest.py"
        and not arquivo.relative_to(raiz).as_posix().startswith(FORA_DA_TRAVA)
    ]


def texto_que_pode_sair(raiz: Path) -> list[str]:
    achados: set[tuple[str, int, str]] = set()
    for arquivo in fontes(raiz):
        relativo = arquivo.relative_to(raiz).as_posix()
        arvore = ast.parse(arquivo.read_text(encoding="utf-8"), filename=relativo)
        for linha, motivo in (*saidas_proibidas(arvore, relativo), *excecao_como_texto(arvore)):
            achados.add((relativo, linha, motivo))
    return [f"{relativo}:{linha}: {motivo}" for relativo, linha, motivo in sorted(achados)]


def test_texto_livre_nao_sai_por_log_trace_nem_erro() -> None:
    achados = texto_que_pode_sair(RAIZ)
    assert not achados, (
        "Caminho por onde texto livre pode sair (ADR-112). Registre o id por "
        "core.observabilidade.api.iniciar_span:\n" + "\n".join(achados)
    )


def test_toda_pasta_de_producao_esta_na_trava() -> None:
    """Pacote novo no import-linter entra na trava ou é liberado aqui, à vista da revisão."""
    config = tomllib.loads((RAIZ / "pyproject.toml").read_text(encoding="utf-8"))
    raizes = set(config["tool"]["importlinter"]["root_packages"])
    assert raizes == set(PASTAS) | LIBERADAS


CAPTURA = "def f():\n    try:\n        g()\n    except ValueError as erro:\n        {}\n"

REPROVA = {
    "print": "def f(texto):\n    print(texto)\n",
    "print com outro nome": "mostrar = print\n",
    "print de builtins": "from builtins import print as mostrar\n\nmostrar('x')\n",
    "breakpoint": "def f(texto):\n    breakpoint()\n",
    "logging": "import logging\n",
    "getLogger": "from logging import getLogger\n",
    "submódulo de logging": "import logging.handlers\n",
    "logging dentro da função": "def f(texto):\n    import logging\n\n    logging.info(texto)\n",
    "logging dinâmico": "import importlib\n\nlog = importlib.import_module('logging')\n",
    "logging por __import__": "log = __import__('logging')\n",
    "biblioteca de log": "from structlog import get_logger\n",
    "traceback": "import traceback\n",
    "warnings": "import warnings\n",
    "stderr": "import sys\n\nsys.stderr.write('x')\n",
    "stderr com outro nome": "import sys as s\n\ns.stderr.write('x')\n",
    "stdout importado": "from sys import stdout\n\nstdout.write('x')\n",
    "stderr por getattr": "import sys\n\ngetattr(sys, 'stderr').write('x')\n",
    "exc_info": "import sys\n\nerro = sys.exc_info()\n",
    "escrita no descritor": "import os\n\nos.write(2, b'x')\n",
    "OpenTelemetry direto": "from opentelemetry import trace\n",
    "motor sem hide_parameters": "from sqlalchemy import create_engine\n\nm = create_engine('')\n",
    "motor pelo módulo": "import sqlalchemy as sa\n\ne = sa.create_engine('x')\n",
    "motor assíncrono": "from sqlalchemy.ext.asyncio import create_async_engine as criar\n",
    "echo na criação": "from core.base.api import criar_engine\n\ncriar_engine('', echo=True)\n",
    "echo depois": "def f(motor):\n    motor.echo = True\n",
    "str da exceção": CAPTURA.format("return str(erro)"),
    "repr da exceção": CAPTURA.format("return repr(erro)"),
    "f-string com a exceção": CAPTURA.format("return f'falhou: {erro}'"),
    "f-string com repr": CAPTURA.format("return f'falhou: {erro!r}'"),
    "format da exceção": CAPTURA.format("return 'falhou: {}'.format(erro)"),
    "porcento com a exceção": CAPTURA.format("return 'falhou: %s' % erro"),
    "porcento com tupla": CAPTURA.format("return '%s: %s' % ('x', erro)"),
    "args da exceção": CAPTURA.format("return erro.args[0]"),
    "documento do JSON": CAPTURA.format("return erro.doc"),
    "mensagem do JSON": CAPTURA.format("return erro.msg"),
    "erro do driver": CAPTURA.format("return str(erro.orig)"),
    "erros do Pydantic com a entrada": CAPTURA.format("return erro.errors()"),
    "atributo por getattr": CAPTURA.format("return getattr(erro, 'args')"),
    "cópia da exceção": CAPTURA.format("copia = erro; return str(copia)"),
    "exceção recebida": "def f(erro: Exception) -> str:\n    return str(erro)\n",
    "exceção recebida, opcional": (
        "from pydantic import ValidationError\n\n\n"
        "def f(*, e: ValidationError | None) -> str:\n    return f'{e}'\n"
    ),
    "nota na exceção": CAPTURA.format("erro.add_note('x')"),
    "exceção como mensagem de outra": CAPTURA.format("raise RuntimeError(erro) from None"),
    "exceção dentro de laço": CAPTURA.format("return [str(erro) for _ in range(1)]"),
}

ACEITA = {
    "nome de atributo print": "def f(papel):\n    papel.print()\n",
    "texto e comentário": '"""Não use print nem logging."""\nAVISO = "print"  # logging\n',
    "tipo da exceção": CAPTURA.format("return type(erro).__name__"),
    "código da exceção": CAPTURA.format("return erro.codigo"),
    "código por getattr": CAPTURA.format("return getattr(erro, 'codigo', None)"),
    "erros do Pydantic sem a entrada": CAPTURA.format("return erro.errors(include_input=False)"),
    "tipo da exceção recebida": "def f(erro: Exception) -> str:\n    return type(erro).__name__\n",
    "encadeia sem mensagem": CAPTURA.format("raise RuntimeError('falhou') from erro"),
    "passa a exceção adiante": CAPTURA.format("return classificar(erro)"),
    "str de outra coisa": CAPTURA.format("return str(erro.status)"),
    "echo desligado": "from core.base.api import criar_engine\n\ncriar_engine('', echo=False)\n",
    "span seguro": (
        "from core.observabilidade.api import iniciar_span\n\n\n"
        "def f(id_turno):\n    with iniciar_span('turno', {'id': id_turno}):\n        pass\n"
    ),
}


def escrever(raiz: Path, caminho: str, codigo: str) -> None:
    arquivo = raiz / caminho
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(codigo, encoding="utf-8")


@pytest.mark.parametrize("nome", REPROVA)
def test_trava_reprova(tmp_path: Path, nome: str) -> None:
    escrever(tmp_path, "core/kernel/servicos/turno.py", REPROVA[nome])
    achados = texto_que_pode_sair(tmp_path)
    assert achados
    assert all(achado.startswith("core/kernel/servicos/turno.py:") for achado in achados)


@pytest.mark.parametrize("nome", ACEITA)
def test_trava_aceita(tmp_path: Path, nome: str) -> None:
    escrever(tmp_path, "core/kernel/servicos/turno.py", ACEITA[nome])
    assert texto_que_pode_sair(tmp_path) == []


@pytest.mark.parametrize(
    ("caminho", "reprova"),
    [
        ("core/kernel/servicos/turno.py", True),
        ("core/base/infra/sessao.py", True),
        ("bootstrap/montagem.py", True),
        ("controle/diretorio.py", True),
        ("connectors/chatwoot/client.py", True),
        ("contracts/canal.py", True),
        ("packs/exemplo/regras.py", True),
        ("learning/eventos.py", True),
        ("core/observabilidade/api.py", False),
        ("contracts/fakes/canal.py", False),
        ("connectors/_testing/contract.py", False),
        ("core/kernel/tests/test_turno.py", False),
        ("core/conftest.py", False),
        ("cli/main.py", False),
    ],
)
def test_onde_a_trava_vale(tmp_path: Path, caminho: str, reprova: bool) -> None:
    escrever(tmp_path, caminho, REPROVA["logging dentro da função"])
    assert bool(texto_que_pode_sair(tmp_path)) is reprova


@pytest.mark.parametrize(
    ("caminho", "codigo", "reprova"),
    [
        (MONTAGEM_DO_TRACE, REPROVA["OpenTelemetry direto"], False),
        ("bootstrap/outro.py", REPROVA["OpenTelemetry direto"], True),
        (MONTAGEM_DO_TRACE, REPROVA["print"], True),
        (DONO_DO_MOTOR, REPROVA["motor sem hide_parameters"], False),
        ("core/base/infra/migracoes.py", REPROVA["motor sem hide_parameters"], True),
        (DONO_DO_MOTOR, REPROVA["echo na criação"], True),
    ],
)
def test_excecao_vale_so_para_o_dono(
    tmp_path: Path, caminho: str, codigo: str, reprova: bool
) -> None:
    escrever(tmp_path, caminho, codigo)
    assert bool(texto_que_pode_sair(tmp_path)) is reprova
