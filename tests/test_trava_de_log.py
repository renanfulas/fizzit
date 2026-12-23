"""Texto livre não chega a log, trace nem erro (ADR-112).

Reconhecer todo dado pessoal num texto não tem fim; não deixar o texto sair é verificável. Por isso
a trava não procura palavra nem formato: ela lê a árvore do código de produção e proíbe os caminhos
de saída. Quem precisa registrar algo usa `core.observabilidade.api.iniciar_span`, com atributo por
lista de permissão e o id no lugar do texto; o conector usa a API do OpenTelemetry (ADR-85). O
`cli` fala com quem opera e pode usar `print`.

O que reprova, com o motivo em cada achado:

- módulo que escreve log, aviso ou traceback, e chamada com nome de método de log
  (`x.warning(...)`): o logger pode vir pronto de uma biblioteca ou por parâmetro;
- o SDK do OpenTelemetry fora do ponto de montagem, e a API dele fora de quem a ADR-85 autoriza;
- `print`, `breakpoint` e os canais de saída do processo, inclusive com outro nome ou por `getattr`;
- o conteúdo de uma exceção capturada, recebida como parâmetro ou reconhecida por `isinstance`: a
  mensagem do provedor, do banco ou do Pydantic traz o que o cliente escreveu. Sai o tipo e o
  atributo de `ATRIBUTOS_LIBERADOS`; atributo novo entra lá, à vista da revisão;
- motor do SQLAlchemy fora de `core/base/infra/sessao.py` e `echo`: sem `hide_parameters`, o erro do
  banco mostra os valores.

O que ela não vê, e quem cuida:

- a mensagem que o próprio código monta (`raise X(f"... {valor}")`, `assert x, texto`), porque a
  árvore não diz se `valor` é nome de campo ou texto de cliente: revisão;
- texto gravado em arquivo, e a exceção reconhecida pela negação (`if not isinstance(r, Exception):
  continue` e o que vem depois): revisão;
- a exceção que ninguém captura e o log das bibliotecas. O Python, o asyncio e o servidor web
  escrevem a mensagem no stderr com o processo vivo: thread que levanta, tarefa esquecida e rota que
  levanta. É de quem monta o processo (C0.9), que libera aqui só o arquivo onde instalar isso.

Ela protege contra esquecimento, não contra quem quer burlar.
"""

from __future__ import annotations

import ast
import builtins
import re
import tomllib
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]

PASTAS = ("contracts", "core", "bootstrap", "controle", "connectors", "packs", "learning")
LIBERADAS = {"cli"}
# Os dois kits que só os testes importam (contratos `protected` no pyproject.toml).
FORA_DA_TRAVA = ("contracts/fakes/", "connectors/_testing/")

