"""Chamada abandonada pelo tempo-limite não duplica o envio (issue #132, C0.7b; critério 4).

O provedor descumpre o contrato e fica pendurado além de `tentativa.prazo + carência`: a leitura
diz `NAO_EFETIVADO` (nada saiu **ainda**), a operação voltaria a `pendente` e o envio sairia duas
vezes, já que o provedor não deduplica pela chave (ADR-96). Enquanto a chamada abandonada deste
processo não termina, a leitura `NAO_EFETIVADO` dessa operação vale como indeterminada e o mesmo
envio não é chamado de novo; quando ela termina, a leitura volta a valer. Só o mesmo processo é
coberto: outro despachante ou processo não enxerga a chamada (README, "Limites e pendências").

Sem banco, e sem `sleep` longo: o provedor pendurado é solto por `threading.Event`. Os testes de
ciclo completo (`banco`) ficam no fim.
"""

from __future__ import annotations

import threading
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from core.efeitos.api import (
    Despachante,
    EstadoDaOperacao,
    ModoDaTentativa,
    Reconciliacao,
    Reconciliado,
    TipoDeDesfecho,
)
from core.efeitos.tests.apoio import A, esperar
from core.efeitos.tests.apoio_chamadas import (
    ProvedorPendurado,
    despachante_com_banco,
    despachante_sem_banco,
    tentativa,
)


def _abandonar_o_envio(
    despachante: Despachante, provedor: ProvedorPendurado, operacao: UUID
) -> None:
    """Chama o envio, que estoura o tempo-limite e fica abandonado numa thread do pool."""
    desfecho = despachante.executar(tentativa(ModoDaTentativa.ENVIAR, operacao_id=operacao))
    assert desfecho.tipo is TipoDeDesfecho.DESCONHECIDO
    assert desfecho.chamada_em_curso is True
    assert provedor.entrou.wait(5)
    assert despachante.envios_abandonados == 1


def _terminou(despachante: Despachante) -> bool:
    return despachante.envios_abandonados == 0


def test_nao_efetivado_com_a_chamada_ainda_viva_e_indeterminado_e_nao_reenvia() -> None:
    provedor = ProvedorPendurado(so_o_primeiro=True)
    despachante = despachante_sem_banco(provedor)
    operacao = uuid4()
    try:
        _abandonar_o_envio(despachante, provedor, operacao)
        leitura = despachante.executar(tentativa(ModoDaTentativa.RECONCILIAR, operacao_id=operacao))
        # O provedor diz "nada saiu", e é verdade só até a chamada pendurada terminar: confiar
        # nisso devolveria a operação a `pendente` e o envio sairia duas vezes.
        assert leitura.tipo is TipoDeDesfecho.INDETERMINADO
        assert provedor.leituras == 1
        assert provedor.envios == 1
        assert provedor.total_de_saidas() == 0
    finally:
        provedor.soltar()
    assert esperar(lambda: _terminou(despachante))
    assert provedor.total_de_saidas() == 1


def test_depois_que_a_chamada_termina_a_leitura_volta_a_valer() -> None:
    provedor = ProvedorPendurado(so_o_primeiro=True)
    despachante = despachante_sem_banco(provedor)
    operacao = uuid4()
    try:
        _abandonar_o_envio(despachante, provedor, operacao)
        bloqueada = despachante.executar(
            tentativa(ModoDaTentativa.RECONCILIAR, operacao_id=operacao)
        )
        assert bloqueada.tipo is TipoDeDesfecho.INDETERMINADO
    finally:
        provedor.soltar()
    assert esperar(lambda: _terminou(despachante))
    # A chamada terminou e o efeito saiu uma vez: a leitura diz a verdade e ela vale.
    leitura = despachante.executar(tentativa(ModoDaTentativa.RECONCILIAR, operacao_id=operacao))
    assert leitura.tipo is TipoDeDesfecho.EFETIVADO
    assert leitura.id_externo == "externo-lido-0001"
    assert provedor.envios == 1
    assert provedor.total_de_saidas() == 1


def test_chamada_que_termina_sem_enviar_libera_o_nao_efetivado_verdadeiro() -> None:
    # O provedor desistiu da chamada pendurada sem enviar nada: aí `NAO_EFETIVADO` é verdade e o
    # fluxo normal (reenviar com a mesma chave) volta, sem ficar preso para sempre.
    provedor = ProvedorPendurado(so_o_primeiro=True, enviar_ao_liberar=False)
    despachante = despachante_sem_banco(provedor)
    operacao = uuid4()
    try:
        _abandonar_o_envio(despachante, provedor, operacao)
        bloqueada = despachante.executar(
            tentativa(ModoDaTentativa.RECONCILIAR, operacao_id=operacao)
        )
        assert bloqueada.tipo is TipoDeDesfecho.INDETERMINADO
    finally:
        provedor.soltar()
    assert esperar(lambda: _terminou(despachante))
    leitura = despachante.executar(tentativa(ModoDaTentativa.RECONCILIAR, operacao_id=operacao))
    assert leitura.tipo is TipoDeDesfecho.NAO_EFETIVADO
    assert provedor.total_de_saidas() == 0


