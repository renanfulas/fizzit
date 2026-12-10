"""Bordas da C0.4d além dos aceites: validação do pedido, `repr` sem dado e deduplicação exata.

Os aceites ficam nos outros arquivos; aqui entram as regras que a implementação acrescentou:
`True` e `1` não são a mesma precondição, `repr` não traz carga nem id externo, limites inválidos
são recusados, resposta do provedor sem id utilizável vira resultado desconhecido e conclusão de
outra tentativa não muda nada.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine

from core.efeitos.tests.apoio import (
    INICIO,
    A,
    ProvedorFalso,
    admitir,
    cena,
    ciclo,
    concluir,
    gravar_estado,
    motivos,
    pedido,
    registrar,
    situacao,
)


def test_pedido_recusa_tipos_disfarcados_sem_citar_a_carga() -> None:
    from core.efeitos.api import PedidoInvalido

    casos: list[dict[str, Any]] = [
        {"revisao": True},
        {"versao": 2**63},
        {"precondicoes": {"Etapa": "x"}},
        {"precondicoes": {"nome": "Cliente Teste"}},
        {"precondicoes": {"n": 2**63}},
        {"acao": "Enviar"},
        {"origem": "x" * 257},
        {"uso": (("Mensagens", 1),)},
        {"uso": (("mensagens", -1),)},
        {"classe": "conversacional", "versao_controle": True},
    ]
    for campos in casos:
        with pytest.raises(PedidoInvalido) as erro:
            pedido(marcador="MARCADOR-BORDA-0001", **campos)
        assert "MARCADOR-BORDA-0001" not in str(erro.value)


def test_repr_nao_traz_carga_nem_id_externo() -> None:
    from core.efeitos.api import (
        Desfecho,
        Efeito,
        ModoDaTentativa,
        Reconciliacao,
        Reconciliado,
        Tentativa,
        TipoDeDesfecho,
    )

    novo = pedido(marcador="MARCADOR-REPR-0001")
    efeito = Efeito(
        conta=A,
        operacao_id=uuid4(),
        acao="enviar_mensagem",
        chave_idempotencia="fz-0",
        destinatario=None,
        prazo=INICIO,
        carga=novo.carga,
    )
    tentativa = Tentativa(
        conta=A,
        operacao_id=uuid4(),
        destinatario=None,
        modo=ModoDaTentativa.ENVIAR,
        tentativa_id=uuid4(),
        acao="enviar_mensagem",
        chave_idempotencia="fz-0",
        prazo=INICIO,
        carga=novo.carga,
    )
    externo = "wamid.FICTICIO-REPR-0001"
    textos = [
        repr(novo),
        repr(efeito),
        repr(tentativa),
        repr(Desfecho(tipo=TipoDeDesfecho.ACEITO, id_externo=externo)),
        repr(Reconciliado(situacao=Reconciliacao.EFETIVADO, id_externo=externo)),
    ]
    for texto in textos:
        assert "MARCADOR-REPR-0001" not in texto
        assert externo not in texto


def test_limites_invalidos_sao_recusados() -> None:
    from core.efeitos.api import LimitesDoDespacho

    um = timedelta(seconds=1)
    for em_voo, espera, prazo, lote in (
        (timedelta(0), um, um, 1),
        (um, -um, um, 1),
        (um, um, um, 0),
        (um, um, um, True),
    ):
        with pytest.raises(ValueError):
            LimitesDoDespacho(em_voo=em_voo, espera=espera, prazo_de_reconciliacao=prazo, lote=lote)


@pytest.mark.banco
def test_precondicao_true_e_1_nao_sao_o_mesmo_pedido(banco: Engine, chaves: dict[str, Any]) -> None:
    from core.base.api import transacao
    from core.efeitos.api import ConflitoDeOrigem, registrar_operacao

    agregado = uuid4()
    origem = "kernel:confirmacao:tipo-0001"
    primeiro = registrar(
        banco, chaves[A], A, origem=origem, agregado=agregado, precondicoes={"aceite": True}
    )
    assert primeiro.nova
    with pytest.raises(ConflitoDeOrigem), transacao(banco, A) as tx:
        gravar_estado(tx, agregado, 1)
        registrar_operacao(
            tx, chaves[A], pedido(origem=origem, agregado=agregado, precondicoes={"aceite": 1})
        )
    lida = situacao(banco, A, primeiro.operacao_id)
    assert type(dict(lida.precondicoes)["aceite"]) is bool


class _SemId(ProvedorFalso):
    """Responde sem id utilizável: não dá para saber o que saiu."""

    def executar(self, efeito: Any) -> str:
        super().executar(efeito)
        return ""


@pytest.mark.banco
def test_resposta_sem_id_vira_desconhecido_e_reconcilia(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    from core.efeitos.api import EstadoDaOperacao

    c = cena(chaves, provedor=_SemId())
    feita = registrar(banco, chaves[A], A, destinatario=uuid4())
    ciclo(c.despachante, banco, A)
    lida = situacao(banco, A, feita.operacao_id)
    assert lida.estado == EstadoDaOperacao.DESCONHECIDA
    assert motivos(c.alertas, feita.operacao_id) == ["resultado_desconhecido"]
    c.relogio.avancar(timedelta(seconds=10))
    ciclo(c.despachante, banco, A)
    assert c.provedor.tipos(feita.operacao_id) == ["executar", "reconciliar"]
    assert situacao(banco, A, feita.operacao_id).estado == EstadoDaOperacao.ACEITA
    assert len(c.provedor.efeitos[lida.chave_idempotencia]) == 1


@pytest.mark.banco
def test_conclusao_de_outra_tentativa_e_ignorada(banco: Engine, chaves: dict[str, Any]) -> None:
    from dataclasses import replace

    from core.efeitos.api import Desfecho, EstadoDaOperacao, TipoDeDesfecho

    c = cena(chaves)
    feita = registrar(banco, chaves[A], A, destinatario=uuid4())
    [tentativa] = admitir(c.despachante, banco, A)
    falsa = replace(tentativa, tentativa_id=uuid4())
    concluir(c.despachante, banco, A, falsa, Desfecho(tipo=TipoDeDesfecho.ACEITO, id_externo="x"))
    assert situacao(banco, A, feita.operacao_id).estado == EstadoDaOperacao.EM_VOO
    concluir(c.despachante, banco, A, tentativa, c.despachante.executar(tentativa))
    assert situacao(banco, A, feita.operacao_id).estado == EstadoDaOperacao.ACEITA
