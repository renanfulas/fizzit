"""Aceites da C1.10: a nota privada do copiloto na outbox (ADR-58, ADR-79, ADR-125).

Escritos antes do código (risco alto). O despachante é o de `core/efeitos`, com o conferente do
controle, como o `bootstrap/` os liga.
"""

from __future__ import annotations

import traceback
from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine

from contracts.canal import CanalRef, ConversaNoCanal, IdentidadeNoCanal, Texto
from contracts.conta import ContaDivergente
from contracts.nota import PedidoDeNota
from core.base.api import transacao
from core.envio.tests.apoio import (
    A,
    ProvedorFalso,
    Relogio,
    api,
    chaves_ficticias,
    ciclos,
    despachante,
    engine_curto,
    limpar_core,
    situacao,
)

TEXTO = "Cliente Teste pediu a torta: R$ 22,00."
CONVERSA = ConversaNoCanal(canal=CanalRef(tenant_id=A, id="canal-0001"), id="4321")


class ProvedorQueGuarda(ProvedorFalso):
    def __init__(self) -> None:
        super().__init__()
        self.efeitos: list[Any] = []

    def executar(self, efeito: Any) -> str:
        self.efeitos.append(efeito)
        return super().executar(efeito)


@pytest.fixture
def banco(engine_admin: Engine, engine_app: Engine) -> Iterator[Engine]:
    limpar_core(engine_admin)
    engine = engine_curto(engine_app)
    yield engine
    engine.dispose()


@pytest.fixture
def chaves() -> dict[str, Any]:
    return chaves_ficticias()


def _nota(ident: UUID, versao: int = 0, **mudancas: Any) -> Any:
    campos: dict[str, Any] = {
        "conversa_id": ident,
        "origem": f"conversas:nota:{uuid4()}",
        "versao_controle": versao,
        "conversa": CONVERSA,
        "texto": TEXTO,
    }
    return api("core.envio.api").NotaARegistrar(**{**campos, **mudancas})


def _registrar(engine: Engine, chaves: dict[str, Any], pedido: Any) -> Any:
    with transacao(engine, A) as tx:
        return api("core.envio.api").registrar_nota(tx, chaves[A], pedido)


@pytest.mark.banco
def test_nota_sai_pela_outbox_e_volta_inteira(banco: Engine, chaves: dict[str, Any]) -> None:
    envio, efeitos = api("core.envio.api"), api("core.efeitos.api")
    provedor, relogio, conversa = ProvedorQueGuarda(), Relogio(), uuid4()
    registrada = _registrar(banco, chaves, _nota(conversa))
    ciclos(despachante(chaves, provedor, relogio), banco, relogio, A, 1)

    (efeito,) = provedor.efeitos
    assert efeito.operacao_id == registrada.operacao_id
    assert efeito.acao == envio.ACAO_NOTA != envio.ACAO_RESPOSTA
    vista = situacao(banco, A, registrada.operacao_id)
    assert vista.classe is efeitos.ClasseDoEfeito.CONVERSACIONAL
    assert vista.agregado == efeitos.RefAgregado(tipo=envio.AGREGADO_CONVERSA, id=conversa)
    assert vista.estado is efeitos.EstadoDaOperacao.ACEITA
    assert envio.montar_nota(efeito.carga, efeito.chave_idempotencia) == PedidoDeNota(
        chave=efeito.chave_idempotencia, conversa=CONVERSA, texto=TEXTO
    )


@pytest.mark.banco
def test_nota_e_recusada_com_humano_ou_versao_nova(banco: Engine, chaves: dict[str, Any]) -> None:
    envio, conversa = api("core.envio.api"), uuid4()
    with transacao(banco, A) as tx:
        humano = envio.assumir(tx, conversa).versao
    assert _registrar(banco, chaves, _nota(conversa, 0)) == envio.RespostaRecusada("controle_mudou")
    assert _registrar(banco, chaves, _nota(conversa, humano)) == envio.RespostaRecusada(
        "humano_no_controle"
    )
    provedor, relogio = ProvedorFalso(), Relogio()
    ciclos(despachante(chaves, provedor, relogio), banco, relogio, A, 1)
    assert provedor.executadas == []


