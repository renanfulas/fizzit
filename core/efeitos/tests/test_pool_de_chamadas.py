"""Pool de chamadas do despachante: cota por conta, caminho sem vaga e corrida do tempo-limite
(issue #133, C0.7b; ADR-06, ADR-68, ADR-89).

- (a) Cota por conta: um conector pendurado numa conta não prende as vagas das outras (vizinho
  barulhento). `VAGAS_POR_CONTA` fica abaixo de `VAGAS_NO_PROVEDOR`.
- (b) Sem vaga, nada é chamado: o desfecho é `NAO_TENTADO` (seguro repetir) com alerta próprio
  `pool_esgotado`, e não `DESCONHECIDO` com `resultado_desconhecido`, que mandaria ler antes de
  repetir uma operação que nem saiu.
- (c) Se o provedor termina no instante do tempo-limite, o resultado real, inclusive
  `EfeitoRecusado`, não se perde.

As provas sem banco chamam só `executar`; as de ciclo completo levam o marcador `banco`.
"""

from __future__ import annotations

from concurrent.futures import Future
from concurrent.futures import TimeoutError as FuturoTimeout
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from contracts.fakes.conta import id_de_conta_ficticio
from core.efeitos.api import (
    Desfecho,
    EfeitoRecusado,
    EstadoDaOperacao,
    ModoDaTentativa,
    MotivoDoAlerta,
    Reconciliacao,
    Reconciliado,
    TipoDeDesfecho,
)
from core.efeitos.infra.despacho import (
    VAGAS_NO_PROVEDOR,
    VAGAS_POR_CONTA,
    _resultado_do_span,
    _Vagas,
)
from core.efeitos.tests.apoio import A, B, esperar
from core.efeitos.tests.apoio_chamadas import (
    ProvedorPendurado,
    abandonar_envios,
    despachante_com_banco,
    despachante_sem_banco,
    tentativa,
)
from core.observabilidade.api import VALORES_PERMITIDOS


def _proxima_em(engine_admin: Engine, operacao_id: UUID) -> datetime:
    with engine_admin.connect() as con:
        valor = con.execute(
            text("SELECT proxima_em FROM core.efeitos_operacao WHERE id = :i"), {"i": operacao_id}
        ).scalar_one()
    assert isinstance(valor, datetime)
    return valor


def _contas_para_encher_o_pool() -> list[str]:
    """Uma conta por vez até ocupar todas as vagas do pool, cada uma no teto dela."""
    contas: list[str] = []
    restante = VAGAS_NO_PROVEDOR
    numero = 0
    while restante > 0:
        usadas = min(VAGAS_POR_CONTA, restante)
        contas.extend([id_de_conta_ficticio(numero)] * usadas)
        restante -= usadas
        numero += 1
    return contas


# -- (a) cota por conta ------------------------------------------------------------------------


def test_cota_por_conta_fica_abaixo_do_teto_global() -> None:
    assert 1 <= VAGAS_POR_CONTA < VAGAS_NO_PROVEDOR


def test_conta_com_chamadas_abandonadas_nao_consome_as_vagas_das_outras() -> None:
    provedor = ProvedorPendurado()
    despachante = despachante_sem_banco(provedor)
    try:
        desfechos = abandonar_envios(despachante, provedor, [A] * VAGAS_POR_CONTA)
        assert {d.tipo for d in desfechos} == {TipoDeDesfecho.DESCONHECIDO}
        assert despachante.envios_abandonados == VAGAS_POR_CONTA
        chegaram = provedor.envios
        # A conta A chegou ao teto dela: não chama o provedor.
        sem_vaga = despachante.executar(tentativa(ModoDaTentativa.ENVIAR, conta=A))
        assert sem_vaga.tipo is TipoDeDesfecho.NAO_TENTADO
        assert sem_vaga.pool_esgotado is True
        assert provedor.envios == chegaram
        # As outras contas seguem, inclusive mais vezes do que sobraria se A tivesse as vagas todas.
        for _ in range(VAGAS_NO_PROVEDOR):
            feito = despachante.executar(tentativa(ModoDaTentativa.ENVIAR, conta=B))
            assert feito.tipo is TipoDeDesfecho.ACEITO
    finally:
        provedor.soltar()
    assert esperar(lambda: despachante.envios_abandonados == 0)


