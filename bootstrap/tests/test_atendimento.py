"""Aceites da C0.9 contra Postgres real e o Chatwoot simulado.

Cada teste tem o nome do aceite do cartão que demonstra.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from bootstrap.atendimento.canais import FilaDeAvisos
from bootstrap.atendimento.ciclo import RESPOSTA_FIXA, Limpeza
from bootstrap.atendimento.preparo import preparar_core, recusar_papel_sem_rls
from bootstrap.tests.apoio import CONTA_A, CONTA_B, Cenario, Fabrica
from core.base.api import transacao
from core.conversas.api import AVISO_DE_CARTAO
from core.efeitos import api as efeitos
from core.envio.api import assumir, devolver_ao_bot

pytestmark = pytest.mark.banco

COM_CARTAO = "meu cartão é 4111 1111 1111 1111"  # número de teste publicado


def _conversa_do_core(c: Cenario, conta: str) -> uuid.UUID:
    (linha,) = c.consulta("SELECT id FROM core.conversas_conversa WHERE tenant_id = :t", t=conta)
    return uuid.UUID(str(linha[0]))


def test_mensagem_avisada_recebe_a_resposta_fixa_uma_vez(cenario: Fabrica) -> None:
    c = cenario()
    c.a.cliente_escreve()
    canal = c.a.ligar()
    fila = FilaDeAvisos()
    cabecalhos, corpo = c.a.aviso()
    conversa = canal.chatwoot.avisos.conversa_a_ler(cabecalhos, corpo)
    assert conversa is not None
    fila.pedir(conversa)

    for avisada in fila.tirar(CONTA_A):
        c.atendimento.ler_conversa(avisada)
    c.atendimento.responder_turnos(CONTA_A)
    c.atendimento.despachar(CONTA_A)
    for _ in range(3):
        c.volta(CONTA_A)

    assert [p["content"] for p in c.a.enviadas] == [RESPOSTA_FIXA]
    assert c.operacoes(CONTA_A) == ["aceita"]


def test_aviso_e_varredura_repetidos_nao_duplicam_turno_nem_resposta(cenario: Fabrica) -> None:
    c = cenario()
    c.a.cliente_escreve()
    canal = c.a.ligar()
    cabecalhos, corpo = c.a.aviso()
    conversa = canal.chatwoot.avisos.conversa_a_ler(cabecalhos, corpo)
    assert conversa is not None

    for _ in range(3):
        c.atendimento.ler_conversa(conversa)
        c.volta(CONTA_A)

    assert len(c.a.enviadas) == 1
    turnos = c.consulta("SELECT count(*) FROM core.conversas_turno WHERE tenant_id = :t", t=CONTA_A)
    assert turnos[0][0] == 1


def test_sem_aviso_a_varredura_entrega_uma_vez(cenario: Fabrica) -> None:
    c = cenario()
    c.a.cliente_escreve()

    for _ in range(3):
        c.volta(CONTA_A)

    assert [p["content"] for p in c.a.enviadas] == [RESPOSTA_FIXA]


def test_mensagem_nova_depois_da_resposta_recebe_outra(cenario: Fabrica) -> None:
    c = cenario()
    c.a.cliente_escreve()
    c.volta(CONTA_A)
    c.a.cliente_escreve()
    c.volta(CONTA_A)
    c.volta(CONTA_A)

    assert len(c.a.enviadas) == 2


@pytest.mark.parametrize("marcador_verificado", [True, False])
def test_tempo_esgotado_depois_de_criar_reconcilia_sem_reenviar(
    cenario: Fabrica, marcador_verificado: bool
) -> None:
    c = cenario(marcador_verificado=marcador_verificado)
    c.a.cliente_escreve()
    c.a.tempo_esgotado = "depois"
    c.volta(CONTA_A)
    assert c.operacoes(CONTA_A) == ["desconhecida"]
    c.a.tempo_esgotado = None

    for _ in range(3):
        c.relogio.avancar(timedelta(seconds=90))
        c.volta(CONTA_A)

    assert len(c.a.enviadas) == 1
    assert c.operacoes(CONTA_A) == (["aceita"] if marcador_verificado else ["desconhecida"])

    c.relogio.avancar(timedelta(minutes=15))
    c.volta(CONTA_A)
    c.volta(CONTA_A)

    assert len(c.a.enviadas) == 1
    if not marcador_verificado:
        assert c.operacoes(CONTA_A) == ["escalada"]
        assert ("efeitos", "prazo_de_reconciliacao") in c.motivos()


def test_tempo_esgotado_antes_de_criar_nao_reenvia_sozinho(cenario: Fabrica) -> None:
    c = cenario(marcador_verificado=True)
    c.a.cliente_escreve()
    c.a.tempo_esgotado = "antes"
    c.volta(CONTA_A)
    c.a.tempo_esgotado = None

    for _ in range(10):
        c.relogio.avancar(timedelta(minutes=2))
        c.volta(CONTA_A)

    assert c.a.enviadas == []
    assert c.operacoes(CONTA_A) == ["escalada"]
    assert ("efeitos", "prazo_de_reconciliacao") in c.motivos()


def test_duas_contas_em_instalacoes_separadas_nao_se_veem(cenario: Fabrica) -> None:
    c = cenario()
    c.a.cliente_escreve(conversa=1)
    c.volta()
    assert (len(c.a.enviadas), len(c.b.enviadas)) == (1, 0)

    c.b.cliente_escreve(conversa=1)  # o mesmo id de conversa, na outra instalação
    c.volta()
    c.volta()

    assert (len(c.a.enviadas), len(c.b.enviadas)) == (1, 1)
    for conta in (CONTA_A, CONTA_B):
        assert c.operacoes(conta) == ["aceita"]


def test_com_humano_no_controle_a_resposta_nao_sai(cenario: Fabrica) -> None:
    c = cenario()
    c.a.cliente_escreve()
    c.volta(CONTA_A)
    assert len(c.a.enviadas) == 1
    with transacao(c.engine, CONTA_A) as tx:
        assumir(tx, _conversa_do_core(c, CONTA_A))

    c.a.cliente_escreve()
    c.volta(CONTA_A)
    c.volta(CONTA_A)

    assert len(c.a.enviadas) == 1


def test_humano_respondeu_antes_do_turno(cenario: Fabrica) -> None:
    c = cenario()
    c.a.cliente_escreve()
    c.a.atendente_responde()

    c.volta(CONTA_A)
    c.volta(CONTA_A)

    assert c.a.enviadas == []


def test_humano_respondeu_entre_o_turno_e_o_envio(cenario: Fabrica) -> None:
    c = cenario()
    c.a.cliente_escreve()
    c.atendimento.varrer(CONTA_A)
    c.atendimento.responder_turnos(CONTA_A)
    c.a.atendente_responde()

    c.atendimento.despachar(CONTA_A)
    c.relogio.avancar(timedelta(minutes=2))
    c.volta(CONTA_A)

    assert c.a.enviadas == []
    assert c.operacoes(CONTA_A) == ["falhou"]  # conversa_mudou: as mensagens voltaram à fila
    assert c.motivos() == []


def test_atendente_assume_e_o_bot_se_cala_ate_a_conversa_voltar(cenario: Fabrica) -> None:
    """A devolução aqui é por código, sem encerramento no Chatwoot, como faria outro caminho."""
    c = cenario()
    c.a.cliente_escreve()
    c.volta(CONTA_A)
    assert len(c.a.enviadas) == 1

    c.a.atendente_responde()
    c.volta(CONTA_A)
    c.a.cliente_escreve(texto="E o prazo?")
    c.volta(CONTA_A)
    c.volta(CONTA_A)
    assert len(c.a.enviadas) == 1
    assert c.motivos() == []

    # O cliente espera o atendente além do prazo: a equipe é avisada, e o bot segue calado.
    c.relogio.avancar(timedelta(minutes=6))
    c.volta(CONTA_A)
    c.atendimento.vigiar(CONTA_A)
    c.volta(CONTA_A)
    assert ("entrada", "espera_vencida") in c.motivos()
    assert len(c.a.enviadas) == 1

    # Devolvida, a mensagem antiga do atendente é lida de novo e não toma a conversa outra vez.
    with transacao(c.engine, CONTA_A) as tx:
        devolver_ao_bot(tx, _conversa_do_core(c, CONTA_A))
    c.a.cliente_escreve(texto="Quero outro")
    c.relogio.avancar(timedelta(minutes=1))
    c.volta(CONTA_A)
    c.volta(CONTA_A)
    assert len(c.a.enviadas) == 2


def test_quem_resolveu_renomeado_no_chatwoot_nao_devolve_a_conversa_ao_atendente(
    cenario: Fabrica,
) -> None:
    """Issue #244: sem o nome na conta, o conector deixa de informar o encerramento, e a mensagem
    antiga do atendente volta a ser o último sinal. O bot segue atendendo."""
    c = cenario()
    c.a.cliente_escreve()
    c.volta(CONTA_A)
    c.a.atendente_responde()
    c.volta(CONTA_A)
    c.a.atendente_resolve()
    c.a.cliente_escreve(texto="Quero outro")
    c.volta(CONTA_A)
    c.volta(CONTA_A)
    assert len(c.a.enviadas) == 2

    c.a.chatwoot.pessoas = [{**p, "name": "Outro Nome"} for p in c.a.chatwoot.pessoas]
    for texto in ("E o prazo?", "Alô?"):
        c.a.cliente_escreve(texto=texto)
        c.relogio.avancar(timedelta(minutes=1))
        c.volta(CONTA_A)
        c.volta(CONTA_A)
    assert len(c.a.enviadas) == 4

    c.a.atendente_responde()
    c.volta(CONTA_A)
    c.a.cliente_escreve(texto="Obrigado")
    c.volta(CONTA_A)
    c.volta(CONTA_A)
    assert len(c.a.enviadas) == 4


def test_resposta_atrasada_do_celular_cala_o_bot_mas_a_equipe_e_avisada(cenario: Fabrica) -> None:
    """O Chatwoot registra a mensagem do celular depois da pergunta do cliente e dá a espera por
    encerrada; o atendente não viu a pergunta."""
    c = cenario()
    c.volta(CONTA_A)
    c.a.cliente_escreve(texto="E o prazo?")
    c.a.celular_registra_atrasada(ha=timedelta(seconds=90))
    assert not c.a.chatwoot.conversas[1]["waiting_since"]

    c.volta(CONTA_A)
    assert c.motivos() == []
    for _ in range(4):
        c.relogio.avancar(timedelta(minutes=2))
        c.volta(CONTA_A)

    assert c.a.enviadas == []
    assert c.motivos() == [("entrada", "espera_vencida")]


def test_varredura_parada_alerta_fora_do_whatsapp(cenario: Fabrica) -> None:
    from connectors.chatwoot.tests.simulado import com_status

    c = cenario()
    c.a.chatwoot.falhas = [com_status(401)] * 50  # credencial recusada
    c.relogio.avancar(timedelta(minutes=6))
    c.atendimento.varrer(CONTA_A)

    c.atendimento.vigiar(CONTA_A)
    c.atendimento.entregar_alertas(CONTA_A)

    assert ("entrada", "varredura_parada") in c.motivos()
    assert {a.conta for a in c.alertas} == {CONTA_A}


def test_cliente_sem_resposta_no_prazo_alerta(cenario: Fabrica) -> None:
    c = cenario()
    c.a.cliente_escreve()
    c.atendimento.varrer(CONTA_A)  # leu, mas o worker está parado
    c.relogio.avancar(timedelta(minutes=6))
    c.atendimento.varrer(CONTA_A)

    c.atendimento.vigiar(CONTA_A)
    c.atendimento.vigiar(CONTA_A)
    c.atendimento.entregar_alertas(CONTA_A)

    motivos = c.motivos()
    assert motivos.count(("entrada", "espera_vencida")) == 1
    assert motivos.count(("conversas", "sem_resposta")) == 1


def test_alerta_nao_leva_telefone_nem_texto(cenario: Fabrica) -> None:
    c = cenario()
    c.a.cliente_escreve()
    c.atendimento.varrer(CONTA_A)
    c.relogio.avancar(timedelta(minutes=6))
    c.atendimento.varrer(CONTA_A)
    c.atendimento.vigiar(CONTA_A)
    c.atendimento.entregar_alertas(CONTA_A)

    assert c.alertas
    visto = repr(c.alertas)
    assert "2025550123" not in visto and "Texto de teste" not in visto


def test_o_preparo_tira_da_aplicacao_a_reescrita_da_trilha(
    cenario: Fabrica, engine_admin: Engine, papel_app: str
) -> None:
    c = cenario()
    with engine_admin.connect() as con:
        con.execute(text('SET ROLE "fizzit_owner"'))
        preparar_core(con, papel_app=papel_app)  # repetir o preparo não muda nada
        preparar_core(con, papel_app=papel_app)
    try:
        for tabela in ("core.entrada_evento", "core.entrada_quarentena_descarte"):
            recusa = pytest.raises(ProgrammingError, match="permission denied")
            with recusa, transacao(c.engine, CONTA_A) as tx:
                tx.execute(text(f"UPDATE {tabela} SET recebido_em = now()"))
        c.a.cliente_escreve()
        c.volta(CONTA_A)
        assert len(c.a.enviadas) == 1
        # Apagar, só o que passou do prazo: o gatilho recusa o resto (ADR-129).
        no_prazo = pytest.raises(DBAPIError, match="no prazo de retenção")
        with no_prazo, transacao(c.engine, CONTA_A) as tx:
            tx.execute(text("DELETE FROM core.entrada_evento"))
        with engine_admin.begin() as con:
            con.execute(text("RESET ROLE"))
            con.execute(text("UPDATE core.entrada_evento SET recebido_em = '2025-01-01Z'"))
        assert c.atendimento.reter(CONTA_A) == Limpeza(cheia=False)
        assert c.consulta("SELECT count(*) FROM core.entrada_evento")[0][0] == 0
    finally:
        with engine_admin.connect() as con:
            con.execute(
                text(
                    "GRANT UPDATE, DELETE ON core.entrada_evento, "
                    f'core.entrada_quarentena_descarte TO "{papel_app}"'
                )
            )
            con.execute(text("RESET ROLE"))


def test_limpeza_que_falha_numa_tabela_segue_nas_outras_e_o_atraso_alerta(
    cenario: Fabrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = cenario()
    c.a.cliente_escreve()
    c.volta(CONTA_A)
    with c.admin.begin() as con:
        con.execute(text("UPDATE core.entrada_envelope SET consumido_em = '2025-01-01Z'"))
        con.execute(text("UPDATE core.entrada_evento SET recebido_em = '2025-01-01Z'"))

    def falhar(*_: Any) -> int:
        raise RuntimeError("falha provocada")

    with monkeypatch.context() as quebrada:
        quebrada.setattr("core.entrada.infra.retencao.apagar_envelopes", falhar)
        feita = c.atendimento.reter(CONTA_A)
    assert feita == Limpeza(cheia=False, falhas=(("envelopes", "RuntimeError"),))
    assert c.consulta("SELECT count(*) FROM core.entrada_evento")[0][0] == 0
    for _ in range(2):
        c.atendimento.vigiar(CONTA_A)
        c.atendimento.entregar_alertas(CONTA_A)
    assert c.motivos().count(("atendimento", "retencao_atrasada")) == 1

    assert c.atendimento.reter(CONTA_A) == Limpeza(cheia=False)
    assert c.consulta("SELECT count(*) FROM core.entrada_envelope")[0][0] == 0
    c.relogio.avancar(timedelta(days=2))
    c.atendimento.varrer(CONTA_A)
    c.atendimento.vigiar(CONTA_A)
    c.atendimento.entregar_alertas(CONTA_A)
    assert c.motivos().count(("atendimento", "retencao_atrasada")) == 1


def test_o_texto_da_resposta_vence_como_a_mensagem_e_nada_sai_de_novo(cenario: Fabrica) -> None:
    c = cenario()
    c.a.cliente_escreve()
    c.volta(CONTA_A)
    c.relogio.avancar(timedelta(minutes=11))
    c.volta(CONTA_A)  # a última leitura do status encerra o acompanhamento da entrega
    com_texto = "SELECT count(*) FROM core.efeitos_operacao WHERE carga_cifrada IS NOT NULL"
    assert c.atendimento.reter(CONTA_A) == Limpeza(cheia=False)
    assert c.consulta(com_texto)[0][0] == 1

    with c.admin.begin() as con:
        con.execute(text("UPDATE core.efeitos_operacao SET atualizada_em = '2025-01-01Z'"))
    c.atendimento.vigiar(CONTA_A)
    c.atendimento.entregar_alertas(CONTA_A)
    assert c.motivos().count(("atendimento", "retencao_atrasada")) == 1

    assert c.atendimento.reter(CONTA_A) == Limpeza(cheia=False)
    assert c.consulta(com_texto)[0][0] == 0
    c.volta(CONTA_A)
    assert c.operacoes(CONTA_A) == ["aceita"] and len(c.a.enviadas) == 1
    c.relogio.avancar(timedelta(days=2))
    c.atendimento.vigiar(CONTA_A)
    c.atendimento.entregar_alertas(CONTA_A)
    assert c.motivos().count(("atendimento", "retencao_atrasada")) == 1


def test_envio_sem_tempo_de_prazo_volta_a_fila_e_sai_depois(
    cenario: Fabrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = cenario()
    c.a.cliente_escreve()
    c.atendimento.varrer(CONTA_A)
    c.atendimento.responder_turnos(CONTA_A)
    admitir = c.atendimento._despachante.admitir

    def admitir_e_atrasar(tx: Connection, **opcoes: Any) -> list[Any]:
        tentativas = admitir(tx, **opcoes)
        c.relogio.avancar(timedelta(seconds=45))  # o que veio antes no lote demorou
        return tentativas

    with monkeypatch.context() as atrasado:
        atrasado.setattr(c.atendimento._despachante, "admitir", admitir_e_atrasar)
        c.atendimento.despachar(CONTA_A)

    assert c.a.enviadas == []
    assert c.operacoes(CONTA_A) == ["pendente"]

    c.atendimento.despachar(CONTA_A)
    assert len(c.a.enviadas) == 1
    assert c.operacoes(CONTA_A) == ["aceita"]


def test_papel_que_ignora_a_rls_nao_serve_para_a_aplicacao(
    cenario: Fabrica, engine_admin: Engine
) -> None:
    c = cenario()
    with c.engine.connect() as con:
        recusar_papel_sem_rls(con)
    with engine_admin.connect() as con, pytest.raises(SystemExit, match="RLS"):
        recusar_papel_sem_rls(con)
    with engine_admin.connect() as con:
        dono = con.execute(
            text("SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = 'core'")
        ).scalar_one()
        con.execute(text(f'SET ROLE "{dono}"'))
        try:
            with pytest.raises(SystemExit, match="RLS"):
                recusar_papel_sem_rls(con)
        finally:
            con.execute(text("RESET ROLE"))


def test_turno_com_cartao_recebe_o_aviso_uma_vez_no_lugar_da_resposta(cenario: Fabrica) -> None:
    c = cenario()
    c.a.cliente_escreve(texto=COM_CARTAO)

    for _ in range(3):
        c.volta(CONTA_A)
    assert [p["content"] for p in c.a.enviadas] == [AVISO_DE_CARTAO]

    c.a.cliente_escreve()
    c.volta(CONTA_A)
    assert [p["content"] for p in c.a.enviadas] == [AVISO_DE_CARTAO, RESPOSTA_FIXA]


def test_aviso_de_cartao_refeito_porque_a_conversa_mudou_sai_uma_vez(cenario: Fabrica) -> None:
    c = cenario()
    c.a.cliente_escreve(texto=COM_CARTAO)
    c.atendimento.varrer(CONTA_A)
    c.atendimento.responder_turnos(CONTA_A)
    c.a.cliente_escreve()  # antes de a resposta sair: ela cai e o turno é refeito
    c.volta(CONTA_A)
    assert c.a.enviadas == []

    c.relogio.avancar(timedelta(seconds=10))  # passa a pausa da resposta refeita
    for _ in range(3):
        c.volta(CONTA_A)

    assert [p["content"] for p in c.a.enviadas] == [AVISO_DE_CARTAO]


def test_um_so_despachante_para_todas_as_contas_e_voltas(
    cenario: Fabrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recriar o despachante apaga o registro de envios abandonados e as vagas (#159)."""
    criados: list[object] = []

    class Contado(efeitos.Despachante):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            criados.append(self)

    monkeypatch.setattr(efeitos, "Despachante", Contado)
    c = cenario()
    c.a.cliente_escreve()
    c.b.cliente_escreve()
    for _ in range(3):
        c.volta()

    assert len(criados) == 1
    assert len(c.a.enviadas) == 1
    assert len(c.b.enviadas) == 1