MODULOS_DE_SAIDA = frozenset(
    {
        "cgitb",
        "faulthandler",
        "logging",
        "loguru",
        "pdb",
        "pprint",
        "rich",
        "sentry_sdk",
        "structlog",
        "syslog",
        "traceback",
        "warnings",
    }
)
# Loggers prontos de biblioteca; os demais caem na chamada do método.
LOGGERS_DE_BIBLIOTECA = frozenset({"aiohttp.log", "asyncio.log"})
METODOS_DE_LOG = frozenset({"critical", "debug", "error", "exception", "info", "warning"})
MONTAGEM_DO_TRACE = "bootstrap/observabilidade.py"
# O processo do atendimento instala ali o que cala as bibliotecas e a exceção solta (C0.9). Só o
# que escreve está liberado: `print` e o texto de uma exceção continuam reprovados.
SAIDA_DO_ATENDIMENTO = "bootstrap/atendimento/saida.py"
LIBERADO_NA_SAIDA = frozenset(
    {
        "importa logging",
        "chama .error()",
        "chama .info()",
        "usa sys.excepthook",
        "usa sys.unraisablehook",
    }
)
# No core, só o módulo de observabilidade; no conector, a API direto (ADR-85). O que o span leva
# passa de novo pela lista de permissão antes de sair (`ProcessadorSaneador`).
USAM_A_API_DO_TRACE = (MONTAGEM_DO_TRACE, "core/observabilidade/", "connectors/")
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
VIRAM_TEXTO = frozenset({"SystemExit", "ascii", "exit", "format", "repr", "str"})
# O que se pode ler de uma exceção: código de vocabulário fechado, número ou booleano. Nunca `args`,
# `msg`, `orig`, `doc`, `params` nem `errors()` com a entrada.
ATRIBUTOS_LIBERADOS = frozenset(
    {
        "campo",
        "close",
        "code",
        "codigo",
        "definitiva",
        "definitivo",
        "errno",
        "sqlstate",
        "status",
    }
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


def usa_o_sdk(nome: str) -> bool:
    return nome.startswith(("opentelemetry.sdk", "opentelemetry.exporter"))


def saidas_proibidas(arvore: ast.AST, relativo: str) -> Iterator[Achado]:
    nomes = apelidos(arvore)
    for no in ast.walk(arvore):
        for modulo in modulos_importados(no, nomes):
            pacote = modulo.split(".")[0]
            if pacote in MODULOS_DE_SAIDA or modulo in LOGGERS_DE_BIBLIOTECA:
                yield no.lineno, f"importa {modulo}"  # type: ignore[attr-defined]
            if pacote == "opentelemetry" and not relativo.startswith(USAM_A_API_DO_TRACE):
                yield no.lineno, "usa o OpenTelemetry direto"  # type: ignore[attr-defined]
            if usa_o_sdk(modulo) and relativo != MONTAGEM_DO_TRACE:
                yield no.lineno, f"importa {modulo}"  # type: ignore[attr-defined]
        for linha, nome in nomes_citados(no, nomes):
            if nome in SAIDAS_DO_PROCESSO:
                yield linha, f"usa {nome}"
            if usa_o_sdk(nome) and relativo != MONTAGEM_DO_TRACE:
                yield linha, f"usa {nome}"
            partes = nome.split(".")
            cria_motor = partes[0] == "sqlalchemy" and partes[-1] in CRIAM_MOTOR
            if cria_motor and relativo != DONO_DO_MOTOR:
                yield linha, f"cria o motor do banco fora de {DONO_DO_MOTOR}"
        if isinstance(no, ast.Call):
            if isinstance(no.func, ast.Attribute) and no.func.attr in METODOS_DE_LOG:
                yield no.lineno, f"chama .{no.func.attr}()"
            for argumento in no.keywords:
                desligado = isinstance(argumento.value, ast.Constant) and not argumento.value.value
                if argumento.arg in {"echo", "echo_pool"} and not desligado:
                    yield no.lineno, f"liga {argumento.arg} do banco"
        if isinstance(no, ast.Attribute) and no.attr == "echo" and isinstance(no.ctx, ast.Store):
            yield no.lineno, "liga echo do banco"


def vira_texto(funcao: ast.expr) -> bool:
    if isinstance(funcao, ast.Attribute):
        return funcao.attr in {"exit", "format"}
    return isinstance(funcao, ast.Name) and funcao.id in VIRAM_TEXTO


def nomes_na_expressao(expressao: ast.expr | None) -> set[str]:
    if expressao is None:
        return set()
    nomes: set[str] = set()
    for no in ast.walk(expressao):
        if isinstance(no, ast.Name):
            nomes.add(no.id)
        elif isinstance(no, ast.Attribute):
            nomes.add(no.attr)
        elif isinstance(no, ast.Constant) and isinstance(no.value, str):
            nomes.update(re.findall(r"\w+", no.value))
    return nomes


def excecoes_conhecidas(arvores: list[ast.Module]) -> set[str]:
    """As embutidas e as que o projeto declara, por herança: aqui o nome delas é em português."""
    bases = {
        no.name: {nome for base in no.bases for nome in nomes_na_expressao(base)}
        for arvore in arvores
        for no in ast.walk(arvore)
        if isinstance(no, ast.ClassDef)
    }
    excecoes = {
        nome
        for nome, valor in vars(builtins).items()
        if isinstance(valor, type) and issubclass(valor, BaseException)
    }
    while novas := {
        nome
        for nome, de in bases.items()
        if nome not in excecoes and any(tem_nome_de_excecao(b, excecoes) for b in de)
    }:
        excecoes |= novas
    return excecoes


def tem_nome_de_excecao(nome: str, excecoes: set[str]) -> bool:
    return nome in excecoes or nome.endswith(("Exception", "Error"))


def tipo_de_excecao(expressao: ast.expr | None, excecoes: set[str]) -> bool:
    return any(tem_nome_de_excecao(nome, excecoes) for nome in nomes_na_expressao(expressao))


def reconhecidas(teste: ast.expr, excecoes: set[str]) -> list[str]:
    """Os nomes que `isinstance(nome, <exceção>)` prova serem exceção, sozinho ou num `and`."""
    termos = (
        teste.values if isinstance(teste, ast.BoolOp) and isinstance(teste.op, ast.And) else [teste]
    )
    return [
        termo.args[0].id
        for termo in termos
        if isinstance(termo, ast.Call)
        and isinstance(termo.func, ast.Name)
        and termo.func.id == "isinstance"
        and len(termo.args) == 2
        and isinstance(termo.args[0], ast.Name)
        and tipo_de_excecao(termo.args[1], excecoes)
    ]


def excecoes_no_escopo(
    arvore: ast.AST, excecoes: set[str]
) -> Iterator[tuple[str, Sequence[ast.AST]]]:
    """Cada exceção que o código tem na mão: o nome dela e o trecho em que vale."""
    for no in ast.walk(arvore):
        if isinstance(no, ast.ExceptHandler) and no.name:
            yield no.name, no.body
        elif isinstance(no, ast.FunctionDef | ast.AsyncFunctionDef):
            for parametro in (*no.args.posonlyargs, *no.args.args, *no.args.kwonlyargs):
                if tipo_de_excecao(parametro.annotation, excecoes):
                    yield parametro.arg, no.body
        elif isinstance(no, ast.match_case):
            for padrao in ast.walk(no.pattern):
                if (
                    isinstance(padrao, ast.MatchAs)
                    and padrao.name
                    and isinstance(padrao.pattern, ast.MatchClass)
                    and tipo_de_excecao(padrao.pattern.cls, excecoes)
                ):
                    yield padrao.name, no.body
        elif isinstance(no, ast.If):
            for nome in reconhecidas(no.test, excecoes):
                yield nome, no.body
        elif isinstance(no, ast.IfExp):
            for nome in reconhecidas(no.test, excecoes):
                yield nome, [no.body]
        elif isinstance(no, ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp):
            itens = [no.key, no.value] if isinstance(no, ast.DictComp) else [no.elt]
            for gerador in no.generators:
                for teste in gerador.ifs:
                    for nome in reconhecidas(teste, excecoes):
                        yield nome, itens


def erros_sem_a_entrada(no: ast.AST) -> bool:
    """`erro.errors(include_input=False)`, a forma do Pydantic que não devolve a entrada.

    Ainda traz nome de campo extra, chave de `dict` e tag de união, que vêm de fora: quem lê `loc`
    filtra por lista fechada, como `contracts.interpretacao` faz.
    """
    return isinstance(no, ast.Call) and any(
        argumento.arg == "include_input"
        and isinstance(argumento.value, ast.Constant)
        and argumento.value.value is False
        for argumento in no.keywords
    )


def usos_da_excecao(erro: str, corpo: Sequence[ast.AST]) -> Iterator[Achado]:
    def e_o_erro(no: ast.AST) -> bool:
        return isinstance(no, ast.Name) and no.id == erro

    nos = [filho for comando in corpo for filho in ast.walk(comando)]
    liberados = {id(no.func) for no in nos if isinstance(no, ast.Call) and erros_sem_a_entrada(no)}
    # `erro.orig.sqlstate`: do erro do driver, embrulhado pelo SQLAlchemy, só o código.
    liberados |= {
        id(no.value) for no in nos if isinstance(no, ast.Attribute) and no.attr == "sqlstate"
    }
    for no in nos:
        if isinstance(no, ast.FormattedValue) and e_o_erro(no.value):
            yield no.lineno, "põe a exceção numa f-string"
        elif isinstance(no, ast.Attribute) and e_o_erro(no.value):
            so_o_codigo = no.attr in {"errors", "orig"} and id(no) in liberados
            if no.attr not in ATRIBUTOS_LIBERADOS and not so_o_codigo:
                yield no.lineno, f"lê {no.attr} da exceção"
        elif isinstance(no, ast.BinOp) and isinstance(no.op, ast.Mod):
            valores: list[ast.expr] = [no.right]
            if isinstance(no.right, ast.Tuple):
                valores = no.right.elts
            elif isinstance(no.right, ast.Dict):
                valores = no.right.values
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


def excecao_como_texto(arvore: ast.AST, excecoes: set[str]) -> Iterator[Achado]:
    """O conteúdo de uma exceção virando texto. O tipo e os atributos liberados podem sair."""
    for erro, corpo in excecoes_no_escopo(arvore, excecoes):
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
    arvores = {
        arquivo.relative_to(raiz).as_posix(): ast.parse(arquivo.read_text(encoding="utf-8"))
        for arquivo in fontes(raiz)
    }
    excecoes = excecoes_conhecidas(list(arvores.values()))
    achados: set[tuple[str, int, str]] = set()
    for relativo, arvore in arvores.items():
        for linha, motivo in (
            *saidas_proibidas(arvore, relativo),
            *excecao_como_texto(arvore, excecoes),
        ):
            if relativo != SAIDA_DO_ATENDIMENTO or motivo not in LIBERADO_NA_SAIDA:
                achados.add((relativo, linha, motivo))
    return [f"{relativo}:{linha}: {motivo}" for relativo, linha, motivo in sorted(achados)]


def test_texto_livre_nao_sai_por_log_trace_nem_erro() -> None:
    achados = texto_que_pode_sair(RAIZ)
    assert not achados, (
        "Caminho por onde texto livre pode sair (ADR-112). Registre o id num span: no core, por "
        "core.observabilidade.api.iniciar_span; no conector, pela API do OpenTelemetry:\n"
        + "\n".join(achados)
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
    "pprint": "from pprint import pprint\n\npprint({})\n",
    "logger da biblioteca web": "def f(pedido, texto):\n    pedido.app.logger.warning(texto)\n",
    "logger pronto importado": "from aiohttp.log import server_logger\n",
    "logger do asyncio": "from asyncio.log import logger\n",
    "logger recebido": "def f(registro, texto):\n    registro.info('corpo %s', texto)\n",
    "exceção da tarefa": "def f(tarefa):\n    return f'falhou: {tarefa.exception()}'\n",
    "SDK do OpenTelemetry": "from opentelemetry import sdk\n",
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
    "porcento com dicionário": CAPTURA.format("return '%(e)s' % {'e': erro}"),
    "exceção em match": (
        "def f(saida: object) -> str:\n    match saida:\n"
        "        case ValueError() as erro:\n            return str(erro)\n    return ''\n"
    ),
    "args da exceção": CAPTURA.format("return erro.args[0]"),
    "documento do JSON": CAPTURA.format("return erro.doc"),
    "mensagem do JSON": CAPTURA.format("return erro.msg"),
    "detalhe do driver": CAPTURA.format("return erro.orig.diag.message_detail"),
    "erro do driver": CAPTURA.format("return str(erro.orig)"),
    "erros do Pydantic com a entrada": CAPTURA.format("return erro.errors()"),
    "atributo por getattr": CAPTURA.format("return getattr(erro, 'args')"),
    "cópia da exceção": CAPTURA.format("copia = erro; return str(copia)"),
    "exceção recebida": "def f(erro: Exception) -> str:\n    return str(erro)\n",
    "exceção recebida, opcional": (
        "from pydantic import ValidationError\n\n\n"
        "def f(*, e: ValidationError | None) -> str:\n    return f'{e}'\n"
    ),
    "exceção do projeto recebida": (
        "class Recusa(Exception): ...\n\n\nclass RecusaFinal(Recusa): ...\n\n\n"
        "def f(recusa: RecusaFinal) -> str:\n    return str(recusa)\n"
    ),
    "anotação entre aspas": "def f(erro: 'ValueError') -> str:\n    return str(erro)\n",
    "resultado de gather": (
        "def f(r: object) -> str | None:\n"
        "    if isinstance(r, Exception):\n        return str(r)\n    return None\n"
    ),
    "resultado de gather em lista": (
        "def f(rs: list[object]) -> list[str]:\n"
        "    return [repr(r) for r in rs if isinstance(r, Exception)]\n"
    ),
    "condicional com isinstance": (
        "def f(r: object) -> str:\n    return str(r) if isinstance(r, OSError) else ''\n"
    ),
    "encerra com a exceção": "import sys\n\n\n" + CAPTURA.format("sys.exit(erro)"),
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
    "isinstance de outro tipo": (
        "def f(r: object) -> str:\n    return str(r) if isinstance(r, int) else ''\n"
    ),
    "código do erro do banco": CAPTURA.format("return erro.orig.sqlstate"),
    "número do erro do sistema": CAPTURA.format("return erro.errno"),
    "atributo com nome de log": "def f(conexao):\n    return conexao.info\n",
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
        ("core/observabilidade/api.py", True),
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
        ("core/observabilidade/api.py", REPROVA["OpenTelemetry direto"], False),
        ("connectors/chatwoot/client.py", REPROVA["OpenTelemetry direto"], False),
        ("bootstrap/outro.py", REPROVA["OpenTelemetry direto"], True),
        (MONTAGEM_DO_TRACE, "from opentelemetry.sdk.trace import TracerProvider\n", False),
        ("connectors/chatwoot/client.py", REPROVA["SDK do OpenTelemetry"], True),
        ("connectors/chatwoot/client.py", "import opentelemetry.sdk.trace\n", True),
        (MONTAGEM_DO_TRACE, REPROVA["print"], True),
        (DONO_DO_MOTOR, REPROVA["motor sem hide_parameters"], False),
        ("core/base/infra/migracoes.py", REPROVA["motor sem hide_parameters"], True),
        (DONO_DO_MOTOR, REPROVA["echo na criação"], True),
        (SAIDA_DO_ATENDIMENTO, REPROVA["logging dentro da função"], False),
        (SAIDA_DO_ATENDIMENTO, REPROVA["print"], True),
        (SAIDA_DO_ATENDIMENTO, REPROVA["str da exceção"], True),
        (SAIDA_DO_ATENDIMENTO, REPROVA["traceback"], True),
        ("bootstrap/atendimento/rota.py", REPROVA["logging dentro da função"], True),
    ],
)
def test_excecao_vale_so_para_o_dono(
    tmp_path: Path, caminho: str, codigo: str, reprova: bool
) -> None:
    escrever(tmp_path, caminho, codigo)
    assert bool(texto_que_pode_sair(tmp_path)) is reprova