def test_varias_contas_penduradas_esgotam_so_o_teto_global() -> None:
    provedor = ProvedorPendurado()
    despachante = despachante_sem_banco(provedor)
    contas = _contas_para_encher_o_pool()
    try:
        desfechos = abandonar_envios(despachante, provedor, contas)
        assert {d.tipo for d in desfechos} == {TipoDeDesfecho.DESCONHECIDO}
        assert despachante.envios_abandonados == VAGAS_NO_PROVEDOR
        chegaram = provedor.envios
        # Pool inteiro ocupado: até uma conta nova fica sem vaga, e nada é chamado.
        nova = despachante.executar(
            tentativa(ModoDaTentativa.ENVIAR, conta=id_de_conta_ficticio(9999))
        )
        assert nova.tipo is TipoDeDesfecho.NAO_TENTADO
        assert nova.pool_esgotado is True
        assert provedor.envios == chegaram
    finally:
        provedor.soltar()
    assert esperar(lambda: despachante.envios_abandonados == 0)


def test_a_vaga_volta_quando_a_chamada_abandonada_termina() -> None:
    provedor = ProvedorPendurado()
    despachante = despachante_sem_banco(provedor)
    try:
        abandonar_envios(despachante, provedor, [A] * VAGAS_POR_CONTA)
        cheio = despachante.executar(tentativa(ModoDaTentativa.ENVIAR, conta=A))
        assert cheio.tipo is TipoDeDesfecho.NAO_TENTADO
    finally:
        provedor.soltar()
    # Assim que a primeira chamada pendurada termina, a conta volta a ter vaga.
    assert esperar(
        lambda: (
            despachante.executar(tentativa(ModoDaTentativa.ENVIAR, conta=A)).tipo
            is not TipoDeDesfecho.NAO_TENTADO
        )
    )


# -- (b) caminho sem vaga ----------------------------------------------------------------------


@pytest.mark.parametrize("modo", [ModoDaTentativa.ENVIAR, ModoDaTentativa.RECONCILIAR])
def test_sem_vaga_nada_e_chamado_e_o_desfecho_e_nao_tentado(modo: ModoDaTentativa) -> None:
    provedor = ProvedorPendurado()
    despachante = despachante_sem_banco(provedor)
    try:
        abandonar_envios(despachante, provedor, [A] * VAGAS_POR_CONTA)
        envios, leituras = provedor.envios, provedor.leituras
        desfecho = despachante.executar(tentativa(modo, conta=A))
        assert desfecho.tipo is TipoDeDesfecho.NAO_TENTADO
        assert desfecho.pool_esgotado is True
        assert (provedor.envios, provedor.leituras) == (envios, leituras)
        # Só o caminho do pool leva a marca: o prazo vencido também é `NAO_TENTADO`, sem alerta.
        assert Desfecho(tipo=TipoDeDesfecho.NAO_TENTADO).pool_esgotado is False
    finally:
        provedor.soltar()
    assert esperar(lambda: despachante.envios_abandonados == 0)


def test_o_alerta_do_pool_existe_no_catalogo_de_efeitos() -> None:
    assert MotivoDoAlerta("pool_esgotado") is MotivoDoAlerta.POOL_ESGOTADO


