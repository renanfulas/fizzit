"""Saneamento de dado pessoal em texto de conversa (ADR-11, ADR-85).

Regra pura, sem banco, rede nem log: troca e-mail, CNPJ, CPF e telefone por marcas fixas
(`[email]`, `[cnpj]`, `[cpf]`, `[telefone]`) antes de o texto ir para log, trace ou texto de
exibição. Devolve também só a contagem por tipo, nunca o valor achado. Não vale para o registro de
decisão: a ADR-34 manda guardá-lo cifrado, não saneado.

Complementa `observabilidade`, que filtra atributo de span por lista de permissão e mascara valor
suspeito, mas não limpa texto livre de conversa. Limitação de camada: `conversas` está na camada 1
(ADR-78), então `kernel`, `efeitos` e `observabilidade`, abaixo dela, não podem importar
`sanear_texto`; quem precisar sanear texto nessas camadas pede a mudança de lugar ao integrador.

Antes das regras, caracteres de formato (categoria Unicode `Cf`: espaço de largura zero, word
joiner, BOM, marcas de direção) são removidos e traços tipográficos viram `-`; o texto devolvido sai
assim normalizado. As regras rodam numa só varredura com repetições limitadas (custo linear).

Limites conhecidos, de propósito conservadores (mascarar a mais é melhor que vazar):
- CPF e CNPJ só com pontuação (`NNN.NNN.NNN-NN`) são mascarados sempre; sem pontuação, só se os
  dígitos verificadores fecham, para não confundir número de pedido com documento.
- Qualquer sequência de oito ou mais dígitos, separados ou não por espaço, pontuação comum, `,`,
  `*`, `|` ou ponto médio, que não seja documento, vira telefone, mesmo colada em letra, `_` ou `+`.
  Falsos positivos conhecidos: valor como `R$ 12.345.678,90`, data completa (que pode ser
  nascimento), CEP, código EAN, número de pedido longo e lista de números separados por vírgula.
  Acima de quinze dígitos (o máximo de um telefone internacional) vira `[numero]`.
- E-mail segue os limites do padrão (parte local até 64 caracteres, rótulo até 63, até dez rótulos,
  domínio de topo de 2 a 24 letras). Parte local maior que 64 mascara só os 64 últimos caracteres;
  parte local de mais de 64 dígitos seguidos vira `[numero]` e deixa o domínio visível.
- CNPJ alfanumérico (novo formato da Receita) ainda não é reconhecido: pendência da onda 3.
- Nome e endereço não são detectáveis por padrão e ficam fora; a defesa deles é não os pôr em texto
  que sai do escopo da conta.
"""

from __future__ import annotations

import re
import unicodedata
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


# Caracteres que só mudam a aparência ou não aparecem (categoria Unicode "Cf": espaço de largura
# zero, word joiner, BOM, marcas de direção) somem antes das regras; traços tipográficos viram `-`.
_TRACOS = str.maketrans(
    dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe63\uff0d", "-")
)

# Todas as regras numa só varredura da esquerda para a direita. Na mesma posição vale a primeira
# alternativa: e-mail (que engole os dígitos da parte local), CNPJ, CPF e, por fim, número solto.
# Varredura única impede que uma regra corte o achado de outra (CNPJ colado em e-mail deixava a raiz
# visível) e mantém o resultado idempotente. Cada repetição tem limite, para o custo ficar linear
# no tamanho da entrada (sem retrocesso quadrático).
_LOCAL = r"[\w.%+\-]{1,64}"
_ROTULO = r"[\w\-]{1,63}"
_EMAIL = rf"{_LOCAL}@{_ROTULO}(?:\.{_ROTULO}){{0,8}}\.[^\W\d_]{{2,24}}"
_CNPJ = r"(?<!\d)\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}(?!\d)"
_CPF = r"(?<!\d)\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?!\d)"
# Candidato a telefone ou número longo: oito ou mais dígitos, separados só por espaço e pontuação
# comum. Fronteiras só de dígito, como no CPF: letra, `_` ou `+` colados não escondem o número.
# Traços tipográficos já viraram `-`; ficam na classe por defesa. U+00B7 é o ponto médio.
_SEPARADOR = r"[\s().\-/_,*|\u2013\u2014\u00b7]"
_NUMERO = rf"(?<!\d)\+?\(?\d(?:{_SEPARADOR}*\d){{7,}}(?!\d)"
_ACHADO = re.compile(
    rf"(?P<email>{_EMAIL})|(?P<cnpj>{_CNPJ})|(?P<cpf>{_CPF})|(?P<numero>{_NUMERO})"
)
_SO_NUMERO = re.compile(_NUMERO)
_MAX_DIGITOS_TELEFONE = 15
_PONTUACAO_DE_DOCUMENTO = frozenset("./-")


def _digitos(texto: str) -> list[int]:
    return [int(c) for c in texto if c.isdecimal()]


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


def _documento(achado: str, valido: bool) -> bool:
    """Com pontuação de documento, mascara sempre; sem ela, só se os verificadores fecham."""
    return valido or any(c in _PONTUACAO_DE_DOCUMENTO for c in achado)


def _normalizar(texto: str) -> str:
    sem_formato = "".join(c for c in texto if unicodedata.category(c) != "Cf")
    return sem_formato.translate(_TRACOS)


def _numero(texto: str, inicio: int, fim: int) -> tuple[TipoDado, int]:
    """Documento sem pontuação e com verificador errado: trata o trecho como número solto."""
    achado = _SO_NUMERO.match(texto, inicio)
    if achado is not None:
        fim = max(fim, achado.end())
    longo = len(_digitos(texto[inicio:fim])) > _MAX_DIGITOS_TELEFONE
    return (TipoDado.NUMERO_LONGO if longo else TipoDado.TELEFONE), fim


def _classificar(texto: str, achado: re.Match[str]) -> tuple[TipoDado, int]:
    valor, inicio, fim = achado.group(0), achado.start(), achado.end()
    if achado.lastgroup == "email":
        return TipoDado.EMAIL, fim
    if achado.lastgroup == "cnpj" and _documento(valor, cnpj_valido(valor)):
        return TipoDado.CNPJ, fim
    if achado.lastgroup == "cpf" and _documento(valor, cpf_valido(valor)):
        return TipoDado.CPF, fim
    return _numero(texto, inicio, fim)


def sanear_texto(texto: str) -> TextoSaneado:
    """Troca e-mail, CNPJ, CPF e telefone por marcas e conta os achados por tipo."""
    normalizado = _normalizar(texto)
    contagem: Counter[TipoDado] = Counter()
    partes: list[str] = []
    posicao = 0
    while (achado := _ACHADO.search(normalizado, posicao)) is not None:
        tipo, fim = _classificar(normalizado, achado)
        partes.append(normalizado[posicao : achado.start()])
        partes.append(tipo.value)
        contagem[tipo] += 1
        posicao = fim
    partes.append(normalizado[posicao:])
    return TextoSaneado(texto="".join(partes), achados=dict(contagem))
