"""Achados da revisão de segurança da C0.4d, cada um com o seu teste.

- A1: recusa transitória repetida não segura a fila para sempre: escala com alerta e aparece nas
  pendências.
- A2: chamada ao provedor mais longa que o prazo em voo não leva a reenvio duplicado enquanto um
  segundo despachante roda: a leitura vem depois da carência, a conclusão tardia é ignorada, e o
  provedor que respeita `Efeito.prazo` não envia depois dele.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine

from core.efeitos.tests.apoio import (
    EM_VOO,
    ESPERA,
    A,
    ProvedorFalso,
    Relogio,
    admitir,
    cena,
    ciclos,
    concluir,
    motivos,
    registrar,
    situacao,
)

pytestmark = pytest.mark.banco


def test_recusa_transitoria_repetida_escala_com_alerta_e_a_fila_segue(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao
    from core.efeitos import api
    from core.efeitos.api import EstadoDaOperacao

    c = cena(chaves)
    destino = uuid4()
    teimosa = registrar(banco, chaves[A], A, destinatario=destino)
    seguinte = registrar(banco, chaves[A], A, destinatario=destino)
    c.provedor.roteiro[teimosa.operacao_id] = ["erro_transitorio"] * 20

    ciclos(c.despachante, banco, c.relogio, A, voltas=15)

    # Padrão: no máximo 10 recusas transitórias; depois escala, sem reenvio sozinho.
    assert c.provedor.tipos(teimosa.operacao_id) == ["executar"] * 10
    lida = situacao(banco, A, teimosa.operacao_id)
    assert lida.estado == EstadoDaOperacao.ESCALADA
    assert lida.motivo == "recusas_esgotadas"
    assert motivos(c.alertas, teimosa.operacao_id) == ["recusas_esgotadas"]
    with transacao(banco, A, somente_leitura=True) as tx:
        pendencias = api.listar_pendencias(tx)
    assert [p.operacao_id for p in pendencias] == [teimosa.operacao_id]
    # A fila do destinatário segue, na ordem.
    assert c.provedor.ordem[destino][-1] == seguinte.operacao_id
    assert situacao(banco, A, seguinte.operacao_id).estado == EstadoDaOperacao.ACEITA


class _Lento(ProvedorFalso):
    """Na primeira chamada, o tempo passa além do prazo em voo e um segundo despachante roda.

    `antes=True`: a demora vem antes de enviar, e o provedor respeita `Efeito.prazo` (não envia
    depois dele). `antes=False`: a mensagem sai e a resposta demora.
    """

    def __init__(self, relogio: Relogio, *, antes: bool) -> None:
        super().__init__()
        self.relogio = relogio
        self.antes = antes
        self.durante: Any = None

    def _resolver(self, modo: str, efeito: Any) -> str:
        from core.efeitos.api import EfeitoDesconhecido

        demora, self.durante = self.durante, None
        if demora is None:
            return super()._resolver(modo, efeito)
        if self.antes:
            demora()
            if self.relogio() >= efeito.prazo:
                raise EfeitoDesconhecido("prazo da tentativa vencido")
            return super()._resolver(modo, efeito)
        id_externo = super()._resolver(modo, efeito)
        demora()
        return id_externo


@pytest.mark.parametrize("antes", [False, True])
def test_chamada_mais_longa_que_o_prazo_nao_reenvia_duplicado(
    banco: Engine,
    chaves: dict[str, Any],
    novo_engine: Callable[[], Engine],
    antes: bool,
) -> None:
    from core.efeitos.api import EstadoDaOperacao

    relogio = Relogio()
    provedor = _Lento(relogio, antes=antes)
    primeiro = cena(chaves, provedor=provedor, relogio=relogio)
    segundo = cena(
        chaves,
        provedor=provedor,
        conferente=primeiro.conferente,
        relogio=relogio,
        alertas=primeiro.alertas,
    )
    outro_engine = novo_engine()
    # Com a demora antes do envio, o segundo despachante reenviaria ao mesmo destinatário
    # enquanto o primeiro ainda está na chamada; sem destinatário, o contador do falso não acusa
    # a sobreposição artificial (no mundo real o tempo-limite já teria encerrado a chamada).
    feita = registrar(banco, chaves[A], A, destinatario=None if antes else uuid4())

    def segundo_roda() -> None:
        relogio.avancar(EM_VOO + ESPERA)
        ciclos(segundo.despachante, outro_engine, relogio, A, voltas=4)

    [tentativa] = admitir(primeiro.despachante, banco, A)
    provedor.durante = segundo_roda
    desfecho = primeiro.despachante.executar(tentativa)
    concluir(primeiro.despachante, banco, A, tentativa, desfecho)
    ciclos(segundo.despachante, outro_engine, relogio, A, voltas=3)

    lida = situacao(banco, A, feita.operacao_id)
    assert lida.estado == EstadoDaOperacao.ACEITA
    assert len(provedor.efeitos[lida.chave_idempotencia]) == 1, "efeito duplicado"
    assert provedor.violacoes == []
    if not antes:
        assert provedor.tipos(feita.operacao_id) == ["executar", "reconciliar"]


def test_tentativa_com_prazo_vencido_nao_chama_a_rede(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    from core.efeitos.api import EstadoDaOperacao

    c = cena(chaves)
    feita = registrar(banco, chaves[A], A, destinatario=uuid4())
    [tentativa] = admitir(c.despachante, banco, A)
    c.relogio.avancar(EM_VOO)
    concluir(c.despachante, banco, A, tentativa, c.despachante.executar(tentativa))
    assert c.provedor.chamadas == []
    assert situacao(banco, A, feita.operacao_id).estado == EstadoDaOperacao.PENDENTE
    ciclos(c.despachante, banco, c.relogio, A, voltas=2)
    assert c.provedor.tipos(feita.operacao_id) == ["executar"]
    assert situacao(banco, A, feita.operacao_id).estado == EstadoDaOperacao.ACEITA
