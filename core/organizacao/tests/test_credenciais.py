"""Aceite da C0.4b: credencial no escopo dono (ADR-45, ADR-72, ADR-11, ADR-37).

Escrito antes do código: falha até a C0.4b existir. Segredos fictícios montados em tempo de
execução. A cifra e o cofre de chaves seguem o contrato de `core.base.api` descrito no topo de
`core/base/tests/test_cifra.py`.

Contrato esperado de `core.organizacao.api` (dono da credencial: `organizacao`, ADR-78):

- `TipoDeCredencial` (`StrEnum`): `PAGAMENTO = "pagamento"`, `CANAL = "canal"`,
  `ENTREGA = "entrega"`.
- `guardar_credencial(tx, chave: ChaveDaConta, *, tipo: TipoDeCredencial, segredo: str,
  empresa_id: UUID | None = None, marca_id: UUID | None = None, loja_id: UUID | None = None)
  -> uuid.UUID`: grava a credencial no escopo dono, que é exatamente um entre empresa, marca e
  loja, nunca a conta inteira. Nenhum ou mais de um escopo levanta `EscopoInvalido` antes do
  banco. O segredo é gravado só cifrado com a chave da conta (`cifrar`, coluna `bytea` com classe
  de dado `sensivel`), nunca em claro, em log ou em parâmetro de SQL. Uma credencial vigente por
  `(tenant_id, tipo, escopo)`: guardar de novo substitui.
- `resolver_credencial(tx, chave: ChaveDaConta, *, tipo: TipoDeCredencial, loja_id: UUID,
  marca_id: UUID | None = None) -> CredencialResolvida`: credencial da loja que vende, procurada
  na loja, depois na marca (se informada e ligada à loja) e depois na empresa da loja; o recebedor
  do Pix vem da empresa da loja que vendeu (ADR-45). Não cai para outro tipo, outra empresa nem
  para a conta. Sem credencial, ou loja fora da conta da transação, levanta `CredencialAusente`.
- `CredencialResolvida`: imutável, com `tipo`, `escopo` (`"empresa"`, `"marca"` ou `"loja"`),
  `dono_id: UUID` e `segredo: str`; `repr` e `str` nunca mostram o segredo.
- As duas funções recebem a transação da etapa e nunca confirmam nem desfazem (ADR-82). Chave de
  outra conta levanta `core.base.api.ChaveDeOutraConta` antes de tocar no banco.
"""

from __future__ import annotations

import logging
import os
import re
import uuid
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import Connection, Engine, text

if TYPE_CHECKING:
    from core.base.api import ChaveDaConta

pytestmark = pytest.mark.banco

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"


class _Cofre:
    """Cofre em memória; cumpre `core.base.api.CofreDeChaves` por estrutura."""

    def __init__(self) -> None:
        self.guardadas: dict[str, bytes] = {}

    def ler(self, conta: str) -> bytes | None:
        return self.guardadas.get(conta)

    def gravar(self, conta: str, embrulhada: bytes) -> None:
        self.guardadas[conta] = embrulhada

    def gravar_se_ausente(self, conta: str, embrulhada: bytes) -> bool:
        if conta in self.guardadas:
            return False
        self.guardadas[conta] = embrulhada
        return True

    def apagar(self, conta: str) -> None:
        self.guardadas.pop(conta, None)


def _chaves(*contas: str) -> dict[str, ChaveDaConta]:
    from core.base.api import chave_da_conta, criar_chave_da_conta

    cofre, mestra = _Cofre(), os.urandom(32)
    for conta in contas:
        criar_chave_da_conta(cofre, mestra, conta)
    return {conta: chave_da_conta(cofre, mestra, conta) for conta in contas}


def _segredo(recebedor: str) -> str:
    return f"credencial-ficticia-{recebedor}-{uuid.uuid4().hex}"


def _valores_do_core(tx: Connection) -> list[tuple[str, str]]:
    """(coluna, valor como texto) de toda coluna de tabela do `core` que a conta enxerga."""
    colunas = tx.execute(
        text(
            "SELECT c.relname, a.attname FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped "
            "WHERE n.nspname = 'core' AND c.relkind IN ('r', 'p')"
        )
    ).all()
    valores = []
    for tabela, coluna in colunas:
        for (valor,) in tx.execute(text(f'SELECT CAST("{coluna}" AS text) FROM core."{tabela}"')):
            if valor is not None:
                valores.append((f"core.{tabela}.{coluna}", str(valor)))
    return valores


