"""A gravação avisa quem atende a conversa, uma vez por sinal (C0.24; ADR-115).

O caminho inteiro, com turno e envio, está em `core/conversas/tests/test_atendente.py`; aqui ficam a
transação da troca, a leitura velha e a fila.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text

from core.entrada.infra import leitura as estado
from core.entrada.infra import repositorio as eventos
from core.entrada.tests.apoio_ingress import CANAL_A, INICIO, A, Relogio, pendentes
from core.entrada.tests.apoio_leitura import (
    CONVERSA,
    HUMANO,
    MINUTO,
    ControleAnotado,
    Provedor,
    alertas,
    avisar,
    gravar,
    ler_aviso,
    montar_leitura,
    varrer,
)

pytestmark = pytest.mark.banco


class Cena:
    """Um canal já varrido uma vez, com a troca de controle anotada."""

    def __init__(self, engine: Engine, admin: Engine, chaves: dict[str, Any]) -> None:
        self.engine, self.admin, self.chaves = engine, admin, chaves
        self.relogio = Relogio()
        self.provedor = Provedor(self.relogio)
        self.controle = ControleAnotado()
        self.leitura = montar_leitura(chaves, self.relogio, controle=self.controle)
        self.varrer()
        self.passar()

    def passar(self) -> None:
        self.relogio.avancar(MINUTO)

    def varrer(self) -> Any:
        return varrer(self.engine, self.leitura, self.provedor)

    def avisar(self) -> Any:
        return avisar(self.engine, self.leitura, self.provedor)

    def escrever(self, *args: Any, **campos: Any) -> None:
        self.provedor.escrever(*args, **campos)
        self.passar()

    def encerrar(self) -> None:
        self.provedor.leitor.encerrar(CONVERSA)
        self.passar()

    def quem(self) -> list[str]:
        """As trocas de controle, na ordem."""
        return [quem for _, quem in self.controle.trocas]

    def fila(self) -> list[str]:
        return [
            e.id_mensagem.removeprefix("wamid.") for e in pendentes(self.engine, self.chaves, A)
        ]


@pytest.fixture
def cena(banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]) -> Iterator[Cena]:
    yield Cena(banco_ingress, engine_admin, chaves)


def test_cada_sinal_vale_uma_vez(cena: Cena) -> None:
    cena.escrever("m-1")
    cena.avisar()
    assert cena.quem() == []

    cena.escrever("m-2", HUMANO)
    for _ in range(3):
        cena.avisar()
        cena.varrer()
    assert cena.quem() == ["humano"]

    cena.encerrar()
    cena.escrever("m-3")
    for _ in range(3):
        cena.avisar()
        cena.varrer()
    assert cena.quem() == ["humano", "bot"]
    assert cena.fila() == ["m-3"]


def test_troca_que_falha_desfaz_so_a_conversa_e_vale_na_rodada_seguinte(cena: Cena) -> None:
    """Sem a tomada gravada, a mensagem do cliente também não entra: o bot falaria."""
    cena.escrever("m-1", HUMANO)
    cena.escrever("m-2")
    cena.escrever("m-9", conversa="conversa-0009")
    cena.controle.falha = True
    resultado = cena.varrer()
    assert not resultado.completa
    assert cena.quem() == []
    assert cena.fila() == ["m-9"]

    assert cena.varrer().completa
    assert cena.quem() == ["humano"]
    assert sorted(cena.fila()) == ["m-2", "m-9"]


@pytest.mark.parametrize("primeira", [True, False], ids=["primeiro sinal", "sinal trocado"])
def test_leitura_velha_gravada_depois_da_nova_nao_troca_quem_atende(
    cena: Cena, primeira: bool
) -> None:
    if not primeira:
        cena.escrever("m-0", HUMANO)
        cena.encerrar()
        cena.avisar()
    antes = cena.quem()
    cena.escrever("m-1", HUMANO)
    velha = ler_aviso(cena.engine, cena.leitura, cena.provedor)
    cena.encerrar()
    cena.escrever("m-2")
    nova = ler_aviso(cena.engine, cena.leitura, cena.provedor)
    assert gravar(cena.engine, cena.leitura, nova).completa

    # A nova já viu o que a velha traz: a velha nem chega a pedir a troca, e é desfeita.
    assert not gravar(cena.engine, cena.leitura, velha).completa
    assert cena.fila() == ["m-2"]
    assert cena.quem() == [*antes, "bot"]

    cena.avisar()
    assert cena.quem() == [*antes, "bot"]


def test_leitura_velha_com_mensagem_que_a_nova_nao_viu_nao_troca_quem_atende(cena: Cena) -> None:
    """A velha traz uma mensagem do atendente apagada antes da nova: para ela é um registro novo, e
    só a comparação com o último sinal aplicado impede a troca."""
    cena.escrever("m-0", HUMANO)
    cena.avisar()
    cena.escrever("m-1", HUMANO)
    velha = ler_aviso(cena.engine, cena.leitura, cena.provedor)
    cena.provedor.apagar("m-1")
    cena.encerrar()
    cena.escrever("m-2")
    assert gravar(
        cena.engine, cena.leitura, ler_aviso(cena.engine, cena.leitura, cena.provedor)
    ).completa

    assert not gravar(cena.engine, cena.leitura, velha).completa
    assert cena.fila() == ["m-2"]
    # O controle anotado não desfaz: o último pedido é o da velha, desfeito com a transação dela.
    assert cena.quem() == ["humano", "bot", "humano"]


def test_encerramento_tira_da_fila_o_que_veio_antes_dele(cena: Cena) -> None:
    cena.escrever("m-1")
    cena.avisar()
    assert cena.fila() == ["m-1"]
    cena.escrever("m-2")
    cena.encerrar()
    cena.escrever("m-3")
    cena.avisar()
    assert cena.fila() == ["m-3"]


def test_encerramento_ja_aplicado_nao_tira_da_fila_o_que_a_leitura_antiga_nao_viu(
    cena: Cena,
) -> None:
    cena.escrever("m-1")
    cena.encerrar()
    cena.avisar()
    antiga = ler_aviso(cena.engine, cena.leitura, cena.provedor)
    cena.passar()
    cena.escrever("m-2")
    cena.avisar()
    assert gravar(cena.engine, cena.leitura, antiga).completa
    assert cena.fila() == ["m-2"]


def test_encerramento_fecha_ate_o_que_ficou_atras_do_trecho_lido(cena: Cena) -> None:
    """A leitura para na última mensagem já vista; a fila pode ter mensagens de antes dela."""
    for n in range(1, 5):
        cena.escrever(f"m-{n}")
        cena.avisar()
    assert len(cena.fila()) == 4
    cena.encerrar()
    cena.escrever("m-5")
    cena.avisar()
    assert cena.fila() == ["m-5"]


def test_encerramento_que_so_a_leitura_seguinte_ve_conta_quando_ela_chega(cena: Cena) -> None:
    """Resolver no Chatwoot não gera aviso: quem o traz é a mensagem seguinte do cliente."""
    cena.escrever("m-1", HUMANO)
    cena.avisar()
    cena.encerrar()
    assert cena.quem() == ["humano"]
    cena.escrever("m-2")
    cena.avisar()
    assert cena.quem() == ["humano", "bot"]
    assert cena.fila() == ["m-2"]


def test_atendente_de_antes_da_ligacao_do_canal_tambem_assume(cena: Cena) -> None:
    cena.escrever("m-1", HUMANO, ha=timedelta(days=2))
    cena.escrever("m-2")
    cena.varrer()
    assert cena.quem() == ["humano"]


def _assumida_e_encerrada(cena: Cena) -> None:
    """O atendente assume, encerra, e o cliente volta a escrever: a conversa é do bot."""
    cena.escrever("m-1", HUMANO)
    cena.avisar()
    cena.encerrar()
    cena.escrever("m-2")
    cena.avisar()
    assert cena.quem() == ["humano", "bot"]


def _reler(cena: Cena) -> None:
    for _ in range(3):
        cena.avisar()
        cena.varrer()


def test_releitura_sem_o_encerramento_mantem_o_bot(cena: Cena) -> None:
    """Issue #244: a mensagem antiga do atendente volta a ser o último sinal e não vale de novo."""
    _assumida_e_encerrada(cena)
    cena.provedor.sumir_com_encerramentos()
    _reler(cena)
    cena.escrever("m-3")
    cena.avisar()
    assert cena.quem() == ["humano", "bot"]
    assert cena.fila() == ["m-2", "m-3"]


