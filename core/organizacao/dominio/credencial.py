"""Credencial no escopo dono: empresa, marca ou loja, nunca a conta inteira (ADR-45, ADR-72).

Regra pura: tipo, escopo e a forma do valor resolvido. Sem banco e sem cifra; o segredo nunca
aparece em `repr`, `str` nem mensagem de exceção.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

Escopo = Literal["empresa", "marca", "loja"]


class TipoDeCredencial(StrEnum):
    """Que credencial é: de pagamento, de canal ou de entrega."""

    PAGAMENTO = "pagamento"
    CANAL = "canal"
    ENTREGA = "entrega"


class EscopoInvalido(ValueError):
    """Credencial sem dono ou com mais de um (empresa, marca, loja); a conta inteira não é dono."""


class CredencialAusente(LookupError):
    """Nenhuma credencial do tipo no escopo dono da loja, ou loja fora da conta da transação."""


@dataclass(frozen=True, repr=False)
class CredencialResolvida:
    """Credencial resolvida para a loja que vende; `repr` e `str` nunca mostram o segredo."""

    tipo: TipoDeCredencial
    escopo: Escopo
    dono_id: uuid.UUID
    segredo: str = field(compare=False)

    def __repr__(self) -> str:
        return (
            f"CredencialResolvida(tipo={self.tipo.value!r}, escopo={self.escopo!r}, "
            f"dono_id={self.dono_id!s}, segredo=<oculto>)"
        )

    __str__ = __repr__


def escopos_aceitos(tipo: TipoDeCredencial) -> tuple[Escopo, ...]:
    """Escopos que podem ser dono do tipo, na ordem de procura a partir da loja que vende.

    Pagamento fica só na loja ou na empresa: o recebedor do Pix vem da empresa da loja que vendeu
    (ADR-45), e a marca não tem empresa e se liga a lojas de empresas diferentes (ADR-19). Canal e
    entrega também aceitam a marca: o número do consumidor é um por marca (ADR-72).
    """
    if tipo is TipoDeCredencial.PAGAMENTO:
        return ("loja", "empresa")
    return ("loja", "marca", "empresa")


def escopo_do_dono(
    tipo: TipoDeCredencial,
    empresa_id: uuid.UUID | None,
    marca_id: uuid.UUID | None,
    loja_id: uuid.UUID | None,
) -> tuple[Escopo, uuid.UUID]:
    """Exatamente um dono entre os escopos aceitos para o tipo; senão `EscopoInvalido`."""
    candidatos: tuple[tuple[Escopo, uuid.UUID | None], ...] = (
        ("empresa", empresa_id),
        ("marca", marca_id),
        ("loja", loja_id),
    )
    donos = [(escopo, ident) for escopo, ident in candidatos if ident is not None]
    if len(donos) != 1:
        raise EscopoInvalido("credencial precisa de exatamente um dono: empresa, marca ou loja")
    escopo, ident = donos[0]
    if not isinstance(ident, uuid.UUID):
        raise EscopoInvalido("o dono da credencial é um UUID")
    if escopo not in escopos_aceitos(tipo):
        raise EscopoInvalido("este tipo de credencial não aceita este escopo de dono")
    return escopo, ident


def contexto_do_segredo(tipo: TipoDeCredencial, escopo: Escopo, dono_id: uuid.UUID) -> bytes:
    """Dado associado da cifra: o segredo de um dono, copiado para outro, não abre."""
    return f"organizacao_credencial/{tipo.value}/{escopo}/{dono_id}".encode()
