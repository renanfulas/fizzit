"""Fake de conta: gera contas fictícias com a organização mínima da ADR-19. Contrato: conta v1.

Os tipos de ``contracts.conta`` e ``contracts.dinheiro`` são valores, sem porta a implementar; o
fake é o gerador de dados fictícios que consumidores usam nos testes (core, conectores, packs).
Ele monta contas válidas segundo o contrato, com ids opacos determinísticos: a mesma chamada
devolve as mesmas referências, e contas diferentes nunca compartilham id.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from contracts.conta import (
    ALFABETO_DO_ID_DE_CONTA,
    PREFIXO_DO_ID_DE_CONTA,
    EmpresaRef,
    LocalEstoqueRef,
    LojaRef,
    MarcaRef,
    TenantContext,
    verificador_do_id_de_conta,
)

_ESPACO_DOS_IDS = uuid.UUID("0f1e2d3c-4b5a-4987-8a6b-5c4d3e2f1a0b")
FUSO_PADRAO = "America/Sao_Paulo"


@dataclass(frozen=True, slots=True)
class ContaFicticia:
    """Conta fictícia: contexto, uma empresa, uma marca e lojas com um local de estoque cada."""

    contexto: TenantContext
    empresa: EmpresaRef
    marca: MarcaRef
    lojas: tuple[LojaRef, ...]
    locais_estoque: tuple[LocalEstoqueRef, ...]


def id_de_conta_ficticio(numero: int) -> str:
    """Id de conta válido e determinístico para teste: o mesmo ``numero``, o mesmo id."""
    corpo, resto = "", numero
    for _ in range(16):
        resto, digito = divmod(resto, len(ALFABETO_DO_ID_DE_CONTA))
        corpo = ALFABETO_DO_ID_DE_CONTA[digito] + corpo
    return PREFIXO_DO_ID_DE_CONTA + corpo + verificador_do_id_de_conta(corpo)


def outra_conta_ficticia(tenant_id: str) -> str:
    """Id válido de uma conta que não é ``tenant_id``, para os casos de isolamento."""
    primeira = id_de_conta_ficticio(0)
    return primeira if tenant_id != primeira else id_de_conta_ficticio(1)


def _id(tenant_id: str, tipo: str, ordem: int) -> str:
    return str(uuid.uuid5(_ESPACO_DOS_IDS, f"{tenant_id}/{tipo}/{ordem}"))


def conta_ficticia(
    tenant_id: str = "conta-aaaaaaaaaaaaaaaag", *, lojas: int = 1, fuso_horario: str = FUSO_PADRAO
) -> ContaFicticia:
    """Monta uma conta fictícia válida.

    Conta de uma loja nasce com um cadastro de cada (ADR-19); com ``lojas=n`` vêm ``n`` lojas e
    ``n`` locais de estoque, na mesma ordem. Levanta ``ValueError`` se ``lojas < 1`` e
    ``ValidationError`` se ``tenant_id`` (formato ``TenantId``, o do core) ou ``fuso_horario``
    violam o contrato. Os ids gerados são UUID em texto, dentro de ``IdOpaco``.
    """
    if lojas < 1:
        raise ValueError("uma conta fictícia precisa de pelo menos uma loja")
    contexto = TenantContext(tenant_id=tenant_id, fuso_horario=fuso_horario)
    return ContaFicticia(
        contexto=contexto,
        empresa=EmpresaRef(tenant_id=tenant_id, id=_id(tenant_id, "empresa", 1)),
        marca=MarcaRef(tenant_id=tenant_id, id=_id(tenant_id, "marca", 1)),
        lojas=tuple(
            LojaRef(tenant_id=tenant_id, id=_id(tenant_id, "loja", n)) for n in range(1, lojas + 1)
        ),
        locais_estoque=tuple(
            LocalEstoqueRef(tenant_id=tenant_id, id=_id(tenant_id, "local_estoque", n))
            for n in range(1, lojas + 1)
        ),
    )
