"""A forma do link de pagamento e como tirá-lo de um texto (ADR-136).

Quem emite e confere o link é o `kernel`. A forma fica aqui porque a entrada, numa camada abaixo
dele, precisa tirá-lo do que o cliente escreve antes de gravar. Regra pura.
"""

from __future__ import annotations

import re
from collections import deque

MARCA_DO_LINK = "fzlink1"
"""Começo de toda referência. Só letra e número: nenhum aplicativo a escreve de outro jeito."""

TAMANHO_DO_CORPO = 96
"""Caracteres `[A-Za-z0-9_-]` depois da marca."""

MARCADOR_DE_LINK = "[link de pagamento]"

_PEDACOS = re.compile(r"\s+|\S+")
# Depois da marca, cada trecho entre pontuações vale sozinho: o que vier colado a um pedaço do link
# ("1.", ">", "a:") não o esconde. Letra acentuada não parte a palavra. "-" e "_" na frente, com ou
# sem número curto, são do alfabeto do link e também se separam.
_LETRA = r"A-Za-z0-9_\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u00ff-"
_POR_PONTUACAO = rf"\s+|[{_LETRA}]+|[^{_LETRA}\s]+"
_TRECHOS = re.compile(rf"[0-9]{{0,4}}[-_]+(?=[A-Za-z0-9]{{4}})|{_POR_PONTUACAO}")
# Quando o pedaço logo depois da marca tem justo o que falta, é o fim de um link partido em dois: o
# começo não se separa, para a contagem fechar.
_TRECHOS_INTEIROS = re.compile(_POR_PONTUACAO)
_MARCA = re.compile(MARCA_DO_LINK, re.IGNORECASE)
# A marca partida por linha, citação ou caractere invisível.
_MARCA_PARTIDA = re.compile("[^A-Za-z0-9]*".join(MARCA_DO_LINK), re.IGNORECASE)
_CORRIDA = re.compile(r"[A-Za-z0-9_-]+")
_LETRA_OU_NUMERO = re.compile(r"[A-Za-z0-9]")  # sem nenhum, o pedaço fica como veio (emoji)
_INVISIVEL = re.compile("[\u00ad\u200b-\u200f\u2060\ufeff]")
_MENOR_CONTINUACAO = 12
# Pedaço curto do corpo: sai se não tiver cara de palavra nem de número.
_MENOR_FRAGMENTO = 4
# Pedaços com cara de palavra que um fragmento seguinte ainda leva junto.
_MAIOR_INTERVALO = 2
_COMUM = re.compile(r"[A-Z]?[a-z]*|[A-Z]+|[0-9]+")
_MENOR_CORPO_SOLTO = 64
_ROTULO = re.compile(r"[A-Z]?[a-z]{4,}[0-9]{1,2}")  # "parte1", "linha12"


