"""O nome cadastral da empresa: forma e contexto da cifra. Regra pura (ADR-136)."""

from __future__ import annotations

import re
import uuid

LIMITE = 200
# O nome empresarial antigo de quem trabalha sozinho termina com o CPF da pessoa. A página o
# mostraria a quem tivesse o link.
_DOCUMENTO = re.compile(r"\d(?:[ ./-]?\d){10,}")


def validar_nome_cadastral(nome: str) -> str:
    """O nome sem espaço nas bordas. Fora da forma levanta `ValueError`, sem mostrá-lo."""
    limpo = nome.strip()
    if not limpo or len(limpo) > LIMITE or not limpo.isprintable():
        raise ValueError("nome cadastral vazio, longo demais ou com caractere de controle")
    if _DOCUMENTO.search(limpo):
        raise ValueError("nome cadastral com número de documento: cadastre só o nome")
    return limpo


def contexto_do_nome(empresa_id: uuid.UUID) -> bytes:
    return b"\x1f".join((b"core.organizacao_empresa", empresa_id.bytes, b"nome_cadastral"))
