"""Achados da revisão de segurança da C0.4d, cada um com o seu teste.

- A1: recusa transitória repetida não segura a fila para sempre: escala com alerta e aparece nas
  pendências.
- A2: chamada ao provedor mais longa que o prazo em voo não leva a reenvio duplicado enquanto um
  segundo despachante roda: a leitura vem depois da carência, a conclusão tardia é ignorada, e o
  provedor que respeita `Efeito.prazo` não envia depois dele.
- A3: chave da conta que falha ou não abre o cifrado é erro de infraestrutura: a volta para, com
  alerta, sem marcar nada como falhou; `carga_ilegivel` só quando a mesma chave abre outra carga.
- M1: exceção do coletor de alertas não desfaz a transição nem envenena a conta; `falhou` e
  `bloqueada` são listáveis.
- M2: exceção do conferente (inclusive erro de SQL dentro dele) não trava a conta: a operação não
  é admitida nem barrada, recua com alerta e as outras filas seguem.
- M3: operações que ainda esperam não ocupam o lote e não escondem as que podem sair.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine

from core.efeitos.tests.apoio import (
    EM_VOO,
    ESPERA,
    A,
    CofreFicticio,
    ConferenteFalso,
    ProvedorFalso,
    Relogio,
    admitir,
    cena,
    ciclo,
    ciclos,
    concluir,
    gravar_estado,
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


class _ChavesQueFalham:
    """Mapa de chaves cuja leitura falha como um cofre com a chave mestra errada."""

    def __init__(self, mestra_errada: bytes, cofre: CofreFicticio) -> None:
        self.mestra = mestra_errada
        self.cofre = cofre

    def __getitem__(self, conta: str) -> Any:
        from core.base.api import chave_da_conta

        return chave_da_conta(self.cofre, self.mestra, conta)


def test_chave_mestra_errada_nao_marca_nada_como_falhou(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import chave_da_conta, criar_chave_da_conta
    from core.efeitos.api import EstadoDaOperacao

    cofre = CofreFicticio()
    criar_chave_da_conta(cofre, os.urandom(32), A)
    feitas = [registrar(banco, chaves[A], A, destinatario=uuid4()) for _ in range(2)]

    # 1. O cofre não abre com a mestra errada: `chaves` levanta.
    errada = cena(_ChavesQueFalham(os.urandom(32), cofre))  # type: ignore[arg-type]
    ciclos(errada.despachante, banco, errada.relogio, A, voltas=2)
    # 2. Chave válida, mas de outro cofre: não abre nenhuma carga da conta.
    outra_mestra = os.urandom(32)
    criar_chave_da_conta(outro := CofreFicticio(), outra_mestra, A)
    estranha = cena({A: chave_da_conta(outro, outra_mestra, A)})
    ciclos(estranha.despachante, banco, estranha.relogio, A, voltas=2)

    for c in (errada, estranha):
        assert c.provedor.chamadas == []
        assert c.alertas and {str(a.motivo) for a in c.alertas} == {"chave_indisponivel"}
        assert all(a.operacao_id is None for a in c.alertas)
    for feita in feitas:
        lida = situacao(banco, A, feita.operacao_id)
        assert lida.estado == EstadoDaOperacao.PENDENTE and lida.motivo is None

    # A chave certa volta a enviar tudo.
    certa = cena(chaves)
    ciclos(certa.despachante, banco, certa.relogio, A, voltas=2)
    for feita in feitas:
        assert situacao(banco, A, feita.operacao_id).estado == EstadoDaOperacao.ACEITA


def test_carga_ilegivel_so_quando_a_chave_abre_outra_carga(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from sqlalchemy import text

    from core.efeitos.api import EstadoDaOperacao

    c = cena(chaves)
    estragada = registrar(banco, chaves[A], A, destinatario=uuid4())
    boa = registrar(banco, chaves[A], A, destinatario=uuid4())
    with engine_admin.connect() as con:
        con.execute(
            text("UPDATE core.efeitos_operacao SET carga_cifrada = :x WHERE id = :i"),
            {"x": b"\x01" + bytes(40), "i": estragada.operacao_id},
        )
    ciclos(c.despachante, banco, c.relogio, A, voltas=2)
    lida = situacao(banco, A, estragada.operacao_id)
    assert lida.estado == EstadoDaOperacao.FALHOU and lida.motivo == "carga_ilegivel"
    assert situacao(banco, A, boa.operacao_id).estado == EstadoDaOperacao.ACEITA
    assert c.provedor.tipos(estragada.operacao_id) == []


def test_coletor_de_alertas_que_falha_nao_desfaz_a_transicao(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao
    from core.efeitos import api
    from core.efeitos.api import EstadoDaOperacao

    c = cena(chaves)

    def quebrado(alerta: Any) -> None:
        raise RuntimeError("coletor fora do ar")

    c.despachante._alertar = quebrado
    recusada = registrar(banco, chaves[A], A, destinatario=uuid4())
    barrada = registrar(banco, chaves[A], A, destinatario=uuid4(), versao=1)
    duvida = registrar(banco, chaves[A], A, destinatario=uuid4())
    c.provedor.roteiro[recusada.operacao_id] = ["erro_definitivo"]
    c.provedor.roteiro[duvida.operacao_id] = ["timeout_enviado"]
    agregado = situacao(banco, A, barrada.operacao_id).agregado.id
    with transacao(banco, A) as tx:
        gravar_estado(tx, agregado, 2)

    ciclos(c.despachante, banco, c.relogio, A, voltas=2)

    assert situacao(banco, A, recusada.operacao_id).estado == EstadoDaOperacao.FALHOU
    assert situacao(banco, A, barrada.operacao_id).estado == EstadoDaOperacao.BLOQUEADA
    assert situacao(banco, A, duvida.operacao_id).estado in {
        EstadoDaOperacao.DESCONHECIDA,
        EstadoDaOperacao.ACEITA,
    }
    assert c.despachante.alertas_nao_entregues >= 3
    with transacao(banco, A, somente_leitura=True) as tx:
        falhas = {(f.operacao_id, f.estado) for f in api.listar_falhas(tx)}
    assert falhas == {
        (recusada.operacao_id, EstadoDaOperacao.FALHOU),
        (barrada.operacao_id, EstadoDaOperacao.BLOQUEADA),
    }
    # A conta segue: uma operação nova sai normalmente.
    nova = registrar(banco, chaves[A], A, destinatario=uuid4())
    ciclos(c.despachante, banco, c.relogio, A, voltas=1)
    assert situacao(banco, A, nova.operacao_id).estado == EstadoDaOperacao.ACEITA


class _ConferenteQueFalha(ConferenteFalso):
    def __init__(self) -> None:
        super().__init__()
        self.falhar: set[Any] = set()

    def conferir(self, tx: Any, conferencia: Any) -> str | None:
        from sqlalchemy import text

        if conferencia.operacao_id in self.falhar:
            # Erro de SQL: deixaria a transação inteira abortada sem o ponto de salvamento.
            tx.execute(text("SELECT 1 / 0"))
        return super().conferir(tx, conferencia)


def test_falha_do_conferente_nao_trava_a_conta(banco: Engine, chaves: dict[str, Any]) -> None:
    from core.efeitos.api import EstadoDaOperacao

    conferente = _ConferenteQueFalha()
    c = cena(chaves, conferente=conferente)
    x = uuid4()
    problema = registrar(banco, chaves[A], A, destinatario=x)
    atras = registrar(banco, chaves[A], A, destinatario=x)
    livre = registrar(banco, chaves[A], A, destinatario=uuid4())
    conferente.falhar.add(problema.operacao_id)

    ciclos(c.despachante, banco, c.relogio, A, voltas=3)

    lida = situacao(banco, A, problema.operacao_id)
    assert lida.estado == EstadoDaOperacao.PENDENTE and lida.motivo is None
    assert "conferente_indisponivel" in motivos(c.alertas, problema.operacao_id)
    assert c.provedor.tipos(problema.operacao_id) == []
    # A fila do destinatário segura a operação de trás; as outras filas seguem.
    assert situacao(banco, A, atras.operacao_id).estado == EstadoDaOperacao.PENDENTE
    assert situacao(banco, A, livre.operacao_id).estado == EstadoDaOperacao.ACEITA

    conferente.falhar.clear()
    ciclos(c.despachante, banco, c.relogio, A, voltas=3)
    assert c.provedor.ordem[x] == [problema.operacao_id, atras.operacao_id]


def test_operacoes_em_espera_nao_ocupam_o_lote(banco: Engine, chaves: dict[str, Any]) -> None:
    from core.efeitos.api import Despachante, EstadoDaOperacao, LimitesDoDespacho

    c = cena(chaves)
    pequeno = Despachante(
        provedor=c.provedor,
        conferente=c.conferente,
        chaves=lambda conta: chaves[conta],
        alertar=c.alertas.append,
        relogio=c.relogio,
        limites=LimitesDoDespacho(
            em_voo=EM_VOO, espera=ESPERA, prazo_de_reconciliacao=EM_VOO * 30, lote=2
        ),
    )
    esperando = [registrar(banco, chaves[A], A, destinatario=None) for _ in range(3)]
    for feita in esperando:
        c.provedor.roteiro[feita.operacao_id] = ["erro_transitorio"]
    ciclo(pequeno, banco, A)
    ciclo(pequeno, banco, A)  # o lote de 2 só pega duas por volta
    for feita in esperando:
        assert situacao(banco, A, feita.operacao_id).estado == EstadoDaOperacao.PENDENTE
    pronta = registrar(banco, chaves[A], A, destinatario=None)

    # Mesmo instante: as três esperam a recusa transitória; a nova sai.
    assert [t.operacao_id for t in ciclo(pequeno, banco, A)] == [pronta.operacao_id]
    assert situacao(banco, A, pronta.operacao_id).estado == EstadoDaOperacao.ACEITA


def _despachante(c: Any, chaves: dict[str, Any], **limites: Any) -> Any:
    from core.efeitos.api import Despachante, LimitesDoDespacho

    padrao: dict[str, Any] = {
        "em_voo": EM_VOO,
        "espera": ESPERA,
        "prazo_de_reconciliacao": EM_VOO * 30,
        "lote": 50,
    }
    padrao.update(limites)
    return Despachante(
        provedor=c.provedor,
        conferente=c.conferente,
        chaves=lambda conta: chaves[conta],
        alertar=c.alertas.append,
        relogio=c.relogio,
        limites=LimitesDoDespacho(**padrao),
    )


def test_tempo_esgotado_respeita_a_carencia_antes_de_aceitar_nao_efetivado(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    """N1: leitura NAO_EFETIVADO logo depois de um tempo esgotado não autoriza reenvio."""
    from core.efeitos.api import EstadoDaOperacao

    c = cena(chaves)
    lento = _despachante(c, chaves, carencia=ESPERA * 3)
    feita = registrar(banco, chaves[A], A, destinatario=uuid4())
    c.provedor.roteiro[feita.operacao_id] = ["timeout_nao_enviado"]

    ciclo(lento, banco, A)
    for _ in range(2):  # leituras dentro da carência: NAO_EFETIVADO vale como indeterminado
        c.relogio.avancar(ESPERA)
        ciclo(lento, banco, A)
        assert situacao(banco, A, feita.operacao_id).estado == EstadoDaOperacao.DESCONHECIDA
    assert c.provedor.tipos(feita.operacao_id) == ["executar", "reconciliar", "reconciliar"]

    c.relogio.avancar(ESPERA)  # fim da carência: a leitura vale e a operação volta a pendente
    ciclo(lento, banco, A)
    assert situacao(banco, A, feita.operacao_id).estado == EstadoDaOperacao.PENDENTE
    ciclo(lento, banco, A)
    assert c.provedor.tipos(feita.operacao_id) == [
        "executar",
        "reconciliar",
        "reconciliar",
        "reconciliar",
        "executar",
    ]
    assert situacao(banco, A, feita.operacao_id).estado == EstadoDaOperacao.ACEITA


def test_tempo_esgotado_e_leitura_nao_efetivado_repetidos_escalam(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    """N2: o ciclo tempo esgotado, NAO_EFETIVADO, reenvio tem o mesmo teto da recusa."""
    from core.efeitos.api import EstadoDaOperacao

    c = cena(chaves)
    x = uuid4()
    teimosa = registrar(banco, chaves[A], A, destinatario=x)
    seguinte = registrar(banco, chaves[A], A, destinatario=x)
    c.provedor.roteiro[teimosa.operacao_id] = ["timeout_nao_enviado"] * 30

    ciclos(c.despachante, banco, c.relogio, A, voltas=40)

    tipos = c.provedor.tipos(teimosa.operacao_id)
    assert tipos.count("executar") == 10, tipos
    lida = situacao(banco, A, teimosa.operacao_id)
    assert lida.estado == EstadoDaOperacao.ESCALADA
    assert lida.motivo == "recusas_esgotadas"
    alertas = motivos(c.alertas, teimosa.operacao_id)
    assert alertas == ["resultado_desconhecido"] * 10 + ["recusas_esgotadas"]
    assert c.provedor.efeitos[lida.chave_idempotencia] == []
    assert c.provedor.ordem[x][-1] == seguinte.operacao_id
    assert situacao(banco, A, seguinte.operacao_id).estado == EstadoDaOperacao.ACEITA
