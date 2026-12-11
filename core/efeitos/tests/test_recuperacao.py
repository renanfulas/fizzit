"""Aceite da C0.4d: queda, tempo esgotado e resultado desconhecido (ADR-50, ADR-68, ADR-96).

Contrato completo no topo de `test_outbox.py`. O que estes testes fixam:

- Queda em qualquer ponto entre o commit do registro e o recibo não perde nem repete o efeito:
  operação registrada e não admitida sai uma vez; tentativa admitida e não concluída (prazo
  `em_voo` vencido) vira `desconhecida` e é reconciliada por leitura antes de qualquer reenvio;
  a conclusão tardia do despachante que caiu é ignorada.
- Tempo esgotado é resultado desconhecido: a próxima tentativa é `RECONCILIAR`, com a mesma chave
  de idempotência, e só reenvia se a leitura disser `NAO_EFETIVADO`. O provedor falso, como o
  Chatwoot no modo transporte, não deduplica pela chave (ADR-96, condição 1): retry cego aparece
  como efeito duplicado. `INDETERMINADO` nunca reenvia; vencido o prazo, a operação escala.
- O desconhecido é observável (`situacao`, `listar_pendencias`) e alerta uma vez por transição,
  sem carga, mensagem de erro do provedor ou dado do cliente em alerta, log, erro ou banco.
- O `Vigia` prova, dentro de cada chamada ao provedor, que nenhuma conexão do pool está em uso e
  que nenhuma sessão da aplicação tem transação aberta ou trava (ADR-89).
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine

from core.efeitos.tests.apoio import (
    EM_VOO,
    ESPERA,
    INICIO,
    PRAZO,
    A,
    B,
    ProvedorFalso,
    Relogio,
    Vigia,
    admitir,
    cena,
    ciclo,
    ciclos,
    concluir,
    formas,
    linhas_de_efeitos,
    motivos,
    registrar,
    situacao,
)

pytestmark = pytest.mark.banco


def test_queda_entre_commit_e_envio_nao_perde_nem_repete_efeito(
    banco: Engine, engine_admin: Engine, papel_app: str, chaves: dict[str, Any]
) -> None:
    from core.efeitos.api import EstadoDaOperacao, ModoDaTentativa

    vigia = Vigia(engine_admin, papel_app, [banco])
    provedor = ProvedorFalso(vigia=vigia)
    relogio = Relogio()
    alertas: list[Any] = []
    antes = cena(chaves, provedor=provedor, relogio=relogio, alertas=alertas)

    p, q, r = (registrar(banco, chaves[A], A, destinatario=uuid4()) for _ in range(3))
    provedor.roteiro[r.operacao_id] = ["timeout_enviado"]

    # O despachante admite as três e confirma a admissão.
    tentativas = {t.operacao_id: t for t in admitir(antes.despachante, banco, A)}
    assert set(tentativas) == {p.operacao_id, q.operacao_id, r.operacao_id}
    assert all(t.modo == ModoDaTentativa.ENVIAR for t in tentativas.values())
    # q sai e r sai com a resposta perdida; o processo cai antes de concluir. p nem saiu.
    desfecho_q = antes.despachante.executar(tentativas[q.operacao_id])
    desfecho_r = antes.despachante.executar(tentativas[r.operacao_id])
    # Registro confirmado depois da admissão e nunca admitido: a queda clássica.
    s = registrar(banco, chaves[A], A, destinatario=uuid4())

    depois = cena(chaves, provedor=provedor, relogio=relogio, alertas=alertas)
    ciclo(depois.despachante, banco, A)
    assert provedor.tipos(s.operacao_id) == ["executar"]
    for em_voo in (p, q, r):
        lida = situacao(banco, A, em_voo.operacao_id)
        assert lida.estado == EstadoDaOperacao.EM_VOO, "reassumiu tentativa antes do prazo"
    assert provedor.tipos(p.operacao_id) == []

    # Vencido o prazo em voo: lê antes de reenviar.
    relogio.avancar(EM_VOO + ESPERA)
    ciclos(depois.despachante, banco, relogio, A, voltas=6)
    assert provedor.tipos(p.operacao_id) == ["reconciliar", "executar"]
    assert provedor.tipos(q.operacao_id) == ["executar", "reconciliar"]
    assert provedor.tipos(r.operacao_id) == ["executar", "reconciliar"]
    assert provedor.tipos(s.operacao_id) == ["executar"]
    for operacao in (p, q, r, s):
        lida = situacao(banco, A, operacao.operacao_id)
        assert lida.estado == EstadoDaOperacao.ACEITA
        saidas = provedor.efeitos[lida.chave_idempotencia]
        assert len(saidas) == 1, "efeito perdido ou repetido"
        assert lida.id_externo == saidas[0]
        assert provedor.chaves(operacao.operacao_id) == {lida.chave_idempotencia}
    for caida in (p, q, r):
        assert motivos(alertas, caida.operacao_id) == ["resultado_desconhecido"]
    assert motivos(alertas, s.operacao_id) == []

    # O despachante que caiu volta e conclui tarde: nada muda.
    recibo_q = situacao(banco, A, q.operacao_id).id_externo
    concluir(antes.despachante, banco, A, tentativas[q.operacao_id], desfecho_q)
    concluir(antes.despachante, banco, A, tentativas[r.operacao_id], desfecho_r)
    assert situacao(banco, A, q.operacao_id).estado == EstadoDaOperacao.ACEITA
    assert situacao(banco, A, q.operacao_id).id_externo == recibo_q
    assert situacao(banco, A, r.operacao_id).estado == EstadoDaOperacao.ACEITA
    ciclos(depois.despachante, banco, relogio, A, voltas=3)
    # q e r antes da queda; s; p lida e reenviada; q e r lidas. Nada mais.
    assert len(provedor.chamadas) == 7
    assert vigia.conferencias == 7
    assert vigia.violacoes == [], vigia.violacoes


def test_timeout_vira_resultado_desconhecido_e_reconcilia_antes_de_reenviar(
    banco: Engine, engine_admin: Engine, papel_app: str, chaves: dict[str, Any]
) -> None:
    from core.efeitos.api import EstadoDaOperacao, ModoDaTentativa

    vigia = Vigia(engine_admin, papel_app, [banco])
    c = cena(chaves, provedor=ProvedorFalso(vigia=vigia))
    provedor = c.provedor
    nao_saiu, saiu, sem_leitura = (
        registrar(banco, chaves[A], A, destinatario=uuid4()) for _ in range(3)
    )
    provedor.roteiro[nao_saiu.operacao_id] = ["timeout_nao_enviado"]
    provedor.roteiro[saiu.operacao_id] = ["timeout_enviado"]
    provedor.roteiro[sem_leitura.operacao_id] = ["timeout_enviado"]
    provedor.sempre_indeterminado.add(sem_leitura.operacao_id)

    ciclo(c.despachante, banco, A)
    for operacao in (nao_saiu, saiu, sem_leitura):
        lida = situacao(banco, A, operacao.operacao_id)
        assert lida.estado == EstadoDaOperacao.DESCONHECIDA
        assert lida.prazo_de_reconciliacao == INICIO + PRAZO
    # Antes da espera, nada é tentado de novo.
    assert ciclo(c.despachante, banco, A) == []
    assert len(provedor.chamadas) == 3

    relogio = c.relogio
    relogio.avancar(ESPERA)
    reconciliacoes = admitir(c.despachante, banco, A)
    assert {t.operacao_id for t in reconciliacoes} == {
        nao_saiu.operacao_id,
        saiu.operacao_id,
        sem_leitura.operacao_id,
    }
    assert all(t.modo == ModoDaTentativa.RECONCILIAR for t in reconciliacoes)
    for tentativa in reconciliacoes:
        concluir(c.despachante, banco, A, tentativa, c.despachante.executar(tentativa))
    ciclos(c.despachante, banco, relogio, A, voltas=6)

    assert provedor.tipos(nao_saiu.operacao_id) == ["executar", "reconciliar", "executar"]
    assert provedor.tipos(saiu.operacao_id) == ["executar", "reconciliar"]
    tipos_sem_leitura = provedor.tipos(sem_leitura.operacao_id)
    assert tipos_sem_leitura[0] == "executar"
    assert tipos_sem_leitura.count("executar") == 1, "reenvio cego sem leitura confiável"
    assert tipos_sem_leitura.count("reconciliar") >= 2, "parou de tentar ler antes do prazo"
    for operacao in (nao_saiu, saiu, sem_leitura):
        lida = situacao(banco, A, operacao.operacao_id)
        assert provedor.chaves(operacao.operacao_id) == {lida.chave_idempotencia}
        assert len(provedor.efeitos[lida.chave_idempotencia]) == 1
    assert situacao(banco, A, nao_saiu.operacao_id).estado == EstadoDaOperacao.ACEITA
    lida_saiu = situacao(banco, A, saiu.operacao_id)
    assert lida_saiu.estado == EstadoDaOperacao.ACEITA
    assert lida_saiu.id_externo == provedor.efeitos[lida_saiu.chave_idempotencia][0]
    assert situacao(banco, A, sem_leitura.operacao_id).estado == EstadoDaOperacao.DESCONHECIDA

    # Vencido o prazo sem leitura confiável: escala, nunca reenvia.
    relogio.agora = INICIO + PRAZO + ESPERA
    ciclos(c.despachante, banco, relogio, A, voltas=3)
    assert situacao(banco, A, sem_leitura.operacao_id).estado == EstadoDaOperacao.ESCALADA
    assert provedor.tipos(sem_leitura.operacao_id).count("executar") == 1
    assert vigia.violacoes == [], vigia.violacoes


def test_resultado_desconhecido_e_observavel_e_gera_alerta(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    from core.base.api import transacao
    from core.efeitos import api
    from core.efeitos.api import ClasseDoEfeito, EstadoDaOperacao

    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.INFO, logger="sqlalchemy.engine")
    c = cena(chaves)
    marcador = "MARCADOR-DESCONHECIDO-0001"
    duvida = registrar(banco, chaves[A], A, destinatario=uuid4(), marcador=marcador)
    tranquila = registrar(banco, chaves[A], A, destinatario=uuid4())
    # Erro cru de rede com a carga na mensagem; leitura sem resposta confiável.
    c.provedor.roteiro[duvida.operacao_id] = ["timeout_nao_enviado"]
    c.provedor.sempre_indeterminado.add(duvida.operacao_id)

    ciclo(c.despachante, banco, A)
    with transacao(banco, A, somente_leitura=True) as tx:
        pendencias = api.listar_pendencias(tx)
        lida = api.situacao(tx, duvida.operacao_id)
    assert [p.operacao_id for p in pendencias] == [duvida.operacao_id]
    assert lida is not None
    assert lida.estado == EstadoDaOperacao.DESCONHECIDA
    assert lida.prazo_de_reconciliacao == INICIO + PRAZO
    with transacao(banco, B, somente_leitura=True) as tx:
        assert api.listar_pendencias(tx) == []

    assert motivos(c.alertas, duvida.operacao_id) == ["resultado_desconhecido"]
    assert motivos(c.alertas, tranquila.operacao_id) == []
    alerta = next(a for a in c.alertas if a.operacao_id == duvida.operacao_id)
    assert alerta.conta == A
    assert alerta.acao == "enviar_mensagem"
    assert alerta.classe == ClasseDoEfeito.TRANSACIONAL

    # Dentro do prazo: segue visível e não alerta de novo a cada leitura.
    ciclos(c.despachante, banco, c.relogio, A, voltas=4)
    assert motivos(c.alertas, duvida.operacao_id) == ["resultado_desconhecido"]
    assert situacao(banco, A, duvida.operacao_id).estado == EstadoDaOperacao.DESCONHECIDA

    # Vencido o prazo: escala, alerta uma vez e segue nas pendências.
    c.relogio.agora = INICIO + PRAZO + ESPERA
    ciclos(c.despachante, banco, c.relogio, A, voltas=3)
    assert motivos(c.alertas, duvida.operacao_id) == [
        "resultado_desconhecido",
        "prazo_de_reconciliacao",
    ]
    with transacao(banco, A, somente_leitura=True) as tx:
        pendencias = api.listar_pendencias(tx)
    assert [(p.operacao_id, p.estado) for p in pendencias] == [
        (duvida.operacao_id, EstadoDaOperacao.ESCALADA)
    ]
    assert c.provedor.tipos(duvida.operacao_id).count("executar") == 1

    # Nem a carga nem a mensagem crua do erro de rede vazam.
    textos = [caplog.text, *map(repr, c.alertas), *map(str, c.alertas), repr(pendencias)]
    textos += linhas_de_efeitos(engine_admin)
    for texto in textos:
        for forma in formas(marcador):
            assert forma not in texto, "carga ou erro cru do provedor vazou"
        assert "tempo esgotado enviando" not in texto