def test_mensagem_antiga_fechada_na_primeira_leitura_nao_assume_depois(cena: Cena) -> None:
    """O atendente e o encerramento chegam na mesma leitura: a mensagem dele nunca foi o último
    sinal, e mesmo assim já foi vista."""
    cena.escrever("m-1", HUMANO)
    cena.encerrar()
    cena.escrever("m-2")
    cena.avisar()
    cena.provedor.sumir_com_encerramentos()
    _reler(cena)
    assert cena.quem() == ["bot"]
    assert cena.fila() == ["m-2"]


@pytest.mark.parametrize(
    "posicao", [0, 1, 2], ids=["no topo", "atrás do cliente", "atrás do atendente antigo"]
)
def test_mensagem_nova_do_atendente_toma_o_controle(cena: Cena, posicao: int) -> None:
    """Chega junto com as antigas, depois de releituras sem o encerramento, no topo ou fora de
    ordem (resposta do celular registrada atrasada)."""
    cena.provedor.leitor.por_pagina = 10
    _assumida_e_encerrada(cena)
    cena.provedor.sumir_com_encerramentos()
    _reler(cena)

    cena.escrever("m-3", HUMANO, ha=timedelta(minutes=10), posicao=posicao)
    cena.avisar()
    assert cena.quem() == ["humano", "bot", "humano"]
    _reler(cena)
    assert cena.quem() == ["humano", "bot", "humano"]


