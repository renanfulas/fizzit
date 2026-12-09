"""SQL das credenciais de `organizacao`. Recebe a transação de quem chama (ADR-82).

O segredo chega aqui já cifrado (`bytea`); nenhum parâmetro leva o valor em claro. A conta vem
da sessão, e a RLS confere de novo no banco (ADR-18, ADR-42).
"""

from __future__ import annotations

import uuid

from sqlalchemy import Connection, text

from core.base.api import novo_id
from core.organizacao.dominio.credencial import Escopo, TipoDeCredencial

# Uma instrução por escopo, com a coluna fixa: o índice parcial da coluna decide o conflito.
_GRAVAR: dict[Escopo, str] = {
    escopo: (
        "INSERT INTO core.organizacao_credencial "
        f"(tenant_id, id, tipo, {escopo}_id, segredo_cifrado) VALUES (:t, :i, :tipo, :dono, :s) "
        f"ON CONFLICT (tenant_id, tipo, {escopo}_id) WHERE {escopo}_id IS NOT NULL "
        "DO UPDATE SET segredo_cifrado = EXCLUDED.segredo_cifrado, atualizada_em = now() "
        "RETURNING id"
    )
    for escopo in ("empresa", "marca", "loja")
}


def gravar(
    tx: Connection,
    conta: str,
    tipo: TipoDeCredencial,
    escopo: Escopo,
    dono_id: uuid.UUID,
    cifrado: bytes,
) -> uuid.UUID:
    ident = tx.execute(
        text(_GRAVAR[escopo]),
        {"t": conta, "i": novo_id(), "tipo": tipo.value, "dono": dono_id, "s": cifrado},
    ).scalar_one()
    return uuid.UUID(str(ident))


def empresa_da_loja(tx: Connection, conta: str, loja_id: uuid.UUID) -> uuid.UUID | None:
    valor = tx.execute(
        text("SELECT empresa_id FROM core.organizacao_loja WHERE tenant_id = :t AND id = :l"),
        {"t": conta, "l": loja_id},
    ).scalar_one_or_none()
    return None if valor is None else uuid.UUID(str(valor))


def marca_ligada_a_loja(
    tx: Connection, conta: str, loja_id: uuid.UUID, marca_id: uuid.UUID
) -> bool:
    return (
        tx.execute(
            text(
                "SELECT 1 FROM core.organizacao_loja_marca "
                "WHERE tenant_id = :t AND loja_id = :l AND marca_id = :m"
            ),
            {"t": conta, "l": loja_id, "m": marca_id},
        ).first()
        is not None
    )


def candidatas(
    tx: Connection,
    conta: str,
    tipo: TipoDeCredencial,
    loja_id: uuid.UUID,
    marca_id: uuid.UUID | None,
    empresa_id: uuid.UUID,
) -> dict[Escopo, tuple[uuid.UUID, bytes]]:
    """Credenciais do tipo na loja, na marca (se informada) e na empresa da loja, por escopo."""
    linhas = tx.execute(
        text(
            "SELECT loja_id, marca_id, empresa_id, segredo_cifrado "
            "FROM core.organizacao_credencial WHERE tenant_id = :t AND tipo = :tipo "
            "AND (loja_id = :l OR marca_id = CAST(:m AS uuid) OR empresa_id = :e)"
        ),
        {"t": conta, "tipo": tipo.value, "l": loja_id, "m": marca_id, "e": empresa_id},
    ).all()
    achadas: dict[Escopo, tuple[uuid.UUID, bytes]] = {}
    for loja, marca, empresa, cifrado in linhas:
        if loja is not None:
            achadas["loja"] = (uuid.UUID(str(loja)), bytes(cifrado))
        elif marca is not None:
            achadas["marca"] = (uuid.UUID(str(marca)), bytes(cifrado))
        elif empresa is not None:
            achadas["empresa"] = (uuid.UUID(str(empresa)), bytes(cifrado))
    return achadas
