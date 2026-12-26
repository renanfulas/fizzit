"""Leitura de CSV do ensaio. A planilha é um lote de dados, com revisão posterior."""

import csv
import io
import re
from typing import Protocol, Self
from unicodedata import category, normalize

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from contracts.privacidade import redigir_cartoes

from .fala import Item

LIMITE_CSV = 65536
CABECALHO = ("codigo", "nome", "unidade", "preco", "disponivel")
MAX_COLUNAS = 30
APELIDOS = {
    "codigo": {"codigo", "id", "sku", "codigo do produto", "referencia"},
    "nome": {"nome", "produto", "nome do produto", "item"},
    "unidade": {"unidade", "unidade de venda", "unid", "embalagem"},
    "preco": {"preco", "preco unitario", "preco de venda", "preco (r$)", "valor (r$)", "valor"},
    "disponivel": {"disponivel", "disponibilidade", "ativo"},
}
PRECO = re.compile(r"([0-9]{1,4})(?:[.,]([0-9]{1,2}))?")
DISPONIBILIDADE = {
    "sim": True,
    "true": True,
    "disponivel": True,
    "ativo": True,
    "nao": False,
    "false": False,
    "esgotado": False,
    "inativo": False,
}


class Colunas(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    codigo: int = Field(ge=0, lt=MAX_COLUNAS)
    nome: int = Field(ge=0, lt=MAX_COLUNAS)
    unidade: int = Field(ge=0, lt=MAX_COLUNAS)
    preco: int = Field(ge=0, lt=MAX_COLUNAS)
    disponivel: int = Field(ge=0, lt=MAX_COLUNAS)

    def indices(self) -> tuple[int, ...]:
        return (self.codigo, self.nome, self.unidade, self.preco, self.disponivel)

    @model_validator(mode="after")
    def distintas(self) -> Self:
        if len(set(self.indices())) != len(CABECALHO):
            raise ValueError("Selecione uma coluna diferente para cada campo.")
        return self


class Leitor(Protocol):
    @property
    def line_num(self) -> int: ...

    def __next__(self) -> list[str]: ...


def _normalizar(valor: str) -> str:
    texto = normalize("NFKD", valor.casefold())
    return " ".join("".join(c for c in texto if category(c) != "Mn").split())


def _sugerir(cabecalho: list[str]) -> dict[str, int]:
    nomes = [_normalizar(valor) for valor in cabecalho]
    sugestoes = {}
    for campo, apelidos in APELIDOS.items():
        indices = [i for i, nome in enumerate(nomes) if nome in apelidos]
        if len(indices) == 1:
            sugestoes[campo] = indices[0]
    return sugestoes


def _linhas(corpo: bytes) -> tuple[Leitor, list[str], dict[str, int]]:
    if not 0 < len(corpo) <= LIMITE_CSV:
        raise ValueError("Use uma planilha de até 64 KB.")
    try:
        texto = corpo.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        raise ValueError("Salve o arquivo como CSV UTF-8.") from None
    possiveis: list[tuple[Leitor, list[str], dict[str, int]]] = []
    for delimitador in ("\t", ";", ","):
        leitor: Leitor = csv.reader(
            io.StringIO(texto, newline=""), delimiter=delimitador, strict=True
        )
        try:
            cabecalho = next(leitor, [])
        except csv.Error:
            continue
        if len(CABECALHO) <= len(cabecalho) <= MAX_COLUNAS:
            possiveis.append((leitor, cabecalho, _sugerir(cabecalho)))
    if not possiveis:
        raise ValueError(
            "Confira o cabeçalho da planilha. Use de 5 a 30 colunas na primeira linha."
        )
    possiveis.sort(key=lambda p: (len(p[2]), len(p[1])), reverse=True)
    leitor, cabecalho, sugestoes = possiveis[0]
    if len(possiveis) > 1:
        _, outro_cabecalho, outras_sugestoes = possiveis[1]
        if (len(sugestoes), len(cabecalho)) == (len(outras_sugestoes), len(outro_cabecalho)):
            raise ValueError(
                "Não identifiquei o separador pelo cabeçalho. Copie as células da planilha."
            )
    return leitor, cabecalho, sugestoes


def colunas_csv(corpo: bytes) -> dict[str, object]:
    _, cabecalho, sugestoes = _linhas(corpo)
    rotulos = []
    for n, titulo in enumerate(cabecalho, 1):
        try:
            rotulos.append(_rotulo(titulo.strip()))
        except ValueError:
            rotulos.append(f"Coluna {n}")
    return {"colunas": rotulos, "sugestoes": sugestoes}


def _rotulo(valor: str) -> str:
    if not 1 <= len(valor) <= 50 or valor[0] in "=+-@":
        raise ValueError("Preencha nome e unidade como texto, sem fórmulas.")
    if any(category(c).startswith("C") or c in "\u2028\u2029" for c in valor):
        raise ValueError("Nome e unidade devem caber em uma linha de texto.")
    if "<" in valor or ">" in valor:
        raise ValueError("Nome e unidade não aceitam os sinais de menor e maior.")
    if redigir_cartoes(valor) != valor:
        raise ValueError("Use dados fictícios de produto, sem números de cartão.")
    return valor


def _centavos(valor: str) -> int:
    partes = PRECO.fullmatch(valor.removeprefix("R$").strip())
    if partes is None:
        raise ValueError("O preço deve ser em reais, como 7,50 ou 7.50, sem separador de milhar.")
    reais, fracao = partes.groups()
    total = int(reais) * 100 + int((fracao or "").ljust(2, "0"))
    if total == 0:
        raise ValueError("O preço deve ser maior que zero.")
    return total


def ler_csv(corpo: bytes, colunas: Colunas | None = None) -> tuple[Item, ...]:
    leitor, cabecalho, sugestoes = _linhas(corpo)
    if colunas is None:
        if len(sugestoes) != len(CABECALHO):
            raise ValueError("Confira o cabeçalho e selecione as colunas dos produtos.")
        colunas = Colunas.model_validate(sugestoes)
    indices = colunas.indices()
    if max(indices) >= len(cabecalho):
        raise ValueError("A coluna selecionada não está na planilha.")
    itens: list[Item] = []
    vistos: set[str] = set()
    try:
        while True:
            posicao = leitor.line_num + 1
            linha = next(leitor, None)
            if linha is None:
                break
            if not linha or not any(c.strip() for c in linha):
                continue
            if len(linha) != len(cabecalho):
                esperado = "cinco" if len(cabecalho) == 5 else str(len(cabecalho))
                raise ValueError(f"Linha {posicao}: esperava {esperado} colunas.")
            codigo, nome, unidade, preco, disponivel = (linha[i].strip() for i in indices)
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", codigo) or codigo.upper() == "T":
                raise ValueError(f"Linha {posicao}: use um código válido de produto.")
            if codigo.casefold() in vistos:
                raise ValueError(f"Linha {posicao}: código repetido.")
            estado = _normalizar(disponivel)
            if estado not in DISPONIBILIDADE:
                raise ValueError(f"Linha {posicao}: marque a disponibilidade como sim ou não.")
            try:
                item = Item(
                    id=codigo,
                    nome=_rotulo(nome),
                    unidade=_rotulo(unidade),
                    centavos=_centavos(preco),
                    disponivel=DISPONIBILIDADE[estado],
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
        raise ValueError(
            f"Não consegui ler a planilha perto da linha {leitor.line_num}. Confira as aspas."
        ) from None
    if not itens:
        raise ValueError("Preencha pelo menos uma linha de produto.")
    return tuple(itens)