@pytest.mark.banco
@pytest.mark.parametrize("mudanca", ["assumir", "encerrar_atendimento"])
def test_nota_na_fila_cai_na_admissao_se_o_controle_muda(
    banco: Engine, chaves: dict[str, Any], mudanca: str
) -> None:
    envio, efeitos = api("core.envio.api"), api("core.efeitos.api")
    conversa = uuid4()
    registrada = _registrar(banco, chaves, _nota(conversa))
    with transacao(banco, A) as tx:
        getattr(envio, mudanca)(tx, conversa)
    provedor, relogio = ProvedorFalso(), Relogio()
    ciclos(despachante(chaves, provedor, relogio), banco, relogio, A, 3)
    assert provedor.executadas == []
    assert situacao(banco, A, registrada.operacao_id).estado is efeitos.EstadoDaOperacao.BLOQUEADA


@pytest.mark.banco
def test_nota_sem_resultado_nao_segura_a_resposta_ao_cliente(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    """Nem que o destinatário da resposta seja o próprio id da conversa (ADR-79)."""
    envio, efeitos = api("core.envio.api"), api("core.efeitos.api")

    class NotaPendurada(ProvedorQueGuarda):
        def executar(self, efeito: Any) -> str:
            if efeito.acao == envio.ACAO_NOTA:
                raise efeitos.EfeitoDesconhecido
            return super().executar(efeito)

        def reconciliar(self, efeito: Any) -> Any:
            return efeitos.Reconciliado(situacao=efeitos.Reconciliacao.INDETERMINADO)

    conversa, relogio = uuid4(), Relogio()
    provedor = NotaPendurada()
    worker = despachante(chaves, provedor, relogio)
    nota = _registrar(banco, chaves, _nota(conversa))
    ciclos(worker, banco, relogio, A, 1)
    assert situacao(banco, A, nota.operacao_id).estado is efeitos.EstadoDaOperacao.DESCONHECIDA

    with transacao(banco, A) as tx:
        assert not envio.resposta_em_aberto(tx, conversa)
        assert envio.conversas_com_resposta_em_aberto(tx) == []
        resposta = envio.responder(
            tx,
            chaves[A],
            envio.PedidoDeResposta(
                conversa_id=conversa,
                origem=f"conversas:turno:{uuid4()}",
                destinatario=conversa,
                versao_controle=0,
                carga=envio.carga_do_envio(
                    para=IdentidadeNoCanal(canal=CONVERSA.canal, id_no_canal="9001"),
                    conteudo=Texto(corpo="Oi"),
                ),
            ),
        )
    ciclos(worker, banco, relogio, A, 1)
    assert provedor.executadas == [resposta.operacao_id]


@pytest.mark.banco
def test_conversa_de_outra_conta_nao_e_registrada(banco: Engine, chaves: dict[str, Any]) -> None:
    alheia = ConversaNoCanal(
        canal=CanalRef(tenant_id="conta-bbbbbbbbbbbbbbbbr", id="canal-0001"), id="4321"
    )
    with pytest.raises(ContaDivergente):
        _registrar(banco, chaves, _nota(uuid4(), conversa=alheia))


# --- O texto é dado pessoal -----------------------------------------------------------------------


def test_o_texto_nao_aparece_em_repr() -> None:
    assert "Cliente Teste" not in repr(_nota(uuid4()))


@pytest.mark.parametrize("texto", ["", "Cliente Teste " * 400, 7])
def test_nota_fora_do_contrato_e_recusada_sem_mostrar_o_texto(texto: Any) -> None:
    with pytest.raises(api("core.envio.api").CargaInvalida) as erro:
        _nota(uuid4(), texto=texto)
    assert erro.value.__context__ is None
    assert "Cliente Teste " * 2 not in "".join(traceback.format_exception(erro.value))


def test_cartao_no_texto_nao_vai_para_a_carga() -> None:
    envio = api("core.envio.api")
    pedido = _nota(uuid4(), texto="Cartão 4111 1111 1111 1111")
    assert b"4111" not in pedido.carga
    assert "4111" not in envio.montar_nota(pedido.carga, "chave-0001").texto


def test_carga_de_outra_acao_nao_vira_nota_nem_a_nota_vira_envio() -> None:
    envio = api("core.envio.api")
    do_envio = envio.carga_do_envio(
        para=IdentidadeNoCanal(canal=CONVERSA.canal, id_no_canal="9001"),
        conteudo=Texto(corpo="Cliente Teste"),
        conversa=CONVERSA,
    )
    ruins = (do_envio, b"Cliente Teste", b'{"chave": "x", "texto": "Cliente Teste"}', b"[]")
    for carga in ruins:
        with pytest.raises(envio.CargaInvalida) as erro:
            envio.montar_nota(carga, "chave-0001")
        assert erro.value.__context__ is None and "Cliente" not in str(erro.value)
    with pytest.raises(envio.CargaInvalida):
        envio.montar_envio(_nota(uuid4()).carga, "chave-0001")
