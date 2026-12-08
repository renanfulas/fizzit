"""Interface pública do módulo `organizacao`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Empresa, marca, loja e local de estoque da conta, ligados por relações (ADR-19). Toda função
recebe a transação aberta pelo ponto de entrada com `core.base.api.transacao` e nunca confirma,
desfaz nem abre outra (ADR-82). A conta é a da transação: não há parâmetro de conta.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Connection

from core.organizacao.dominio.fuso import FusoInvalido, validar_fuso
from core.organizacao.infra import repositorio

__all__ = [
    "FusoInvalido",
    "criar_empresa",
    "criar_local_estoque",
    "criar_loja",
    "criar_marca",
    "fuso_da_loja",
    "ligar_local_estoque_a_loja",
    "ligar_marca_a_loja",
    "locais_estoque_da_loja",
    "marcas_da_loja",
]


def criar_empresa(tx: Connection, nome: str) -> uuid.UUID:
    """Cria uma empresa na conta da transação e devolve o id (UUIDv7)."""
    return repositorio.inserir_empresa(tx, nome)


def criar_marca(tx: Connection, nome: str) -> uuid.UUID:
    """Cria uma marca na conta da transação e devolve o id (UUIDv7)."""
    return repositorio.inserir_marca(tx, nome)


def criar_loja(tx: Connection, empresa_id: uuid.UUID, nome: str, fuso: str) -> uuid.UUID:
    """Cria uma loja da empresa; `fuso` é nome IANA (`FusoInvalido` antes do banco)."""
    return repositorio.inserir_loja(tx, empresa_id, nome, validar_fuso(fuso))


def criar_local_estoque(tx: Connection, nome: str) -> uuid.UUID:
    """Cria um local de estoque na conta da transação e devolve o id (UUIDv7)."""
    return repositorio.inserir_local_estoque(tx, nome)


def ligar_marca_a_loja(tx: Connection, loja_id: uuid.UUID, marca_id: uuid.UUID) -> None:
    """Liga marca e loja da mesma conta; repetir não duplica."""
    repositorio.inserir_loja_marca(tx, loja_id, marca_id)


def ligar_local_estoque_a_loja(
    tx: Connection, local_estoque_id: uuid.UUID, loja_id: uuid.UUID
) -> None:
    """Liga um local de estoque a uma loja da mesma conta; repetir não duplica."""
    repositorio.inserir_local_estoque_loja(tx, local_estoque_id, loja_id)


def fuso_da_loja(tx: Connection, loja_id: uuid.UUID) -> str | None:
    """Fuso IANA da loja, ou `None` se a loja não existe na conta."""
    return repositorio.ler_fuso_da_loja(tx, loja_id)


def marcas_da_loja(tx: Connection, loja_id: uuid.UUID) -> list[uuid.UUID]:
    """Ids das marcas ligadas à loja, na conta da transação."""
    return repositorio.ler_marcas_da_loja(tx, loja_id)


def locais_estoque_da_loja(tx: Connection, loja_id: uuid.UUID) -> list[uuid.UUID]:
    """Ids dos locais de estoque ligados à loja, na conta da transação."""
    return repositorio.ler_locais_da_loja(tx, loja_id)