def test_vagas_respeitam_o_teto_da_conta_e_o_global_e_nao_acumulam_contas() -> None:
    vagas = _Vagas(total=3, por_conta=2)
    assert vagas.tomar("conta-aaaaaaaaaaaaaaaag") and vagas.tomar("conta-aaaaaaaaaaaaaaaag")
    assert not vagas.tomar("conta-aaaaaaaaaaaaaaaag")  # teto da conta
    assert vagas.tomar("conta-bbbbbbbbbbbbbbbbr")
    assert not vagas.tomar(
        "conta-cccccccccccccccc0"
    )  # teto global, mesmo para conta que não usou nada
    for conta in ("conta-aaaaaaaaaaaaaaaag", "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"):
        vagas.devolver(conta)
    assert vagas.tomar("conta-cccccccccccccccc0")
    vagas.devolver("conta-cccccccccccccccc0")
    assert vagas._em_uso == 0
    assert vagas._da_conta == {}  # o dicionário não cresce com as contas que passaram


def test_resultado_do_span_esta_na_lista_permitida_e_distingue_o_pool() -> None:
    permitidos = VALORES_PERMITIDOS["fizzit.resultado"]
    for tipo in TipoDeDesfecho:
        assert _resultado_do_span(Desfecho(tipo=tipo)) in permitidos
    esgotado = Desfecho(tipo=TipoDeDesfecho.NAO_TENTADO, pool_esgotado=True)
    assert _resultado_do_span(esgotado) == "erro"
    assert _resultado_do_span(Desfecho(tipo=TipoDeDesfecho.NAO_TENTADO)) == "expirado"


