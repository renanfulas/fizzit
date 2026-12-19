"""Saneamento de dado pessoal em texto livre (ADR-11, ADR-85, ADR-106).

Regra pura, sem banco, rede, relógio nem chave, na camada `base` para `conversas`, `kernel`,
`efeitos` e `observabilidade` a usarem em log, trace e texto de exibição. Troca e-mail, CNPJ, CPF e
telefone por marcas fixas (`[email]`, `[cnpj]`, `[cpf]`, `[telefone]`), segredo e token por
`[segredo]`, IP v4 e v6 por `[ip]` e número de cartão que o saneador não uniu por `[cartao]`, e
tira de toda URL a credencial, a query e o fragmento. Devolve também só a contagem por tipo, nunca o
valor achado. Não vale para o registro de decisão: a ADR-34 manda guardá-lo cifrado, não saneado.

Complementa `observabilidade`, que filtra atributo de span por lista de permissão e mascara valor
suspeito, mas não limpa texto livre de conversa. Id técnico (hash, UUID, txid) vai em atributo
estruturado com lista de permissão (ADR-85), não em texto livre saneado: aqui ele pode virar
`[cnpj]` ou `[telefone]`. Segredo, URL e IP ficam em `saneamento_estruturado.py` (limites e
ordem das passadas no docstring dele); cartão usa `contracts.privacidade` (ADR-95, ADR-106).

Ordem de cada rodada: cartão que as outras regras cortariam (`achar_cartoes` do contrato,
`_proteger_cartoes`); segredo, URL e IP v4 (`saneamento_estruturado`); as regras numéricas e de
e-mail abaixo; IP v6. Cartão que as regras numéricas já esconderiam inteiro continua `[numero]` ou
`[telefone]`; o que elas não unem (preenchimento hangul, braille) ou que IP, segredo ou número
vizinho cortaria vira `[cartao]` com a cadeia de dígitos colada a ele. A rodada se repete enquanto o
texto mudar (até quatro), e isso torna o resultado idempotente.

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
  de 2 a 24 letras). A parte local aceita letras e dígitos Unicode, o ponto e o `atext` da RFC 5322
  (`!#$%&'*+/=?^_`{|}~-`, inclusive o apóstrofo de `o'hara`) e não tem limite: o início do e-mail
  recua até o começo da sequência contínua desses caracteres. Achado anterior feito só deles
  (telefone, CPF ou CNPJ colado, inclusive o canônico, como em `joao<telefone>xxx...@dominio`) é
  absorvido e vira um só `[email]`, sem prefixo visível; achado com outro caractere (espaço) para o
  recuo no fim dele. Custo linear: caractere recuado passa a ser do e-mail e não é revisitado.
  Número, CPF ou CNPJ colado a um `@dominio` válido vira um só `[email]`, e um `@dominio` colado
  logo depois de um e-mail estende a mesma marca. CNPJ alfanumérico que começa dentro do domínio
  (`<email>12.ABC.345/01DE-35`, cujo `12.ABC` o domínio engoliria) estende o `[email]` até o fim
  do CNPJ. Ficam inteiros (sem máscara) e-mails fora do padrão comum: parte local entre aspas,
  comentário entre parênteses, literal de IP no domínio, `@` e `.` de largura total e domínio com
  mais de dez rótulos ou rótulo acima de 63 caracteres.
- CNPJ alfanumérico (formato em vigor, 12 posições de `0-9A-Za-z` e 2 dígitos verificadores; valor
  do caractere é o código ASCII da maiúscula menos 48, pesos do CNPJ numérico). Mascara só com
  ao menos uma letra e os verificadores certos, em três formas:
  - máscara canônica `NN.NNN.NNN/NNNN-NN`, separadores nas posições exatas (ex.:
    `12.ABC.345/01DE-35`), e a mesma com um espaço entre os grupos (`12 ABC 345 01DE 35`, que
    também exige dígito na raiz). Sem fronteira: dígito ou letra colado antes ou depois não esconde
    o CNPJ, e a sobra (`12.ABC.345/01DE-35<telefone>`) cai nas outras regras;
  - sem pontuação, com dígito na raiz, dentro de uma sequência alfanumérica (letras e dígitos
    ASCII seguidos): a sequência inteira vira `[cnpj]` (fail-closed, sem sobra parcial) quando
    alguma janela de 14 caracteres que fecha tem antes dela só `letras + dígitos` ou depois dela
    só `dígitos + letras` (basta um lado). Cobre CNPJ colado a palavra (`cnpj<cnpj>`,
    `<cnpj>obrigado`), a dígitos ou telefone sem separador, a trecho misto de um lado só
    (`1x<cnpj>`, `<cnpj>z2w`), colado por caractere invisível (que some na normalização) e dois
    CNPJs colados. Oito dígitos seguidos, ou dígitos no fim que começam um número com separador,
    contam como borda (viram número). Limite: CNPJ entre trechos que misturam letras e dígitos
    dos dois lados ao mesmo tempo (`x1y<cnpj>z2w`, como no meio de um hash) fica visível; com
    três caracteres `[a-z0-9]` aleatórios de cada lado, cerca de 16% dos casos; a taxa sobe com o
    contexto (4% com 2, 59% com 6, 87% com 10 caracteres de cada lado) e dois caracteres de cada
    lado já bastam (taxas no README).
  Número, CPF ou CNPJ numérico que engoliria o começo de um CNPJ alfanumérico (`<telefone>
  12.ABC...`, `(DD) NNNNN-NNNN<cnpj>`) é cortado antes dele, e a sobra até o último dígito
  continua mascarada com o tipo original, mesmo com menos de oito dígitos.
  Qualquer outra pontuação não é CNPJ: `ingredientes-12`, `CAMISETAAZUL-01`, `NF-e 1234ABCD5678-12`
  passam intactos, e `datadenascimento-12/05/1990` tem a data inteira mascarada como telefone.
  Limites: SKU ou código isolado de 14 caracteres com verificador certo por acaso vira `[cnpj]`
  (cerca de 1 em 120 dos que têm letra e terminam em dois dígitos); outros separadores (tabulação,
  dois espaços, mistura de `.` e espaço) não são reconhecidos. Candidato rejeitado volta às demais
  regras (CPF, telefone).
- Idempotente: logo depois de um achado a fronteira não vale (na segunda passada ali há `]`), e o
  trecho antes de um CNPJ em forma fixa colado a dígito é revarrido como se o CNPJ já fosse
  `[cnpj]`. Cada trecho é revarrido no máximo uma vez, e cada sequência alfanumérica é avaliada no
  máximo uma vez por limite de varredura (custo segue linear).
- Nome e endereço não são detectáveis por padrão e ficam fora; a defesa deles é não os pôr em texto
  que sai do escopo da conta.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter
from enum import Enum
from itertools import accumulate, chain
from operator import mul
from typing import NamedTuple

from pydantic import BaseModel, ConfigDict

from contracts.privacidade import achar_cartoes
from core.base.dominio.saneamento_estruturado import (
    MARCA_IP,
    MARCA_SEGREDO,
    MARCA_URL,
    mascarar_estruturado,
    mascarar_ipv6,
)


class TipoDado(Enum):
    """Tipo de dado pessoal achado; o valor é a marca que entra no texto."""

    EMAIL = "[email]"
    CNPJ = "[cnpj]"
    CPF = "[cpf]"
    TELEFONE = "[telefone]"
    NUMERO_LONGO = "[numero]"
    SEGREDO = MARCA_SEGREDO
    IP = MARCA_IP
    CARTAO = "[cartao]"
    # Nome do tipo na contagem: a URL não ganha marca, só perde credencial, query e fragmento.
    URL = MARCA_URL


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
# alternativa: e-mail (que engole os dígitos da parte local), CNPJ alfanumérico, CNPJ, CPF e, por
# fim, número solto. Varredura única impede que uma regra corte o achado de outra e mantém o
# resultado idempotente. Cada repetição tem limite, para o custo ficar linear no tamanho da entrada.
# Parte local: letras e dígitos Unicode, o ponto e o `atext` da RFC 5322 (`!#$%&'*+/=?^_`{|}~-`).
_CLASSE_LOCAL = r"[\w.!#$%&'*+/=?^`{|}~\-]"
_LOCAL = rf"{_CLASSE_LOCAL}{{1,64}}"
_ROTULO = r"[\w\-]{1,63}"
_EMAIL = rf"{_LOCAL}@{_ROTULO}(?:\.{_ROTULO}){{0,8}}\.[^\W\d_]{{2,24}}"
_CNPJ = r"\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}(?!\d)"
# Alfanumérico: sem re.I de propósito (Unicode casaria U+212A e U+017F). Três formas:
# - fixas de 18 caracteres, sem fronteira (o verificador certo é exigido, então o que vem colado
#   antes ou depois não as esconde): a canônica `NN.NNN.NNN/NNNN-NN`, separadores nas posições
#   exatas, e a com espaços `NN NNN NNN NNNN NN` (um espaço comum entre os grupos);
# - sem pontuação: alguma janela de 14 caracteres dentro de uma sequência alfanumérica. A regra só
#   acha o começo da sequência (`_GATILHO_PURO`); as janelas são testadas em `_Sequencias`.
# Exigir letra, dígito na raiz (menos na canônica) e verificador certo é decidido em Python
# (`_cnpj_alfa_aceito`): a regra só dá a forma, sem lookahead ilimitado.
_AN = "[0-9A-Za-z]"
_CNPJ_ALFA_CANONICO = rf"{_AN}{{2}}\.{_AN}{{3}}\.{_AN}{{3}}/{_AN}{{4}}-[0-9]{{2}}"
_CNPJ_ALFA_ESPACOS = rf"{_AN}{{2}} {_AN}{{3}} {_AN}{{3}} {_AN}{{4}} [0-9]{{2}}"
_CNPJ_ALFA_FIXO = rf"{_CNPJ_ALFA_CANONICO}|{_CNPJ_ALFA_ESPACOS}"
# Começo de sequência alfanumérica com ao menos 14 caracteres: os dígitos e a primeira letra.
_GATILHO_PURO = rf"(?={_AN}{{14}})[0-9]*[A-Za-z]"
# Janela candidata: letra e dígito entre as 12 primeiras posições e dois dígitos no fim.
_JANELA = re.compile(
    rf"(?=(?=[0-9]{{0,11}}[A-Za-z])(?=[A-Za-z]{{0,11}}[0-9])({_AN}{{12}}[0-9]{{2}}))"
)
_CPF = r"\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?!\d)"
# Candidato a telefone ou número longo: oito ou mais dígitos, separados só por espaço e pontuação
# comum. Fronteiras só de dígito, como no CPF: letra, `_` ou `+` colados não escondem o número.
# Traços tipográficos já viraram `-`; ficam na classe por defesa. U+00B7 é o ponto médio.
_SEPARADOR = r"[\s().\-/_,*|\u2013\u2014\u00b7]"
_NUMERO = rf"\+?\(?\d(?:{_SEPARADOR}*\d){{7,}}(?!\d)"


def _regras(*, colado: bool, alfa: bool) -> re.Pattern[str]:
    # Fora de um achado, as regras numéricas pedem fronteira de dígito e o CNPJ sem pontuação, o
    # começo da sequência alfanumérica. Logo depois de um achado (`colado`) elas não valem: na
    # segunda passada ali há `]`. As variantes coladas só são usadas com `match` numa posição.
    esq = "" if colado else r"(?<!\d)"
    puro = _GATILHO_PURO if colado else rf"(?<!{_AN}){_GATILHO_PURO}"
    alternativas = [rf"(?P<email>{_EMAIL})"]
    if alfa:
        alternativas.append(rf"(?P<cnpj_alfa>(?P<fixo>{_CNPJ_ALFA_FIXO})|{puro})")
    alternativas += [
        rf"(?P<cnpj>{esq}{_CNPJ})",
        rf"(?P<cpf>{esq}{_CPF})",
        rf"(?P<numero>{esq}{_NUMERO})",
    ]
    return re.compile("|".join(alternativas))


_ACHADO = _regras(colado=False, alfa=True)
# Mesmas regras sem o CNPJ alfanumérico: segunda chance de um candidato rejeitado.
_SEM_ALFA = _regras(colado=False, alfa=False)
_COLADO = _regras(colado=True, alfa=True)
_COLADO_SEM_ALFA = _regras(colado=True, alfa=False)
_RESTO_EMAIL = re.compile(rf"@{_ROTULO}(?:\.{_ROTULO}){{0,8}}\.[^\W\d_]{{2,24}}")
_CHAR_LOCAL = re.compile(_CLASSE_LOCAL)
_SO_LOCAL = re.compile(rf"{_CLASSE_LOCAL}*")
_SO_FIXO = re.compile(_CNPJ_ALFA_FIXO)
_DIGITO = re.compile(r"\d")
_ALFANUMERICO = re.compile(rf"{_AN}|\d")
_UM_AN = re.compile(_AN)
_SEQUENCIA = re.compile(rf"{_AN}*")
# Bordas usadas por `_Sequencias`: trecho de oito dígitos ou mais e trocas entre dígito e letra.
_OITO_DIGITOS = re.compile("[0-9]{8,}")
_DIGITO_LETRA = re.compile("(?<=[0-9])[A-Za-z]")
_LETRA_DIGITO = re.compile("(?<=[A-Za-z])[0-9]")
_TAMANHO_PURO = 14
_SO_NUMERO = re.compile(_NUMERO)
_MAX_DIGITOS_TELEFONE = 15
_MIN_DIGITOS_NUMERO = 8  # o mesmo mínimo de `_NUMERO`
_PONTUACAO_DE_DOCUMENTO = frozenset("./-")
_TAMANHO_FIXO = 18
_GRUPOS_NUMERICOS = frozenset({"cnpj", "cpf", "numero"})
_SEM_JANELA = 1 << 62  # maior que qualquer posição
_CPF_FORMATADO = re.compile(r"\d{3}\.\d{3}\.\d{3}-")
_DIGITO_POR_RESTO = tuple(0 if resto < 2 else 11 - resto for resto in range(11))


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
    """Exige letra e verificador certo; fora da máscara canônica, também dígito na raiz.

    Aceita a forma com espaços entre os grupos: os espaços saem antes da validação.
    """
    if not any(c.isascii() and c.isalpha() for c in achado):
        return False
    compacto = achado.replace(" ", "")
    if not cnpj_alfanumerico_valido(compacto):
        return False
    return "/" in achado or any(c.isdigit() for c in compacto[:12])


class _Sequencias:
    """Decide se um trecho de sequência alfanumérica contém CNPJ sem pontuação.

    Um trecho `[x, b)` (de `x` até o fim da sequência) vira `[cnpj]` inteiro se alguma janela
    aceita começa depois de um prefixo `letras + dígitos` ou acaba antes de um sufixo `dígitos +
    letras` (fail-closed: basta um lado limpo). Assim um CNPJ colado a palavra, número, telefone,
    outro CNPJ ou a um trecho misto de um lado só (`1x<cnpj>`, `<cnpj>z2w`) some inteiro; só fica
    visível o que tem trecho misto dos dois lados (`x1y<cnpj>z2w`, como no meio de um hash).

    Oito dígitos seguidos ou mais viram número se a sequência não for CNPJ; por isso contam como
    borda do prefixo e do sufixo (na segunda passada ali haverá `[telefone]`). Isso mantém a regra
    idempotente: um trecho entre marcas só é aceito se a sequência inteira já seria.

    Janelas aceitas, trechos de oito dígitos e trocas entre letra e dígito são calculados uma vez
    por sequência e guardados, com a resposta por janela; cada avaliação seguinte dentro da mesma
    sequência custa uma busca binária, para o custo total ficar linear.
    """

    def __init__(self, texto: str) -> None:
        self._texto = texto
        self._chave = (-1, -1, -1)  # início, fim e limite da sequência guardada
        self._fim_efetivo = -1
        self._aceitas: list[int] = []
        self._inicios_longos: list[int] = []
        self._fins_longos: list[int] = []
        self._digito_letra: list[int] = []  # letra logo depois de dígito
        self._letra_digito: list[int] = []  # dígito logo depois de letra
        self._ultimo_sufixo_ok = -1  # índice da última janela com sufixo `dígitos + letras`
        self._menor_inicio_ok: list[int] = [_SEM_JANELA]

    def cnpj_ate(self, x: int, limite: int) -> int | None:
        """Fim da sequência se o trecho que começa em `x` deve virar `[cnpj]`; senão `None`."""
        fim = self._cobrir(x, limite)
        indice = bisect_left(self._aceitas, x)
        if indice == len(self._aceitas):
            return None
        # Basta uma janela adiante de `x` com o sufixo certo, ou com o prefixo certo a partir de
        # `x`; as duas respostas saem das tabelas de `_guardar` por busca binária.
        if self._ultimo_sufixo_ok >= indice or self._menor_inicio_ok[indice] <= x:
            return fim
        return None

    def janela_aceita(self, de: int, ate: int, limite: int) -> int | None:
        """Início da primeira janela aceita que começa em `[de, ate)`, na sequência de `de`."""
        self._cobrir(de, limite)
        indice = bisect_left(self._aceitas, de)
        if indice < len(self._aceitas) and self._aceitas[indice] < ate:
            return self._aceitas[indice]
        return None

    def _cobrir(self, x: int, limite: int) -> int:
        """Garante as tabelas da sequência que contém `x` e devolve o fim dela."""
        inicio, fim, guardado = self._chave
        if not (guardado == limite and inicio <= x < fim):
            fim = _fim_sequencia(self._texto, x, limite)
            self._guardar(x, fim, limite)
        return fim

    def _guardar(self, inicio: int, fim: int, limite: int) -> None:
        texto = self._texto
        self._chave = (inicio, fim, limite)
        # CNPJ em forma fixa que começa nos dois últimos caracteres (`...zA12.ABC.345/01DE-35`)
        # vira marca: o sufixo é medido até antes dele, como na segunda passada.
        self._fim_efetivo = fim if _estender_fixo(texto, fim, limite) == fim else fim - 2
        self._aceitas = _janelas_aceitas(texto, inicio, fim)
        self._ultimo_sufixo_ok = -1
        self._menor_inicio_ok = [_SEM_JANELA]
        if not self._aceitas:
            return
        longos = [m.span() for m in _OITO_DIGITOS.finditer(texto, inicio, fim)]
        # Dígitos no fim da sequência que começam um número continuado por separador
        # (`...B496/48.769`) também viram marca na segunda passada: contam como trecho longo.
        comeco = fim
        while (
            comeco > inicio
            and fim - comeco < _MIN_DIGITOS_NUMERO
            and _DIGITO.match(texto, comeco - 1)
        ):
            comeco -= 1
        if comeco < fim and fim - comeco < _MIN_DIGITOS_NUMERO:
            numero = _SO_NUMERO.match(texto, comeco, limite)
            if numero is not None and numero.end() > fim:
                longos.append((comeco, fim))
        self._inicios_longos = [p for p, _ in longos]
        self._fins_longos = [q for _, q in longos]
        self._digito_letra = [m.start() for m in _DIGITO_LETRA.finditer(texto, inicio, fim)]
        self._letra_digito = [m.start() for m in _LETRA_DIGITO.finditer(texto, inicio, fim)]
        # Por janela, o que não depende de `x`: se o sufixo é `dígitos + letras` e a partir de que
        # `x` o prefixo é `letras + dígitos`. `_menor_inicio_ok[i]` guarda o menor desses `x` entre
        # as janelas de índice `i` em diante.
        for indice, s in enumerate(self._aceitas):
            if self._sufixo_ok(s + _TAMANHO_PURO, self._fim_efetivo):
                self._ultimo_sufixo_ok = indice
        menores = [_SEM_JANELA] * (len(self._aceitas) + 1)
        for indice in range(len(self._aceitas) - 1, -1, -1):
            menores[indice] = min(self._inicio_ok(self._aceitas[indice]), menores[indice + 1])
        self._menor_inicio_ok = menores

    def _inicio_ok(self, s: int) -> int:
        """Menor `x` com que `[z, s)` é `letras + dígitos`, sendo `z = max(x, borda)`.

        A borda é o fim do último trecho longo antes de `s` (trecho longo que contém `s` deixa o
        prefixo vazio: o número e o CNPJ são uma coisa só). O prefixo é certo quando não há letra
        logo depois de dígito em `(z, s)`, isto é, quando a última delas antes de `s` não passa de
        `z`. Devolve `-1` se qualquer `x` serve.
        """
        borda = -1
        j = bisect_left(self._inicios_longos, s) - 1
        if j >= 0:
            borda = min(self._fins_longos[j], s)
        k = bisect_left(self._digito_letra, s) - 1
        ultima = self._digito_letra[k] if k >= 0 else -1
        return -1 if ultima <= borda else ultima

    def _sufixo_ok(self, e: int, fim: int) -> bool:
        """`[e, z)` é `dígitos + letras`, com `z` no fim ou no começo do próximo trecho longo."""
        z = fim
        j = bisect_right(self._fins_longos, e)
        if j < len(self._fins_longos):
            z = min(z, max(self._inicios_longos[j], e))
        k = bisect_right(self._letra_digito, e)
        return k == len(self._letra_digito) or self._letra_digito[k] >= z


def _janelas_aceitas(texto: str, inicio: int, fim: int) -> list[int]:
    """Inícios, em ordem, das janelas de 14 caracteres em `[inicio, fim)` que são CNPJ aceito.

    A regra `_JANELA` só para onde há letra e dígito na raiz e dois dígitos no fim (o que também
    exclui catorze caracteres iguais); o verificador é conferido em Python. Para o custo ficar
    proporcional a `fim - inicio` mesmo com uma janela candidata por posição, as somas ponderadas
    saem de somas prefixas: com valor `v[k]` e peso `a - k` num bloco `[p, q)`, a soma é
    `a * (P0[q] - P0[p]) - (P1[q] - P1[p])`, com `P0` somando `v[k]` e `P1` somando `k * v[k]`.
    Os pesos do CNPJ são `5..2` e `9..2` (primeiro verificador) e `6..2` e `9..2` (segundo).
    """
    janelas = _JANELA.finditer(texto, inicio, fim)
    primeira = next(janelas, None)
    if primeira is None:
        return []
    v = [b - 48 for b in texto[inicio:fim].upper().encode("ascii")]
    p0 = [0, *accumulate(v)]
    p1 = [0, *accumulate(map(mul, range(len(v)), v))]
    digito = _DIGITO_POR_RESTO  # verificador esperado por resto da divisão por 11
    aceitas: list[int] = []
    for janela in chain((primeira,), janelas):
        s = janela.start() - inicio
        a, b, c, d = p0[s], p0[s + 4], p0[s + 5], p0[s + 12]
        q, r, t, u = p1[s], p1[s + 4], p1[s + 5], p1[s + 12]
        primeiro = (5 + s) * (b - a) - (r - q) + (13 + s) * (d - b) - (u - r)
        if v[s + 12] != digito[primeiro % 11]:
            continue
        segundo = (6 + s) * (c - a) - (t - q) + (14 + s) * (p0[s + 13] - c) - (p1[s + 13] - t)
        if v[s + 13] == digito[segundo % 11]:
            aceitas.append(janela.start())
    return aceitas


def _fim_sequencia(texto: str, inicio: int, limite: int) -> int:
    sequencia = _SEQUENCIA.match(texto, inicio, limite)
    return sequencia.end() if sequencia is not None else inicio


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
    if achado.lastgroup == "cnpj" and _documento(valor, cnpj_valido(valor)):
        return TipoDado.CNPJ, fim
    if achado.lastgroup == "cpf" and _documento(valor, cpf_valido(valor)):
        return TipoDado.CPF, fim
    return _numero(texto, inicio, fim, limite)


_RODADAS = 4  # teto das rodadas; a segunda confere o que a primeira expôs e quase sempre acaba aí


def sanear_texto(texto: str) -> TextoSaneado:
    """Troca dado pessoal e segredo por marcas, limpa URL e conta os achados por tipo.

    As regras de segredo, URL e IP rodam antes das numéricas e, por isso, uma marca numérica pode
    expor um IP (`12::ffff:192.0.2.1` seguido de dígitos vira `12::ffff:[numero]`). Enquanto a
    rodada mudar o texto, ela se repete, até `_RODADAS`: o resultado é idempotente e a contagem soma
    o que cada rodada achou.
    """
    atual = _normalizar(texto)
    contagem: Counter[TipoDado] = Counter()
    for _ in range(_RODADAS):
        proximo, achados = _rodada(atual)
        contagem.update(achados)
        if proximo == atual:
            break
        atual = proximo
    return TextoSaneado(texto=atual, achados=dict(contagem))


def _rodada(texto: str) -> tuple[str, Counter[TipoDado]]:
    texto, protegidos, varridos = _proteger_cartoes(texto)
    estruturado = mascarar_estruturado(texto)
    normalizado = estruturado.texto
    # A varredura feita para decidir o cartão vale se nada mudou o texto depois dela.
    achados = varridos if varridos is not None and normalizado == texto else _varrer(normalizado)
    partes: list[str] = []
    posicao = 0
    for item in achados:
        partes += [normalizado[posicao : item.inicio], item.tipo.value]
        posicao = item.fim
    partes.append(normalizado[posicao:])
    contagem = Counter(item.tipo for item in achados)
    montado, ipv6 = mascarar_ipv6("".join(partes))
    extras = {
        TipoDado.SEGREDO: estruturado.segredos,
        TipoDado.IP: estruturado.ips + ipv6,
        TipoDado.URL: estruturado.urls,
        TipoDado.CARTAO: protegidos,
    }
    contagem.update({tipo: quantos for tipo, quantos in extras.items() if quantos})
    return montado, contagem


def _varrer(normalizado: str) -> list[_Achado]:
    """Achados de e-mail, documento e número, em ordem e sem sobreposição."""
    total = len(normalizado)
    achados: list[_Achado] = []  # em ordem, sem sobreposição; o e-mail pode absorver os últimos
    busca = 0  # de onde procurar (anda além do último achado quando um candidato é rejeitado)
    colado = False  # `busca` é o fim de um achado aceito, ou o começo de um CNPJ já achado
    # Fim da varredura. Fica antes do total só ao revarrer o trecho anterior a um CNPJ em forma fixa
    # colado a dígito: o trecho é lido como se o CNPJ já fosse `[cnpj]`, como numa segunda passada.
    limite = total
    revarrido = -1  # início do CNPJ cujo trecho anterior já foi revarrido
    sequencias = _Sequencias(normalizado)
    while True:
        achado, segunda_chance = None, _SEM_ALFA
        if colado and _ALFANUMERICO.match(normalizado, busca, limite):
            # Logo depois de um achado a fronteira não vale: na segunda passada ali há `]`. Vale
            # para a sobra de dígitos do CNPJ e para candidato colado a número já mascarado.
            achado, segunda_chance = _COLADO.match(normalizado, busca, limite), _COLADO_SEM_ALFA
        if achado is None:
            achado, segunda_chance = _ACHADO.search(normalizado, busca, limite), _SEM_ALFA
        if achado is None:
            if limite == total:
                break
            # Fim do trecho revarrido: o CNPJ que o cortou começa em `limite` e é lido como colado.
            busca, limite, colado = limite, total, True
            continue
        inicio = achado.start()
        posicao = achados[-1].fim if achados else 0
        if achado.lastgroup == "cnpj_alfa":
            trecho: tuple[int, int] | None = None
            if achado.group("fixo") is not None:
                if _cnpj_alfa_aceito(achado.group(0)):
                    trecho = achado.span()
            elif (fim_sequencia := sequencias.cnpj_ate(inicio, limite)) is not None:
                trecho = (inicio, _estender_fixo(normalizado, fim_sequencia, limite))
            if trecho is None:
                achado = segunda_chance.match(normalizado, inicio, limite)
                if achado is None:
                    busca, colado = inicio + 1, False
                    continue
                tipo, fim = _classificar(normalizado, achado, limite)
            elif (
                limite == total
                and trecho[0] != revarrido
                and trecho[0] > posicao
                and _DIGITO.match(normalizado, trecho[0] - 1)
            ):
                # Forma fixa colada a dígito: revarre desde o último achado aceito, inclusive
                # candidatos já rejeitados: com o CNPJ no lugar, a fronteira final deles muda.
                revarrido = limite = trecho[0]
                busca, colado = posicao, bool(achados)
                continue
            else:
                tipo, fim = TipoDado.CNPJ, trecho[1]
        else:
            tipo, fim = _classificar(normalizado, achado, limite)
        if tipo is not TipoDado.EMAIL and achado.lastgroup in _GRUPOS_NUMERICOS:
            dentro = _alfa_dentro(normalizado, inicio, fim, limite, sequencias)
            if dentro is not None:
                # Número que engole o começo de um CNPJ alfanumérico (`<telefone> 12.ABC...`,
                # `(DD) NNNNN-NNNN<cnpj>`): corta o número antes do CNPJ. A sobra até o último
                # dígito continua mascarada com o tipo original, mesmo curta: é pedaço de número.
                corte = _depois_do_ultimo_digito(normalizado, inicio, dentro)
                if _CPF_FORMATADO.match(normalizado, inicio, dentro):
                    tipo = TipoDado.CPF  # `<cpf formatado><cnpj>`: o CPF perde só o verificador
                elif tipo in (TipoDado.TELEFONE, TipoDado.NUMERO_LONGO):
                    longo = len(_digitos(normalizado[inicio:corte])) > _MAX_DIGITOS_TELEFONE
                    tipo = TipoDado.NUMERO_LONGO if longo else TipoDado.TELEFONE
                toda_local = _SO_LOCAL.fullmatch(normalizado, inicio, corte) is not None
                achados.append(_Achado(inicio, corte, tipo, toda_local))
                busca, colado = dentro, True
                continue
        if tipo is not TipoDado.EMAIL and (resto := _RESTO_EMAIL.match(normalizado, fim, limite)):
            tipo, fim = TipoDado.EMAIL, resto.end()
        if tipo is TipoDado.EMAIL:
            fim = _estender_email(normalizado, inicio, fim, limite, sequencias)
            while (resto := _RESTO_EMAIL.match(normalizado, fim, limite)) is not None:
                # `@dominio` colado logo depois do e-mail entra na mesma marca.
                fim = _estender_email(normalizado, inicio, resto.end(), limite, sequencias)
            inicio = _recuar_parte_local(normalizado, inicio, achados)
            achados.append(_Achado(inicio, fim, tipo, toda_local=False))
        else:
            toda_local = _SO_LOCAL.fullmatch(normalizado, inicio, fim) is not None
            achados.append(_Achado(inicio, fim, tipo, toda_local))
        busca, colado = fim, True
    return achados


# Trecho em que um número de cartão pode estar: dígitos, espaço e os separadores ASCII que o
# contrato junta (`-./_`), mais todo caractere fora do ASCII (o contrato também junta traços,
# preenchimentos e marcas de formato Unicode). Qualquer outro caractere ASCII (letra, `:`, `,`, `[`)
# separa o número, então o cartão nunca atravessa o limite do trecho.
_QUALQUER_DIGITO = re.compile(r"\d")
_TRECHO_DE_CARTAO = re.compile(r"[0-9\s\-./_\u0080-\U0010ffff]{13,}+")


def _proteger_cartoes(texto: str) -> tuple[str, int, list[_Achado] | None]:
    """Troca por `[cartao]` o número de cartão que as outras regras cortariam (ADR-95, ADR-106).

    Roda no começo da rodada, antes de IP e segredo, e usa `achar_cartoes` do contrato só nos
    trechos com tamanho para ter um cartão (13 dígitos): o recorte evita pagar o custo do contrato
    por grupo de dígitos em texto cheio de números curtos separados por `:` ou `,`. Cartão que as
    regras numéricas já esconderiam inteiro, como um só número (`[numero]`, `[telefone]`, e CPF e
    CNPJ que tenham forma de cartão), não muda: o saneador anterior os classificava assim. O que
    sobra é cartão com separador que elas não unem (preenchimento hangul, braille em branco,
    marca combinante, traço Unicode) ou que um IP, um segredo ou um número vizinho cortaria; esse
    sai inteiro como `[cartao]`, junto da cadeia de dígitos a que está colado, antes de qualquer
    outra regra tocar nele.
    """
    trechos = [
        m
        for m in _TRECHO_DE_CARTAO.finditer(texto)
        if len(_QUALQUER_DIGITO.findall(m.group())) >= 13
    ]
    if not trechos:
        return texto, 0, None
    cobertos = _varrer(texto)
    inicios = [a.inicio for a in cobertos]
    cartoes: list[tuple[int, int]] = []
    for trecho in trechos:
        # Trecho todo dentro do que as regras numéricas já esconderiam: o contrato não é consultado.
        if _digitos_cobertos(texto, trecho.start(), trecho.end(), inicios, cobertos):
            continue
        deslocamento = trecho.start()
        cartoes += [
            (deslocamento + c.inicio, deslocamento + c.fim) for c in achar_cartoes(trecho.group(0))
        ]
    if not cartoes:
        return texto, 0, cobertos
    cadeias: list[tuple[int, int]] = []
    piso = 0
    for inicio, fim in cartoes:
        if inicio < piso:
            continue  # já dentro da cadeia de dígitos de um cartão anterior
        inicio, fim = _cadeia_de_digitos(texto, inicio, fim, piso)
        piso = fim
        # Todo dígito dela dentro do que as regras numéricas já esconderiam: fica como estava.
        if not _digitos_cobertos(texto, inicio, fim, inicios, cobertos):
            cadeias.append((inicio, fim))
    if not cadeias:
        return texto, 0, cobertos
    partes: list[str] = []
    posicao = 0
    for inicio, fim in cadeias:
        partes += [texto[posicao:inicio], TipoDado.CARTAO.value]
        posicao = fim
    partes.append(texto[posicao:])
    return "".join(partes), len(cadeias), None


def _digitos_cobertos(
    texto: str, inicio: int, fim: int, inicios: list[int], cobertos: list[_Achado]
) -> bool:
    """Todo dígito de `[inicio, fim)` está dentro de algum achado das regras numéricas."""
    i = max(bisect_right(inicios, inicio) - 1, 0)
    for posicao in range(inicio, fim):
        if not texto[posicao].isdecimal():
            continue
        while i < len(cobertos) and cobertos[i].fim <= posicao:
            i += 1
        if i == len(cobertos) or cobertos[i].inicio > posicao:
            return False
    return True


_SEPARADORES_DE_CARTAO = frozenset("-./_\u2212\u3164\u115f\u2800")
_CATEGORIAS_DE_JUNTA = frozenset({"Cf", "Mn", "Me", "Pd"})


def _junta(caractere: str) -> bool:
    return (
        caractere.isspace()
        or caractere in _SEPARADORES_DE_CARTAO
        or unicodedata.category(caractere) in _CATEGORIAS_DE_JUNTA
    )


def _cadeia_de_digitos(texto: str, inicio: int, fim: int, piso: int) -> tuple[int, int]:
    """Estende o cartão até o primeiro e o último dígito da cadeia de grupos que o contém.

    O contrato acha a janela que tem forma de cartão; se há dígito colado ao número, a janela
    pode parar no meio dele e deixar o resto legível. A cadeia são os dígitos e os separadores de
    cartão em volta; as pontas dela são dígitos, então espaço e pontuação de frase ficam fora.
    `piso` é o fim da cadeia anterior (linear: cada caractere é lido uma vez).
    """
    de, ate = inicio, fim
    posicao = inicio
    while posicao > piso and (texto[posicao - 1].isdecimal() or _junta(texto[posicao - 1])):
        posicao -= 1
        if texto[posicao].isdecimal():
            de = posicao
    posicao = fim
    while posicao < len(texto) and (texto[posicao].isdecimal() or _junta(texto[posicao])):
        if texto[posicao].isdecimal():
            ate = posicao + 1
        posicao += 1
    return de, ate


def _depois_do_ultimo_digito(texto: str, inicio: int, fim: int) -> int:
    """Posição logo depois do último dígito em `[inicio, fim)` (o trecho começa num número)."""
    while fim > inicio + 1 and not _DIGITO.match(texto, fim - 1):
        fim -= 1
    return fim


def _alfa_dentro(
    texto: str, inicio: int, fim: int, limite: int, sequencias: _Sequencias
) -> int | None:
    """Início do primeiro CNPJ alfanumérico aceito que começa dentro do número `[inicio, fim)`.

    Formas fixas: as que começam em `(inicio, fim)`. Sem pontuação, quando o número continua com
    letra depois de `fim`: a sequência alfanumérica que começa depois de um separador dentro do
    número, se deve virar `[cnpj]`; e a primeira janela aceita que começa nos últimos dígitos do
    número e atravessa `fim` (`11111111` + `12ABC34501DE35`: o número engoliria o `12`). Cortado
    ali, o trecho seguinte começa colado a uma marca e vira `[cnpj]`, como na segunda passada.
    Custo proporcional a `fim - inicio` mais o da sequência, testada uma vez só.
    """
    candidatos: list[int] = []
    fixo = _fixo_dentro(texto, inicio, fim, limite)
    if fixo is not None:
        candidatos.append(fixo)
    if fim < limite and _UM_AN.match(texto, fim):
        comeco = fim
        while comeco > inicio and _UM_AN.match(texto, comeco - 1):
            comeco -= 1
        if comeco > inicio and sequencias.cnpj_ate(comeco, limite) is not None:
            candidatos.append(comeco)
        de = max(inicio + 1, comeco, fim - _TAMANHO_PURO + 1)
        if de < fim and (janela := sequencias.janela_aceita(de, fim, limite)) is not None:
            candidatos.append(janela)
    return min(candidatos, default=None)


def _fixo_dentro(texto: str, inicio: int, fim: int, limite: int) -> int | None:
    """Início do primeiro CNPJ em forma fixa aceito que começa dentro de `(inicio, fim)`.

    Custo proporcional a `fim - inicio`: cada busca anda uma posição e a forma tem 18 caracteres.
    """
    posicao = inicio + 1
    fim_busca = min(limite, fim + _TAMANHO_FIXO - 1)
    while (candidato := _SO_FIXO.search(texto, posicao, fim_busca)) is not None:
        if candidato.start() >= fim:
            return None
        if _cnpj_alfa_aceito(candidato.group(0)):
            return candidato.start()
        posicao = candidato.start() + 1
    return None


def _estender_email(texto: str, inicio: int, fim: int, limite: int, sequencias: _Sequencias) -> int:
    """Estende o e-mail até o fim de um CNPJ alfanumérico que começa dentro do domínio.

    O domínio engole o começo de um CNPJ colado (`<email>12.ABC.345/01DE-35` casaria até `.ABC`);
    o e-mail passa a cobrir o CNPJ inteiro. Forma fixa: testa no máximo 17 posições. Sem
    pontuação: se a sequência alfanumérica que atravessa o fim do e-mail tem CNPJ, o e-mail cobre a
    sequência inteira.
    """
    arroba = texto.rfind("@", inicio, fim)
    novo = fim
    for posicao in range(max(arroba + 1, fim - _TAMANHO_FIXO + 1), fim):
        fixo = _SO_FIXO.match(texto, posicao, limite)
        if fixo is not None and fixo.end() > fim and _cnpj_alfa_aceito(fixo.group(0)):
            novo = max(novo, fixo.end())
    if novo == fim and fim < limite and _UM_AN.match(texto, fim):
        comeco = fim
        while comeco > arroba + 1 and _UM_AN.match(texto, comeco - 1):
            comeco -= 1
        if (fim_sequencia := sequencias.cnpj_ate(comeco, limite)) is not None:
            novo = _estender_fixo(texto, fim_sequencia, limite)
    return novo


def _estender_fixo(texto: str, fim: int, limite: int) -> int:
    """Fim de um CNPJ em forma fixa aceito que começa nos dois últimos caracteres da sequência.

    A forma fixa começa com dois caracteres alfanuméricos e um separador: se a sequência mascarada
    acaba em `12` e segue `.ABC.345/01DE-35`, a marca cobre também o resto desse CNPJ.
    """
    fixo = _SO_FIXO.match(texto, max(fim - 2, 0), limite)
    if fixo is not None and fixo.end() > fim and _cnpj_alfa_aceito(fixo.group(0)):
        return fixo.end()
    return fim


class _Achado(NamedTuple):
    inicio: int
    fim: int
    tipo: TipoDado
    toda_local: bool  # todos os caracteres podem estar na parte local de um e-mail


def _recuar_parte_local(texto: str, inicio: int, achados: list[_Achado]) -> int:
    """Recua o início do e-mail até o começo da sequência contínua de caracteres de parte local.

    Achado anterior feito só de caracteres de parte local (telefone, CPF ou CNPJ sem espaço) é
    absorvido: sai da lista e o e-mail cobre o trecho inteiro, sem deixar prefixo visível. Achado
    com outro caractere (espaço, `@`) para o recuo no fim dele, e o trecho entre os dois continua
    coberto. Linear: cada caractere recuado passa a ser do e-mail e nunca é revisitado, porque um
    e-mail tem `@` e nunca é absorvido.
    """
    while True:
        piso = achados[-1].fim if achados else 0
        while inicio > piso and _CHAR_LOCAL.match(texto, inicio - 1):
            inicio -= 1
        if inicio > piso or not achados or not achados[-1].toda_local:
            return inicio
        inicio = achados.pop().inicio
