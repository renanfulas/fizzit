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

_PEDACOS = re.compile(r"\s+|\S+")
_MARCA = re.compile(MARCA_DO_LINK, re.IGNORECASE)
_CORRIDA = re.compile(r"[A-Za-z0-9_-]+")
_MENOR_CONTINUACAO = 12
_MENOR_CORPO_SOLTO = 64


def redigir_links(texto: str) -> str:
    """Troca o link de pagamento, inteiro ou quebrado, por `[link de pagamento]`.

    Sai a palavra toda em volta da marca, com o endereço e o que vier colado. Se o link foi partido
    por espaço ou linha, o resto dele sai também, assim como um corpo colado sem a marca. Chame
    antes de `redigir_cartoes`, que poderia partir o link ao achar um número nele.
    """
    if len(texto) < _MENOR_CORPO_SOLTO and _MARCA.search(texto) is None:
        return texto
    saida: list[str] = []
    faltam = 0  # caracteres do link que o pedaço anterior deixou para o seguinte
    for pedaco in _PEDACOS.findall(texto):
        if pedaco.isspace():
            saida.append(pedaco)
            continue
        marcas = list(_MARCA.finditer(pedaco))
        if marcas:
            saida.append(MARCADOR_DE_LINK)
            faltam = TAMANHO_DO_CORPO - _corrida(pedaco, marcas[-1].end())
        elif faltam > 0 and (segue := _corrida(pedaco, 0)) >= _MENOR_CONTINUACAO:
            saida.pop()  # o espaço que partiu o link
            faltam -= segue
        else:
            saida.append(MARCADOR_DE_LINK if _corpo_solto(pedaco) else pedaco)
            faltam = 0
    return "".join(saida)


def _corrida(pedaco: str, inicio: int) -> int:
    achada = _CORRIDA.match(pedaco, inicio)
    return 0 if achada is None else len(achada.group())


def _corpo_solto(pedaco: str) -> bool:
    return any(
        len(c) >= _MENOR_CORPO_SOLTO
        and any("a" <= x <= "z" for x in c)
        and any("A" <= x <= "Z" for x in c)
        and any("0" <= x <= "9" for x in c)
        for c in _CORRIDA.findall(pedaco)
    )
