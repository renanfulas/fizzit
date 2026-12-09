"""Apoio dos testes de `contatos`: cofre fictício, pessoa fictícia, captura de SQL e varredura.

Nada aqui depende da implementação da C0.4b: o cofre é um dicionário que cumpre, por estrutura, o
`CofreDeChaves` esperado em `core.base.api` (contrato no topo de `core/base/tests/test_cifra.py`).
Telefone, nome, e-mail e endereço são montados em tempo de execução, nunca como literal, e mudam a
cada teste para que a varredura do banco ache só os dados do teste que roda.
"""

from __future__ import annotations

import re
import secrets
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import Connection, Engine, event, text

INDICE = re.compile(r"v[0-9]+:[0-9a-f]{64}")
CLASSES_PESSOAIS = frozenset({"pessoal", "sensivel"})


class CofreFicticio:
    """Cofre em memória: guarda a chave da conta já embrulhada pela chave mestra."""

    def __init__(self) -> None:
        self.guardadas: dict[str, bytes] = {}

    def ler(self, conta: str) -> bytes | None:
        return self.guardadas.get(conta)

    def gravar(self, conta: str, embrulhada: bytes) -> None:
        self.guardadas[conta] = embrulhada

    def gravar_se_ausente(self, conta: str, embrulhada: bytes) -> bool:
        if conta in self.guardadas:
            return False
        self.guardadas[conta] = embrulhada
        return True

    def apagar(self, conta: str) -> None:
        self.guardadas.pop(conta, None)


@dataclass(frozen=True)
class PessoaFicticia:
    """Dados pessoais fictícios de um cliente de teste, com as formas que não podem vazar."""

    telefone: str  # como o cliente digitou: "+55 (11) 9NNNN-NNNN"
    telefone_nacional: str  # outra grafia do mesmo número: "119NNNNNNNN"
    telefone_normalizado: str  # "55119NNNNNNNN", forma de `normalizar_telefone`
    nome: str
    email: str
    endereco: str

    def formas_em_claro(self) -> list[str]:
        """Toda forma do dado pessoal que não pode aparecer crua no banco, no log ou no SQL."""
        return [
            self.telefone,
            self.telefone_nacional,
            self.telefone_normalizado,
            self.nome,
            self.email,
            self.endereco,
        ]


def nova_pessoa() -> PessoaFicticia:
    digitos = f"{secrets.randbelow(10**8):08d}"
    sufixo = uuid.uuid4().hex[:8]
    return PessoaFicticia(
        telefone=f"+55 (11) 9{digitos[:4]}-{digitos[4:]}",
        telefone_nacional="11" + "9" + digitos,
        telefone_normalizado="55" + "11" + "9" + digitos,
        nome=f"Cliente Teste {sufixo}",
        email=f"cliente.{sufixo}" + "@" + "example.com",
        endereco=f"Rua Ficticia {sufixo}, 100",
    )


@dataclass(frozen=True)
class Comando:
    sql: str
    parametros: tuple[str | bytes, ...]


def _achatar(valor: object) -> Iterator[str | bytes]:
    if isinstance(valor, str | bytes):
        yield valor
    elif isinstance(valor, bytearray | memoryview):
        yield bytes(valor)
    elif isinstance(valor, Mapping):
        for item in valor.values():
            yield from _achatar(item)
    elif isinstance(valor, Sequence | set | frozenset):
        for item in valor:
            yield from _achatar(item)
    elif valor is not None:
        yield str(valor)


@contextmanager
def sql_capturado(engine: Engine) -> Iterator[list[Comando]]:
    """Captura cada comando SQL e seus parâmetros enviados ao driver enquanto o bloco roda."""
    comandos: list[Comando] = []

    def _antes(
        _con: object,
        _cursor: object,
        sql: str,
        parametros: object,
        _contexto: object,
        _varios: bool,
    ) -> None:
        comandos.append(Comando(sql, tuple(_achatar(parametros))))

    event.listen(engine, "before_cursor_execute", _antes)
    try:
        yield comandos
    finally:
        event.remove(engine, "before_cursor_execute", _antes)


def _aspas(nome: str) -> str:
    return '"' + nome.replace('"', '""') + '"'


@dataclass(frozen=True)
class Coluna:
    tabela: str
    coluna: str
    tipo: str
    classe: str
    valores: tuple[str, ...]  # valores das linhas visíveis à conta, convertidos com ::text


def colunas_do_core(tx: Connection) -> list[Coluna]:
    """Toda coluna de tabela do schema `core`, com a classe declarada e os valores que a conta vê.

    Lê o catálogo direto, sem passar pela implementação: é a verificação independente.
    """
    catalogo = tx.execute(
        text(
            "SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), "
            "coalesce(col_description(c.oid, a.attnum), '') "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped "
            "WHERE n.nspname = 'core' AND c.relkind IN ('r', 'p') ORDER BY 1, 2"
        )
    ).all()
    resultado = []
    for tabela, coluna, tipo, comentario in catalogo:
        valores = tx.execute(
            text(
                f"SELECT CAST({_aspas(coluna)} AS text) FROM core.{_aspas(tabela)} "
                f"WHERE {_aspas(coluna)} IS NOT NULL"
            )
        ).scalars()
        resultado.append(
            Coluna(
                tabela,
                coluna,
                tipo,
                str(comentario).removeprefix("classe:"),
                tuple(str(v) for v in valores),
            )
        )
    return resultado


def vazamentos(colunas: Iterable[Coluna], formas: Iterable[str]) -> list[str]:
    """Colunas em que alguma forma em claro aparece, como texto ou como bytes UTF-8 em hex."""
    achados = []
    for forma in formas:
        hexa = forma.encode().hex()
        for coluna in colunas:
            if any(forma in v or hexa in v for v in coluna.valores):
                achados.append(f"core.{coluna.tabela}.{coluna.coluna}")
    return achados