def test_efetivado_lido_com_a_chamada_viva_vale() -> None:
    # Só o `NAO_EFETIVADO` perde o valor: ler que o efeito saiu continua sendo verdade.
    class Leitor(ProvedorPendurado):
        def reconciliar(self, efeito: Any) -> Reconciliado:
            return Reconciliado(situacao=Reconciliacao.EFETIVADO, id_externo="externo-lido-0002")

    provedor = Leitor(so_o_primeiro=True)
    despachante = despachante_sem_banco(provedor)
    operacao = uuid4()
    try:
        _abandonar_o_envio(despachante, provedor, operacao)
        leitura = despachante.executar(tentativa(ModoDaTentativa.RECONCILIAR, operacao_id=operacao))
        assert leitura.tipo is TipoDeDesfecho.EFETIVADO
        assert leitura.id_externo == "externo-lido-0002"
    finally:
        provedor.soltar()
    assert esperar(lambda: _terminou(despachante))


def test_a_chamada_pendurada_de_uma_operacao_nao_segura_as_outras() -> None:
    provedor = ProvedorPendurado(so_o_primeiro=True)
    despachante = despachante_sem_banco(provedor)
    pendurada = uuid4()
    outra = uuid4()
    try:
        _abandonar_o_envio(despachante, provedor, pendurada)
        leitura = despachante.executar(tentativa(ModoDaTentativa.RECONCILIAR, operacao_id=outra))
        assert leitura.tipo is TipoDeDesfecho.NAO_EFETIVADO
    finally:
        provedor.soltar()
    assert esperar(lambda: _terminou(despachante))


def test_mesmo_envio_nao_chama_o_provedor_enquanto_a_chamada_anterior_vive() -> None:
    # Defesa em profundidade: se um caminho qualquer devolver a operação a `pendente` com a
    # chamada abandonada ainda viva, o envio não repete; sai como resultado desconhecido e a
    # leitura decide depois (critério 4).
    provedor = ProvedorPendurado(so_o_primeiro=True)
    despachante = despachante_sem_banco(provedor)
    operacao = uuid4()
    try:
        _abandonar_o_envio(despachante, provedor, operacao)
        repetido = despachante.executar(tentativa(ModoDaTentativa.ENVIAR, operacao_id=operacao))
        assert repetido.tipo is TipoDeDesfecho.DESCONHECIDO
        assert repetido.chamada_em_curso is True
        assert provedor.envios == 1
        assert provedor.total_de_saidas() == 0
    finally:
        provedor.soltar()
    assert esperar(lambda: _terminou(despachante))
    assert provedor.total_de_saidas() == 1  # só a chamada original saiu


def test_depois_que_a_chamada_termina_o_envio_da_mesma_operacao_chama_o_provedor() -> None:
    provedor = ProvedorPendurado(so_o_primeiro=True, enviar_ao_liberar=False)
    despachante = despachante_sem_banco(provedor)
    operacao = uuid4()
    try:
        _abandonar_o_envio(despachante, provedor, operacao)
    finally:
        provedor.soltar()
    assert esperar(lambda: _terminou(despachante))
    reenvio = despachante.executar(tentativa(ModoDaTentativa.ENVIAR, operacao_id=operacao))
    assert reenvio.tipo is TipoDeDesfecho.ACEITO
    assert provedor.envios == 2
    assert provedor.total_de_saidas() == 1


def test_leitura_abandonada_nao_conta_como_envio_abandonado() -> None:
    # Uma leitura pendurada não tem efeito a duplicar: só o envio entra no registro.
    liberar = threading.Event()

    class LeituraPendurada(ProvedorPendurado):
        def reconciliar(self, efeito: Any) -> Reconciliado:
            liberar.wait(30)
            return Reconciliado(situacao=Reconciliacao.NAO_EFETIVADO)

    provedor = LeituraPendurada()
    despachante = despachante_sem_banco(provedor)
    operacao = uuid4()
    try:
        leitura = despachante.executar(tentativa(ModoDaTentativa.RECONCILIAR, operacao_id=operacao))
        assert leitura.tipo is TipoDeDesfecho.INDETERMINADO
        assert despachante.envios_abandonados == 0
    finally:
        liberar.set()


def test_registro_nao_cresce_com_chamadas_que_terminam() -> None:
    provedor = ProvedorPendurado()
    despachante = despachante_sem_banco(provedor)
    for _ in range(20):
        desfecho = despachante.executar(tentativa(ModoDaTentativa.ENVIAR))
        assert desfecho.tipo is TipoDeDesfecho.ACEITO
    assert despachante.envios_abandonados == 0


@pytest.mark.parametrize("modo", [ModoDaTentativa.ENVIAR, ModoDaTentativa.RECONCILIAR])
def test_chamada_que_termina_dentro_do_limite_nao_deixa_rastro(modo: ModoDaTentativa) -> None:
    provedor = ProvedorPendurado()
    despachante = despachante_sem_banco(provedor, tempo_limite=timedelta(seconds=5))
    despachante.executar(tentativa(modo))
    assert despachante.envios_abandonados == 0


