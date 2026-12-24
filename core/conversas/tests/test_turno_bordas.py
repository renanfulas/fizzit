"""Bordas do worker do turno da C0.6 (além dos aceites): limites, `repr`, lote e conta."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine

from core.conversas.api import LimitesDoTurno, Turnos
from core.conversas.tests.apoio import (
    A,
    Fila,
    Relogio,
    api,
    chaves_ficticias,
    engine_curto,
    limpar_core,
    wamid_sintetico,
)


@pytest.mark.parametrize(
    "ajuste",
    [
        {"reivindicacao": timedelta(0)},
        {"reivindicacao": 60},
        {"lote": 0},
        {"lote": True},
        {"varredura": 0},
    ],
)
def test_limites_do_turno_invalidos(ajuste: dict[str, Any]) -> None:
    valores: dict[str, Any] = {"reivindicacao": timedelta(seconds=60), "lote": 10}
    valores.update(ajuste)
    with pytest.raises(ValueError):
        LimitesDoTurno(**valores)


@pytest.fixture
def banco(engine_admin: Engine, engine_app: Engine) -> Iterator[Engine]:
    limpar_core(engine_admin)
    engine = engine_curto(engine_app)
    yield engine
    engine.dispose()


@pytest.mark.banco
def test_lote_agrupa_em_ordem_e_repr_sem_envelope(banco: Engine) -> None:
    from core.base.api import transacao

    chaves = chaves_ficticias()
    relogio = Relogio()
    fila = Fila(chaves, relogio)
    for numero in (1, 2, 3):
        fila.mensagem(banco, numero, "conversa-xxxx")
        relogio.avancar(timedelta(seconds=1))
    turnos = Turnos(
        chaves=lambda conta: chaves[conta],
        relogio=relogio,
        limites=LimitesDoTurno(reivindicacao=timedelta(seconds=60), lote=2),
    )
    vistos: list[str] = []
    while True:
        with transacao(banco, A) as tx:
            reivindicacao = turnos.reivindicar(tx)
        if reivindicacao is None:
            break
        texto = repr(reivindicacao)
        assert "MARCADOR" not in texto and "wamid" not in texto and "remetente" not in texto
        vistos.extend(e.id_mensagem for e in reivindicacao.envelopes)
        with transacao(banco, A) as tx:
            assert turnos.concluir(tx, reivindicacao) is not None
    assert vistos == [wamid_sintetico(f"mensagem-{n:04d}") for n in (1, 2, 3)]


@pytest.mark.banco
def test_concluir_em_outra_conta_nao_registra(banco: Engine) -> None:
    from core.base.api import transacao

    chaves = chaves_ficticias()
    relogio = Relogio()
    Fila(chaves, relogio).mensagem(banco, 1, "conversa-xxxx")
    turnos = Turnos(
        chaves=lambda conta: chaves[conta],
        relogio=relogio,
        limites=LimitesDoTurno(reivindicacao=timedelta(seconds=60), lote=10),
    )
    with transacao(banco, A) as tx:
        reivindicacao = turnos.reivindicar(tx)
    assert reivindicacao is not None
    with transacao(banco, "conta-bbbbbbbbbbbbbbbbr") as tx:
        assert turnos.concluir(tx, reivindicacao) is None
    with transacao(banco, A) as tx:
        assert turnos.concluir(tx, reivindicacao) is not None
    with pytest.raises(TypeError), transacao(banco, A) as tx:
        turnos.concluir(tx, object())  # type: ignore[arg-type]


def _turnos(chaves: Any, relogio: Relogio, alertas: list[Any] | None = None, **ajustes: Any) -> Any:
    limites: dict[str, Any] = {"reivindicacao": timedelta(seconds=60), "lote": 10}
    limites.update(ajustes)
    return Turnos(
        chaves=lambda conta: chaves[conta],
        relogio=relogio,
        limites=LimitesDoTurno(**limites),
        alertar=None if alertas is None else alertas.append,
    )


@pytest.mark.banco
def test_envelope_ilegivel_sai_da_fila_so_depois_de_n_falhas_e_volta_pelo_operador(
    banco: Engine,
) -> None:
    """A2 do #69 e M3 da revisão: o envelope que não decifra (gravado com outra chave da mesma
    conta) conta uma falha por leitura e a conversa recua; só na `falhas_de_leitura`-ésima falha
    seguida ele sai da fila marcado ilegível e os legíveis seguem. O operador o devolve à fila."""
    from core.base.api import transacao
    from core.conversas.api import AlertaDoTurno, MotivoDoAlertaDoTurno

    entrada = api("core.entrada.api")
    chaves = chaves_ficticias()
    relogio = Relogio()
    Fila(chaves_ficticias(), relogio).mensagem(banco, 1, "conversa-xxxx")  # outra chave
    relogio.avancar(timedelta(seconds=1))
    Fila(chaves, relogio).mensagem(banco, 2, "conversa-yyyy")
    relogio.avancar(timedelta(seconds=1))
    Fila(chaves, relogio).mensagem(banco, 3, "conversa-xxxx")
    alertas: list[AlertaDoTurno] = []
    espera = timedelta(seconds=30)
    turnos = _turnos(chaves, relogio, alertas, falhas_de_leitura=2, espera=espera)

    # Primeira falha: x recua inteira (a ordem não é pulada) e y segue.
    with transacao(banco, A) as tx:
        segunda = turnos.reivindicar(tx)
    assert segunda is not None and segunda.conversa.conversa == "conversa-yyyy"
    assert [a.motivo for a in alertas] == [MotivoDoAlertaDoTurno.ENVELOPE_ILEGIVEL]
    assert "MARCADOR" not in repr(alertas) and "wamid" not in repr(alertas)
    with transacao(banco, A) as tx:
        assert turnos.reivindicar(tx) is None  # x em recuo, y reivindicada
        assert entrada.envelopes_ilegiveis(tx) == []
    # Segunda falha, depois do recuo: sai da fila e o legível de x segue.
    relogio.avancar(espera + timedelta(seconds=1))
    with transacao(banco, A) as tx:
        primeira = turnos.reivindicar(tx)
    assert primeira is not None and primeira.conversa.conversa == "conversa-xxxx"
    assert [e.id_mensagem for e in primeira.envelopes] == [wamid_sintetico("mensagem-0003")]
    assert len(alertas) == 2 and alertas[1].conversa_id == primeira.conversa_id
    with transacao(banco, A) as tx:
        [ilegivel] = entrada.envelopes_ilegiveis(tx)
    for reivindicacao in (primeira, segunda):
        with transacao(banco, A) as tx:
            assert turnos.concluir(tx, reivindicacao) is not None
    with transacao(banco, A) as tx:
        assert turnos.reivindicar(tx) is None
    assert len(alertas) == 2

    # O operador devolve à fila: outra conta não muda nada; na conta, volta com as falhas zeradas.
    with transacao(banco, "conta-bbbbbbbbbbbbbbbbr") as tx:
        assert entrada.devolver_a_fila(tx, [ilegivel]) == 0
    with transacao(banco, A) as tx:
        assert entrada.devolver_a_fila(tx, [ilegivel]) == 1
        assert entrada.devolver_a_fila(tx, [ilegivel]) == 0
        assert entrada.envelopes_ilegiveis(tx) == []
        assert len(entrada.conversas_pendentes(tx, limite=10)) == 1
    with transacao(banco, A) as tx:
        assert turnos.reivindicar(tx) is None  # ainda não abre: primeira falha de novo, recua
    assert len(alertas) == 3
    with transacao(banco, A) as tx:
        assert entrada.envelopes_ilegiveis(tx) == []
        with pytest.raises(TypeError):
            entrada.devolver_a_fila(tx, ["nao-e-uuid"])

    # Coletor de alertas que falha não muda o turno e é contado.
    Fila(chaves_ficticias(), relogio).mensagem(banco, 4, "conversa-zzzz")

    def quebrado(alerta: AlertaDoTurno) -> None:
        raise RuntimeError("coletor fora do ar")

    outro = Turnos(
        chaves=lambda conta: chaves[conta],
        relogio=relogio,
        limites=LimitesDoTurno(reivindicacao=timedelta(seconds=60), lote=10),
        alertar=quebrado,
    )
    with transacao(banco, A) as tx:
        assert outro.reivindicar(tx) is None
    assert outro.alertas_nao_entregues == 1


@pytest.mark.banco
def test_conversas_ocupadas_nao_tomam_a_janela_da_varredura(banco: Engine) -> None:
    """A2(3) do #69: com `varredura` conversas reivindicadas ou em recuo na frente da fila, a
    seguinte ainda é alcançada (a seleção as exclui antes do limite)."""
    from core.base.api import transacao

    chaves = chaves_ficticias()
    relogio = Relogio()
    fila = Fila(chaves, relogio)
    for numero, conversa in enumerate(("conversa-aaaa", "conversa-bbbb", "conversa-cccc"), 1):
        fila.mensagem(banco, numero, conversa)
        relogio.avancar(timedelta(seconds=1))
    turnos = _turnos(chaves, relogio, varredura=2)
    vistas = []
    for _ in range(3):
        with transacao(banco, A) as tx:
            reivindicacao = turnos.reivindicar(tx)
        assert reivindicacao is not None
        vistas.append(reivindicacao.conversa.conversa)
    assert vistas == ["conversa-aaaa", "conversa-bbbb", "conversa-cccc"]
    with transacao(banco, A) as tx:
        assert turnos.reivindicar(tx) is None


@pytest.mark.banco
def test_turno_que_nunca_conclui_para_com_alerta_ate_rearmar(banco: Engine) -> None:
    """A2(2) do #69: cada reivindicação sem conclusão conta; no teto, a conversa para e alerta
    a cada recuo, sem ir ao worker, até o operador rearmá-la."""
    from core.base.api import transacao
    from core.conversas.api import AlertaDoTurno, MotivoDoAlertaDoTurno, rearmar

    chaves = chaves_ficticias()
    relogio = Relogio()
    Fila(chaves, relogio).mensagem(banco, 1, "conversa-xxxx")
    alertas: list[AlertaDoTurno] = []
    espera = timedelta(seconds=30)
    turnos = _turnos(chaves, relogio, alertas, tentativas=2, espera=espera)
    for _ in range(2):  # duas tentativas que caem na etapa 2 e vencem
        with transacao(banco, A) as tx:
            assert turnos.reivindicar(tx) is not None
        relogio.avancar(timedelta(seconds=61))
    with transacao(banco, A) as tx:
        assert turnos.reivindicar(tx) is None
    assert [a.motivo for a in alertas] == [MotivoDoAlertaDoTurno.TENTATIVAS_ESGOTADAS]
    conversa_id = alertas[0].conversa_id
    # Durante o recuo, nada; depois dele, alerta de novo e segue parada.
    with transacao(banco, A) as tx:
        assert turnos.reivindicar(tx) is None
    relogio.avancar(espera + timedelta(seconds=1))
    with transacao(banco, A) as tx:
        assert turnos.reivindicar(tx) is None
    assert len(alertas) == 2
    # O operador rearma: volta ao worker, e concluir zera as tentativas.
    with transacao(banco, "conta-bbbbbbbbbbbbbbbbr") as tx:
        assert rearmar(tx, conversa_id) is False
    with transacao(banco, A) as tx:
        assert rearmar(tx, conversa_id) is True
    with transacao(banco, A) as tx:
        reivindicacao = turnos.reivindicar(tx)
    assert reivindicacao is not None and reivindicacao.conversa_id == conversa_id
    with transacao(banco, A) as tx:
        assert turnos.concluir(tx, reivindicacao) is not None


@pytest.mark.banco
def test_vigiar_alerta_conversa_sem_resposta(banco: Engine) -> None:
    """A2(3) do #69 e critério 6: pendente mais antigo acima do limite gera `sem_resposta`."""
    from core.base.api import transacao
    from core.conversas.api import AlertaDoTurno, MotivoDoAlertaDoTurno

    chaves = chaves_ficticias()
    relogio = Relogio()
    fila = Fila(chaves, relogio)
    fila.mensagem(banco, 1, "conversa-xxxx")
    alertas: list[AlertaDoTurno] = []
    turnos = _turnos(chaves, relogio, alertas, sem_resposta=timedelta(minutes=5))
    with transacao(banco, A) as tx:
        assert turnos.vigiar(tx) == 0
    relogio.avancar(timedelta(minutes=5, seconds=1))
    fila.mensagem(banco, 2, "conversa-yyyy")  # recente: não alerta
    with transacao(banco, A) as tx:
        assert turnos.vigiar(tx) == 1
    assert [a.motivo for a in alertas] == [MotivoDoAlertaDoTurno.SEM_RESPOSTA]
    assert "MARCADOR" not in repr(alertas) and "conversa-xxxx" not in repr(alertas)
    with transacao(banco, A) as tx:
        reivindicacao = turnos.reivindicar(tx)
    assert reivindicacao is not None
    with transacao(banco, A) as tx:
        assert turnos.concluir(tx, reivindicacao) is not None
    with transacao(banco, A) as tx:
        assert turnos.vigiar(tx) == 0


