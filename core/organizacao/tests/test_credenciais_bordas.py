"""Bordas da credencial no escopo dono (C0.4b, ADR-45, ADR-11).

Escopo inválido recusado antes do banco, ordem loja > marca ligada > empresa, substituição,
cifrado trocado entre donos e CHECK de um dono no próprio banco. Segredos fictícios.
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import IntegrityError

from core.base.api import (
    ChaveDaConta,
    ChaveDeOutraConta,
    CifraIlegivel,
    chave_da_conta,
    criar_chave_da_conta,
    transacao,
)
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

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
CANAL = TipoDeCredencial.CANAL


class _Cofre:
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


@pytest.fixture
def chaves() -> dict[str, ChaveDaConta]:
    cofre, mestra = _Cofre(), os.urandom(32)
    for conta in (A, B):
        criar_chave_da_conta(cofre, mestra, conta)
    return {conta: chave_da_conta(cofre, mestra, conta) for conta in (A, B)}


def _segredo() -> str:
    return f"credencial-ficticia-{uuid.uuid4().hex}"


def test_escopo_invalido_e_recusado_antes_do_banco(
    engine_app: Engine, chaves: dict[str, ChaveDaConta]
) -> None:
    with transacao(engine_app, A) as tx:
        empresa = criar_empresa(tx, "empresa de teste")
        marca = criar_marca(tx, "marca de teste")
        loja = criar_loja(tx, empresa, "loja de teste", "America/Sao_Paulo")
    comandos: list[str] = []

    def _antes(*args: object) -> None:
        comandos.append(str(args[2]))

    event.listen(engine_app, "before_cursor_execute", _antes)
    try:
        for escopos in (
            {"marca_id": marca, "loja_id": loja},
            {"empresa_id": empresa, "marca_id": marca, "loja_id": loja},
            {},
        ):
            with pytest.raises(EscopoInvalido), transacao(engine_app, A) as tx:
                guardar_credencial(tx, chaves[A], tipo=CANAL, segredo=_segredo(), **escopos)
        with pytest.raises(ValueError), transacao(engine_app, A) as tx:
            guardar_credencial(tx, chaves[A], tipo=CANAL, segredo="", loja_id=loja)
        with pytest.raises(ChaveDeOutraConta), transacao(engine_app, A) as tx:
            guardar_credencial(tx, chaves[B], tipo=CANAL, segredo=_segredo(), loja_id=loja)
    finally:
        event.remove(engine_app, "before_cursor_execute", _antes)
    assert not any("organizacao_credencial" in c for c in comandos)


def test_ordem_loja_marca_ligada_empresa_e_substituicao(
    engine_app: Engine, chaves: dict[str, ChaveDaConta]
) -> None:
    da_empresa, da_marca, da_loja, nova = _segredo(), _segredo(), _segredo(), _segredo()
    with transacao(engine_app, A) as tx:
        empresa = criar_empresa(tx, "empresa de teste")
        marca = criar_marca(tx, "marca ligada")
        solta = criar_marca(tx, "marca sem ligação")
        loja = criar_loja(tx, empresa, "loja de teste", "America/Sao_Paulo")
        ligar_marca_a_loja(tx, loja, marca)
        primeira = guardar_credencial(
            tx, chaves[A], tipo=CANAL, segredo=da_empresa, empresa_id=empresa
        )
        guardar_credencial(tx, chaves[A], tipo=CANAL, segredo=da_marca, marca_id=marca)
        guardar_credencial(tx, chaves[A], tipo=CANAL, segredo=_segredo(), marca_id=solta)

    with transacao(engine_app, A) as tx:
        assert resolver_credencial(tx, chaves[A], tipo=CANAL, loja_id=loja).escopo == "empresa"
        por_marca = resolver_credencial(tx, chaves[A], tipo=CANAL, loja_id=loja, marca_id=marca)
        assert (por_marca.escopo, por_marca.segredo) == ("marca", da_marca)
        # Marca não ligada à loja não vale: cai na empresa da loja.
        sem_ligacao = resolver_credencial(tx, chaves[A], tipo=CANAL, loja_id=loja, marca_id=solta)
        assert (sem_ligacao.escopo, sem_ligacao.segredo) == ("empresa", da_empresa)
        guardar_credencial(tx, chaves[A], tipo=CANAL, segredo=da_loja, loja_id=loja)
        da_propria = resolver_credencial(tx, chaves[A], tipo=CANAL, loja_id=loja, marca_id=marca)
        assert (da_propria.escopo, da_propria.dono_id) == ("loja", loja)

        # Guardar de novo no mesmo dono substitui, com o mesmo id.
        assert (
            guardar_credencial(tx, chaves[A], tipo=CANAL, segredo=nova, empresa_id=empresa)
            == primeira
        )
        contagem = tx.execute(
            text("SELECT count(*) FROM core.organizacao_credencial WHERE empresa_id = :e"),
            {"e": empresa},
        ).scalar_one()
        assert contagem == 1
    with transacao(engine_app, A) as tx:
        tx.execute(text("DELETE FROM core.organizacao_credencial WHERE loja_id = :l"), {"l": loja})
        assert resolver_credencial(tx, chaves[A], tipo=CANAL, loja_id=loja).segredo == nova


def test_cifrado_copiado_para_outro_dono_nao_abre(
    engine_app: Engine, chaves: dict[str, ChaveDaConta]
) -> None:
    with transacao(engine_app, A) as tx:
        empresa_1 = criar_empresa(tx, "empresa 1")
        empresa_2 = criar_empresa(tx, "empresa 2")
        loja_2 = criar_loja(tx, empresa_2, "loja 2", "America/Sao_Paulo")
        guardar_credencial(tx, chaves[A], tipo=CANAL, segredo=_segredo(), empresa_id=empresa_1)
        guardar_credencial(tx, chaves[A], tipo=CANAL, segredo=_segredo(), empresa_id=empresa_2)
        tx.execute(
            text(
                "UPDATE core.organizacao_credencial SET segredo_cifrado = ("
                "SELECT segredo_cifrado FROM core.organizacao_credencial WHERE empresa_id = :e1) "
                "WHERE empresa_id = :e2"
            ),
            {"e1": empresa_1, "e2": empresa_2},
        )
    with pytest.raises(CifraIlegivel), transacao(engine_app, A) as tx:
        resolver_credencial(tx, chaves[A], tipo=CANAL, loja_id=loja_2)


def test_banco_recusa_credencial_com_dois_donos(
    engine_app: Engine, chaves: dict[str, ChaveDaConta]
) -> None:
    with transacao(engine_app, A) as tx:
        empresa = criar_empresa(tx, "empresa de teste")
        loja = criar_loja(tx, empresa, "loja de teste", "America/Sao_Paulo")
    with pytest.raises(IntegrityError) as erro, transacao(engine_app, A) as tx:
        tx.execute(
            text(
                "INSERT INTO core.organizacao_credencial "
                "(tenant_id, id, tipo, empresa_id, loja_id, segredo_cifrado) "
                "VALUES (:t, :i, 'canal', :e, :l, :s)"
            ),
            {"t": A, "i": uuid.uuid4(), "e": empresa, "l": loja, "s": os.urandom(40)},
        )
    assert getattr(erro.value.orig, "sqlstate", None) == "23514"
