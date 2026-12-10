"""Aceite da C0.6: duas contas não veem os envelopes uma da outra (ADR-18, ADR-42, ADR-71).

Contrato completo no topo de `test_ingress.py`. O que este teste fixa:

- Cada empresa fala por uma instalação própria do Chatwoot (ADR-96, condição 3): o mesmo id de
  evento e a mesma conversa nos dois namespaces dão dois envelopes, um em cada conta.
- Na transação de uma conta, `conversas_pendentes`, `envelopes_pendentes`, `ler_envelope`,
  `capturas_pendentes`, `marcar_consumidos` e o SQL cru do papel da aplicação só alcançam linhas
  dela.
- `Envelopes.entregar` na transação de outra conta levanta `ContaDaTransacaoDivergente`; chave
  de outra conta levanta `ChaveDeOutraConta`; nada é gravado.
- Toda tabela `core.entrada_*` tem RLS forçada com a política padrão, `tenant_id` primeiro na
  chave primária e classe de dado em toda coluna.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, text

from contracts.rotas import OrigemAutenticada, RotaResolvida
from core.entrada.api import Admitida, ContaDaTransacaoDivergente, EventoAdmitido
from core.entrada.tests.apoio_ingress import (
    CANAL_A,
    CANAL_B,
    INBOX_A,
    INBOX_B,
    NS_A,
    NS_B,
    A,
    B,
    api,
    conferir_catalogo,
    contar,
    corpo,
    montar,
    pendentes,
    receber,
    requisicao,
    wamid_sintetico,
)

pytestmark = pytest.mark.banco


def test_duas_contas_nao_veem_envelopes_uma_da_outra(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import ChaveDeOutraConta, transacao

    entrada = api()
    ingress = montar(chaves)
    da_a = receber(
        banco_ingress,
        ingress,
        requisicao(
            "evento-0001",
            corpo(
                texto="Cliente Teste MARCADOR-AAAA",
                id_mensagem=wamid_sintetico("conta-aaaa"),
                midias=("midia-aaaa",),
            ),
        ),
    )
    da_b = receber(
        banco_ingress,
        ingress,
        requisicao(
            "evento-0001",
            corpo(
                texto="Cliente Teste MARCADOR-BBBB",
                id_mensagem=wamid_sintetico("conta-bbbb"),
                midias=("midia-bbbb",),
            ),
            namespace=NS_B,
            conexao=INBOX_B,
        ),
    )
    assert isinstance(da_a.resultado, Admitida) and isinstance(da_b.resultado, Admitida)
    [env_a] = pendentes(banco_ingress, chaves, A)
    [env_b] = pendentes(banco_ingress, chaves, B)
    assert env_a.id != env_b.id
    assert env_a.conversa == entrada.RefConversa(canal=CANAL_A, conversa="conversa-0001")
    assert env_b.conversa == entrada.RefConversa(canal=CANAL_B, conversa="conversa-0001")
    assert env_a.texto == "Cliente Teste MARCADOR-AAAA"
    assert env_b.texto == "Cliente Teste MARCADOR-BBBB"

    # Leitura pela api e pelo SQL cru do papel da aplicação: só a própria conta.
    for conta, meu, alheio in ((A, env_a, env_b), (B, env_b, env_a)):
        with transacao(banco_ingress, conta) as tx:
            assert entrada.conversas_pendentes(tx, limite=10) == [meu.conversa]
            assert entrada.envelopes_pendentes(tx, chaves[conta], alheio.conversa, limite=10) == []
            assert entrada.ler_envelope(tx, chaves[conta], alheio.id) is None
            assert entrada.ler_envelope(tx, chaves[conta], meu.id) is not None
            assert {c.envelope_id for c in entrada.capturas_pendentes(tx)} == {meu.id}
            assert entrada.marcar_consumidos(tx, [alheio.id]) == 0
            vistas = {
                str(r[0]) for r in tx.execute(text("SELECT tenant_id FROM core.entrada_envelope"))
            }
            assert vistas == {conta}
            alterada = tx.execute(
                text("UPDATE core.entrada_envelope SET tenant_id = tenant_id WHERE id = :i"),
                {"i": alheio.id},
            )
            assert alterada.rowcount == 0
    assert [e.id for e in pendentes(banco_ingress, chaves, A)] == [env_a.id]
    assert [e.id for e in pendentes(banco_ingress, chaves, B)] == [env_b.id]

    # Chave de outra conta: recusada antes de ler ou gravar.
    with transacao(banco_ingress, B, somente_leitura=True) as tx, pytest.raises(ChaveDeOutraConta):
        entrada.ler_envelope(tx, chaves[A], env_b.id)

    # Evento roteado para A entregue numa transação de B: recusado, nada gravado.
    rota_a = ingress.diretorio.resolver(OrigemAutenticada(namespace=NS_A, conexao=INBOX_A))
    assert isinstance(rota_a, RotaResolvida) and rota_a.tenant_id == A
    evento = EventoAdmitido(
        rota=rota_a,
        id_evento="evento-cruzado-0001",
        corpo=corpo(id_mensagem=wamid_sintetico("cruzado")),
        recebido_em=ingress.relogio(),
        atrasado=False,
    )
    antes = contar(engine_admin, "entrada_envelope")
    with pytest.raises(ContaDaTransacaoDivergente), transacao(banco_ingress, B) as tx:
        ingress.envelopes.entregar(tx, evento)
    assert contar(engine_admin, "entrada_envelope") == antes

    # Catálogo: toda tabela da entrada é de conta, com RLS forçada e classe de dado.
    conferir_catalogo(engine_admin, "entrada_", {"entrada_envelope", "entrada_evento"})
