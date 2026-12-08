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
- CPF e CNPJ numéricos com pontuação (`NNN.NNN.NNN-NN`) são mascarados sempre; sem ela, só se os
  dígitos verificadores fecham, para não confundir número de pedido com documento.
- Qualquer sequência de oito ou mais dígitos, separados ou não por espaço, pontuação comum, `,`,
  `*`, `|` ou ponto médio, que não seja documento, vira telefone, mesmo colada em letra, `_` ou `+`.
  Falsos positivos conhecidos: valor como `R$ 12.345.678,90`, data completa (que pode ser
  nascimento), CEP, código EAN, número de pedido longo e lista de números separados por vírgula.
  Acima de quinze dígitos (o máximo de um telefone internacional) vira `[numero]`.
- E-mail segue os limites do padrão para o domínio (rótulo até 63, até dez rótulos, domínio de topo
  de 2 a 24 letras). A parte local não tem limite: o início do e-mail recua até o começo da
  sequência contínua de caracteres de parte local (`[\\w.%+-]`). Achado anterior feito só desses
  caracteres (telefone, CPF ou CNPJ colado, como em `joao<telefone>xxx...@dominio`) é absorvido
  e vira um só `[email]`, sem prefixo visível; achado com outro caractere (espaço, `/`) para o
  recuo no fim dele. Custo linear: caractere recuado passa a ser do e-mail e não é revisitado.
  Número, CPF ou CNPJ colado a um `@dominio` válido vira um só `[email]`. Fica de fora só domínio
  com rótulo acima de 63 caracteres (inválido pelo padrão).
- CNPJ alfanumérico (formato em vigor, 12 posições de `0-9A-Za-z` e 2 dígitos verificadores; valor
  do caractere é o código ASCII da maiúscula menos 48, pesos do CNPJ numérico). Mascara só com
  ao menos uma letra e os verificadores certos, em duas formas:
  - máscara canônica `NN.NNN.NNN/NNNN-NN`, separadores nas posições exatas (ex.:
    `12.ABC.345/01DE-35`). Sem fronteira de dígito: dígito colado antes ou depois não esconde o
    CNPJ, e a sobra (`12.ABC.345/01DE-35<telefone>`) cai nas outras regras. Número que engoliria
    o começo do CNPJ (`<telefone> 12.ABC...`) é cortado antes dele;
  - sem pontuação, 14 caracteres seguidos, com dígito na raiz e fronteira de dígito dos dois
    lados (palavra de 14 letras e código passam).
  Qualquer outra pontuação não é CNPJ: `ingredientes-12`, `CAMISETAAZUL-01`, `NF-e 1234ABCD5678-12`
  passam intactos, e `datadenascimento-12/05/1990` tem a data inteira mascarada como telefone.
  Limites: CNPJ com espaços (`12 ABC 345 01DE 35`) e o sem pontuação colado depois de dígito não
  são reconhecidos; CNPJ canônico colado depois do domínio de um e-mail pode ter o começo engolido
  pelo domínio. Candidato rejeitado volta às demais regras (CPF, telefone).
- Idempotente: logo depois de um achado a fronteira de dígito não vale (na segunda passada ali há
  `]`), e o trecho antes de um CNPJ canônico colado a dígito é revarrido como se o CNPJ já fosse
  `[cnpj]`. Cada trecho é revarrido no máximo uma vez (custo segue linear).
- Nome e endereço não são detectáveis por padrão e ficam fora; a defesa deles é não os pôr em texto
  que sai do escopo da conta.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from enum import Enum
