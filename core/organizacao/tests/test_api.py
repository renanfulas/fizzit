"""Api de `organizacao`: relações da conta e fronteira entre contas (ADR-19, ADR-82)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"


def test_fuso_invalido_falha_antes_do_banco() -> None:
    from core.organizacao.dominio.fuso import FusoInvalido, validar_fuso

    assert validar_fuso("America/Sao_Paulo") == "America/Sao_Paulo"
    for fuso in ("", "Marte/Base", "../etc/passwd", " UTC", "/UTC"):
        with pytest.raises(FusoInvalido):
            validar_fuso(fuso)


@pytest.mark.banco
def test_monta_a_organizacao_da_conta(engine_app: Engine) -> None:
    from core.base.api import transacao
    from core.organizacao import api

    with transacao(engine_app, A) as tx:
        empresa = api.criar_empresa(tx, "Empresa Teste")
        marca = api.criar_marca(tx, "Marca Teste")
        loja = api.criar_loja(tx, empresa, "Loja Centro", "America/Sao_Paulo")
        local = api.criar_local_estoque(tx, "Depósito")
        api.ligar_marca_a_loja(tx, loja, marca)
        api.ligar_marca_a_loja(tx, loja, marca)  # repetir não duplica
        api.ligar_local_estoque_a_loja(tx, local, loja)
    assert all(i.version == 7 for i in (empresa, marca, loja, local))
    with transacao(engine_app, A, somente_leitura=True) as tx:
        assert api.fuso_da_loja(tx, loja) == "America/Sao_Paulo"
        assert api.marcas_da_loja(tx, loja) == [marca]
        assert api.locais_estoque_da_loja(tx, loja) == [local]
        conta = tx.execute(
            text("SELECT tenant_id FROM core.organizacao_loja WHERE id = :i"), {"i": loja}
        ).scalar_one()
    assert conta == A
    with transacao(engine_app, B, somente_leitura=True) as tx:
        assert api.fuso_da_loja(tx, loja) is None
        assert api.marcas_da_loja(tx, loja) == []


@pytest.mark.banco
def test_relacao_nao_liga_linhas_de_outra_conta(engine_app: Engine) -> None:
    from core.base.api import transacao
    from core.organizacao import api

    with transacao(engine_app, A) as tx:
        marca_a = api.criar_marca(tx, "Marca da conta a")
    with transacao(engine_app, B) as tx:
        empresa_b = api.criar_empresa(tx, "Empresa da conta b")
        loja_b = api.criar_loja(tx, empresa_b, "Loja da conta b", "America/Manaus")
    with pytest.raises(IntegrityError), transacao(engine_app, B) as tx:
        api.ligar_marca_a_loja(tx, loja_b, marca_a)
    with pytest.raises(IntegrityError), transacao(engine_app, B) as tx:
        api.ligar_local_estoque_a_loja(tx, uuid.uuid4(), loja_b)


@pytest.mark.banco
def test_empresa_da_loja_e_lojas_da_conta_respeitam_a_conta(engine_app: Engine) -> None:
    from core.base.api import transacao
    from core.organizacao import api

    with transacao(engine_app, A) as tx:
        empresa = api.criar_empresa(tx, "Empresa Teste")
        loja = api.criar_loja(tx, empresa, "Loja Norte", "America/Sao_Paulo")
    with transacao(engine_app, B, somente_leitura=True) as tx:
        assert api.empresa_da_loja(tx, loja) is None
        assert (loja, empresa) not in api.lojas_da_conta(tx)
    with transacao(engine_app, A, somente_leitura=True) as tx:
        assert api.empresa_da_loja(tx, loja) == empresa
        assert api.empresa_da_loja(tx, uuid.uuid4()) is None
        assert (loja, empresa) in api.lojas_da_conta(tx)