# -- ciclo completo, com o banco ---------------------------------------------------------------


@pytest.mark.banco
def test_ciclo_leitura_depois_da_carencia_nao_reenvia_com_a_chamada_pendurada(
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

    provedor = ProvedorPendurado(so_o_primeiro=True)
    relogio = Relogio()
    alertas: list[Any] = []
    despachante = despachante_com_banco(provedor, relogio, chaves, alertas)
    try:
        operacao = registrar(banco, chaves[A], A, destinatario=uuid4())
        ciclo(despachante, banco, A)  # o envio estoura: desconhecida, a chamada segue no pool
        assert provedor.entrou.wait(5)
        assert situacao(banco, A, operacao.operacao_id).estado == EstadoDaOperacao.DESCONHECIDA
        # Passados o prazo em voo e a carência: a leitura diria `NAO_EFETIVADO` (nada saiu ainda).
        relogio.avancar(EM_VOO + ESPERA * 2)
        for _ in range(3):
            ciclo(despachante, banco, A)
            relogio.avancar(ESPERA)
        assert provedor.leituras >= 1
        assert provedor.envios == 1  # nenhum segundo envio
        atual = situacao(banco, A, operacao.operacao_id)
        assert atual.estado == EstadoDaOperacao.DESCONHECIDA
        assert motivos(alertas, operacao.operacao_id) == ["resultado_desconhecido"]
    finally:
        provedor.soltar()
    # A chamada pendurada termina e o efeito sai uma vez; a leitura seguinte enxerga e fecha.
    assert esperar(lambda: _terminou(despachante))
    ciclo(despachante, banco, A)
    final = situacao(banco, A, operacao.operacao_id)
    assert final.estado == EstadoDaOperacao.ACEITA
    assert provedor.envios == 1
    assert provedor.total_de_saidas() == 1


@pytest.mark.banco
def test_ciclo_chamada_que_termina_sem_enviar_volta_ao_fluxo_normal(
    banco: Any, chaves: dict[str, Any]
) -> None:
    from core.efeitos.tests.apoio import (
        EM_VOO,
        ESPERA,
        Relogio,
        ciclo,
        registrar,
        situacao,
    )

    provedor = ProvedorPendurado(so_o_primeiro=True, enviar_ao_liberar=False)
    relogio = Relogio()
    despachante = despachante_com_banco(provedor, relogio, chaves, [])
    try:
        operacao = registrar(banco, chaves[A], A, destinatario=uuid4())
        ciclo(despachante, banco, A)
        assert provedor.entrou.wait(5)
        relogio.avancar(EM_VOO + ESPERA * 2)
        ciclo(despachante, banco, A)  # leitura bloqueada pela chamada viva
        assert provedor.envios == 1
        assert situacao(banco, A, operacao.operacao_id).estado == EstadoDaOperacao.DESCONHECIDA
    finally:
        provedor.soltar()  # o provedor desiste sem ter enviado
    assert esperar(lambda: _terminou(despachante))
    # Agora `NAO_EFETIVADO` é verdade: volta a pendente, reenvia com a mesma chave e fecha.
    for _ in range(4):
        relogio.avancar(ESPERA)
        ciclo(despachante, banco, A)
    final = situacao(banco, A, operacao.operacao_id)
    assert final.estado == EstadoDaOperacao.ACEITA
    assert provedor.envios == 2
    assert provedor.total_de_saidas() == 1


@pytest.mark.banco
def test_ciclo_chamada_pendurada_alem_do_prazo_escala_sem_reenvio(
    banco: Any, chaves: dict[str, Any]
) -> None:
    from core.efeitos.tests.apoio import (
        EM_VOO,
        ESPERA,
        PRAZO,
        Relogio,
        ciclo,
        motivos,
        registrar,
        situacao,
    )

    provedor = ProvedorPendurado(so_o_primeiro=True)
    relogio = Relogio()
    alertas: list[Any] = []
    despachante = despachante_com_banco(provedor, relogio, chaves, alertas)
    try:
        operacao = registrar(banco, chaves[A], A, destinatario=uuid4())
        ciclo(despachante, banco, A)
        assert provedor.entrou.wait(5)
        relogio.avancar(EM_VOO + ESPERA * 2)
        ciclo(despachante, banco, A)
        # A chamada continua pendurada além do prazo de reconciliação: não fica presa para
        # sempre; escala para uma pessoa, com alerta, e nunca reenvia.
        relogio.avancar(PRAZO)
        ciclo(despachante, banco, A)
        atual = situacao(banco, A, operacao.operacao_id)
        assert atual.estado == EstadoDaOperacao.ESCALADA
        assert motivos(alertas, operacao.operacao_id) == [
            "resultado_desconhecido",
            "prazo_de_reconciliacao",
        ]
        assert provedor.envios == 1
    finally:
        provedor.soltar()
    assert esperar(lambda: _terminou(despachante))
