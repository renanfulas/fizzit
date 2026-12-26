"""Apoio dos testes da restauração (C0.8, parcial): o banco que volta no tempo e o diário externo.

O ensaio real de restore (PITR, RPO e RTO) depende da instância gerenciada da ADR-101 e **não**
está aqui. Estes testes simulam o *estado* que um restore deixa, sem prometer PITR real:

- `fotografar` e `restaurar`: o administrador copia as tabelas de efeitos (e as extras que o teste
  pedir) para um schema de teste e, depois, devolve o conteúdo. O provedor falso e o diário em
  memória **não** voltam no tempo, como o provedor real e o armazenamento de objetos do diário.
- `DiarioEmMemoria`: a porta `DiarioDeExclusoes` fora do banco, só de acréscimo.
- `LIMITES`: os limites do despacho que a `cena` de `apoio.py` usa.

Dados fictícios: contas `conta-aaaaaaaaaaaaaaaag` e `conta-bbbbbbbbbbbbbbbbr`, "Cliente Teste" e
identificadores opacos.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from typing import Any, cast
from uuid import UUID

from sqlalchemy import Connection, Engine, text

from core.efeitos.api import (
    DiarioIndisponivel,
    EntradaSelada,
    GeracaoEncerrada,
    LimitesDoDespacho,
)
from core.efeitos.tests.apoio import EM_VOO, ESPERA, LOTE, PRAZO

FOTO = "teste_restauracao_foto"
OPERACAO = "core.efeitos_operacao"
TABELAS_DE_EFEITOS = (
    OPERACAO,  # a primeira: `efeitos_uso` aponta para ela
    "core.efeitos_sequencia",
    "core.efeitos_uso",
    "core.efeitos_trava",
    "core.efeitos_marca",
    "core.efeitos_alerta",
)


def limites() -> LimitesDoDespacho:
    """Os limites do despacho das `cena` (sem janela de silêncio do alerta da conta)."""
    return LimitesDoDespacho(
        em_voo=EM_VOO,
        espera=ESPERA,
        prazo_de_reconciliacao=PRAZO,
        lote=LOTE,
        silencio_da_conta=None,
    )


def _nome_da_foto(tabela: str) -> str:
    return f'{FOTO}."{tabela.replace(".", "__")}"'


def fotografar(admin: Engine, extras: Sequence[str] = ()) -> None:
    """Guarda o conteúdo atual das tabelas de efeitos (e das `extras`): o banco no ponto da
    restauração. O administrador está acima da RLS, como o restore do provedor."""
    with admin.connect() as con:
        con.execute(text(f"DROP SCHEMA IF EXISTS {FOTO} CASCADE"))
        con.execute(text(f"CREATE SCHEMA {FOTO}"))
        for tabela in (*TABELAS_DE_EFEITOS, *extras):
            con.execute(text(f"CREATE TABLE {_nome_da_foto(tabela)} AS TABLE {tabela}"))


def restaurar(admin: Engine, extras: Sequence[str] = ()) -> None:
    """Devolve as tabelas ao conteúdo da última `fotografar`: o banco volta no tempo. O provedor e
    o diário externo seguem como estão."""
    tabelas = (*TABELAS_DE_EFEITOS, *extras)
    with admin.connect() as con:
        con.execute(text("TRUNCATE " + ", ".join(tabelas) + " CASCADE"))
        for tabela in tabelas:
            con.execute(text(f"INSERT INTO {tabela} SELECT * FROM {_nome_da_foto(tabela)}"))


def fim_da_restauracao(admin: Engine) -> None:
    with admin.connect() as con:
        con.execute(text(f"DROP SCHEMA IF EXISTS {FOTO} CASCADE"))


def como_administrador(admin: Engine, sql: str, **parametros: Any) -> None:
    """Muda o banco acima da RLS (arranjo do teste, que o papel da aplicação não faria)."""
    with admin.connect() as con:
        con.execute(text(sql), parametros)


class Intercalada:
    """Envolve a transação de uma conexão e roda `gancho` (a ação de **outra** conexão) logo
    depois da primeira instrução que contém `trecho`: reproduz, de forma determinística, a
    corrida de duas conexões em `READ COMMITTED` entre duas instruções de uma função da `api`.
    O gancho roda uma vez; o resto é da transação envolvida."""

    def __init__(self, tx: Connection, trecho: str, gancho: Callable[[], None]) -> None:
        self._tx = tx
        self._trecho = trecho
        self._gancho = gancho
        self._feito = False

    def execute(self, comando: Any, *args: Any, **kwargs: Any) -> Any:
        resultado = self._tx.execute(comando, *args, **kwargs)
        if not self._feito and self._trecho in str(comando):
            self._feito = True
            self._gancho()
        return resultado

    def __getattr__(self, nome: str) -> Any:
        return getattr(self._tx, nome)

    def como_transacao(self) -> Connection:
        return cast(Connection, self)


class DiarioEmMemoria:
    """`DiarioDeExclusoes` fora do banco, só de acréscimo (a porta não tem como alterar nem
    apagar). Guarda o que recebe, cifrado, e nunca olha o conteúdo."""

    def __init__(self) -> None:
        self._trava = threading.Lock()
        self._por_conta: dict[str, list[EntradaSelada]] = {}
        self._geracao: dict[str, UUID] = {}
        self._superadas: set[tuple[str, UUID]] = set()
        self.indisponivel = False
        self.acrescentos = 0

    def _conferir(self) -> None:
        if self.indisponivel:
            raise DiarioIndisponivel("armazenamento fora do ar")

    def acrescentar(self, conta: str, id: UUID, selado: bytes, *, geracao: UUID | None) -> int:
        self._conferir()
        with self._trava:
            entradas = self._por_conta.setdefault(conta, [])
            for existente in entradas:
                if existente.id == id:
                    return existente.posicao  # idempotente: o primeiro conteúdo fica
            if self._geracao.get(conta) != geracao:
                raise GeracaoEncerrada("geração antiga")
            posicao = entradas[-1].posicao + 1 if entradas else 1
            entradas.append(EntradaSelada(posicao=posicao, id=id, selado=bytes(selado)))
            self.acrescentos += 1
            return posicao

    def ler(self, conta: str, *, depois_de: int, limite: int) -> Sequence[EntradaSelada]:
        self._conferir()
        with self._trava:
            entradas = list(self._por_conta.get(conta, []))
        return [e for e in entradas if e.posicao > depois_de][:limite]

    def geracao(self, conta: str) -> UUID | None:
        self._conferir()
        with self._trava:
            return self._geracao.get(conta)

    def fechar(self, conta: str, *, ate: int, anterior: UUID | None, geracao: UUID) -> int:
        self._conferir()
        with self._trava:
            vigente = self._geracao.get(conta)
            if vigente not in (anterior, geracao) or (conta, geracao) in self._superadas:
                raise GeracaoEncerrada("geração superada")
            entradas = self._por_conta.get(conta, [])
            ultima = entradas[-1].posicao if entradas else 0
            if ultima == ate and vigente != geracao:
                if vigente is not None:
                    self._superadas.add((conta, vigente))
                self._geracao[conta] = geracao
            return ultima

    # -- só para as asserções e para forjar um armazenamento adulterado ----------------------

    def cabeca(self, conta: str) -> int:
        with self._trava:
            entradas = self._por_conta.get(conta, [])
            return entradas[-1].posicao if entradas else 0

    def tudo_o_que_ficou_guardado(self) -> list[bytes]:
        """Todo byte que o armazenamento tem, de todas as contas (o que um vazamento mostraria)."""
        with self._trava:
            return [e.selado for entradas in self._por_conta.values() for e in entradas]

    def corromper(self, conta: str, posicao: int) -> None:
        """Simula armazenamento adulterado: inverte um byte da entrada."""
        with self._trava:
            entradas = self._por_conta[conta]
            for indice, e in enumerate(entradas):
                if e.posicao == posicao:
                    ruim = bytearray(e.selado)
                    ruim[-1] ^= 0x01
                    entradas[indice] = EntradaSelada(posicao, e.id, bytes(ruim))

    def copiar_para(self, origem: str, destino: str) -> None:
        """Simula entradas de outra conta coladas no diário de `destino` (mesmo cifrado)."""
        with self._trava:
            existentes = self._por_conta.setdefault(destino, [])
            for e in self._por_conta[origem]:
                posicao = existentes[-1].posicao + 1 if existentes else 1
                existentes.append(EntradaSelada(posicao, e.id, e.selado))

    def esquecer(self, conta: str, posicao: int) -> None:
        """Simula uma lacuna (entrada perdida): o armazenamento deixa de ser só de acréscimo."""
        with self._trava:
            self._por_conta[conta] = [e for e in self._por_conta[conta] if e.posicao != posicao]
