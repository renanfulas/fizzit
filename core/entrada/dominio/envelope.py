"""Formato dos campos alegados e do conteúdo cifrado da quarentena. Regra pura.

Os campos alegados (`namespace`, `conexao`, `id_evento`) têm o tamanho conferido antes de qualquer
regex; a regex só roda sobre no máximo 256 caracteres ASCII, sem retrocesso.

O conteúdo cifrado leva, além do corpo como recebido, a origem e o id do evento: ao decifrar, a
quarentena confere que o cifrado é da linha em que estava (um cifrado copiado para outra linha não
é reprocessado como se fosse dela).
"""

from __future__ import annotations

import hashlib
import re

from pydantic import ValidationError

from contracts.rotas import OrigemAutenticada

MAXIMO_NAMESPACE = 128
MAXIMO_ID_EXTERNO = 256

_NAMESPACE = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_ID_EXTERNO = re.compile(r"[!-~]{1,256}")

_MAGICO = b"fizzit/quarentena/v1"
_CAMPO = b"\x1f"
_FIM_DO_CABECALHO = b"\x1e"


class ConteudoDivergente(Exception):
    """O conteúdo decifrado não é da linha da quarentena em que estava."""


def origem_conferida(origem: object) -> OrigemAutenticada | None:
    """A origem revalidada, se for exatamente `OrigemAutenticada` válida; senão `None`."""
    if type(origem) is not OrigemAutenticada:
        return None
    try:
        return OrigemAutenticada.model_validate(origem.model_dump())
    except ValidationError:
        return None


def resumo_do_corpo(corpo: bytes) -> bytes:
    """SHA-256 do corpo como recebido: nota o mesmo `(namespace, id_evento)` com outro conteúdo."""
    return hashlib.sha256(corpo).digest()


def campos_excedem_tamanho(namespace: str, conexao: str, id_evento: str) -> bool:
    """Algum campo alegado passa do tamanho máximo (conferido antes de qualquer regex)."""
    return (
        len(namespace) > MAXIMO_NAMESPACE
        or len(conexao) > MAXIMO_ID_EXTERNO
        or len(id_evento) > MAXIMO_ID_EXTERNO
    )


def campos_validos(namespace: str, conexao: str, id_evento: str) -> bool:
    """Formato dos campos alegados; chame só depois de `campos_excedem_tamanho` dar `False`."""
    return bool(
        _NAMESPACE.fullmatch(namespace)
        and _ID_EXTERNO.fullmatch(conexao)
        and _ID_EXTERNO.fullmatch(id_evento)
    )


def _cabecalho(origem: OrigemAutenticada, id_evento: str) -> bytes:
    return _CAMPO.join(
        (_MAGICO, origem.namespace.encode(), origem.conexao.encode(), id_evento.encode())
    )


def empacotar(origem: OrigemAutenticada, id_evento: str, corpo: bytes) -> bytes:
    """Bytes que vão para a cifra: cabeçalho com origem e id do evento, e o corpo como recebido."""
    return _cabecalho(origem, id_evento) + _FIM_DO_CABECALHO + corpo


def desempacotar(dado: bytes, origem: OrigemAutenticada, id_evento: str) -> bytes:
    """Devolve o corpo se o cabeçalho é exatamente o da linha; senão `ConteudoDivergente`."""
    esperado = _cabecalho(origem, id_evento) + _FIM_DO_CABECALHO
    if not dado.startswith(esperado):
        raise ConteudoDivergente("conteúdo da quarentena não é desta linha")
    return dado[len(esperado) :]
