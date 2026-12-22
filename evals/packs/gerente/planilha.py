"""Leitura de CSV do ensaio. A planilha é um lote de dados, com revisão posterior."""

import csv
import io
import re
from typing import Protocol
from unicodedata import category

from pydantic import ValidationError

from contracts.privacidade import redigir_cartoes

from .fala import Item

LIMITE_CSV = 65536
CABECALHO = ("codigo", "nome", "unidade", "preco", "disponivel")
PRECO = re.compile(r"([0-9]{1,4})(?:[.,]([0-9]{1,2}))?")
DISPONIBILIDADE = {"sim": True, "true": True, "não": False, "nao": False, "false": False}


class Leitor(Protocol):
    @property
    def line_num(self) -> int: ...

    def __next__(self) -> list[str]: ...


def _linhas(texto: str) -> Leitor:
    for delimitador in (";", ","):
        leitor = csv.reader(io.StringIO(texto, newline=""), delimiter=delimitador, strict=True)
        if tuple(c.strip().lower() for c in next(leitor, ())) == CABECALHO:
            return leitor
    raise ValueError(
        "O cabeçalho precisa ter codigo, nome, unidade, preco e disponivel, nessa ordem."
    )


def _rotulo(valor: str) -> str:
    if not 1 <= len(valor) <= 50 or valor[0] in "=+-@":
        raise ValueError("Preencha nome e unidade como texto, sem fórmulas.")
    if any(category(c).startswith("C") or c in "\u2028\u2029" for c in valor):
        raise ValueError("Nome e unidade devem caber em uma linha de texto.")
    if redigir_cartoes(valor) != valor:
        raise ValueError("Use dados fictícios de produto, sem números de cartão.")
    return valor


def _centavos(valor: str) -> int:
    partes = PRECO.fullmatch(valor)
    if partes is None:
        raise ValueError("O preço deve ser em reais, como 7,50 ou 7.50, sem separador de milhar.")
    reais, fracao = partes.groups()
    total = int(reais) * 100 + int((fracao or "").ljust(2, "0"))
    if total == 0:
        raise ValueError("O preço deve ser maior que zero.")
    return total


def ler_csv(corpo: bytes) -> tuple[Item, ...]:
    if not 0 < len(corpo) <= LIMITE_CSV:
        raise ValueError("Use um CSV de até 64 KB.")
    try:
        texto = corpo.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        raise ValueError("Salve o arquivo como CSV UTF-8.") from None
    itens: list[Item] = []
    vistos: set[str] = set()
    leitor = None
    try:
        leitor = _linhas(texto)
        while True:
            posicao = leitor.line_num + 1
            linha = next(leitor, None)
            if linha is None:
                break
            if not linha:
                continue
            if len(linha) != len(CABECALHO):
                raise ValueError(f"Linha {posicao}: esperava cinco colunas.")
            codigo, nome, unidade, preco, disponivel = (celula.strip() for celula in linha)
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", codigo) or codigo.upper() == "T":
                raise ValueError(f"Linha {posicao}: use um código válido de produto.")
            if codigo.casefold() in vistos:
                raise ValueError(f"Linha {posicao}: código repetido.")
            if disponivel.lower() not in DISPONIBILIDADE:
                raise ValueError(f"Linha {posicao}: marque a disponibilidade como sim ou não.")
            try:
                item = Item(
                    id=codigo, nome=_rotulo(nome), unidade=_rotulo(unidade),
                    centavos=_centavos(preco), disponivel=DISPONIBILIDADE[disponivel.lower()],
                )
            except ValidationError:
                raise ValueError(f"Linha {posicao}: revise os dados do produto.") from None
            except ValueError as erro:
                raise ValueError(f"Linha {posicao}: {erro}") from None
            itens.append(item)
            vistos.add(codigo.casefold())
            if len(itens) > 100:
                raise ValueError("O ensaio aceita até 100 produtos por planilha.")
    except csv.Error:
        posicao = 1 if leitor is None else leitor.line_num
        raise ValueError(
            f"Não consegui ler o CSV perto da linha {posicao}. Confira as aspas."
        ) from None
    if not itens:
        raise ValueError("Preencha pelo menos uma linha de produto.")
    return tuple(itens)