def test_atendente_que_aparece_antes_do_encerramento_continua_fechado(cena: Cena) -> None:
    """Vale a ordem dos registros (ADR-115): o que o provedor registrou antes do encerramento foi
    fechado por ele, ainda que só apareça agora. Se o encerramento some depois, já foi visto."""
    cena.provedor.leitor.por_pagina = 10
    _assumida_e_encerrada(cena)
    cena.escrever("m-atrasada", HUMANO, posicao=2)  # atrás de `m-1`, anterior ao encerramento
    cena.avisar()
    assert cena.quem() == ["humano", "bot"]
    cena.provedor.sumir_com_encerramentos()
    _reler(cena)
    assert cena.quem() == ["humano", "bot"]


def test_encerramento_ja_visto_nao_volta_a_valer_se_a_mensagem_do_atendente_some(
    cena: Cena,
) -> None:
    """O contrário também: o bot não volta por um encerramento antigo (critério 5)."""
    _assumida_e_encerrada(cena)
    cena.escrever("m-3", HUMANO)
    cena.avisar()
    cena.provedor.apagar("m-3")
    _reler(cena)
    assert cena.quem() == ["humano", "bot", "humano"]


@pytest.mark.parametrize("encerrada", [True, False], ids=["depois de encerrar", "ultimo sinal"])
def test_id_reemitido_pelo_provedor_toma_o_controle(cena: Cena, encerrada: bool) -> None:
    """Provedor reinstalado ou voltando a um backup, no mesmo canal: a mensagem nova do atendente
    ganha um id já visto na conversa. A hora de escrita a separa da antiga."""
    cena.escrever("m-1", HUMANO)
    cena.avisar()
    antes = ["humano"]
    if encerrada:
        cena.encerrar()
        cena.escrever("m-2")
        cena.avisar()
        antes.append("bot")
    cena.provedor.sumir_com_encerramentos()
    cena.provedor.apagar("m-1")
    cena.escrever("m-1", HUMANO)
    cena.avisar()
    assert cena.quem() == [*antes, "humano"]
    assert alertas(cena.engine) == ["colisao"]

    # A hora nova fica registrada: reler não assume de novo, nem depois de encerrar.
    _reler(cena)
    assert cena.quem() == [*antes, "humano"]
    cena.encerrar()
    cena.escrever("m-3")
    cena.avisar()
    cena.provedor.sumir_com_encerramentos()
    _reler(cena)
    assert cena.quem() == [*antes, "humano", "bot"]
    assert alertas(cena.engine) == ["colisao"]


