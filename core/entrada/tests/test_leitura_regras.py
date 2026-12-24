"""Regras da entrada por leitura que não dependem do banco (C0.20; ADR-110).

O leitor é o `LeitorFalso` do contrato. Falha de leitura nunca levanta nem vira conversa vazia:
sai como listagem incompleta ou como desfecho da conversa.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest

from contracts.canal import CODIGO_CONVERSA_INEXISTENTE, CanalRef
from contracts.leitura import ConversaLida, FalhaDeLeitura
from core.entrada.api import LeituraDoCanal, LimitesDaLeitura, PlanoDeLeitura, Varredura
from core.entrada.dominio.leitura import (
    Alvo,
    Desfecho,
    LeituraDaConversa,
    LeituraFeita,
    alcancou,
    corpo_canonico,
    do_cliente,
    espera_que_conta,
    namespace_da_leitura,
    nao_vista_desde,
)
from core.entrada.tests.apoio_ingress import CANAL_A, CANAL_B, INICIO, Relogio
from core.entrada.tests.apoio_leitura import (
    BOT,
    CONVERSA,
    HUMANO,
    MINUTO,
    ControleAnotado,
    Provedor,
    mensagem,
)

FALHA = FalhaDeLeitura("fora_do_ar", definitiva=False)


def _leitura(cronometro: Any = None, **ajustes: Any) -> LeituraDoCanal:
    def sem_chave(_conta: str) -> Any:
        raise AssertionError("ler e listar não usam chave nem banco")

    return LeituraDoCanal(
        chaves=sem_chave,
        controle=ControleAnotado(),
        relogio=Relogio(),
        limites=LimitesDaLeitura(**ajustes),
        **({} if cronometro is None else {"cronometro": cronometro}),
    )


def _varredura(desde: datetime = INICIO - 5 * MINUTO) -> Varredura:
    return Varredura(canal=CANAL_A, partida=INICIO, desde=desde, rodada=0)


def _plano(provedor: Provedor, *alvos: tuple[str, str | None]) -> PlanoDeLeitura:
    return PlanoDeLeitura(
        canal=provedor.canal,
        partida=INICIO,
        planejado_em=INICIO,
        alvos=tuple(Alvo(conversa=provedor.ref(c), ate=ate) for c, ate in alvos),
    )


def _desfechos(feita: LeituraFeita) -> list[tuple[str, str, int]]:
    return [(c.conversa.id, c.desfecho.value, len(c.mensagens)) for c in feita.conversas]


# -- o que a mensagem lida vira ---------------------------------------------------------------


def test_so_mensagem_de_cliente_depois_da_partida_conta_da_mais_antiga_para_a_mais_nova() -> None:
    lidas = [
        mensagem("m-4", INICIO + 3 * MINUTO),
        mensagem("m-3", INICIO + 2 * MINUTO, BOT),
        mensagem("m-2", INICIO + MINUTO),
        mensagem("m-2", INICIO + MINUTO),  # repetida entre páginas
        mensagem("m-1", INICIO - MINUTO),  # histórico
    ]
    saida = do_cliente(lidas, INICIO)
    # A do bot não conta como resposta: ele pode não ter visto a anterior.
    assert [(m.lida.id, m.respondida) for m in saida] == [("m-2", False), ("m-4", False)]


def test_humano_responde_ao_que_foi_registrado_e_escrito_antes_dele() -> None:
    lidas = [
        mensagem("m-3", INICIO + 3 * MINUTO),
        mensagem("m-2", INICIO + 2 * MINUTO, HUMANO),
        mensagem("m-1", INICIO + MINUTO),
    ]
    saida = do_cliente(lidas, INICIO)
    assert [(m.lida.id, m.respondida) for m in saida] == [("m-1", True), ("m-3", False)]


def test_resposta_atrasada_do_celular_nao_responde_ao_que_o_humano_nao_viu() -> None:
    lidas = [
        mensagem("m-3", INICIO + 2 * MINUTO),
        mensagem("m-2", INICIO, HUMANO),  # escrita antes da m-1, registrada depois
        mensagem("m-1", INICIO + MINUTO),
    ]
    saida = do_cliente(lidas, INICIO)
    assert [(m.lida.id, m.respondida) for m in saida] == [("m-1", False), ("m-3", False)]


def _nao_vista(*mensagens: Any) -> datetime | None:
    leitura = LeituraDaConversa(Provedor(Relogio()).ref(), Desfecho.LIDA, mensagens)
    return nao_vista_desde(leitura, do_cliente(mensagens, INICIO))


def test_pergunta_que_o_celular_atrasado_nao_viu_fica_nao_vista() -> None:
    pergunta = mensagem("m-1", INICIO + MINUTO)
    assert _nao_vista(mensagem("m-2", INICIO, HUMANO), pergunta) == pergunta.escrita_em


def test_pergunta_que_o_bot_ja_respondeu_nao_fica_nao_vista() -> None:
    assert (
        _nao_vista(
            mensagem("m-3", INICIO, HUMANO),  # escrita antes da pergunta, registrada por último
            mensagem("m-2", INICIO + 2 * MINUTO, BOT),
            mensagem("m-1", INICIO + MINUTO),
        )
        is None
    )


def test_pergunta_depois_da_resposta_do_bot_continua_nao_vista() -> None:
    nova = mensagem("m-3", INICIO + 3 * MINUTO)
    assert (
        _nao_vista(
            mensagem("m-4", INICIO, HUMANO),
            nova,
            mensagem("m-2", INICIO + 2 * MINUTO, BOT),
            mensagem("m-1", INICIO + MINUTO),
        )
        == nova.escrita_em
    )


def test_leitura_volta_ate_a_ultima_tratada_e_nao_ate_uma_hora() -> None:
    alvo = Alvo(conversa=Provedor(Relogio()).ref(), ate="m-1")
    atrasada = mensagem("m-2", INICIO - timedelta(hours=2))
    assert not alcancou([atrasada], alvo, INICIO)
    assert alcancou([atrasada, mensagem("m-1", INICIO)], alvo, INICIO)


def test_conversa_nunca_lida_volta_ate_o_ponto_de_partida() -> None:
    alvo = Alvo(conversa=Provedor(Relogio()).ref())
    assert not alcancou([mensagem("m-2", INICIO)], alvo, INICIO)
    assert not alcancou([mensagem("m-1", INICIO - MINUTO, HUMANO)], alvo, INICIO)
    assert alcancou([mensagem("m-1", INICIO - MINUTO)], alvo, INICIO)


def test_corpo_canonico_ignora_o_que_o_provedor_muda_sozinho() -> None:
    original = mensagem("m-1", INICIO)
    mudada = mensagem(
        "m-1",
        INICIO + timedelta(microseconds=7),
        texto="outro texto",
        contato="contato-0002",
        remetente="remetente-0002",
        midias=("midia-0001",),
    )
    assert corpo_canonico(CONVERSA, original) == corpo_canonico(CONVERSA, mudada)
    outra_hora = mensagem("m-1", INICIO + MINUTO)
    assert corpo_canonico(CONVERSA, original) != corpo_canonico(CONVERSA, outra_hora)
    assert corpo_canonico(CONVERSA, original) != corpo_canonico("conversa-0002", original)


def test_namespace_e_um_por_canal_e_cabe_na_coluna() -> None:
    longos = ["a" * 127 + "b", "a" * 127 + "c"]
    nomes = {namespace_da_leitura(c) for c in ("canal-0001", "canal-0002", *longos)}
    assert len(nomes) == 4
    assert all(len(n) <= 128 for n in nomes)


def test_espera_parada_desde_antes_da_partida_e_historico() -> None:
    ref = Provedor(Relogio()).ref()

    def espera(alterada: datetime, desde: datetime | None) -> datetime | None:
        return espera_que_conta(
            ConversaLida(conversa=ref, alterada_em=alterada, esperando_desde=desde), INICIO
        )

    antiga = INICIO - timedelta(days=1)
    assert espera(antiga, antiga) is None
    assert espera(INICIO + MINUTO, None) is None
    assert espera(INICIO + MINUTO, antiga) == antiga  # voltou a escrever
    assert espera(INICIO + MINUTO, INICIO + MINUTO) == INICIO + MINUTO


@pytest.mark.parametrize(
    "ajuste", [{"folga": timedelta(0)}, {"conversas_por_rodada": 0}, {"falhas_da_conversa": True}]
)
def test_limite_invalido_e_recusado(ajuste: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match=next(iter(ajuste))):
        LimitesDaLeitura(**ajuste)


# -- listar -----------------------------------------------------------------------------------


def test_listagem_junta_as_paginas_e_a_marca_sai_da_primeira() -> None:
    provedor = Provedor(Relogio())
    for n in range(5):
        provedor.definir(f"conversa-{n}", INICIO + n * MINUTO, INICIO)
    listagem = _leitura().listar(provedor.leitor, _varredura())
    assert listagem.completa
    esperadas = [f"conversa-{n}" for n in (4, 3, 2, 1, 0)]
    assert [c.conversa.id for c in listagem.alteradas] == esperadas
    assert len(listagem.em_espera) == 5
    assert listagem.topo == INICIO + 4 * MINUTO


@pytest.mark.parametrize(("depois_de", "lidas"), [(0, 0), (1, 2)])
def test_falha_na_listagem_nao_vira_fim_de_lista(depois_de: int, lidas: int) -> None:
    provedor = Provedor(Relogio())
    for n in range(4):
        provedor.definir(f"conversa-{n}", INICIO + n * MINUTO, None)
    provedor.leitor.programar_falha(FALHA, depois_de=depois_de)
    listagem = _leitura().listar(provedor.leitor, _varredura())
    assert not listagem.alteradas_completas
    assert listagem.espera_completa
    assert len(listagem.alteradas) == lidas


def test_listagem_que_nao_acaba_para_no_limite_e_conta_como_falha() -> None:
    provedor = Provedor(Relogio())
    for n in range(6):
        provedor.definir(f"conversa-{n}", INICIO + n * MINUTO, None)
    listagem = _leitura(paginas_por_listagem=2).listar(provedor.leitor, _varredura())
    assert not listagem.alteradas_completas
    assert len(listagem.alteradas) == 4


@pytest.mark.parametrize("canal", [CANAL_B, CanalRef(tenant_id=CANAL_A.tenant_id, id="outro")])
def test_conversa_de_outro_canal_invalida_a_listagem(canal: CanalRef) -> None:
    alheio = Provedor(Relogio(), canal=canal)
    alheio.definir("conversa-alheia", INICIO, INICIO)
    listagem = _leitura().listar(alheio.leitor, _varredura())
    assert listagem.alteradas == listagem.em_espera == ()
    assert listagem.topo is None and not listagem.completa


# -- ler --------------------------------------------------------------------------------------


def test_ler_para_na_pagina_da_ultima_tratada_e_a_traz_inteira() -> None:
    relogio = Relogio()
    provedor = Provedor(relogio)
    for n in range(1, 8):
        provedor.escrever(f"m-{n}")
    feita = _leitura().ler(provedor.leitor, _plano(provedor, (CONVERSA, "m-4")))
    # Páginas de duas: 7-6 e 5-4. A 4 está na segunda, que vem inteira.
    assert _desfechos(feita) == [(CONVERSA, "lida", 4)]


def test_conversa_que_falha_nao_impede_as_outras_e_nao_vira_leitura_parcial() -> None:
    provedor = Provedor(Relogio())
    for conversa in ("conversa-a", "conversa-b"):
        for n in range(3):
            provedor.escrever(f"{conversa}-m-{n}", conversa=conversa)
    provedor.leitor.programar_falha(FALHA, depois_de=1)  # a segunda página da primeira conversa
    plano = _plano(provedor, ("conversa-a", None), ("conversa-b", None))
    feita = _leitura().ler(provedor.leitor, plano)
    assert _desfechos(feita) == [("conversa-a", "falhou", 0), ("conversa-b", "lida", 3)]


def test_conversa_inexistente_e_falha_do_conector_tem_desfecho_proprio() -> None:
    provedor = Provedor(Relogio())
    provedor.escrever("m-1")
    provedor.leitor.programar_falha(FalhaDeLeitura(CODIGO_CONVERSA_INEXISTENTE, definitiva=False))
    provedor.leitor._falhas[2] = RuntimeError("defeito do conector")  # type: ignore[assignment]
    plano = _plano(provedor, ("conversa-que-sumiu", None), (CONVERSA, None))
    feita = _leitura().ler(provedor.leitor, plano)
    assert [c.desfecho for c in feita.conversas] == [Desfecho.INEXISTENTE, Desfecho.FALHOU]


def test_mensagem_de_outra_conversa_invalida_a_leitura() -> None:
    provedor = Provedor(Relogio())
    provedor.leitor.mensagens[CONVERSA] = [mensagem("m-1", INICIO, conversa="conversa-0002")]
    feita = _leitura().ler(provedor.leitor, _plano(provedor, (CONVERSA, None)))
    assert _desfechos(feita) == [(CONVERSA, "falhou", 0)]


def test_conversa_longa_demais_sai_truncada() -> None:
    provedor = Provedor(Relogio())
    for n in range(7):
        provedor.escrever(f"m-{n}")
    feita = _leitura(paginas_por_conversa=2).ler(
        provedor.leitor, _plano(provedor, (CONVERSA, "sumiu-do-provedor"))
    )
    assert _desfechos(feita) == [(CONVERSA, "truncada", 4)]


def test_rodada_sem_tempo_devolve_o_que_faltou() -> None:
    provedor = Provedor(Relogio())
    nomes = [f"conversa-{n}" for n in range(3)]
    for conversa in nomes:
        provedor.escrever(f"{conversa}-m", conversa=conversa)
    instantes = iter([0.0, 10.0, 46.0])
    leitura = _leitura(cronometro=lambda: next(instantes))
    feita = leitura.ler(provedor.leitor, _plano(provedor, *((c, None) for c in nomes)))
    assert [c.conversa.id for c in feita.conversas] == nomes[:2]
    assert [a.conversa.id for a in feita.sobras] == nomes[2:]


# -- nada pessoal em repr ---------------------------------------------------------------------


def test_repr_nao_mostra_id_de_mensagem_nem_conversa() -> None:
    provedor = Provedor(Relogio())
    lida = provedor.escrever("segredo-m-1", conversa="segredo-conversa")
    leitura = _leitura()
    listagem = leitura.listar(provedor.leitor, _varredura())
    plano = _plano(provedor, ("segredo-conversa", "segredo-m-1"))
    feita = leitura.ler(provedor.leitor, plano)
    vistos = [listagem, plano, plano.alvos[0], feita, feita.conversas[0]]
    vistos += do_cliente([lida], INICIO)
    assert "segredo" not in "".join(f"{v!r}{v}" for v in vistos)
