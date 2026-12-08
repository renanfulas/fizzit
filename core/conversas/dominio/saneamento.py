"""Saneamento de dado pessoal em texto de conversa (ADR-11, ADR-85).

Regra pura, sem banco, rede nem log: troca e-mail, CNPJ, CPF e telefone por marcas fixas
(`[email]`, `[cnpj]`, `[cpf]`, `[telefone]`) antes de o texto ir para trace, log, registro de
decisão ou evento de aprendizado. Devolve também só a contagem por tipo, nunca o valor achado.

Complementa `observabilidade`, que filtra atributo de span por lista de permissão e mascara valor
suspeito, mas não limpa texto livre de conversa.

Limites conhecidos, de propósito conservadores (mascarar a mais é melhor que vazar):
- CPF e CNPJ só com pontuação (`NNN.NNN.NNN-NN`) são mascarados sempre; sem pontuação, só se os
  dígitos verificadores fecham, para não confundir número de pedido com documento.
- Qualquer sequência de oito ou mais dígitos, separados ou não por espaço e pontuação comum, que não
  seja documento, vira telefone; isso inclui datas completas (podem ser nascimento) e número de
  pedido longo. Acima de quinze dígitos (o máximo de um telefone internacional) vira `[numero]`.
- Nome e endereço não são detectáveis por padrão e ficam fora; a defesa deles é não os pôr em texto
  que sai do escopo da conta.
"""

from __future__ import annotations

import re
from collections import Counter
from enum import Enum

from pydantic import BaseModel, ConfigDict


class TipoDado(Enum):
    """Tipo de dado pessoal achado; o valor é a marca que entra no texto."""

    EMAIL = "[email]"
    CNPJ = "[cnpj]"
    CPF = "[cpf]"
    TELEFONE = "[telefone]"
    NUMERO_LONGO = "[numero]"


class TextoSaneado(BaseModel):
    """Texto já sem dado pessoal e quantos achados houve por tipo (sem os valores)."""

    model_config = ConfigDict(frozen=True)

    texto: str
    achados: dict[TipoDado, int]

    @property
    def total(self) -> int:
        return sum(self.achados.values())


_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_CNPJ = re.compile(r"(?<!\d)\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}(?!\d)")
_CPF = re.compile(r"(?<!\d)\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?!\d)")
# Candidato a telefone ou número longo: oito ou mais dígitos, separados só por espaço e pontuação.
_NUMERO = re.compile(r"(?<![\w+])\+?\(?\d(?:[\s().\-/_]*\d){7,}(?!\w)")
_MAX_DIGITOS_TELEFONE = 15
_PONTUACAO_DE_DOCUMENTO = frozenset("./-")


def _digitos(texto: str) -> list[int]:
    return [int(c) for c in texto if c.isdigit()]


def _digito_verificador(digitos: list[int], pesos: range) -> int:
    resto = sum(d * p for d, p in zip(digitos, pesos, strict=True)) % 11
    return 0 if resto < 2 else 11 - resto


def cpf_valido(texto: str) -> bool:
    """Onze dígitos, não todos iguais, com os dois dígitos verificadores corretos."""
    d = _digitos(texto)
    if len(d) != 11 or len(set(d)) == 1:
        return False
    return d[9] == _digito_verificador(d[:9], range(10, 1, -1)) and d[10] == _digito_verificador(
        d[:10], range(11, 1, -1)
    )


def cnpj_valido(texto: str) -> bool:
    """Catorze dígitos, não todos iguais, com os dois dígitos verificadores corretos."""
    d = _digitos(texto)
    if len(d) != 14 or len(set(d)) == 1:
        return False
    primeiro = _verificador_cnpj(d[:12], [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    segundo = _verificador_cnpj(d[:13], [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    return d[12] == primeiro and d[13] == segundo


def _verificador_cnpj(digitos: list[int], pesos: list[int]) -> int:
    resto = sum(d * p for d, p in zip(digitos, pesos, strict=True)) % 11
    return 0 if resto < 2 else 11 - resto


def _documento(achado: re.Match[str], valido: bool) -> bool:
    """Com pontuação de documento, mascara sempre; sem ela, só se os verificadores fecham."""
    return valido or any(c in _PONTUACAO_DE_DOCUMENTO for c in achado.group(0))


def sanear_texto(texto: str) -> TextoSaneado:
    """Troca e-mail, CNPJ, CPF e telefone por marcas e conta os achados por tipo."""
    contagem: Counter[TipoDado] = Counter()

    def trocar(tipo: TipoDado) -> str:
        contagem[tipo] += 1
        return tipo.value

    def por_email(achado: re.Match[str]) -> str:
        return trocar(TipoDado.EMAIL)

    def por_cnpj(achado: re.Match[str]) -> str:
        if _documento(achado, cnpj_valido(achado.group(0))):
            return trocar(TipoDado.CNPJ)
        return achado.group(0)

    def por_cpf(achado: re.Match[str]) -> str:
        if _documento(achado, cpf_valido(achado.group(0))):
            return trocar(TipoDado.CPF)
        return achado.group(0)

    def por_numero(achado: re.Match[str]) -> str:
        quantidade = len(_digitos(achado.group(0)))
        longo = quantidade > _MAX_DIGITOS_TELEFONE
        return trocar(TipoDado.NUMERO_LONGO if longo else TipoDado.TELEFONE)

    saneado = _EMAIL.sub(por_email, texto)
    saneado = _CNPJ.sub(por_cnpj, saneado)
    saneado = _CPF.sub(por_cpf, saneado)
    saneado = _NUMERO.sub(por_numero, saneado)
    return TextoSaneado(texto=saneado, achados=dict(contagem))
