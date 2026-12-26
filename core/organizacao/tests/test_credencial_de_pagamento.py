"""Achado 1 da revisão do PR #37: o recebedor do Pix vem da empresa da loja (ADR-45, ADR-19).

A marca não tem empresa e se liga a lojas de empresas diferentes (relação N:N). Credencial de
pagamento na marca mandaria o Pix de uma loja para o recebedor de outra empresa: o tipo
`PAGAMENTO` só aceita loja ou empresa, e a resolução ignora a marca. Segredos fictícios.
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from core.base.api import ChaveDaConta, chave_da_conta, criar_chave_da_conta, transacao
from core.organizacao.api import (
    EscopoInvalido,
    TipoDeCredencial,
    criar_empresa,
    criar_loja,
    criar_marca,
    guardar_credencial,
    ligar_marca_a_loja,
    resolver_credencial,
)

pytestmark = pytest.mark.banco

A = "conta-aaaaaaaaaaaaaaaag"
PAGAMENTO, CANAL = TipoDeCredencial.PAGAMENTO, TipoDeCredencial.CANAL


class _Cofre:
    def __init__(self) -> None:
        self.guardadas: dict[str, bytes] = {}

    def ler(self, conta: str) -> bytes | None:
        return self.guardadas.get(conta)

    def gravar_se_ausente(self, conta: str, embrulhada: bytes) -> bool:
        if conta in self.guardadas:
            return False
        self.guardadas[conta] = embrulhada
        return True

    def apagar(self, conta: str) -> None:
        self.guardadas.pop(conta, None)


@pytest.fixture
def chave() -> ChaveDaConta:
    cofre, mestra = _Cofre(), os.urandom(32)
    criar_chave_da_conta(cofre, mestra, A)
    return chave_da_conta(cofre, mestra, A)


def _segredo(rotulo: str) -> str:
    return f"credencial-ficticia-{rotulo}-{uuid.uuid4().hex}"


def test_pagamento_com_marca_compartilhada_vem_da_empresa_da_loja(
    engine_app: Engine, chave: ChaveDaConta
) -> None:
    recebedor_1, recebedor_2 = _segredo("empresa-1"), _segredo("empresa-2")
    with transacao(engine_app, A) as tx:
        empresa_1 = criar_empresa(tx, "empresa 1")
        empresa_2 = criar_empresa(tx, "empresa 2")
        loja_1 = criar_loja(tx, empresa_1, "loja 1", "America/Sao_Paulo")
        loja_2 = criar_loja(tx, empresa_2, "loja 2", "America/Sao_Paulo")
        marca = criar_marca(tx, "marca compartilhada")
        ligar_marca_a_loja(tx, loja_1, marca)
        ligar_marca_a_loja(tx, loja_2, marca)
        guardar_credencial(tx, chave, tipo=PAGAMENTO, segredo=recebedor_1, empresa_id=empresa_1)
        guardar_credencial(tx, chave, tipo=PAGAMENTO, segredo=recebedor_2, empresa_id=empresa_2)
        # A marca compartilhada tem credencial de canal (número por marca, ADR-72).
        guardar_credencial(tx, chave, tipo=CANAL, segredo=_segredo("canal"), marca_id=marca)

    # Pagamento na marca gravado por fora da api também é recusado, pelo CHECK do banco.
    with pytest.raises(IntegrityError) as erro, transacao(engine_app, A) as tx:
        tx.execute(
            text(
                "INSERT INTO core.organizacao_credencial "
                "(tenant_id, id, tipo, marca_id, segredo_cifrado) "
                "VALUES (:t, :i, 'pagamento', :m, :s)"
            ),
            {"t": A, "i": uuid.uuid4(), "m": marca, "s": os.urandom(48)},
        )
    assert getattr(erro.value.orig, "sqlstate", None) == "23514"
    assert "pagamento_sem_marca" in str(erro.value.orig)
    # `criar_engine` esconde os parâmetros (cifrado, ids) da mensagem do erro.
    assert "SQL parameters hidden" in str(erro.value)

    with transacao(engine_app, A) as tx:
        assert resolver_credencial(
            tx, chave, tipo=CANAL, loja_id=loja_2, marca_id=marca
        ).escopo == ("marca")
        for loja, empresa, recebedor in (
            (loja_1, empresa_1, recebedor_1),
            (loja_2, empresa_2, recebedor_2),
        ):
            resolvida = resolver_credencial(tx, chave, tipo=PAGAMENTO, loja_id=loja, marca_id=marca)
            assert (resolvida.escopo, resolvida.dono_id, resolvida.segredo) == (
                "empresa",
                empresa,
                recebedor,
            )


def test_pagamento_na_marca_e_recusado_antes_do_banco(
    engine_app: Engine, chave: ChaveDaConta
) -> None:
    with transacao(engine_app, A) as tx:
        marca = criar_marca(tx, "marca de teste")
    with pytest.raises(EscopoInvalido), transacao(engine_app, A) as tx:
        guardar_credencial(tx, chave, tipo=PAGAMENTO, segredo=_segredo("marca"), marca_id=marca)
    # O número do consumidor é por marca (ADR-72): credencial de canal na marca segue valendo.
    with transacao(engine_app, A) as tx:
        guardar_credencial(tx, chave, tipo=CANAL, segredo=_segredo("canal"), marca_id=marca)