def test_o_mesmo_id_em_outra_conversa_e_outro_registro(cena: Cena) -> None:
    cena.escrever("m-1", HUMANO)
    cena.avisar()
    cena.escrever("m-1", HUMANO, conversa="conversa-0009")
    cena.varrer()
    assert cena.controle.trocas == [(CONVERSA, "humano"), ("conversa-0009", "humano")]


def test_cliente_que_espera_o_atendente_alem_do_prazo_alerta(cena: Cena) -> None:
    cena.escrever("m-1", HUMANO)
    cena.escrever("m-2")
    cena.varrer()
    assert alertas(cena.engine) == []
    cena.relogio.avancar(5 * MINUTO)
    cena.varrer()
    cena.varrer()
    assert alertas(cena.engine) == ["espera_vencida"]


def _celular_atrasado(cena: Cena) -> None:
    """O atendente escreve pelo celular, o cliente pergunta, e só então o provedor registra a do
    atendente: para o provedor, ninguém mais espera."""
    cena.passar()
    cena.escrever("m-1")
    cena.escrever("m-2", HUMANO, ha=3 * MINUTO)


def test_pergunta_que_a_resposta_atrasada_do_celular_nao_viu_alerta_uma_vez(cena: Cena) -> None:
    _celular_atrasado(cena)
    cena.varrer()
    assert cena.quem() == ["humano"]
    assert alertas(cena.engine) == []  # o atendente ainda pode responder
    cena.relogio.avancar(5 * MINUTO)
    for _ in range(3):
        cena.varrer()
        cena.passar()
    assert alertas(cena.engine) == ["espera_vencida"]


def test_pergunta_respondida_nao_gera_alerta(cena: Cena) -> None:
    cena.escrever("m-1")
    cena.escrever("m-2", HUMANO)
    cena.varrer()
    cena.relogio.avancar(10 * MINUTO)
    cena.varrer()
    assert alertas(cena.engine) == []


def test_atendente_que_responde_a_pergunta_a_tempo_nao_gera_alerta(cena: Cena) -> None:
    _celular_atrasado(cena)
    cena.varrer()
    cena.escrever("m-3", HUMANO)
    cena.avisar()
    cena.relogio.avancar(10 * MINUTO)
    cena.varrer()
    assert alertas(cena.engine) == []


def test_segunda_resposta_atrasada_nao_apaga_a_espera(cena: Cena) -> None:
    _celular_atrasado(cena)
    cena.varrer()
    cena.escrever("m-3", HUMANO, ha=6 * MINUTO)  # também é de antes da pergunta
    cena.avisar()
    cena.relogio.avancar(5 * MINUTO)
    cena.varrer()
    assert alertas(cena.engine) == ["espera_vencida"]


def test_encerrar_a_conversa_encerra_a_espera_da_pergunta_nao_vista(cena: Cena) -> None:
    _celular_atrasado(cena)
    cena.varrer()
    cena.encerrar()
    cena.avisar()
    cena.relogio.avancar(10 * MINUTO)
    cena.varrer()
    assert cena.quem() == ["humano", "bot"]
    assert alertas(cena.engine) == []


def test_pergunta_nao_vista_do_historico_nao_alerta(cena: Cena) -> None:
    cena.escrever("m-1", ha=timedelta(days=1))
    cena.escrever("m-2", HUMANO, ha=timedelta(days=2))
    cena.varrer()
    cena.relogio.avancar(10 * MINUTO)
    cena.varrer()
    assert alertas(cena.engine) == []


def test_leitura_truncada_sem_ver_quem_atende_cala_o_bot_com_alerta(cena: Cena) -> None:
    cena.escrever("m-0")
    cena.avisar()
    cena.leitura = montar_leitura(
        cena.chaves, cena.relogio, controle=cena.controle, paginas_por_conversa=1
    )
    cena.escrever("h-1", HUMANO)
    for n in range(cena.provedor.leitor.por_pagina):
        cena.escrever(f"n-{n}")
    cena.avisar()
    assert cena.quem() == ["humano"]
    assert alertas(cena.engine) == ["leitura_falhou"]
    # Lida de novo, já sem o corte: a mesma dúvida não vale outra vez.
    cena.avisar()
    assert cena.quem() == ["humano"]
    cena.encerrar()
    cena.escrever("m-9")
    cena.avisar()
    assert cena.quem() == ["humano", "bot"]


