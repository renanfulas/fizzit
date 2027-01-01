"""As threads do processo e o que alerta sem banco (C0.9). Sem banco."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from functools import partial
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest
from sqlalchemy import Engine, text

from bootstrap.atendimento import servir
from bootstrap.atendimento.alertas import AlertaExterno, VigiaDasFalhas
from bootstrap.atendimento.canais import FilaDeAvisos
from bootstrap.atendimento.ciclo import Limpeza
from bootstrap.tests.apoio import CONTA_A
from contracts.canal import CanalRef, ConversaNoCanal

CANAL = CanalRef(tenant_id=CONTA_A, id="canal-0001")


class _Pendurado:
    """Atendimento em que a leitura de uma conversa não volta."""

    def __init__(self) -> None:
        self.lendo, self.solta, self.entregou = (threading.Event() for _ in range(3))

    def ler_conversa(self, conversa: ConversaNoCanal) -> None:
        self.lendo.set()
        self.solta.wait(10)

    def entregar_alertas(self, conta: str) -> None:
        self.entregou.set()

    def responder_turnos(self, conta: str) -> int:
        return 0

    def despachar(self, conta: str) -> int:
        return 0

    def varrer(self, conta: str) -> None: ...

    def vigiar(self, conta: str) -> None: ...

    def conferir_caixas(self, conta: str) -> None: ...

    def reter(self, conta: str) -> Limpeza:
        return Limpeza(cheia=False)


def test_leitura_pendurada_nao_segura_a_entrega_dos_alertas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(servir, "INTERVALO_DO_WORKER", 0.01)
    atendimento, fila = _Pendurado(), FilaDeAvisos()
    fila.pedir(ConversaNoCanal(canal=CANAL, id="1"))
    montagem = SimpleNamespace(
        atendimento=atendimento,
        fila=fila,
        contas=[CONTA_A],
        falhas=VigiaDasFalhas(lambda alerta: None),
        falhas_da_entrega=VigiaDasFalhas(lambda alerta: None),
        diretorio=SimpleNamespace(recarregar=lambda: None),
        rota=SimpleNamespace(contagem={}),
        sincronia=None,
        turnos_do_copiloto={},
    )
    parar = threading.Event()
    threads = servir.iniciar_trabalhadores(cast(servir.Montagem, montagem), parar)
    try:
        assert atendimento.lendo.wait(5)
        atendimento.entregou.clear()
        assert atendimento.entregou.wait(5), "o alerta ficou atrás da leitura"
    finally:
        parar.set()
        atendimento.solta.set()
        for thread in threads:
            thread.join(5)


def test_cada_conta_tem_um_so_worker_de_envio(monkeypatch: pytest.MonkeyPatch) -> None:
    """Um worker por conta envia em série: o paralelismo não passa de `VAGAS_POR_CONTA` (#159).

    Olha quem chama `despachar`, não o nome das threads: outra etapa não reprova, outro remetente
    sim."""
    contas = ["conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"]
    montagem = MagicMock(contas=contas, turnos_do_copiloto={contas[1]: 2})
    montagem.fila.tirar.return_value = []
    montagem.rota.contagem = {}
    envios: list[tuple[str, str]] = []
    turnos: list[tuple[str, str]] = []

    def anotar(onde: list[tuple[str, str]], conta: str) -> int:
        onde.append((threading.current_thread().name, conta))
        return 0

    montagem.atendimento.despachar.side_effect = partial(anotar, envios)
    montagem.atendimento.responder_turnos.side_effect = partial(anotar, turnos)
    monkeypatch.setattr(servir, "_repetir", lambda parar, intervalo, passo, chamado: passo())
    monkeypatch.setattr(servir, "saida", MagicMock())

    threads = servir.iniciar_trabalhadores(cast(servir.Montagem, montagem), threading.Event())
    for thread in threads:
        thread.join(5)

    assert sorted(envios) == [(f"worker-{conta}", conta) for conta in contas]
    # Na conta com copiloto, o worker não faz turno: o envio não espera o modelo (ADR-134).
    assert sorted(turnos) == [
        (f"copiloto-1-{contas[1]}", contas[1]),
        (f"copiloto-2-{contas[1]}", contas[1]),
        (f"worker-{contas[0]}", contas[0]),
    ]


def test_o_pool_tem_uma_conexao_por_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    contas = ["conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr", "conta-cccccccccccccccc0"]
    montagem = MagicMock(contas=contas, turnos_do_copiloto={contas[0]: 4, contas[2]: 4})
    monkeypatch.setattr(servir, "_repetir", lambda *_: None)

    threads = servir.iniciar_trabalhadores(cast(servir.Montagem, montagem), threading.Event())
    for thread in threads:
        thread.join(5)

    assert len(threads) == servir._tamanho_do_pool(len(contas), turnos_do_copiloto=8)


def test_cada_aviso_lido_ja_chama_quem_responde(monkeypatch: pytest.MonkeyPatch) -> None:
    """Já no primeiro: o lote tem até vinte leituras, e a última não pode segurar a primeira."""
    monkeypatch.setattr(servir, "saida", MagicMock())
    montagem, chegou = MagicMock(turnos_do_copiloto={CONTA_A: 1}), threading.Event()
    montagem.fila.tirar.return_value = ["conversa-1", "conversa-2"]
    chamado_antes_de: list[bool] = []
    montagem.atendimento.ler_conversa.side_effect = lambda _: chamado_antes_de.append(
        chegou.is_set()
    )

    servir.passo_do_worker(cast(servir.Montagem, montagem), CONTA_A, chegou)

    assert chamado_antes_de == [False, True]
    montagem.atendimento.responder_turnos.assert_not_called()


@pytest.mark.parametrize("fim", ["respondeu", "ninguém", "falhou"])
def test_quem_responde_acorda_o_envio_e_ja_procura_o_proximo_cliente(
    fim: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Turno que falha espera a pausa: repetir na hora giraria em falso com o banco fora."""
    monkeypatch.setattr(servir, "saida", MagicMock())
    montagem, pronto = MagicMock(), threading.Event()
    montagem.atendimento.responder_turnos.side_effect = {
        "respondeu": [1],
        "ninguém": [0],
        "falhou": RuntimeError,
    }[fim]

    volta = servir.passo_do_copiloto(cast(servir.Montagem, montagem), CONTA_A, pronto)

    assert (volta is servir.SEM_ESPERA) is (fim == "respondeu")
    assert pronto.is_set() is (fim == "respondeu")


def test_chamado_feito_durante_o_passo_nao_se_perde() -> None:
    """Com pausa de uma hora, só o chamado explica a segunda volta."""
    parar, chamado, voltas = threading.Event(), threading.Event(), []

    def passo() -> None:
        voltas.append(1)
        chamado.set()
        if len(voltas) == 2:
            parar.set()

    thread = threading.Thread(
        target=servir._repetir, args=(parar, 3600.0, passo, chamado), daemon=True
    )
    thread.start()
    thread.join(5)

    assert not thread.is_alive() and len(voltas) == 2


@pytest.mark.parametrize(("lidas", "espera"), [(3, False), (2, True)], ids=["cheio", "parcial"])
def test_lote_cheio_de_releitura_nao_espera_a_proxima_volta(lidas: int, espera: bool) -> None:
    montagem = MagicMock()
    montagem.atendimento.acompanhar.return_value = lidas
    montagem.atendimento.lote_da_releitura = 3
    parar = MagicMock()
    parar.is_set.side_effect = [False, True]

    ligada = cast(servir.Montagem, montagem)

    servir._repetir(parar, 1.0, lambda: servir.passo_do_status(ligada, "c"))

    assert parar.wait.called is espera


def test_o_worker_le_poucos_avisos_por_volta_e_guarda_o_resto() -> None:
    fila = FilaDeAvisos()
    for numero in range(30):
        fila.pedir(ConversaNoCanal(canal=CANAL, id=str(numero)))

    primeira, segunda = fila.tirar(CONTA_A), fila.tirar(CONTA_A)

    assert [c.id for c in primeira] == [str(n) for n in range(20)]
    assert [c.id for c in segunda] == [str(n) for n in range(20, 30)]


def _falhar_por(falhas: VigiaDasFalhas, agora: list[datetime], tempo: timedelta) -> None:
    falhas.registrar(CONTA_A, False)
    agora[0] += tempo
    falhas.registrar(CONTA_A, False)


def test_etapa_que_nao_completa_alerta_direto_e_repete_de_hora_em_hora() -> None:
    recebidos: list[AlertaExterno] = []
    agora = [datetime(2027, 1, 1, tzinfo=UTC)]
    falhas = VigiaDasFalhas(recebidos.append, relogio=lambda: agora[0])

    _falhar_por(falhas, agora, timedelta(seconds=119))
    assert recebidos == []
    _falhar_por(falhas, agora, timedelta(seconds=1))
    assert [(a.conta, a.motivo) for a in recebidos] == [(CONTA_A, "etapas_falhando")]

    _falhar_por(falhas, agora, timedelta(minutes=59))
    assert len(recebidos) == 1
    _falhar_por(falhas, agora, timedelta(minutes=1))
    assert len(recebidos) == 2

    falhas.registrar(CONTA_A, True)
    falhas.registrar(CONTA_A, False)
    assert len(recebidos) == 2, "voltou a completar: a contagem recomeça"
    _falhar_por(falhas, agora, timedelta(minutes=2))
    assert len(recebidos) == 3


def test_alerta_direto_que_nao_sai_e_tentado_de_novo() -> None:
    recebidos: list[AlertaExterno] = []
    fora_do_ar = [True]

    def coletor(alerta: AlertaExterno) -> None:
        if fora_do_ar[0]:
            raise OSError
        recebidos.append(alerta)

    falhas = VigiaDasFalhas(coletor, tolerancia=timedelta())
    with pytest.raises(OSError):
        falhas.registrar(CONTA_A, False)

    fora_do_ar[0] = False
    falhas.registrar(CONTA_A, False)

    assert len(recebidos) == 1


@pytest.mark.banco
def test_conexao_do_processo_tem_limite_de_tempo_mesmo_depois_de_volta_ao_pool(
    engine_app: Engine,
) -> None:
    motor = servir._motor_do_processo(engine_app.url.render_as_string(hide_password=False))
    try:
        for _ in range(2):  # a devolução ao pool faz RESET ALL, que não pode tirar o limite
            with motor.connect() as con:
                assert con.execute(text("SHOW statement_timeout")).scalar_one() == "30s"
    finally:
        motor.dispose()


@pytest.mark.parametrize("cheia", [True, False], ids=["cheia", "parcial"])
def test_limpeza_com_lote_cheio_continua_sem_esperar_uma_hora(
    cheia: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Também quando outra etapa falha: ela não pode atrasar o que ainda há a apagar."""
    registradas: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        "bootstrap.atendimento.saida.falha", lambda *campos: registradas.append(campos)
    )
    montagem = MagicMock()
    montagem.atendimento.reter.return_value = Limpeza(cheia, (("envelopes", "RuntimeError"),))
    parar = MagicMock()
    parar.is_set.side_effect = [False, True]

    ligada = cast(servir.Montagem, montagem)

    servir._repetir(parar, 1.0, lambda: servir.passo_da_retencao(ligada, "c"))

    assert parar.wait.called is not cheia
    assert registradas == [("retenção (envelopes)", "c", "RuntimeError")]


def _sincronia(*contas: str) -> MagicMock:
    sincronia = MagicMock(contas=frozenset(contas))
    sincronia.da_conta.side_effect = lambda conta: ["loja-um", "loja-dois"]
    return sincronia


def test_so_a_conta_com_planilha_ganha_a_thread_do_catalogo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contas = ["conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"]
    montagem = MagicMock(contas=contas, sincronia=_sincronia(contas[1]), turnos_do_copiloto={})
    monkeypatch.setattr(servir, "_repetir", lambda *_: None)

    threads = servir.iniciar_trabalhadores(cast(servir.Montagem, montagem), threading.Event())
    for thread in threads:
        thread.join(5)

    assert [t.name for t in threads if t.name.startswith("catalogo")] == [f"catalogo-{contas[1]}"]
    assert len(threads) == servir._tamanho_do_pool(len(contas), 1)


def test_loja_que_falha_nao_impede_a_outra_e_conta_como_falha(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conta = "conta-aaaaaaaaaaaaaaaag"
    sincronia = _sincronia(conta)
    sincronia.sincronizar.side_effect = [RuntimeError("detalhe-interno"), None]
    monkeypatch.setattr(servir, "saida", MagicMock())

    servir.passo_do_catalogo(sincronia, conta)

    assert [c.args[0] for c in sincronia.sincronizar.call_args_list] == ["loja-um", "loja-dois"]
    sincronia.falhas.registrar.assert_called_once_with(conta, False)
