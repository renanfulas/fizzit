"""Vários clientes da mesma conta ao mesmo tempo no copiloto (ADR-134).

Os testes `no_ar` rodam as threads de `servir`, com o pool do tamanho que `montar` lhe dá e sem
folga: thread que precisasse de duas conexões esgotaria o tempo. O modelo é falso e lento; o banco e
o conector são os de verdade.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest

from bootstrap.atendimento import servir
from bootstrap.atendimento.alertas import VigiaDasFalhas
from bootstrap.atendimento.canais import FilaDeAvisos
from bootstrap.atendimento.configuracao import ConfiguracaoDoAtendimento
from bootstrap.tests import apoio
from bootstrap.tests.test_copiloto_no_atendimento import CANAL, Copiloto, montar_copiloto
from contracts.canal import ConversaNoCanal
from contracts.fakes.provedor_de_modelo import PROPOSTA_FICTICIA, USO_FICTICIO, ProvedorFalso
from contracts.medicao import FatoDeMedicao, ResultadoDoRegistro
from contracts.provedor_de_modelo import FalaDoCliente, PedidoAoModelo, RespostaDoModelo

pytestmark = pytest.mark.banco

A = apoio.CONTA_A
TETO = ConfiguracaoDoAtendimento.model_fields["turnos_do_copiloto_por_conta"].default
PAUSA = 2.0
"""Dobro da pausa de verdade: turno ou envio que esperasse por ela apareceria no tempo medido."""


def _nada(*_: object) -> None: ...


class ProvedorLento(ProvedorFalso):
    """Responde a mesma proposta a todos, depois de `pensar(fala)`. Guarda quem esteve no modelo ao
    mesmo tempo que quem."""

    def __init__(self, pensar: Callable[[str], object] = _nada) -> None:
        super().__init__()
        self.pensar = pensar
        self.falas: list[str] = []
        self.juntas: list[tuple[str, ...]] = []
        self._agora: list[str] = []
        self._trava = threading.Lock()

    def completar(self, pedido: PedidoAoModelo) -> RespostaDoModelo:
        primeira = pedido.mensagens[0]
        assert isinstance(primeira, FalaDoCliente)
        with self._trava:
            self.falas.append(primeira.texto)
            self._agora.append(primeira.texto)
            self.juntas.append(tuple(self._agora))
        try:
            self.pensar(primeira.texto)
        finally:
            with self._trava:
                self._agora.remove(primeira.texto)
        return RespostaDoModelo(modelo=pedido.modelo, uso=USO_FICTICIO, proposta=PROPOSTA_FICTICIA)

    @property
    def pico(self) -> int:
        return max(map(len, self.juntas))


def _ate(condicao: Callable[[], bool], segundos: float = 20.0) -> None:
    limite = time.monotonic() + segundos
    while not condicao():
        assert time.monotonic() < limite, "não aconteceu no prazo"
        time.sleep(0.01)


@pytest.fixture
def ligar(
    cenario: apoio.Fabrica, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[..., Copiloto]]:
    """O copiloto com o pool de `turnos` threads de turno, sem conexão de sobra."""
    motores = []
    monkeypatch.setattr(servir, "INTERVALO_DO_WORKER", PAUSA)

    def com(provedor: ProvedorFalso, *, turnos: int = TETO, **ligacao: Any) -> Copiloto:
        c = montar_copiloto(cenario(), provedor)
        motor = servir._motor_do_processo(
            c.servico.engine.url.render_as_string(hide_password=False),
            pool_size=servir._tamanho_do_pool(1, turnos_do_copiloto=turnos),
            max_overflow=0,
            pool_timeout=3,
        )
        motores.append(motor)
        c.servico.engine = motor
        c.ligar(**ligacao)
        return c

    yield com
    for motor in motores:
        motor.dispose()


@contextmanager
def no_ar(
    c: Copiloto,
    monkeypatch: pytest.MonkeyPatch,
    *,
    avisos: Sequence[int] = (),
    turnos: int = TETO,
) -> Iterator[FilaDeAvisos]:
    """O processo de verdade para a conta A, com `avisos` já na fila. Nenhuma etapa pode falhar."""
    falhas: list[tuple[str, ...]] = []
    monkeypatch.setattr("bootstrap.atendimento.saida.falha", lambda *f: falhas.append(f))
    fila, parar = FilaDeAvisos(), threading.Event()
    _avisar(fila, *avisos)
    montagem = SimpleNamespace(
        atendimento=c.servico.atendimento,
        fila=fila,
        contas=[A],
        falhas=VigiaDasFalhas(_nada),
        falhas_da_entrega=VigiaDasFalhas(_nada),
        diretorio=SimpleNamespace(recarregar=_nada),
        rota=SimpleNamespace(contagem={}),
        sincronia=None,
        turnos_do_copiloto={A: turnos},
    )
    threads = servir.iniciar_trabalhadores(cast(servir.Montagem, montagem), parar)
    try:
        yield fila
    finally:
        parar.set()
        for thread in threads:
            thread.join(20)
    assert not any(thread.is_alive() for thread in threads)
    assert falhas == []


def _avisar(fila: FilaDeAvisos, *conversas: int) -> None:
    for conversa in conversas:
        fila.pedir(ConversaNoCanal(canal=CANAL, id=str(conversa)))


def _escrevem(c: Copiloto, conversas: Sequence[int]) -> None:
    for conversa in conversas:
        c.servico.a.cliente_escreve(conversa, f"Pergunta da conversa {conversa}")


def _juntos(vezes: int, trabalho: Callable[[], object]) -> list[threading.Thread]:
    threads = [threading.Thread(target=trabalho, daemon=True) for _ in range(vezes)]
    for thread in threads:
        thread.start()
    return threads


def _esperar(threads: Sequence[threading.Thread]) -> None:
    for thread in threads:
        thread.join(20)
    assert not any(thread.is_alive() for thread in threads)


# --- A fila anda ---------------------------------------------------------------------------------


def test_oito_clientes_juntos_terminam_em_bem_menos_que_oito_turnos(
    ligar: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    clientes, demora = range(1, 9), 1.0
    provedor = ProvedorLento(lambda fala: time.sleep(demora))
    c = ligar(provedor)
    _escrevem(c, clientes)

    inicio = time.perf_counter()
    with no_ar(c, monkeypatch, avisos=clientes):
        _ate(lambda: len(c.publicadas) == len(clientes))
        levou = time.perf_counter() - inicio

    # Um por vez seriam 8 s só de modelo; com quatro por vez são duas rodadas.
    assert levou < len(clientes) * demora / 2
    assert provedor.pico == TETO == 4
    assert sorted(nota["conversa"] for nota in c.publicadas) == list(clientes)
    assert all(nota["private"] is True for nota in c.publicadas)
    assert len(provedor.falas) == len(clientes)
    assert c.servico.operacoes(A) == ["aceita"] * len(clientes)
    assert c.fatos.tipos().count("sugestao_exibida") == len(clientes)


def test_um_cliente_so_nao_espera_as_pausas(ligar: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """O aviso chega com todas as threads em pausa. A do worker acaba; as outras são chamadas."""
    provedor = ProvedorLento()
    c = ligar(provedor)
    _escrevem(c, [1])

    with no_ar(c, monkeypatch) as fila:
        time.sleep(PAUSA / 4)  # as threads já entraram em pausa
        inicio = time.perf_counter()
        _avisar(fila, 1)
        _ate(lambda: len(c.publicadas) == 1)
        levou = time.perf_counter() - inicio

    # Três pausas em fila (aviso, turno e envio) passariam disto; a do aviso já existia.
    assert levou < PAUSA * 1.6


# --- O que não pode mudar ------------------------------------------------------------------------


def test_o_envio_nao_espera_o_modelo(ligar: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    solta = threading.Event()
    provedor = ProvedorLento(lambda fala: fala.endswith("1") or solta.wait(30))
    c = ligar(provedor, turnos=2)
    _escrevem(c, [1])
    c.servico.atendimento.varrer(A)
    c.servico.atendimento.responder_turnos(A)
    assert c.servico.operacoes(A) == ["pendente"]
    _escrevem(c, [2, 3])
    c.servico.atendimento.varrer(A)
    presos = _juntos(2, lambda: c.servico.atendimento.responder_turnos(A))
    _ate(lambda: len(provedor.falas) == 3)

    with no_ar(c, monkeypatch, turnos=0):  # só as outras threads: as de turno estão no modelo
        c.servico.a.cliente_escreve(4)
        _ate(lambda: [nota["conversa"] for nota in c.publicadas] == [1])
        assert all(thread.is_alive() for thread in presos)
        solta.set()
        _esperar(presos)
        _ate(lambda: len(c.publicadas) == 3)


def test_uma_conversa_nunca_tem_dois_turnos_ao_mesmo_tempo_e_segue_na_ordem(
    ligar: Any,
) -> None:
    pensando, solta = threading.Event(), threading.Event()

    def pensar(fala: str) -> None:
        pensando.set()
        assert solta.wait(20)

    provedor = ProvedorLento(pensar)
    c = ligar(provedor)
    c.servico.a.cliente_escreve(1, "primeira")
    c.servico.atendimento.varrer(A)
    em_curso = _juntos(1, lambda: c.servico.atendimento.responder_turnos(A))
    assert pensando.wait(10)

    c.servico.a.cliente_escreve(1, "segunda")
    c.servico.atendimento.varrer(A)
    feitos: list[int] = []
    _esperar(_juntos(3, lambda: feitos.append(c.servico.atendimento.responder_turnos(A))))
    assert feitos == [0, 0, 0] and provedor.falas == ["primeira"]

    solta.set()
    _esperar(em_curso)
    _esperar(_juntos(3, lambda: c.servico.atendimento.responder_turnos(A)))
    assert provedor.falas == ["primeira", "segunda"] and provedor.pico == 1
    ordem = c.servico.consulta(
        "SELECT o.sequencia, t.geracao FROM core.efeitos_operacao o JOIN core.conversas_turno t "
        "ON o.origem LIKE '%' || t.id || '%' WHERE o.tenant_id = :t ORDER BY o.sequencia",
        t=A,
    )
    assert [tuple(linha) for linha in ordem] == [(1, 1), (2, 2)]
    # Uma nota em voo por conversa: a segunda só é admitida depois do fim da primeira (ADR-79).
    c.servico.atendimento.despachar(A)
    assert c.servico.operacoes(A) == ["aceita", "pendente"]
    c.servico.atendimento.despachar(A)
    assert c.servico.operacoes(A) == ["aceita", "aceita"]


def test_atendente_que_assume_no_meio_cala_so_a_conversa_dele(ligar: Any) -> None:
    solta = threading.Event()
    provedor = ProvedorLento(lambda fala: solta.wait(20))
    c = ligar(provedor, turnos=3)
    _escrevem(c, [1, 2, 3])
    c.servico.atendimento.varrer(A)
    turnos = _juntos(3, lambda: c.servico.atendimento.responder_turnos(A))
    _ate(lambda: len(provedor.falas) == 3)

    c.servico.a.atendente_responde(2)
    c.servico.atendimento.varrer(A)
    solta.set()
    _esperar(turnos)
    # Assume também depois do turno pronto, antes do envio (ADR-54).
    c.servico.a.atendente_responde(3)
    c.servico.atendimento.varrer(A)
    c.servico.atendimento.despachar(A)

    assert provedor.pico == 3
    assert [nota["conversa"] for nota in c.publicadas] == [1]


def test_teto_de_gasto_para_os_turnos_seguintes(ligar: Any) -> None:
    """Quem já passou pela conferência termina: o excesso é de até um turno por thread a mais."""
    juntas = threading.Barrier(3)
    gastos: list[str] = []

    def pensar(fala: str) -> None:
        juntas.wait(20)
        gastos.append(fala)

    provedor = ProvedorLento(pensar)
    c = ligar(provedor, turnos=3, modelo_ligado=lambda: len(gastos) < 1)
    _escrevem(c, range(1, 7))
    c.servico.atendimento.varrer(A)
    for _ in range(2):
        _esperar(_juntos(3, lambda: c.servico.atendimento.responder_turnos(A)))
    c.servico.atendimento.entregar_alertas(A)

    assert len(provedor.falas) == 3
    assert c.motivos() == ["copiloto_sem_modelo"] * 3


def test_nota_publicada_antes_do_fim_do_turno_conta_como_exibida(ligar: Any) -> None:
    """O envio roda em outra thread e pode publicar a nota logo depois do commit do turno."""
    c = ligar(ProvedorLento())
    registrar = c.fatos.registrar

    def publicar_antes(contexto: Any, fato: FatoDeMedicao) -> ResultadoDoRegistro:
        if fato.tipo == "sugestao_elegivel":
            c.servico.atendimento.despachar(A)
        return cast(ResultadoDoRegistro, registrar(contexto, fato))

    c.fatos.registrar = publicar_antes
    _escrevem(c, [1])
    c.servico.atendimento.varrer(A)
    c.servico.atendimento.responder_turnos(A)

    assert len(c.publicadas) == 1
    assert c.fatos.tipos() == ["conversa_atribuida", "sugestao_exibida", "sugestao_elegivel"]


def test_turno_que_passa_do_prazo_nao_publica_junto_com_o_que_o_substituiu(ligar: Any) -> None:
    """Preso além da reivindicação, o turno perde a conversa para outra thread."""
    solta = threading.Event()
    provedor = ProvedorLento(lambda fala: len(provedor.falas) > 1 or solta.wait(20))
    c = ligar(provedor)
    _escrevem(c, [1])
    c.servico.atendimento.varrer(A)
    preso = _juntos(1, lambda: c.servico.atendimento.responder_turnos(A))
    _ate(lambda: len(provedor.falas) == 1)

    c.servico.relogio.avancar(timedelta(seconds=61))
    assert c.servico.atendimento.responder_turnos(A) == 1
    solta.set()
    _esperar(preso)
    c.servico.atendimento.despachar(A)
    c.servico.atendimento.despachar(A)

    assert len(provedor.falas) == 2 and len(c.publicadas) == 1
    assert c.servico.operacoes(A) == ["aceita"]