@pytest.mark.banco
def test_leitura_que_levanta_recua_com_geracao_nova_e_alerta_sem_dado(
    banco: Engine, engine_admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M4 da revisão do gate: se `ler_pendentes` levanta (erro de banco, por exemplo), só a
    leitura é desfeita (ponto de salvamento), a conversa recua por `espera` com geração nova, sai
    o alerta `envelope_ilegivel` sem dado do cliente e a seguinte é reivindicada."""
    from sqlalchemy import text

    from core.base.api import transacao
    from core.conversas.api import AlertaDoTurno, MotivoDoAlertaDoTurno

    chaves = chaves_ficticias()
    relogio = Relogio()
    fila = Fila(chaves, relogio)
    fila.mensagem(banco, 1, "conversa-xxxx")
    relogio.avancar(timedelta(seconds=1))
    fila.mensagem(banco, 2, "conversa-yyyy")
    entrada = api("core.entrada.api")
    original = entrada.ler_pendentes
    marcador = "MARCADOR-" + "EXCECAO-0001"

    def quebrada(tx: Any, chave: Any, ref: Any, *, limite: int) -> Any:
        if ref.conversa == "conversa-xxxx":
            tx.execute(text("SELECT 1/0"))  # aborta o bloco no banco, como um erro real
            raise RuntimeError(marcador)
        return original(tx, chave, ref, limite=limite)

    monkeypatch.setattr(entrada, "ler_pendentes", quebrada)  # o módulo que `turnos` usa
    alertas: list[AlertaDoTurno] = []
    espera = timedelta(seconds=30)
    turnos = _turnos(chaves, relogio, alertas, espera=espera)
    with transacao(banco, A) as tx:
        reivindicacao = turnos.reivindicar(tx)
    assert reivindicacao is not None and reivindicacao.conversa.conversa == "conversa-yyyy"
    with engine_admin.connect() as con:
        ate, geracao = con.execute(
            text(
                "SELECT reivindicada_ate, geracao FROM core.conversas_conversa "
                "WHERE conversa = 'conversa-xxxx'"
            )
        ).one()
    assert ate == relogio() + espera
    assert geracao == 1
    assert [a.motivo for a in alertas] == [MotivoDoAlertaDoTurno.ENVELOPE_ILEGIVEL]
    assert marcador not in repr(alertas) and "conversa-xxxx" not in repr(alertas)
    # Durante o recuo ela não volta; a fila segue com a conversa saudável já reivindicada.
    with transacao(banco, A) as tx:
        assert turnos.reivindicar(tx) is None
