"""Persistência da C2.4 com o papel da aplicação no Postgres."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from psycopg.errors import LockNotAvailable
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from contracts.catalogo import EscopoDoCatalogo
from contracts.conta import LojaRef, MarcaRef
from contracts.examples.pedido import REVISAO
from contracts.pedido import (
    AcaoDoPedido,
    AtorDoComando,
    EstadoDoPedido,
    PedidoRef,
    ReciboDoComando,
    RevisaoDoPedido,
    SituacaoDoPedido,
    TipoDeAtor,
)
from core.base.api import ChaveDeOutraConta, criar_engine, ponto_de_salvamento, transacao
from core.kernel.infra import pedido as infra
from core.kernel.tests.apoio_pedido import nova_chave
from core.organizacao import api as organizacao

pytestmark = pytest.mark.banco
A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
AGORA = datetime(2027, 1, 15, 12, tzinfo=UTC)
CHAVE = "revisao-do-pedido"
COMPARAVEL: dict[str, Any] = {"acao": "confirmar", "versao_esperada": 1}
CLIENTE = "contato-0001"


def _escopo(engine: Engine, conta: str) -> EscopoDoCatalogo:
    with transacao(engine, conta) as tx:
        marca = organizacao.criar_marca(tx, "Marca")
        empresa = organizacao.criar_empresa(tx, "Empresa XXXX")
        loja = organizacao.criar_loja(tx, empresa, "Loja", "America/Sao_Paulo")
        organizacao.ligar_marca_a_loja(tx, loja, marca)
    return EscopoDoCatalogo(
        marca=MarcaRef(tenant_id=conta, id=str(marca)),
        loja=LojaRef(tenant_id=conta, id=str(loja)),
    )


def _revisao(escopo: EscopoDoCatalogo, id_: str) -> RevisaoDoPedido:
    return RevisaoDoPedido.model_validate(
        {
            **REVISAO,
            "pedido": PedidoRef(tenant_id=escopo.tenant_id, id=id_),
            "escopo": escopo,
            "revisao": 1,
            "versao": 1,
        }
    )


def _situacao(revisao: RevisaoDoPedido) -> SituacaoDoPedido:
    return SituacaoDoPedido(
        pedido=revisao.pedido,
        loja=revisao.escopo.loja,
        revisao=revisao.revisao,
        versao=revisao.versao,
        estado=EstadoDoPedido.RASCUNHO,
        atualizado_em=AGORA,
        prazo=revisao.valida_ate,
    )


def test_revisao_e_recibo_persistem_isolados_e_o_snapshot_e_cifrado(engine_app: Engine) -> None:
    revisao = _revisao(_escopo(engine_app, A), "pedido-cifrado")
    outro = _revisao(_escopo(engine_app, B), "pedido-cifrado")
    chave_conta_a, chave_conta_b = nova_chave(A), nova_chave(B)
    with transacao(engine_app, A) as tx:
        infra.travar(tx, revisao.pedido, CHAVE)
        infra.gravar_situacao(tx, _situacao(revisao), None, cliente=CLIENTE)
        infra.gravar_revisao(tx, chave_conta_a, revisao)
        infra.gravar_recibo(tx, revisao.pedido, CHAVE, COMPARAVEL, 1)

    with transacao(engine_app, B) as tx:
        assert infra.ler_pedido(tx, outro.pedido) is None
        assert infra.ler_recibo(tx, B, CHAVE) is None
        assert infra.ler_revisao(tx, chave_conta_b, outro.pedido, 1) is None
        assert (
            tx.execute(
                text("SELECT count(*) FROM core.kernel_pedido WHERE tenant_id = :conta"),
                {"conta": A},
            ).scalar_one()
            == 0
        )
        with pytest.raises(ChaveDeOutraConta):
            infra.ler_revisao(tx, chave_conta_a, outro.pedido, 1)
        infra.gravar_situacao(tx, _situacao(outro), None, cliente=CLIENTE)
        infra.gravar_revisao(tx, chave_conta_b, outro)
        infra.gravar_recibo(tx, outro.pedido, CHAVE, COMPARAVEL, 1)

    with transacao(engine_app, A) as tx:
        assert infra.ler_pedido(tx, revisao.pedido) == infra.PedidoGravado(
            _situacao(revisao), CLIENTE, email_recusado=False, correcoes=0
        )
        assert infra.ler_revisao(tx, chave_conta_a, revisao.pedido, 1) == revisao
        assert infra.ler_recibo(tx, A, CHAVE) == (COMPARAVEL, 1)
        conteudo = tx.execute(
            text("SELECT conteudo FROM core.kernel_pedido_revisao WHERE pedido_id = :pedido"),
            {"pedido": revisao.pedido.id},
        ).scalar_one()
        assert revisao.cliente.encode() not in conteudo
        assert revisao.preco.linhas[0].nome.encode() not in conteudo
        for tabela in ("kernel_pedido_revisao", "kernel_pedido_recibo"):
            with pytest.raises(DBAPIError), ponto_de_salvamento(tx):
                tx.execute(
                    text(f"UPDATE core.{tabela} SET pedido_id = pedido_id WHERE pedido_id = :p"),
                    {"p": revisao.pedido.id},
                )


def test_compare_e_troque_rejeita_versao_concorrente(engine_app: Engine) -> None:
    revisao = _revisao(_escopo(engine_app, A), "pedido-concorrente")
    inicial = _situacao(revisao)
    espera = SituacaoDoPedido(
        pedido=inicial.pedido,
        loja=inicial.loja,
        revisao=inicial.revisao,
        versao=2,
        estado=EstadoDoPedido.AGUARDANDO_ACEITE,
        atualizado_em=AGORA,
        prazo=AGORA + timedelta(minutes=5),
    )
    cancelada = SituacaoDoPedido(
        pedido=inicial.pedido,
        loja=inicial.loja,
        revisao=inicial.revisao,
        versao=2,
        estado=EstadoDoPedido.CANCELADO,
        atualizado_em=AGORA,
    )
    with transacao(engine_app, A) as tx:
        infra.gravar_situacao(tx, inicial, None, cliente=CLIENTE)
        infra.gravar_revisao(tx, nova_chave(A), revisao)
    with transacao(engine_app, A) as tx:
        infra.gravar_situacao(tx, espera, inicial, cliente=CLIENTE)
        recibo = ReciboDoComando(
            chave="confirmacao-teste",
            acao=AcaoDoPedido.CONFIRMAR,
            pedido=inicial.pedido,
            revisao=inicial.revisao,
            de=inicial.estado,
            para=espera.estado,
            versao=espera.versao,
            ator=AtorDoComando(tipo=TipoDeAtor.CLIENTE, id=revisao.cliente),
            aplicado_em=AGORA,
        )
        infra.gravar_recibo(tx, inicial.pedido, recibo.chave, COMPARAVEL, recibo)
    with transacao(engine_app, A) as tx:
        with pytest.raises(infra.SituacaoMudou):
            infra.gravar_situacao(tx, cancelada, inicial, cliente=CLIENTE)
        gravado = infra.ler_pedido(tx, inicial.pedido)
        assert gravado is not None and gravado.situacao == espera
        assert infra.ler_recibo(tx, A, recibo.chave) == (COMPARAVEL, recibo)


@pytest.mark.parametrize(
    ("outro_pedido", "outra_chave"),
    [("pedido-b", "chave-a"), ("pedido-a", "chave-b")],
)
def test_travas_serializam_chave_e_pedido_antes_da_primeira_gravacao(
    engine_app: Engine, outro_pedido: str, outra_chave: str
) -> None:
    segundo = criar_engine(engine_app.url.render_as_string(hide_password=False), pool_size=1)
    try:
        with transacao(engine_app, A) as primeira:
            infra.travar(primeira, PedidoRef(tenant_id=A, id="pedido-a"), "chave-a")
            with pytest.raises(DBAPIError) as erro, transacao(segundo, A) as tx:
                tx.execute(text("SET LOCAL lock_timeout = '200ms'"))
                infra.travar(tx, PedidoRef(tenant_id=A, id=outro_pedido), outra_chave)
            assert isinstance(erro.value.orig, LockNotAvailable)
            with transacao(segundo, B) as tx:
                infra.travar(tx, PedidoRef(tenant_id=B, id="pedido-a"), "chave-a")
    finally:
        segundo.dispose()


def test_recibo_com_pagador_e_recusado_pelo_banco(engine_app: Engine) -> None:
    revisao = _revisao(_escopo(engine_app, A), "pedido-sem-pagador")
    with transacao(engine_app, A) as tx:
        infra.gravar_situacao(tx, _situacao(revisao), None, cliente=CLIENTE)
        infra.gravar_revisao(tx, nova_chave(A), revisao)
        with pytest.raises(DBAPIError), ponto_de_salvamento(tx):
            infra.gravar_recibo(tx, revisao.pedido, "com-pagador", {"pagador": {}}, 1)