@pytest.mark.banco
def test_ciclo_sem_vaga_volta_a_pendente_sem_chamar_e_alerta_o_pool(
    banco: Any, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.efeitos.tests.apoio import (
        ESPERA,
        INICIO,
        Relogio,
        ciclo,
        motivos,
        registrar,
        situacao,
    )

    provedor = ProvedorPendurado()
    relogio = Relogio()
    alertas: list[Any] = []
    despachante = despachante_com_banco(provedor, relogio, chaves, alertas)
    try:
        abandonar_envios(despachante, provedor, [A] * VAGAS_POR_CONTA)
        operacao = registrar(banco, chaves[A], A, destinatario=uuid4())
        chegaram = provedor.envios
        ciclo(despachante, banco, A)  # admitida, sem vaga: nada é chamado
        assert provedor.envios == chegaram
        assert operacao.operacao_id not in provedor.operacoes
        atual = situacao(banco, A, operacao.operacao_id)
        assert atual.estado == EstadoDaOperacao.PENDENTE  # nada saiu: repete direto, sem ler
        # Reagenda depois da espera, e não na próxima volta: sem girar em falso com o pool cheio.
        assert _proxima_em(engine_admin, operacao.operacao_id) == INICIO + ESPERA
        # Alerta próprio do pool (da conta, sem operação); nenhum `resultado_desconhecido`.
        assert motivos(alertas, operacao.operacao_id) == []
        da_conta = [a for a in alertas if a.operacao_id is None]
        assert [a.motivo for a in da_conta] == [MotivoDoAlerta.POOL_ESGOTADO]
        assert da_conta[0].conta == A
    finally:
        provedor.soltar()

    # Esvaziado o pool, a mesma operação sai uma vez só, com a mesma chave.
    def _fechou() -> bool:
        relogio.avancar(ESPERA)
        ciclo(despachante, banco, A)
        return bool(situacao(banco, A, operacao.operacao_id).estado == EstadoDaOperacao.ACEITA)

    assert esperar(_fechou)
    assert provedor.operacoes.count(operacao.operacao_id) == 1
    assert esperar(lambda: despachante.envios_abandonados == 0)


@pytest.mark.banco
def test_ciclo_leitura_sem_vaga_segue_desconhecida_sem_reenviar(
    banco: Any, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.efeitos.tests.apoio import (
        EM_VOO,
        ESPERA,
        Relogio,
        ciclo,
        motivos,
        registrar,
        situacao,
    )

    provedor = ProvedorPendurado()
    relogio = Relogio()
    alertas: list[Any] = []
    despachante = despachante_com_banco(provedor, relogio, chaves, alertas)
    try:
        operacao = registrar(banco, chaves[A], A, destinatario=uuid4())
        provedor.presos.add(operacao.operacao_id)  # o envio da operação fica pendurado no provedor
        ciclo(despachante, banco, A)
        assert provedor.entrou.wait(5)
        antes = situacao(banco, A, operacao.operacao_id)
        assert antes.estado == EstadoDaOperacao.DESCONHECIDA
        # As demais vagas da conta ficam presas por outras chamadas.
        abandonar_envios(despachante, provedor, [A] * (VAGAS_POR_CONTA - 1))
        relogio.avancar(EM_VOO + ESPERA * 2)
        leituras = provedor.leituras
        ciclo(despachante, banco, A)  # a leitura não tem vaga: nada é chamado
        assert provedor.leituras == leituras
        depois = situacao(banco, A, operacao.operacao_id)
        assert depois.estado == EstadoDaOperacao.DESCONHECIDA
        assert depois.prazo_de_reconciliacao == antes.prazo_de_reconciliacao  # prazo não recomeça
        assert _proxima_em(engine_admin, operacao.operacao_id) == relogio() + ESPERA
        assert provedor.operacoes.count(operacao.operacao_id) == 1  # nenhum reenvio
        assert motivos(alertas, operacao.operacao_id) == ["resultado_desconhecido"]
        assert [a.motivo for a in alertas if a.operacao_id is None] == [
            MotivoDoAlerta.POOL_ESGOTADO
        ]
    finally:
        provedor.soltar()

    def _fechou() -> bool:
        relogio.avancar(ESPERA)
        ciclo(despachante, banco, A)
        return bool(situacao(banco, A, operacao.operacao_id).estado == EstadoDaOperacao.ACEITA)

    # Liberado o pool, a leitura enxerga o efeito que saiu uma vez e fecha: sem segundo envio.
    assert esperar(_fechou)
    assert provedor.operacoes.count(operacao.operacao_id) == 1
    assert esperar(lambda: despachante.envios_abandonados == 0)


@pytest.mark.banco
def test_alerta_do_pool_respeita_a_janela_de_silencio_da_conta(
    banco: Any, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.efeitos.tests.apoio import ESPERA, Relogio, ciclo, contar, registrar

    provedor = ProvedorPendurado()
    relogio = Relogio()
    alertas: list[Any] = []
    despachante = despachante_com_banco(
        provedor, relogio, chaves, alertas, silencio_da_conta=timedelta(minutes=15)
    )
    sql = (
        "SELECT count(*) FROM core.efeitos_alerta WHERE tenant_id = :c AND motivo = 'pool_esgotado'"
    )
    try:
        abandonar_envios(despachante, provedor, [A] * VAGAS_POR_CONTA)
        registrar(banco, chaves[A], A, destinatario=uuid4())
        for _ in range(4):  # quatro voltas sem vaga, dentro da janela de 15 min
            ciclo(despachante, banco, A)
            relogio.avancar(ESPERA)
        # Uma linha e um alerta entregue: o pool cheio não grava uma linha por volta.
        assert contar(engine_admin, sql, c=A) == 1
        assert [a.motivo for a in alertas] == [MotivoDoAlerta.POOL_ESGOTADO]
        relogio.avancar(timedelta(minutes=15))  # passada a janela, volta a alertar
        ciclo(despachante, banco, A)
        assert contar(engine_admin, sql, c=A) == 2
        assert [a.motivo for a in alertas] == [MotivoDoAlerta.POOL_ESGOTADO] * 2
    finally:
        provedor.soltar()
    assert esperar(lambda: despachante.envios_abandonados == 0)


@pytest.mark.banco
def test_item_da_restauracao_lido_sem_vaga_continua_em_restauracao(
    banco: Any, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao
    from core.efeitos import api
    from core.efeitos.tests.apoio import EM_VOO, ESPERA, Relogio, ciclo, registrar, situacao
    from core.efeitos.tests.apoio_restauracao import limites

    provedor = ProvedorPendurado()
    relogio = Relogio()
    alertas: list[Any] = []
    despachante = despachante_com_banco(provedor, relogio, chaves, alertas)

    def _estado() -> tuple[Any, Any]:
        atual = situacao(banco, A, operacao.operacao_id)
        return atual.estado, atual.motivo

    try:
        operacao = registrar(banco, chaves[A], A, destinatario=uuid4())
        with transacao(banco, A) as tx:
            api.iniciar_restauracao(tx, agora=relogio(), limites=limites())
        assert _estado() == (EstadoDaOperacao.DESCONHECIDA, "restauracao")
        abandonar_envios(despachante, provedor, [A] * VAGAS_POR_CONTA)
        relogio.avancar(EM_VOO + ESPERA)
        ciclo(despachante, banco, A)  # a leitura da restauração não tem vaga: nada é chamado
        assert provedor.leituras == 0
        # Continua em dúvida pela restauração: o motivo não se perde, e nada volta a `pendente`.
        assert _estado() == (EstadoDaOperacao.DESCONHECIDA, "restauracao")
        assert [a.motivo for a in alertas] == [MotivoDoAlerta.POOL_ESGOTADO]
    finally:
        provedor.soltar()

    def _escalou() -> bool:
        relogio.avancar(ESPERA)
        ciclo(despachante, banco, A)
        return _estado() == (EstadoDaOperacao.ESCALADA, "restauracao_nao_efetivada")

    # Com vaga, a leitura diz que nada saiu e o item escala para uma pessoa, sem reenvio.
    assert esperar(_escalou)
    assert operacao.operacao_id not in provedor.operacoes
    assert esperar(lambda: despachante.envios_abandonados == 0)


# -- (c) corrida do tempo-limite ---------------------------------------------------------------


class _FuturoNoLimite(Future[Any]):
    """Já terminado, mas a espera do despachante estoura: o fim da chamada e o tempo-limite se
    cruzaram. `result(timeout=...)` levanta o estouro; `result()` entrega o que ela devolveu."""

    def result(self, timeout: float | None = None) -> Any:
        if timeout is not None:
            raise FuturoTimeout
        return super().result()


class _PoolNoLimite:
    def __init__(self, *, resultado: Any = None, erro: BaseException | None = None) -> None:
        self._resultado = resultado
        self._erro = erro

    def submit(self, fn: Any, /, *args: Any, **kwargs: Any) -> Future[Any]:
        futuro = _FuturoNoLimite()
        if self._erro is not None:
            futuro.set_exception(self._erro)
        else:
            futuro.set_result(self._resultado)
        return futuro


def _com_pool(monkeypatch: pytest.MonkeyPatch, **resultado: Any) -> Any:
    despachante = despachante_sem_banco(ProvedorPendurado())
    monkeypatch.setattr(despachante, "_pool", _PoolNoLimite(**resultado))
    return despachante


def test_recusa_que_chega_no_limite_nao_se_perde(monkeypatch: pytest.MonkeyPatch) -> None:
    despachante = _com_pool(monkeypatch, erro=EfeitoRecusado("destino_invalido", definitivo=True))
    desfecho = despachante.executar(tentativa(ModoDaTentativa.ENVIAR))
    assert desfecho.tipo is TipoDeDesfecho.RECUSADO
    assert desfecho.definitivo is True
    assert desfecho.codigo == "destino_invalido"
    assert despachante.envios_abandonados == 0


def test_recusa_transitoria_que_chega_no_limite_nao_se_perde(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    despachante = _com_pool(monkeypatch, erro=EfeitoRecusado("limite_de_taxa", definitivo=False))
    desfecho = despachante.executar(tentativa(ModoDaTentativa.ENVIAR))
    assert desfecho.tipo is TipoDeDesfecho.RECUSADO
    assert desfecho.definitivo is False


def test_envio_aceito_que_chega_no_limite_nao_vira_desconhecido(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    despachante = _com_pool(monkeypatch, resultado="externo-0001")
    desfecho = despachante.executar(tentativa(ModoDaTentativa.ENVIAR))
    assert desfecho.tipo is TipoDeDesfecho.ACEITO
    assert desfecho.id_externo == "externo-0001"
    assert despachante.envios_abandonados == 0


def test_leitura_que_chega_no_limite_vale(monkeypatch: pytest.MonkeyPatch) -> None:
    lido = Reconciliado(situacao=Reconciliacao.EFETIVADO, id_externo="externo-0002")
    despachante = _com_pool(monkeypatch, resultado=lido)
    desfecho = despachante.executar(tentativa(ModoDaTentativa.RECONCILIAR))
    assert desfecho.tipo is TipoDeDesfecho.EFETIVADO
    assert desfecho.id_externo == "externo-0002"


def test_vaga_volta_quando_o_resultado_chega_no_limite(monkeypatch: pytest.MonkeyPatch) -> None:
    despachante = _com_pool(monkeypatch, resultado="externo-0001")
    for _ in range(VAGAS_NO_PROVEDOR * 2):  # se a vaga vazasse, o pool esgotaria no meio
        desfecho = despachante.executar(tentativa(ModoDaTentativa.ENVIAR))
        assert desfecho.tipo is TipoDeDesfecho.ACEITO


def test_tempo_limite_do_proprio_provedor_continua_desconhecido_sem_chamada_em_curso(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # O `TimeoutError` que o provedor levanta é uma exceção dele, não a chamada abandonada: o
    # desfecho é desconhecido, mas nada segue na rede.
    despachante = _com_pool(monkeypatch, erro=TimeoutError("tempo esgotado do provedor"))
    desfecho = despachante.executar(tentativa(ModoDaTentativa.ENVIAR))
    assert desfecho.tipo is TipoDeDesfecho.DESCONHECIDO
    assert desfecho.chamada_em_curso is False
    assert despachante.envios_abandonados == 0


def test_chamada_que_nao_terminou_no_limite_continua_abandonada() -> None:
    provedor = ProvedorPendurado()
    despachante = despachante_sem_banco(provedor, tempo_limite=timedelta(milliseconds=50))
    try:
        (desfecho,) = abandonar_envios(despachante, provedor, [A])
        assert desfecho.tipo is TipoDeDesfecho.DESCONHECIDO
        assert desfecho.chamada_em_curso is True
    finally:
        provedor.soltar()
    assert esperar(lambda: despachante.envios_abandonados == 0)


def _concluir_sem_vaga(
    monkeypatch: pytest.MonkeyPatch, sem_vaga_desde: datetime | None, *, depois: timedelta
) -> tuple[dict[str, Any], list[str]]:
    """`concluir` de um envio sem vaga, sem banco: o que grava na operação e o que alerta."""
    despachante = despachante_sem_banco(ProvedorPendurado())
    agora = datetime(2027, 1, 5, 12, tzinfo=UTC) + depois
    alertas: list[str] = []
    monkeypatch.setattr(despachante, "_agora", lambda: agora)
    monkeypatch.setattr(
        despachante, "_gravar_alertas", lambda tx, a, q: alertas.extend(x.motivo.value for x in a)
    )
    monkeypatch.setattr("core.efeitos.infra.despacho.conta_da_transacao", lambda tx: A)
    item = tentativa(ModoDaTentativa.ENVIAR)
    linha = SimpleNamespace(
        id=item.operacao_id,
        acao=item.acao,
        classe="transacional",
        origem="pedido:1",
        tentativa_modo="enviar",
        prazo_de_reconciliacao=None,
        sem_vaga_desde=sem_vaga_desde,
        da_restauracao=False,
    )
    tx = MagicMock()
    tx.execute.return_value.first.return_value = linha
    despachante.concluir(tx, item, Desfecho(tipo=TipoDeDesfecho.NAO_TENTADO, pool_esgotado=True))
    return tx.execute.call_args_list[-1].args[1], alertas


def test_envio_sem_vaga_marca_a_primeira_vez_e_escala_no_prazo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inicio = datetime(2027, 1, 5, 12, tzinfo=UTC)

    gravado, alertas = _concluir_sem_vaga(monkeypatch, None, depois=timedelta())
    assert (gravado["e"], gravado["s"]) == ("pendente", inicio)
    assert alertas == ["pool_esgotado"]

    gravado, alertas = _concluir_sem_vaga(monkeypatch, inicio, depois=timedelta(minutes=29))
    assert (gravado["e"], gravado["s"]) == ("pendente", inicio), "a primeira vez não se move"

    gravado, alertas = _concluir_sem_vaga(monkeypatch, inicio, depois=timedelta(days=1))
    assert (gravado["e"], gravado["m"]) == ("escalada", "sem_vaga_esgotada")
    assert alertas == ["sem_vaga_esgotada", "pool_esgotado"]


@pytest.mark.banco
def test_envio_sem_vaga_escala_no_prazo_com_alerta_e_a_fila_segue(
    banco: Any, chaves: dict[str, Any]
) -> None:
    from core.efeitos.tests.apoio import PRAZO, Relogio, ciclo, motivos, registrar, situacao

    provedor = ProvedorPendurado()
    relogio = Relogio()
    alertas: list[Any] = []
    despachante = despachante_com_banco(provedor, relogio, chaves, alertas)
    destinatario = uuid4()
    try:
        abandonar_envios(despachante, provedor, [A] * VAGAS_POR_CONTA)
        primeira = registrar(banco, chaves[A], A, destinatario=destinatario)
        segunda = registrar(banco, chaves[A], A, destinatario=destinatario)
        ciclo(despachante, banco, A)
        relogio.avancar(PRAZO - timedelta(seconds=1))
        ciclo(despachante, banco, A)
        assert situacao(banco, A, primeira.operacao_id).estado == EstadoDaOperacao.PENDENTE
        assert situacao(banco, A, segunda.operacao_id).estado == EstadoDaOperacao.PENDENTE

        relogio.avancar(timedelta(minutes=1))
        ciclo(despachante, banco, A)
        ciclo(despachante, banco, A)

        assert situacao(banco, A, primeira.operacao_id).estado == EstadoDaOperacao.ESCALADA
        assert motivos(alertas, primeira.operacao_id) == ["sem_vaga_esgotada"]
        # A cabeça saiu da fila; a seguinte conta o prazo dela.
        assert situacao(banco, A, segunda.operacao_id).estado == EstadoDaOperacao.PENDENTE
        assert motivos(alertas, segunda.operacao_id) == []
        assert primeira.operacao_id not in provedor.operacoes
    finally:
        provedor.soltar()
    assert esperar(lambda: despachante.envios_abandonados == 0)


def _concluir_direto(
    monkeypatch: pytest.MonkeyPatch,
    modo: ModoDaTentativa,
    desfecho: Desfecho,
    **campos: Any,
) -> dict[str, Any]:
    """`concluir` sem banco sobre uma linha com marca velha de sem vaga: o que grava nela."""
    despachante = despachante_sem_banco(ProvedorPendurado())
    agora = datetime(2027, 1, 5, 12, tzinfo=UTC)
    monkeypatch.setattr(despachante, "_agora", lambda: agora)
    monkeypatch.setattr(despachante, "_gravar_alertas", lambda tx, a, q: None)
    monkeypatch.setattr("core.efeitos.infra.despacho.conta_da_transacao", lambda tx: A)
    item = tentativa(modo)
    linha = SimpleNamespace(
        id=item.operacao_id,
        acao=item.acao,
        classe="transacional",
        origem="pedido:1",
        tentativa_modo=modo.value,
        prazo_de_reconciliacao=agora + timedelta(minutes=29),
        sem_vaga_desde=agora - timedelta(days=1),
        carencia_ate=None,
        recusas=0,
        primeira_recusa_em=None,
        da_restauracao=False,
    )
    for nome, valor in campos.items():
        setattr(linha, nome, valor)
    tx = MagicMock()
    tx.execute.return_value.first.return_value = linha
    despachante.concluir(tx, item, desfecho)
    gravados: list[dict[str, Any]] = [
        c.args[1] for c in tx.execute.call_args_list if len(c.args) > 1
    ]
    return next(g for g in gravados if "s" in g)


@pytest.mark.parametrize(("da_restauracao", "motivo"), [(False, None), (True, "restauracao")])
def test_leitura_sem_vaga_nao_escala_por_marca_velha(
    monkeypatch: pytest.MonkeyPatch, da_restauracao: bool, motivo: str | None
) -> None:
    """O envio de uma operação desconhecida pode ter saído: nunca vira "sem vaga"."""
    gravado = _concluir_direto(
        monkeypatch,
        ModoDaTentativa.RECONCILIAR,
        Desfecho(tipo=TipoDeDesfecho.NAO_TENTADO, pool_esgotado=True),
        da_restauracao=da_restauracao,
    )

    assert (gravado["e"], gravado["m"], gravado["s"]) == ("desconhecida", motivo, None)
    assert gravado["prazo"] == datetime(2027, 1, 5, 12, 29, tzinfo=UTC)


def test_tentativa_que_teve_vaga_zera_a_contagem(monkeypatch: pytest.MonkeyPatch) -> None:
    gravado = _concluir_direto(
        monkeypatch,
        ModoDaTentativa.ENVIAR,
        Desfecho(tipo=TipoDeDesfecho.RECUSADO, codigo="limite_de_taxa", definitivo=False),
    )

    assert (gravado["e"], gravado["s"]) == ("pendente", None)


@pytest.mark.banco
def test_vencimento_em_voo_e_restauracao_zeram_a_marca(
    banco: Any, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao
    from core.efeitos import api
    from core.efeitos.tests.apoio import EM_VOO, Relogio, admitir, registrar, situacao
    from core.efeitos.tests.apoio_restauracao import como_administrador, limites

    relogio = Relogio()
    despachante = despachante_com_banco(ProvedorPendurado(), relogio, chaves, [])

    def marcar(operacao_id: UUID) -> None:
        como_administrador(
            engine_admin,
            "UPDATE core.efeitos_operacao SET sem_vaga_desde = now() WHERE id = :i",
            i=operacao_id,
        )

    def marca(operacao_id: UUID) -> object:
        with engine_admin.connect() as con:
            return con.execute(
                text("SELECT sem_vaga_desde FROM core.efeitos_operacao WHERE id = :i"),
                {"i": operacao_id},
            ).scalar_one()

    em_voo = registrar(banco, chaves[A], A, destinatario=uuid4())
    assert len(admitir(despachante, banco, A)) == 1  # admitida e nunca concluída
    marcar(em_voo.operacao_id)
    relogio.avancar(EM_VOO + timedelta(seconds=1))
    admitir(despachante, banco, A)
    assert situacao(banco, A, em_voo.operacao_id).estado == EstadoDaOperacao.DESCONHECIDA
    assert marca(em_voo.operacao_id) is None

    pendente = registrar(banco, chaves[A], A, destinatario=uuid4())
    marcar(pendente.operacao_id)
    with transacao(banco, A) as tx:
        api.iniciar_restauracao(tx, agora=relogio(), limites=limites())
    assert situacao(banco, A, pendente.operacao_id).estado == EstadoDaOperacao.DESCONHECIDA
    assert marca(pendente.operacao_id) is None