from typing import NamedTuple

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
# Fronteira esquerda das regras numéricas. A varredura colada a um CNPJ alfanumérico canônico
# (que termina em dígito) usa as mesmas regras sem ela, para a sobra de dígitos não ficar visível.
_ESQ = r"(?<!\d)"
_CNPJ = r"\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}(?!\d)"
# Alfanumérico: sem re.I de propósito (Unicode casaria U+212A e U+017F). Duas formas só:
# - canônica, `NN.NNN.NNN/NNNN-NN` com os separadores nas posições exatas e sem fronteira de dígito
#   (o verificador certo é exigido, então dígito colado antes ou depois não a esconde);
# - sem pontuação, 12 posições e 2 dígitos, com fronteira de dígito como o CNPJ numérico.
# Exigir letra, dígito na raiz (só sem pontuação) e verificador certo é decidido em Python
# (`_cnpj_alfa_aceito`): a regra só dá a forma, sem lookahead ilimitado.
_AN = "[0-9A-Za-z]"
_CNPJ_ALFA_CANONICO = rf"{_AN}{{2}}\.{_AN}{{3}}\.{_AN}{{3}}/{_AN}{{4}}-\d{{2}}"
_CNPJ_ALFA_PURO = rf"{_AN}{{12}}\d{{2}}(?!\d)"
_CPF = r"\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?!\d)"
# Candidato a telefone ou número longo: oito ou mais dígitos, separados só por espaço e pontuação
# comum. Fronteiras só de dígito, como no CPF: letra, `_` ou `+` colados não escondem o número.
# Traços tipográficos já viraram `-`; ficam na classe por defesa. U+00B7 é o ponto médio.
_SEPARADOR = r"[\s().\-/_,*|\u2013\u2014\u00b7]"
_NUMERO = rf"\+?\(?\d(?:{_SEPARADOR}*\d){{7,}}(?!\d)"


def _regras(esq: str, *, alfa: bool) -> re.Pattern[str]:
    alternativas = [rf"(?P<email>{_EMAIL})", rf"(?P<cnpj>{esq}{_CNPJ})"]
    if alfa:
        alternativas.append(rf"(?P<cnpj_alfa>{_CNPJ_ALFA_CANONICO}|{esq}{_CNPJ_ALFA_PURO})")
    alternativas += [rf"(?P<cpf>{esq}{_CPF})", rf"(?P<numero>{esq}{_NUMERO})"]
    return re.compile("|".join(alternativas))


_ACHADO = _regras(_ESQ, alfa=True)
# Mesmas regras sem o CNPJ alfanumérico: segunda chance de um candidato rejeitado.
_SEM_ALFA = _regras(_ESQ, alfa=False)
# Sem a fronteira esquerda: só para `match` logo depois de um CNPJ alfanumérico canônico.
_COLADO = _regras("", alfa=True)
_COLADO_SEM_ALFA = _regras("", alfa=False)
_RESTO_EMAIL = re.compile(rf"@{_ROTULO}(?:\.{_ROTULO}){{0,8}}\.[^\W\d_]{{2,24}}")
_CHAR_LOCAL = re.compile(r"[\w.%+\-]")
_SO_LOCAL = re.compile(r"[\w.%+\-]*")
_SO_CANONICO = re.compile(_CNPJ_ALFA_CANONICO)
_DIGITO = re.compile(r"\d")
_ALFANUMERICO = re.compile(rf"{_AN}|\d")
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
    primeiro = _verificador_cnpj(d[:12], _PESOS_CNPJ_1)
    segundo = _verificador_cnpj(d[:13], _PESOS_CNPJ_2)
    return d[12] == primeiro and d[13] == segundo


def _verificador_cnpj(digitos: list[int], pesos: list[int]) -> int:
    resto = sum(d * p for d, p in zip(digitos, pesos, strict=True)) % 11
    return 0 if resto < 2 else 11 - resto


_PESOS_CNPJ_1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
_PESOS_CNPJ_2 = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]


_SO_CARACTERES_DE_CNPJ_ALFA = re.compile(r"[0-9A-Za-z./\-]*")


