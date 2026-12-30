"""O nome cadastral da empresa: forma e contexto da cifra. Regra pura (ADR-136)."""

from __future__ import annotations

import uuid

LIMITE = 200
# O nome empresarial antigo de quem trabalha sozinho termina com o CPF da pessoa. A página o
# mostraria a quem tivesse o link. Conta os dígitos do nome inteiro, com qualquer separador.
_DIGITOS_DE_DOCUMENTO = 11


def validar_nome_cadastral(nome: str) -> str:
    """O nome sem espaço nas bordas. Fora da forma levanta `ValueError`, sem mostrá-lo."""
    limpo = nome.strip()
    if not limpo or len(limpo) > LIMITE or not limpo.isprintable():
        raise ValueError("nome cadastral vazio, longo demais ou com caractere de controle")
    if sum(x.isdigit() for x in limpo) >= _DIGITOS_DE_DOCUMENTO:
        raise ValueError("nome cadastral com número de documento: cadastre só o nome")
    return limpo


def contexto_do_nome(empresa_id: uuid.UUID) -> bytes:
    return b"\x1f".join((b"core.organizacao_empresa", empresa_id.bytes, b"nome_cadastral"))
