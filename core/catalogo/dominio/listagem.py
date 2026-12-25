"""Ordem da listagem, chaves de comparação e cursor da página. Sem banco."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Iterable, Iterator

from contracts.catalogo import (
    LIMITE_DE_ITENS,
    CargaDeCatalogo,
    CursorInvalido,
    EscopoDoCatalogo,
    FiltroDeCatalogo,
    ItemDeCatalogo,
    chave_de_texto,
)
from contracts.privacidade import redigir_cartoes

_LIMITES = {"nome": 120, "grupo": 120, "variacao": 120, "categoria": 120, "descricao": 500}


def sem_cartao(item: ItemDeCatalogo) -> ItemDeCatalogo:
    """O item com todo número de cartão dos textos trocado pelo marcador (ADR-95, ADR-111).

    O `id` não passa pela redação. O marcador pode ser maior que o número: o texto que estourar o
    limite do contrato é cortado, em vez de derrubar a carga.
    """
    mudados = {}
    for campo, limite in _LIMITES.items():
        texto = getattr(item, campo)
        if texto is not None and (redigido := redigir_cartoes(texto)) != texto:
            mudados[campo] = redigido[:limite].rstrip()
    return item.model_copy(update=mudados) if mudados else item


def resumo_da_carga(carga: CargaDeCatalogo) -> bytes:
    """Impressão digital do que seria publicado: 32 bytes, igual para a mesma carga em outra ordem.

    Calculada sobre os itens já sem número de cartão, para o cartão não entrar no resumo.
    """
    itens = sorted((sem_cartao(item) for item in carga.itens), key=lambda item: item.id)
    canonico = json.dumps(
        {
            "moeda": carga.moeda.value,
            "itens": [item.model_dump(mode="json", exclude_none=True) for item in itens],
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonico.encode()).digest()


def ordenar(itens: Iterable[ItemDeCatalogo]) -> Iterator[tuple[int, ItemDeCatalogo]]:
    """Posição (a partir de 1) de cada item: pelo nome comparável e, no empate, pelo id."""
    return enumerate(sorted(itens, key=lambda i: (chave_de_texto(i.nome), i.id)), start=1)


def chave_da_busca(item: ItemDeCatalogo) -> str:
    """Texto comparável em que se procura cada palavra do termo.

    Redige de novo: juntar os campos ou decompor os caracteres pode formar um número de cartão que
    nenhum campo tinha sozinho.
    """
    textos = (item.nome, item.grupo, item.variacao, item.categoria, item.descricao)
    return redigir_cartoes(chave_de_texto(" ".join(texto for texto in textos if texto)))


def palavras(termo: str | None) -> list[str] | None:
    """Palavras comparáveis do termo; `None` se nenhum item pode atender.

    NUL não existe em texto de catálogo e o Postgres não o aceita nem como parâmetro.
    """
    chave = chave_de_texto(termo or "")
    return None if "\x00" in chave else chave.split()


def resumo_da_consulta(escopo: EscopoDoCatalogo, filtro: FiltroDeCatalogo) -> str:
    """Identifica escopo e filtro no cursor, sem repetir o termo, que pode ter dado pessoal."""
    texto = escopo.model_dump_json() + filtro.model_dump_json()
    return hashlib.sha256(texto.encode()).hexdigest()[:16]


def fechar_cursor(consulta: str, versao: int, apos: int) -> str:
    """Cursor da página que começa depois da posição `apos`."""
    dados = json.dumps([consulta, versao, apos], separators=(",", ":"))
    return base64.urlsafe_b64encode(dados.encode()).decode()


def abrir_cursor(cursor: str, consulta: str) -> tuple[int, int]:
    """Versão e posição do cursor; `CursorInvalido` se não é deste escopo e filtro.

    Só vale a forma exata que `fechar_cursor` emite. O cursor não é assinado: adulterá-lo só muda
    a posição dentro do mesmo escopo, que o servidor escolhe de novo a cada chamada.
    """
    try:
        dados = json.loads(base64.urlsafe_b64decode(cursor))
    except ValueError:
        dados = None
    match dados:
        case [str(dona), int(versao), int(apos)] if (
            dona == consulta
            and 1 <= apos <= LIMITE_DE_ITENS
            and fechar_cursor(dona, versao, apos) == cursor
            and not isinstance(versao, bool)
            and not isinstance(apos, bool)
        ):
            return versao, apos
    raise CursorInvalido("cursor de outra consulta")
