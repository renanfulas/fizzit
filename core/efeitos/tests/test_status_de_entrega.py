"""O status de um envio aceito é relido até a confirmação ou o prazo (ADR-116, #204).

O provedor aceita a mensagem e pode recusá-la depois. A primeira falha vira um alerta, uma vez só,
e nada é reenviado; vencido o prazo sem confirmação, uma última leitura indeterminada também alerta.
`LeitorFalso` faz o papel do conector: responde o roteiro do teste, e o último item se repete.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine

from contracts.canal import DeliveryStatus
from contracts.status_de_entrega import StatusLido
from core.base.api import transacao
from core.efeitos.api import (
    Desfecho,
    Despachante,
    LimitesDoAcompanhamento,
    LimitesDoDespacho,
    TipoDeDesfecho,
)
from core.efeitos.tests.apoio import (
    ACAO,
    EM_VOO,
    ESPERA,
    LOTE,
    PRAZO,
    A,
    B,
    ConferenteFalso,
    ProvedorFalso,
    Relogio,
    Vigia,
    admitir,
    ciclo,
    concluir,
    entregar,
    motivos,
    registrar,
    situacao,
)

pytestmark = pytest.mark.banco

SEGUNDO = timedelta(seconds=1)
INTERVALOS = (10 * SEGUNDO, 30 * SEGUNDO, 60 * SEGUNDO)
PRAZO_DA_ENTREGA = timedelta(minutes=5)
ENVIADA = StatusLido(status=DeliveryStatus.ENVIADA)
ENTREGUE = StatusLido(status=DeliveryStatus.ENTREGUE)
INDETERMINADO = StatusLido.indeterminado()


class LeitorFalso:
    def __init__(self, *roteiro: StatusLido | Exception, vigia: Vigia | None = None) -> None:
        self.roteiro = list(roteiro) or [ENVIADA]
        self.vigia = vigia
        self.pedidos: list[tuple[str, UUID, str]] = []

    def ler_status(self, efeito: Any, id_externo: str) -> StatusLido:
        if self.vigia is not None:
            self.vigia.conferir("ler_status")
        self.pedidos.append((efeito.conta, efeito.operacao_id, id_externo))
        item = self.roteiro.pop(0) if len(self.roteiro) > 1 else self.roteiro[0]
        if isinstance(item, Exception):
            raise item
        return item


class Loja:
    """Um despachante com acompanhamento, o provedor falso e o leitor falso, no mesmo relógio."""

    def __init__(
        self,
        engine: Engine,
        chaves: Mapping[str, Any],
        leitor: LeitorFalso,
        *,
        acoes: frozenset[str] = frozenset({ACAO}),
    ) -> None:
        self.engine, self.chaves, self.leitor = engine, chaves, leitor
        self.relogio, self.alertas = Relogio(), list[Any]()
        self.provedor = ProvedorFalso()
        self.despachante = Despachante(
            provedor=self.provedor,
            conferente=ConferenteFalso(),
            chaves=lambda conta: chaves[conta],
            alertar=self.alertas.append,
            relogio=self.relogio,
            leitor_de_status=leitor,
            limites=LimitesDoDespacho(
                em_voo=EM_VOO,
                espera=ESPERA,
                prazo_de_reconciliacao=PRAZO,
                lote=LOTE,
                silencio_da_conta=None,
                acompanhamento=LimitesDoAcompanhamento(
                    acoes=acoes, intervalos=INTERVALOS, prazo=PRAZO_DA_ENTREGA
                ),
            ),
        )

    def enviar(self, conta: str = A, **campos: Any) -> UUID:
        operacao: UUID = registrar(self.engine, self.chaves[conta], conta, **campos).operacao_id
        ciclo(self.despachante, self.engine, conta)
        return operacao

    def reservar(self, conta: str = A) -> list[Any]:
        with transacao(self.engine, conta) as tx:
            return self.despachante.reservar_leituras_de_status(tx)

    def gravar(self, leitura: Any, lido: StatusLido | None) -> None:
        with transacao(self.engine, leitura.conta) as tx:
            self.despachante.concluir_leitura_de_status(tx, leitura, lido)
        entregar(self.despachante, self.engine, leitura.conta)

    def acompanhar(self, conta: str = A) -> int:
        leituras = self.reservar(conta)
        for leitura in leituras:
            self.gravar(leitura, self.despachante.ler_status(leitura))
        return len(leituras)

    def vigiar(self, conta: str = A) -> int:
        with transacao(self.engine, conta) as tx:
            encerrados = self.despachante.vigiar_leituras_de_status(tx)
        entregar(self.despachante, self.engine, conta)
        return int(encerrados)

    def passar(self, total: timedelta, passo: timedelta = 5 * SEGUNDO) -> None:
        for _ in range(int(total / passo)):
            self.relogio.avancar(passo)
            self.acompanhar()

    def situacao(self, operacao: UUID) -> Any:
        return situacao(self.engine, A, operacao)


def test_recusa_depois_do_aceite_alerta_uma_vez_e_nada_e_reenviado(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    loja = Loja(banco, chaves, LeitorFalso(ENVIADA, StatusLido.falhou("131047"), ENTREGUE))
    operacao = loja.enviar()

    loja.passar(timedelta(minutes=15))
    ciclo(loja.despachante, banco, A)

    assert motivos(loja.alertas, operacao) == ["falha_na_entrega"]
    assert len(loja.leitor.pedidos) == 2, "a falha encerra o acompanhamento"
    assert loja.provedor.executadas() == [operacao]
    atual = loja.situacao(operacao)
    assert (atual.estado, atual.status_de_entrega, atual.codigo_da_falha) == (
        "aceita",
        "falhou",
        "131047",
    )


def test_confirmada_a_entrega_para_de_ler(banco: Engine, chaves: dict[str, Any]) -> None:
    loja = Loja(banco, chaves, LeitorFalso(ENTREGUE))
    operacao = loja.enviar()

    loja.passar(timedelta(minutes=15))

    assert len(loja.leitor.pedidos) == 1
    assert loja.alertas == []
    assert loja.situacao(operacao).status_de_entrega == "entregue"


def test_enviada_ate_o_prazo_le_com_recuo_le_no_fim_e_nao_alerta(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    loja = Loja(banco, chaves, LeitorFalso(ENVIADA))
    operacao = loja.enviar()
    horas: list[int] = []
    inicio = loja.relogio()

    for _ in range(180):
        loja.relogio.avancar(5 * SEGUNDO)
        if loja.acompanhar():
            horas.append(int((loja.relogio() - inicio).total_seconds()))

    assert horas == [10, 40, 100, 160, 220, 280, 300]
    assert loja.alertas == []
    assert loja.situacao(operacao).status_de_entrega == "enviada"


@pytest.mark.parametrize(
    "ultima", [INDETERMINADO, ConnectionError("rede")], ids=["indeterminado", "excecao"]
)
def test_prazo_vencido_sem_leitura_alerta_mesmo_depois_de_enviada(
    banco: Engine, chaves: dict[str, Any], ultima: StatusLido | Exception
) -> None:
    loja = Loja(banco, chaves, LeitorFalso(ENVIADA, ultima))
    operacao = loja.enviar()

    loja.passar(PRAZO_DA_ENTREGA - 5 * SEGUNDO)
    assert loja.alertas == [], "antes do prazo, leitura indeterminada só adia"
    loja.passar(timedelta(minutes=5))

    assert motivos(loja.alertas, operacao) == ["entrega_sem_leitura"]
    assert loja.situacao(operacao).status_de_entrega == "enviada"
    assert loja.reservar() == []


def test_leitura_que_volta_antes_do_prazo_nao_alerta(banco: Engine, chaves: dict[str, Any]) -> None:
    loja = Loja(banco, chaves, LeitorFalso(INDETERMINADO, INDETERMINADO, ENTREGUE))
    loja.enviar()

    loja.passar(timedelta(minutes=15))

    assert loja.alertas == []


def test_sem_vaga_no_pool_a_leitura_volta_e_a_do_fim_continua_do_fim(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    loja = Loja(banco, chaves, LeitorFalso(INDETERMINADO))
    operacao = loja.enviar()
    loja.relogio.avancar(PRAZO_DA_ENTREGA)
    (leitura,) = loja.reservar()
    assert leitura.final

    loja.gravar(leitura, None)  # nada foi lido

    assert [a.motivo for a in loja.alertas] == ["pool_esgotado"]
    loja.relogio.avancar(ESPERA)
    loja.acompanhar()
    assert motivos(loja.alertas, operacao) == ["entrega_sem_leitura"]


def test_a_vigia_alerta_o_acompanhamento_que_ninguem_conclui(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    """A etapa de leitura parada, falhando ou sem vaga: quem alerta é a vigia."""
    loja = Loja(banco, chaves, LeitorFalso(StatusLido.falhou("131047")))
    operacao = loja.enviar()
    loja.relogio.avancar(PRAZO_DA_ENTREGA + timedelta(minutes=1))
    loja.reservar()  # reservada e nunca concluída
    assert loja.vigiar() == 0, "dentro da tolerância, a leitura final ainda pode sair"
    loja.relogio.avancar(timedelta(minutes=1))
    assert loja.vigiar() == 0, "a vigia ainda não o vê vencido há a tolerância"

    loja.relogio.avancar(timedelta(minutes=1))

    assert (loja.vigiar(B), loja.vigiar(), loja.vigiar()) == (0, 1, 0)
    assert motivos(loja.alertas, operacao) == ["entrega_sem_leitura"]
    loja.relogio.avancar(EM_VOO)
    assert loja.reservar() == []


def test_depois_de_uma_parada_a_leitura_final_vem_antes_da_vigia(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    """Na volta, vigia e releitura começam juntas, com mais vencidas do que cabe num lote."""
    loja = Loja(banco, chaves, LeitorFalso(ENTREGUE))
    operacoes = [loja.enviar() for _ in range(5)]
    loja.relogio.avancar(timedelta(hours=1))

    assert loja.vigiar() == 0
    assert loja.acompanhar() == 3, "o lote da releitura cabe na tolerância da vigia"
    assert loja.acompanhar() == 2

    assert loja.alertas == []
    assert {loja.situacao(op).status_de_entrega for op in operacoes} == {"entregue"}


@pytest.mark.parametrize("quem_encerrou", [ENVIADA, ENTREGUE], ids=["enviada", "entregue"])
def test_falha_lida_por_quem_atrasou_alerta_mesmo_depois_de_outro_encerrar(
    banco: Engine, chaves: dict[str, Any], quem_encerrou: StatusLido
) -> None:
    loja = Loja(banco, chaves, LeitorFalso(quem_encerrou))
    operacao = loja.enviar()
    loja.relogio.avancar(PRAZO_DA_ENTREGA)
    (atrasada,) = loja.reservar()
    loja.relogio.avancar(EM_VOO)
    loja.acompanhar()
    assert loja.alertas == []

    loja.gravar(atrasada, StatusLido.falhou("131047"))
    loja.gravar(atrasada, StatusLido.falhou("131047"))

    assert motivos(loja.alertas, operacao) == ["falha_na_entrega"]


def test_quem_cai_no_meio_nao_perde_a_leitura_nem_duplica_o_alerta(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    loja = Loja(banco, chaves, LeitorFalso(StatusLido.falhou("131047")))
    operacao = loja.enviar()
    loja.relogio.avancar(INTERVALOS[0])
    (perdida,) = loja.reservar()
    assert loja.reservar() == [], "reservada, outro processo não a pega"

    loja.relogio.avancar(EM_VOO)
    loja.acompanhar()
    loja.gravar(perdida, StatusLido.falhou("131047"))  # o primeiro processo volta atrasado

    assert motivos(loja.alertas, operacao) == ["falha_na_entrega"]


def test_reserva_vencida_nao_sobrescreve_a_mais_nova(banco: Engine, chaves: dict[str, Any]) -> None:
    loja = Loja(banco, chaves, LeitorFalso(ENTREGUE))
    operacao = loja.enviar()
    loja.relogio.avancar(PRAZO_DA_ENTREGA)
    (perdida,) = loja.reservar()
    loja.relogio.avancar(EM_VOO)
    loja.acompanhar()

    loja.gravar(perdida, INDETERMINADO)

    assert loja.alertas == []
    assert loja.situacao(operacao).status_de_entrega == "entregue"


def test_envio_efetivado_na_reconciliacao_tambem_e_acompanhado(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    loja = Loja(banco, chaves, LeitorFalso(StatusLido.falhou("131047")))
    operacao = registrar(banco, chaves[A], A).operacao_id
    loja.provedor.roteiro[operacao] = ["timeout_enviado"]
    for _ in range(3):
        ciclo(loja.despachante, banco, A)
        loja.relogio.avancar(ESPERA)
    assert loja.situacao(operacao).estado == "aceita"

    loja.passar(timedelta(minutes=1))

    assert motivos(loja.alertas, operacao) == ["resultado_desconhecido", "falha_na_entrega"]


def test_so_a_acao_acompanhada_e_o_envio_aceito_entram(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    loja = Loja(banco, chaves, LeitorFalso(), acoes=frozenset({"outra_acao"}))
    loja.enviar()
    recusada = registrar(banco, chaves[A], A).operacao_id
    (tentativa,) = admitir(loja.despachante, banco, A)
    concluir(
        loja.despachante,
        banco,
        A,
        tentativa,
        Desfecho(tipo=TipoDeDesfecho.RECUSADO, codigo="destino_invalido", definitivo=True),
    )
    assert loja.situacao(recusada).estado == "falhou"

    loja.passar(timedelta(minutes=10))

    assert loja.leitor.pedidos == []


def test_uma_conta_nao_le_nem_muda_o_envio_da_outra(banco: Engine, chaves: dict[str, Any]) -> None:
    loja = Loja(banco, chaves, LeitorFalso(StatusLido.falhou("131047")))
    operacao = loja.enviar(A)
    loja.relogio.avancar(INTERVALOS[0])

    assert loja.reservar(B) == []
    (da_a,) = loja.reservar(A)
    with transacao(banco, B) as tx:
        loja.despachante.concluir_leitura_de_status(tx, da_a, StatusLido.falhou("131047"))
    entregar(loja.despachante, banco, B)

    assert loja.alertas == []
    assert loja.situacao(operacao).status_de_entrega is None


def test_a_leitura_nao_segura_conexao_transacao_nem_trava(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any], papel_app: str
) -> None:
    vigia = Vigia(engine_admin, papel_app, [banco])
    loja = Loja(banco, chaves, LeitorFalso(ENTREGUE, vigia=vigia))
    loja.enviar()

    loja.passar(timedelta(minutes=1))

    assert vigia.conferencias == 1
    assert vigia.violacoes == []


def test_acompanhamento_sem_leitor_nao_monta(chaves: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="leitor_de_status"):
        Despachante(
            provedor=ProvedorFalso(),
            conferente=ConferenteFalso(),
            chaves=lambda conta: chaves[conta],
            alertar=list[Any]().append,
            relogio=Relogio(),
            limites=LimitesDoDespacho(
                em_voo=EM_VOO,
                espera=ESPERA,
                prazo_de_reconciliacao=PRAZO,
                lote=LOTE,
                acompanhamento=LimitesDoAcompanhamento(acoes=frozenset({ACAO})),
            ),
        )