def cnpj_alfanumerico_valido(texto: str) -> bool:
    """CNPJ alfanumérico: 12 posições `0-9A-Z` na raiz e 2 dígitos verificadores corretos.

    Aceita minúsculas e só a pontuação `.`, `/` e `-`, em qualquer posição (a posição exata dos
    separadores é exigida por quem varre o texto, não aqui). Qualquer outro caractere, inclusive
    espaço, letra acentuada e dígito que não seja ASCII, reprova. Catorze caracteres iguais
    (`00000000000000`) reprovam, como no CNPJ numérico. O valor de cada posição é o código ASCII
    da maiúscula menos 48 (dígito vale ele mesmo), com os pesos do CNPJ numérico.
    """
    if _SO_CARACTERES_DE_CNPJ_ALFA.fullmatch(texto) is None:
        return False
    c = [x.upper() for x in texto if x not in _PONTUACAO_DE_DOCUMENTO]
    if len(c) != 14 or len(set(c)) == 1 or not (c[12].isdigit() and c[13].isdigit()):
        return False
    v = [ord(x) - 48 for x in c]
    return v[12] == _verificador_cnpj(v[:12], _PESOS_CNPJ_1) and v[13] == _verificador_cnpj(
        v[:13], _PESOS_CNPJ_2
    )


def _cnpj_alfa_aceito(achado: str) -> bool:
    """Exige letra e verificador certo; sem a máscara canônica, também dígito na raiz."""
    if not any(c.isascii() and c.isalpha() for c in achado):
        return False
    if not cnpj_alfanumerico_valido(achado):
        return False
    return "." in achado or any(c.isdigit() for c in achado[:12])


def _documento(achado: str, valido: bool) -> bool:
    """Com pontuação de documento, mascara sempre; sem ela, só se os verificadores fecham."""
    return valido or any(c in _PONTUACAO_DE_DOCUMENTO for c in achado)


def _normalizar(texto: str) -> str:
    sem_formato = "".join(c for c in texto if unicodedata.category(c) != "Cf")
    return sem_formato.translate(_TRACOS)


def _numero(texto: str, inicio: int, fim: int, limite: int) -> tuple[TipoDado, int]:
    """Documento sem pontuação e com verificador errado: trata o trecho como número solto."""
    achado = _SO_NUMERO.match(texto, inicio, limite)
    if achado is not None:
        fim = max(fim, achado.end())
    longo = len(_digitos(texto[inicio:fim])) > _MAX_DIGITOS_TELEFONE
    return (TipoDado.NUMERO_LONGO if longo else TipoDado.TELEFONE), fim


def _classificar(texto: str, achado: re.Match[str], limite: int) -> tuple[TipoDado, int]:
    valor, inicio, fim = achado.group(0), achado.start(), achado.end()
    if achado.lastgroup == "email":
        return TipoDado.EMAIL, fim
    if achado.lastgroup == "cnpj_alfa":
        return TipoDado.CNPJ, fim
    if achado.lastgroup == "cnpj" and _documento(valor, cnpj_valido(valor)):
        return TipoDado.CNPJ, fim
    if achado.lastgroup == "cpf" and _documento(valor, cpf_valido(valor)):
        return TipoDado.CPF, fim
    return _numero(texto, inicio, fim, limite)


