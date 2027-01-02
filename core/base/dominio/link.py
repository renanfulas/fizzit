"""A forma do link de pagamento e como tirá-lo de um texto (ADR-136).

Quem emite e confere o link é o `kernel`. A forma fica aqui porque a entrada, numa camada abaixo
dele, precisa tirá-lo do que o cliente escreve antes de gravar. Regra pura.
"""

from __future__ import annotations

import re

MARCA_DO_LINK = "fzlink1"
"""Começo de toda referência. Só letra e número: nenhum aplicativo a escreve de outro jeito."""

TAMANHO_DO_CORPO = 96
"""Caracteres `[A-Za-z0-9_-]` depois da marca."""

MARCADOR_DE_LINK = "[link de pagamento]"

# Marcador de item de lista: "1.", "2)", "(3)", "[4]", "#5", "6/9", "a)", "*7.*", a tecla em emoji.
_NUMERO_DE_ITEM = r"[\[(#*_~]*[0-9]{1,4}(?:/[0-9]{1,3})?"
_LETRA_DE_ITEM = r"[\[(*_~]*[A-Za-z](?=[\].)])"
_FIM_DE_ITEM = r"[\].):\u00ba\u00b0*_~\ufe0f\u20e3-]"
_ITEM = re.compile(f"(?:{_NUMERO_DE_ITEM}|{_LETRA_DE_ITEM}){_FIM_DE_ITEM}*")
# Marcador colado ao pedaço ("1.AbCd") é um pedaço à parte.
_COLADO = f"(?:{_NUMERO_DE_ITEM}|{_LETRA_DE_ITEM}){_FIM_DE_ITEM}+(?=[A-Za-z0-9_-]{{4}})"
_PEDACOS = re.compile(rf"\s+|{_COLADO}|\S+")
_MARCA = re.compile(MARCA_DO_LINK, re.IGNORECASE)
# A marca partida por linha, citação ou caractere invisível.
_MARCA_PARTIDA = re.compile("[^A-Za-z0-9]*".join(MARCA_DO_LINK), re.IGNORECASE)
_CORRIDA = re.compile(r"[A-Za-z0-9_-]+")
_INVISIVEL = re.compile("[\u00ad\u200b-\u200f\u2060\ufeff]")
_MENOR_CONTINUACAO = 12
# Pedaço curto do corpo: sai se não tiver cara de palavra nem de número.
_MENOR_FRAGMENTO = 4
# Pedaços com cara de palavra que um fragmento seguinte ainda leva junto.
_MAIOR_INTERVALO = 2
_PONTUACAO = ".,;:!?()[]{}<>\"'*~`|\u2026\u2018\u2019\u201c\u201d"
_COMUM = re.compile(r"[A-Z]?[a-z]*|[A-Z]+|[0-9]+")
_MENOR_CORPO_SOLTO = 64


def redigir_links(texto: str) -> str:
    """Troca o link de pagamento, inteiro ou quebrado, por `[link de pagamento]`.

    Sai a palavra toda em volta da marca, com o endereço e o que vier colado. Se o link foi partido,
    mesmo dentro da marca ou numa citação com `>`, o resto dele sai também, assim como um corpo
    colado sem a marca. Depois da marca, pedaço de 4 a 11 caracteres sai quando não tem cara de
    palavra nem de número. Chame antes de `redigir_cartoes`, que poderia partir o link ao achar um
    número nele.
    """
    if len(texto) < _MENOR_CORPO_SOLTO and _MARCA_PARTIDA.search(texto) is None:
        return texto
    saida: list[str] = []
    faltam = 0  # caracteres do link que ainda não apareceram
    seguido = 0  # tamanho da saída logo depois do link; zero se já veio alguma palavra
    corte = 0  # tamanho da saída depois do último pedaço do link; zero antes da marca
    comuns = 0  # palavras desde esse pedaço
    for pedaco in _PEDACOS.findall(_MARCA_PARTIDA.sub(MARCA_DO_LINK, texto)):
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
        elif faltam > 0 and _ITEM.fullmatch(limpo):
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
            if comuns:
                saida.append(MARCADOR_DE_LINK)  # as palavras do intervalo são do cliente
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


def _fragmento(pedaco: str) -> bool:
    """Pedaço inteiro no alfabeto do link que não é palavra nem número."""
    miolo = pedaco.strip(_PONTUACAO)
    return (
        len(miolo) >= _MENOR_FRAGMENTO
        and _CORRIDA.fullmatch(miolo) is not None
        and not all(_COMUM.fullmatch(parte) for parte in miolo.split("-"))
    )


def _embaralhada(corrida: str) -> bool:
    """Mistura minúscula, maiúscula e número, como o corpo do link e nenhuma palavra."""
    return (
        any("a" <= x <= "z" for x in corrida)
        and any("A" <= x <= "Z" for x in corrida)
        and any("0" <= x <= "9" for x in corrida)
    )
