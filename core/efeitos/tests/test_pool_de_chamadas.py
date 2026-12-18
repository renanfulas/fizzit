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
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest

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


def _contas_para_encher_o_pool() -> list[str]:
    """Uma conta por vez até ocupar todas as vagas do pool, cada uma no teto dela."""
    contas: list[str] = []
    restante = VAGAS_NO_PROVEDOR
    numero = 0
    while restante > 0:
        usadas = min(VAGAS_POR_CONTA, restante)
        contas.extend([f"empresa-{numero:04d}"] * usadas)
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
        nova = despachante.executar(tentativa(ModoDaTentativa.ENVIAR, conta="empresa-9999"))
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
    assert vagas.tomar("empresa-aaaa") and vagas.tomar("empresa-aaaa")
    assert not vagas.tomar("empresa-aaaa")  # teto da conta
    assert vagas.tomar("empresa-bbbb")
    assert not vagas.tomar("empresa-cccc")  # teto global, mesmo para conta que não usou nada
    for conta in ("empresa-aaaa", "empresa-aaaa", "empresa-bbbb"):
        vagas.devolver(conta)
    assert vagas.tomar("empresa-cccc")
    vagas.devolver("empresa-cccc")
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
    banco: Any, chaves: dict[str, Any]
) -> None:
    from core.efeitos.tests.apoio import ESPERA, Relogio, ciclo, motivos, registrar, situacao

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
    banco: Any, chaves: dict[str, Any]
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