def test_duas_gravacoes_da_mesma_conversa_nao_se_travam(
    cena: Cena, novo_engine: Callable[[], Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A velha, sem sinal novo, e a nova, com o atendente: as duas pegam as mesmas linhas, na mesma
    ordem. Antes, cada uma segurava a que a outra pedia, e o banco desfazia uma delas."""
    cena.escrever("m-0")
    cena.avisar()
    cena.escrever("m-1")
    velha = ler_aviso(cena.engine, cena.leitura, cena.provedor)
    cena.escrever("m-2", HUMANO)
    nova = ler_aviso(cena.engine, cena.leitura, cena.provedor)
    encontro = threading.Barrier(2)
    registrar, anotar = eventos.registrar_evento, estado.anotar_sinal

    def esperar_a_outra() -> None:
        with contextlib.suppress(threading.BrokenBarrierError):
            encontro.wait(1)  # com a ordem certa a outra nem chega aqui

    def registrar_devagar(*args: Any, **campos: Any) -> Any:
        saida = registrar(*args, **campos)
        esperar_a_outra()
        return saida

    def anotar_devagar(*args: Any, **campos: Any) -> Any:
        saida = anotar(*args, **campos)
        esperar_a_outra()
        return saida

    monkeypatch.setattr(eventos, "registrar_evento", registrar_devagar)
    monkeypatch.setattr(estado, "anotar_sinal", anotar_devagar)
    with ThreadPoolExecutor(2) as pool:
        feitas = [
            pool.submit(gravar, engine, cena.leitura, feita)
            for engine, feita in ((cena.engine, velha), (novo_engine(), nova))
        ]
        assert [f.result(timeout=30).completa for f in feitas] == [True, True]
    assert cena.quem() == ["humano"]


def test_mensagem_no_instante_do_encerramento_alerta_se_ninguem_responder(cena: Cena) -> None:
    """Limite aceito: o provedor pode registrar o encerramento logo depois da mensagem seguinte.
    Ela conta como anterior, o bot não a responde, e a espera do cliente alerta."""
    cena.escrever("m-1", HUMANO)
    cena.escrever("m-2")
    cena.encerrar()
    cena.varrer()
    assert cena.quem() == ["bot"]
    assert cena.fila() == [] and alertas(cena.engine) == []
    cena.relogio.avancar(5 * MINUTO)
    cena.varrer()
    assert alertas(cena.engine) == ["espera_vencida"]


def test_a_marca_do_sinal_so_existe_cifrada(cena: Cena) -> None:
    cena.escrever("mensagem-do-atendente", HUMANO)
    cena.avisar()
    with cena.admin.connect() as con:
        linha = con.execute(
            text(
                "SELECT entrada_leitura::text, sinal_do_atendente_cifrado "
                "FROM core.entrada_leitura WHERE tenant_id = :t"
            ),
            {"t": CANAL_A.tenant_id},
        ).one()
    assert linha[1] is not None
    assert b"mensagem-do-atendente" not in bytes(linha[1])
    assert "mensagem-do-atendente" not in linha[0]
    assert cena.relogio() > INICIO


def test_os_registros_do_atendente_so_existem_cifrados(cena: Cena) -> None:
    cena.escrever("mensagem-do-atendente", HUMANO)
    cena.encerrar()
    cena.avisar()
    with cena.admin.connect() as con:
        linhas = con.execute(
            text(
                "SELECT entrada_evento::text FROM core.entrada_evento "
                "WHERE tenant_id = :t AND namespace = :n"
            ),
            {"t": CANAL_A.tenant_id, "n": f"atendente:{CANAL_A.id}"},
        ).scalars()
        registros = list(linhas)
    assert len(registros) == 2  # a mensagem e o encerramento
    for registro in registros:
        assert "mensagem-do-atendente" not in registro
        assert "encerramento-" not in registro