def redigir_links(texto: str) -> str:
    """Troca o link de pagamento, inteiro ou quebrado, por `[link de pagamento]`.

    Sai a palavra toda em volta da marca, com o endereço e o que vier colado. Se o link foi partido,
    mesmo dentro da marca ou numa citação com `>`, o resto dele sai também, assim como um corpo
    colado sem a marca. Depois da marca, o texto é lido em trechos separados por espaço e
    pontuação, e trecho de 4 a 11 caracteres sai quando não tem cara de palavra nem de número. Chame
    antes de `redigir_cartoes`, que poderia partir o link ao achar um número nele.
    """
    if len(texto) < _MENOR_CORPO_SOLTO and _MARCA_PARTIDA.search(texto) is None:
        return texto
    saida: list[str] = []
    faltam = 0  # caracteres do link que ainda não apareceram
    seguido = 0  # tamanho da saída logo depois do link; zero se já veio alguma palavra
    corte = 0  # tamanho da saída depois do último pedaço do link; zero antes da marca
    comuns = 0  # palavras desde esse pedaço
    pendentes: deque[str] = deque()  # trechos do pedaço em avaliação
    inteiros = iter(_PEDACOS.findall(_MARCA_PARTIDA.sub(MARCA_DO_LINK, texto)))
    logo_apos = False  # o último pedaço com letra ou número foi o da marca
    while True:
        if not pendentes:
            bruto = next(inteiros, None)
            if bruto is None:
                break
            sem_invisivel = _INVISIVEL.sub("", bruto)
            tem_texto = _LETRA_OU_NUMERO.search(sem_invisivel) is not None
            com_marca = _MARCA.search(sem_invisivel) is not None
            if faltam > 0 and tem_texto and not com_marca:
                fecha = logo_apos and any(len(c) == faltam for c in _CORRIDA.findall(sem_invisivel))
                trechos = _TRECHOS_INTEIROS if fecha else _TRECHOS
                pendentes.extend(trechos.findall(sem_invisivel))
            else:
                pendentes.append(bruto)
            if tem_texto:
                logo_apos = com_marca
        pedaco = pendentes.popleft()
        limpo = _INVISIVEL.sub("", pedaco)
        marcas = list(_MARCA.finditer(limpo))
        corrida = _CORRIDA.search(limpo, marcas[-1].end() if marcas else 0)
        if marcas:
            saida.append(MARCADOR_DE_LINK)
            faltam = TAMANHO_DO_CORPO - (0 if corrida is None else len(corrida.group()))
            seguido = corte = len(saida)
            comuns = 0
        elif corrida is None or not any(x.isalnum() for x in corrida.group()):
            saida.append(pedaco)  # só espaço ou pontuação: o link pode seguir depois
        elif faltam > 0 and _neutro(limpo):
            saida.append(pedaco)  # não conta no intervalo entre dois pedaços do link
            seguido = 0  # pode ser a lista do cliente: um pedaço longo depois não a apaga
        elif (
            faltam > 0
            and len(corrida.group()) >= _MENOR_CONTINUACAO
            and (seguido or _embaralhada(corrida.group()))
        ):
            if seguido:
                del saida[seguido:]  # o que partiu o link
            else:
                saida.append(MARCADOR_DE_LINK)
                seguido = len(saida)
            corte, comuns = len(saida), 0
            faltam -= len(corrida.group())
        elif faltam > 0 and corte and comuns <= _MAIOR_INTERVALO and _fragmento(limpo):
            if comuns or any(x.isalnum() for trecho in saida[corte:] for x in trecho):
                saida.append(MARCADOR_DE_LINK)  # o que há no intervalo é do cliente
            else:
                del saida[corte:]
            seguido = corte = len(saida)
            comuns = 0
            faltam -= len(corrida.group())
        else:
            solto = any(
                len(c) >= _MENOR_CORPO_SOLTO and _embaralhada(c) for c in _CORRIDA.findall(limpo)
            )
            saida.append(MARCADOR_DE_LINK if solto else pedaco)
            seguido = 0
            comuns += 1
    return "".join(saida)


def _neutro(trecho: str) -> bool:
    """Marcador de lista, rótulo, número ou palavra curta: não é pedaço do link nem fala do
    cliente que separe um pedaço do outro."""
    return len(trecho) < _MENOR_FRAGMENTO or trecho.isdigit() or bool(_ROTULO.fullmatch(trecho))


def _fragmento(trecho: str) -> bool:
    """Trecho inteiro no alfabeto do link que não é palavra nem número."""
    return (
        len(trecho) >= _MENOR_FRAGMENTO
        and _CORRIDA.fullmatch(trecho) is not None
        and not all(_COMUM.fullmatch(parte) for parte in trecho.split("-"))
    )


def _embaralhada(corrida: str) -> bool:
    """Mistura minúscula, maiúscula e número, como o corpo do link e nenhuma palavra."""
    return (
        any("a" <= x <= "z" for x in corrida)
        and any("A" <= x <= "Z" for x in corrida)
        and any("0" <= x <= "9" for x in corrida)
    )
