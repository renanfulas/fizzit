"""Gerador de conta de demonstração com dados obviamente fictícios (C0.12, ADR-19, ADR-37).

Escreve só pela `api` dos módulos, dentro de uma transação aberta por `core.base.api.transacao`
(com `SET LOCAL` da conta, sem pular a RLS). Não usa credencial, rede nem envio. A geração é
determinística pela semente: empresas, marcas, lojas e contatos saem iguais para a mesma semente,
e repetir o comando na mesma conta não grava nada de novo (o contato sentinela, achado pelo índice
cego, marca a semente como já gerada; a conta inteira entra numa só transação).

Telefones ficam na faixa NANP 555-0100 a 555-0199 e e-mails em `example.com`.
Entidades sem tabela em `main` (por exemplo catálogo e pedido) ficam fora; conversas exigem
envelope de entrada e turno, e o contato é a única parte de conversa que o gerador cria.
"""

from __future__ import annotations

import hashlib
import json
import random
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Connection, Engine

from core.base.api import (
    ChaveDaConta,
    ChaveDaContaAusente,
    CofreDeChaves,
    chave_da_conta,
    criar_chave_da_conta,
    transacao,
)
from core.contatos import api as contatos
from core.organizacao import api as organizacao

CONTATOS_MAXIMOS = 100
_SEGMENTOS = ("alimentício", "varejo", "serviços")
_FUSO = "America/Sao_Paulo"


@dataclass(frozen=True)
class ResultadoDaDemonstracao:
    """O que o gerador fez; `criada=False` quando a semente já estava na conta."""

    conta: str
    semente: int
    criada: bool
    empresas: int
    marcas: int
    lojas: int
    locais_estoque: int
    contatos: int


class CofreEmArquivo:
    """Cofre de demonstração: chave da conta embrulhada, num JSON local. Nunca para produção."""

    def __init__(self, caminho: Path) -> None:
        self._caminho = caminho

    def _ler_tudo(self) -> dict[str, str]:
        if not self._caminho.exists():
            return {}
        dado = json.loads(self._caminho.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in dado.items()}

    def ler(self, conta: str) -> bytes | None:
        valor = self._ler_tudo().get(conta)
        return None if valor is None else bytes.fromhex(valor)

    def gravar_se_ausente(self, conta: str, embrulhada: bytes) -> bool:
        tudo = self._ler_tudo()
        if conta in tudo:
            return False
        tudo[conta] = embrulhada.hex()
        self._caminho.parent.mkdir(parents=True, exist_ok=True)
        self._caminho.write_text(json.dumps(tudo), encoding="utf-8")
        return True

    def apagar(self, conta: str) -> None:
        tudo = self._ler_tudo()
        tudo.pop(conta, None)
        self._caminho.write_text(json.dumps(tudo), encoding="utf-8")


def mestra_de_demonstracao(semente: int) -> bytes:
    """Chave mestra só de demonstração, derivada da semente (32 bytes); produção usa o cofre."""
    return hashlib.sha256(f"fizzit-demonstracao/{semente}".encode()).digest()


def _telefone(indice: int) -> str:
    return f"+1212555{100 + indice:04d}"


def _chave(cofre: CofreDeChaves, mestra: bytes, conta: str) -> ChaveDaConta:
    try:
        return chave_da_conta(cofre, mestra, conta)
    except ChaveDaContaAusente:
        criar_chave_da_conta(cofre, mestra, conta)
        return chave_da_conta(cofre, mestra, conta)


def gerar(
    engine: Engine,
    conta: str,
    semente: int,
    cofre: CofreDeChaves,
    *,
    contatos_quantidade: int = 5,
) -> ResultadoDaDemonstracao:
    """Gera a conta de demonstração da semente; repetir com a mesma semente não muda nada."""
    if not 1 <= contatos_quantidade <= CONTATOS_MAXIMOS - 1:
        raise ValueError("quantidade de contatos fora do intervalo")
    sorteio = random.Random(semente)
    mestra = mestra_de_demonstracao(semente)
    chave = _chave(cofre, mestra, conta)
    base = sorteio.randrange(0, CONTATOS_MAXIMOS - contatos_quantidade)
    sufixo = f"{semente % 10000:04d}"
    segmento = _SEGMENTOS[sorteio.randrange(len(_SEGMENTOS))]
    with transacao(engine, conta) as tx:
        if contatos.buscar_por_telefone(tx, chave, _telefone(base)) is not None:
            return ResultadoDaDemonstracao(conta, semente, False, 0, 0, 0, 0, 0)
        _montar(tx, chave, sufixo, segmento, base, contatos_quantidade)
    return ResultadoDaDemonstracao(conta, semente, True, 2, 2, 3, 2, contatos_quantidade)


def _montar(
    tx: Connection, chave: ChaveDaConta, sufixo: str, segmento: str, base: int, quantidade: int
) -> None:
    empresas = [
        organizacao.criar_empresa(tx, f"Empresa {letra} {sufixo}, segmento {segmento}")
        for letra in ("AAAA", "BBBB")
    ]
    marcas = [organizacao.criar_marca(tx, f"Marca {numero} {sufixo}") for numero in ("Um", "Dois")]
    locais = [
        organizacao.criar_local_estoque(tx, f"Depósito {numero} {sufixo}")
        for numero in ("Um", "Dois")
    ]
    lojas: list[uuid.UUID] = []
    for posicao, empresa in enumerate([empresas[0], empresas[0], empresas[1]]):
        loja = organizacao.criar_loja(tx, empresa, f"Loja {posicao + 1} {sufixo}", _FUSO)
        organizacao.ligar_marca_a_loja(tx, loja, marcas[posicao % 2])
        organizacao.ligar_local_estoque_a_loja(tx, locais[posicao % 2], loja)
        lojas.append(loja)
    for numero in range(quantidade):
        contatos.registrar_contato(
            tx,
            chave,
            telefone=_telefone(base + numero),
            nome=f"Cliente Teste {numero + 1}",
            email=f"cliente-teste-{sufixo}-{numero + 1}@example.com",
            endereco=f"Rua Exemplo {numero + 1}, Cidade Teste",
        )