def test_credencial_resolvida_no_escopo_dono_distingue_duas_empresas(
    engine_app: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    from core.base.api import ChaveDeOutraConta, transacao
    from core.organizacao.api import (
        CredencialAusente,
        EscopoInvalido,
        TipoDeCredencial,
        criar_empresa,
        criar_loja,
        guardar_credencial,
        resolver_credencial,
    )

    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.INFO, logger="sqlalchemy.engine")
    chaves = _chaves(A, B)
    recebedor_1, recebedor_2 = _segredo("recebedor-1"), _segredo("recebedor-2")
    pagamento = TipoDeCredencial.PAGAMENTO

    # Uma conta, duas empresas, cada uma com sua loja e seu recebedor (ADR-19, ADR-45).
    with transacao(engine_app, A) as tx:
        empresa_1 = criar_empresa(tx, "empresa 1 da conta a")
        empresa_2 = criar_empresa(tx, "empresa 2 da conta a")
        loja_1 = criar_loja(tx, empresa_1, "loja 1", "America/Sao_Paulo")
        loja_2 = criar_loja(tx, empresa_2, "loja 2", "America/Sao_Paulo")
        guardar_credencial(tx, chaves[A], tipo=pagamento, segredo=recebedor_1, empresa_id=empresa_1)
        guardar_credencial(tx, chaves[A], tipo=pagamento, segredo=recebedor_2, empresa_id=empresa_2)

    with transacao(engine_app, A) as tx:
        da_loja_1 = resolver_credencial(tx, chaves[A], tipo=pagamento, loja_id=loja_1)
        da_loja_2 = resolver_credencial(tx, chaves[A], tipo=pagamento, loja_id=loja_2)
    assert (da_loja_1.segredo, da_loja_1.escopo, da_loja_1.dono_id) == (
        recebedor_1,
        "empresa",
        empresa_1,
    )
    assert (da_loja_2.segredo, da_loja_2.escopo, da_loja_2.dono_id) == (
        recebedor_2,
        "empresa",
        empresa_2,
    )
    for resolvida in (da_loja_1, da_loja_2):
        assert resolvida.segredo not in repr(resolvida)
        assert resolvida.segredo not in str(resolvida)

    # Sem credencial do tipo, não cai para outro tipo, outra empresa nem a conta inteira.
    with pytest.raises(CredencialAusente), transacao(engine_app, A) as tx:
        resolver_credencial(tx, chaves[A], tipo=TipoDeCredencial.ENTREGA, loja_id=loja_1)

    # Credencial da conta inteira, ou com dois donos, não existe.
    for escopos in ({}, {"empresa_id": empresa_1, "loja_id": loja_1}):
        with pytest.raises(EscopoInvalido), transacao(engine_app, A) as tx:
            guardar_credencial(
                tx, chaves[A], tipo=pagamento, segredo=_segredo("sem-dono"), **escopos
            )

    # Outra conta não resolve a loja da conta A, nem com a própria chave nem com a de A.
    with pytest.raises(CredencialAusente), transacao(engine_app, B) as tx:
        resolver_credencial(tx, chaves[B], tipo=pagamento, loja_id=loja_1)
    with pytest.raises(ChaveDeOutraConta), transacao(engine_app, B) as tx:
        resolver_credencial(tx, chaves[A], tipo=pagamento, loja_id=loja_1)

    # Nunca gravada em claro: nenhuma coluna do core guarda o segredo, nem em texto nem em hex.
    with transacao(engine_app, A) as tx:
        valores = _valores_do_core(tx)
    for segredo in (recebedor_1, recebedor_2):
        hexa = segredo.encode().hex()
        assert [c for c, v in valores if segredo in v or hexa in v] == []

    # Nunca em log: nem no log da aplicação nem no SQL que o SQLAlchemy registra com parâmetros.
    assert any(r.name.startswith("sqlalchemy.engine") for r in caplog.records), (
        "a captura do log de SQL não pegou nada"
    )
    registros = caplog.text + "".join(r.getMessage() + repr(r.__dict__) for r in caplog.records)
    for segredo in (recebedor_1, recebedor_2):
        assert segredo not in registros
        assert not re.search(re.escape(segredo.encode().hex()), registros)