def sanear_texto(texto: str) -> TextoSaneado:
    """Troca e-mail, CNPJ, CPF e telefone por marcas e conta os achados por tipo."""
    normalizado = _normalizar(texto)
    total = len(normalizado)
    achados: list[_Achado] = []  # em ordem, sem sobreposição; o e-mail pode absorver os últimos
    busca = 0  # de onde procurar (anda além do último achado quando um candidato é rejeitado)
    colado = False  # `busca` é o fim de um achado aceito
    # Fim da varredura. Fica antes do total só ao revarrer o trecho anterior a um CNPJ canônico
    # colado a dígito: o trecho é lido como se o CNPJ já fosse `[cnpj]`, como numa segunda passada.
    limite = total
    revarrido = -1  # início do CNPJ canônico cujo trecho anterior já foi revarrido
    while True:
        achado, segunda_chance = None, _SEM_ALFA
        if colado and _ALFANUMERICO.match(normalizado, busca, limite):
            # Logo depois de um achado a fronteira de dígito não vale: na segunda passada ali há
            # `]`. Vale para a sobra de dígitos do CNPJ canônico e para candidato que começa em
            # letra colado a número já mascarado.
            achado, segunda_chance = _COLADO.match(normalizado, busca, limite), _COLADO_SEM_ALFA
        if achado is None:
            achado, segunda_chance = _ACHADO.search(normalizado, busca, limite), _SEM_ALFA
        if achado is None:
            if limite == total:
                break
            busca, limite = limite, total
            colado = bool(achados) and achados[-1].fim == busca
            continue
        if achado.lastgroup == "cnpj_alfa":
            if not _cnpj_alfa_aceito(achado.group(0)):
                rejeitado = achado.start()
                achado = segunda_chance.match(normalizado, rejeitado, limite)
                if achado is None:
                    busca, colado = rejeitado + 1, False
                    continue
            elif (
                limite == total
                and achado.start() != revarrido
                and achado.start() > (posicao := achados[-1].fim if achados else 0)
                and _DIGITO.match(normalizado, achado.start() - 1)
            ):
                # Revarre desde o último achado aceito, inclusive candidatos já rejeitados: com o
                # CNPJ no lugar, a fronteira final deles muda.
                revarrido = limite = achado.start()
                busca, colado = posicao, bool(achados)
                continue
        inicio = achado.start()
        tipo, fim = _classificar(normalizado, achado, limite)
        if (
            limite == total
            and achado.lastgroup != "email"
            and (dentro := _canonico_dentro(normalizado, inicio, fim)) is not None
        ):
            # Número que engole o começo de um CNPJ canônico (`...0062.36T.L76/24ST-70`): corta
            # o número antes do CNPJ e revarre o trecho, para a raiz não ficar visível.
            revarrido = limite = dentro
            busca = posicao = achados[-1].fim if achados else 0
            colado = bool(achados)
            continue
        if tipo is not TipoDado.EMAIL and (resto := _RESTO_EMAIL.match(normalizado, fim, limite)):
            tipo, fim = TipoDado.EMAIL, resto.end()
        if tipo is TipoDado.EMAIL:
            inicio = _recuar_parte_local(normalizado, inicio, achados)
            achados.append(_Achado(inicio, fim, tipo, toda_local=False))
        else:
            toda_local = _SO_LOCAL.fullmatch(normalizado, inicio, fim) is not None
            achados.append(_Achado(inicio, fim, tipo, toda_local))
        busca, colado = fim, True
    partes: list[str] = []
    posicao = 0
    for item in achados:
        partes += [normalizado[posicao : item.inicio], item.tipo.value]
        posicao = item.fim
    partes.append(normalizado[posicao:])
    contagem = Counter(item.tipo for item in achados)
    return TextoSaneado(texto="".join(partes), achados=dict(contagem))


def _canonico_dentro(texto: str, inicio: int, fim: int) -> int | None:
    """Início do primeiro CNPJ alfanumérico canônico aceito que começa dentro de `(inicio, fim)`.

    Custo proporcional a `fim - inicio`: cada busca anda uma posição e a forma tem 18 caracteres.
    """
    posicao = inicio + 1
    while (candidato := _SO_CANONICO.search(texto, posicao, fim + 17)) is not None:
        if candidato.start() >= fim:
            return None
        if _cnpj_alfa_aceito(candidato.group(0)):
            return candidato.start()
        posicao = candidato.start() + 1
    return None


class _Achado(NamedTuple):
    inicio: int
    fim: int
    tipo: TipoDado
    toda_local: bool  # todos os caracteres podem estar na parte local de um e-mail


def _recuar_parte_local(texto: str, inicio: int, achados: list[_Achado]) -> int:
    """Recua o início do e-mail até o começo da sequência contínua de caracteres de parte local.

    Achado anterior feito só de caracteres de parte local (telefone, CPF ou CNPJ sem pontuação
    estranha) é absorvido: sai da lista e o e-mail cobre o trecho inteiro, sem deixar prefixo
    visível. Achado com outro caractere (espaço, `/`, `@`) para o recuo no fim dele, e o trecho
    entre os dois continua coberto. Linear: cada caractere recuado passa a ser do e-mail e nunca é
    revisitado, porque um e-mail tem `@` e nunca é absorvido.
    """
    while True:
        piso = achados[-1].fim if achados else 0
        while inicio > piso and _CHAR_LOCAL.match(texto, inicio - 1):
            inicio -= 1
        if inicio > piso or not achados or not achados[-1].toda_local:
            return inicio
        inicio = achados.pop().inicio
