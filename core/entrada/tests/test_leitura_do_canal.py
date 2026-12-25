"""Aceite da C0.20: a mensagem lida do canal vira envelope, uma vez, e nada se perde calado.

Cada proteção do modelo `tests/test_modelo_entrada_por_leitura.py` (ADR-110) que mora na entrada
tem aqui um teste contra o Postgres real que falha sem ela:

| Proteção do modelo | Teste |
| --- | --- |
| relê a página | `test_mensagem_que_aparece_atras_de_outra_mais_nova_tambem_entra` |
| varre as alteradas | `test_aviso_perdido_a_varredura_acha` |
| marca atômica | `test_queda_no_meio_nao_avanca_a_marca` |
| lista de espera | `test_lista_de_espera_recupera_o_que_saiu_da_janela` |

A quinta, conferir antes de enviar, é da C0.21; aqui fica a última vista que ela usa.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text

from contracts.leitura import FalhaDeLeitura
from core.entrada.api import (
    MODULO_DO_ALERTA,
    ContaDaTransacaoDivergente,
    RefConversa,
    VersoesDoIndice,
    capturas_pendentes,
    conversas_a_reler,
    devolver_a_fila,
    marcar_consumidos,
    ultima_vista,
)
from core.entrada.tests.apoio_ingress import (
    CANAL_A,
    CANAL_B,
    INICIO,
    A,
    B,
    Falha,
    Relogio,
    conferir_catalogo,
    contar,
    linhas,
    pendentes,
)
from core.entrada.tests.apoio_leitura import (
    BOT,
    CONVERSA,
    HUMANO,
    MINUTO,
    Provedor,
    alertas,
    avisar,
    gravar,
    ler_aviso,
    ler_varredura,
    marca,
    mensagem,
    montar_leitura,
    varrer,
    vigiar,
)

pytestmark = pytest.mark.banco

FORA_DO_AR = FalhaDeLeitura("fora_do_ar", definitiva=False)


class Cena:
    """Um canal já varrido uma vez: o ponto de partida está gravado em `INICIO`."""

    def __init__(self, engine: Engine, admin: Engine, chaves: dict[str, Any], **ajustes: Any):
        self.engine, self.admin, self.chaves = engine, admin, chaves
        self.relogio = Relogio()
        self.provedor = Provedor(self.relogio)
        self.leitura = montar_leitura(chaves, self.relogio, **ajustes)
        self.varrer()
        self.relogio.avancar(MINUTO)

    def varrer(self) -> Any:
        return varrer(self.engine, self.leitura, self.provedor)

    def avisar(self, conversa: str = CONVERSA) -> Any:
        return avisar(self.engine, self.leitura, self.provedor, conversa)

    def fila(self) -> list[str]:
        """Ids das mensagens pendentes de turno, na ordem da fila."""
        return [
            e.id_mensagem.removeprefix("wamid.") for e in pendentes(self.engine, self.chaves, A)
        ]

    def alertas(self) -> list[str]:
        return alertas(self.engine)

    def vista(self, conversa: str = CONVERSA) -> str | None:
        from core.base.api import transacao

        with transacao(self.engine, A, somente_leitura=True) as tx:
            ref = RefConversa(canal=CANAL_A, conversa=conversa)
            return ultima_vista(tx, self.chaves[A], ref)


@pytest.fixture
def cena(banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]) -> Cena:
    return Cena(banco_ingress, engine_admin, chaves)


@pytest.fixture
def nova_cena(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> Callable[..., Cena]:
    return lambda **ajustes: Cena(banco_ingress, engine_admin, chaves, **ajustes)


# -- um envelope por mensagem -----------------------------------------------------------------


def test_aviso_perdido_a_varredura_acha(cena: Cena) -> None:
    cena.provedor.escrever("m-1")
    cena.provedor.definir(CONVERSA, cena.relogio(), None)  # só a lista de alteradas a mostra
    resultado = cena.varrer()
    assert (resultado.mensagens, resultado.completa) == (1, True)
    assert cena.fila() == ["m-1"]
    assert cena.alertas() == []


def test_aviso_e_varredura_repetidos_dao_um_envelope_por_mensagem(cena: Cena) -> None:
    cena.provedor.escrever("m-1")
    assert cena.avisar().mensagens == 1
    assert cena.avisar().mensagens == 0
    cena.provedor.escrever("m-2")
    assert cena.varrer().mensagens == 1
    assert cena.varrer().mensagens == 0
    assert cena.avisar().mensagens == 0
    assert cena.fila() == ["m-1", "m-2"]
    assert contar(cena.admin, "entrada_envelope") == 2
    assert cena.alertas() == []


def test_aviso_e_varredura_ao_mesmo_tempo_dao_um_envelope(
    cena: Cena, novo_engine: Callable[[], Engine]
) -> None:
    from core.base.api import transacao

    cena.provedor.escrever("m-1")
    do_aviso = ler_aviso(cena.engine, cena.leitura, cena.provedor)
    da_varredura = ler_varredura(cena.engine, cena.leitura, cena.provedor)
    outro = novo_engine()
    saida: list[Any] = []

    def gravar_a_varredura() -> None:
        try:
            saida.append(gravar(outro, cena.leitura, da_varredura))
        except BaseException as erro:  # noqa: BLE001 - a thread devolve o erro ao teste
            saida.append(erro)

    fio = threading.Thread(target=gravar_a_varredura)
    with transacao(cena.engine, A) as tx:
        assert cena.leitura.gravar(tx, do_aviso).mensagens == 1
        fio.start()
        fio.join(timeout=1)
        assert fio.is_alive(), "a varredura precisa esperar o aviso confirmar"
    fio.join(timeout=20)
    assert not fio.is_alive()
    assert [getattr(s, "mensagens", s) for s in saida] == [0]
    assert contar(cena.admin, "entrada_envelope") == 1


def test_rotacao_do_indice_nao_duplica(cena: Cena) -> None:
    cena.provedor.escrever("m-1")
    cena.varrer()
    cena.leitura = montar_leitura(cena.chaves, cena.relogio, versoes=VersoesDoIndice((2, 1)))
    assert cena.varrer().mensagens == 0
    assert contar(cena.admin, "entrada_envelope") == 1


# -- nada fica para trás ----------------------------------------------------------------------


def test_mensagem_que_aparece_atras_de_outra_mais_nova_tambem_entra(cena: Cena) -> None:
    cena.provedor.escrever("m-2")
    cena.varrer()
    cena.provedor.escrever("m-1", ha=MINUTO, posicao=1)
    assert cena.varrer().mensagens == 1
    assert sorted(cena.fila()) == ["m-1", "m-2"]


def test_leva_de_mensagens_entregues_com_atraso_entra_inteira(cena: Cena) -> None:
    cena.provedor.escrever("m-0")
    cena.varrer()
    cena.relogio.avancar(timedelta(hours=3))
    for n in range(1, 6):  # mais de uma página, todas com hora de duas horas atrás
        cena.provedor.escrever(f"m-{n}", ha=timedelta(hours=2))
    assert cena.varrer().mensagens == 5
    assert cena.fila() == [f"m-{n}" for n in range(6)]


def test_queda_no_meio_nao_avanca_a_marca(cena: Cena) -> None:
    from core.base.api import transacao

    antes = marca(cena.admin)
    cena.provedor.escrever("m-1")
    cena.provedor.definir(CONVERSA, cena.relogio(), None)  # a lista de espera não a mostra
    cena.relogio.avancar(timedelta(hours=1))
    cena.provedor.escrever("m-2", BOT, conversa="conversa-0002")
    feita = ler_varredura(cena.engine, cena.leitura, cena.provedor)
    with pytest.raises(Falha), transacao(cena.engine, A) as tx:
        assert cena.leitura.gravar(tx, feita).mensagens == 1
        raise Falha
    assert marca(cena.admin) == antes
    assert contar(cena.admin, "entrada_envelope") == 0
    # Se a marca tivesse ido até a conversa mais nova, a mensagem estaria fora da folga.
    assert cena.varrer().mensagens == 1
    assert cena.fila() == ["m-1"]
    assert marca(cena.admin) == cena.relogio()


def test_lista_de_espera_recupera_o_que_saiu_da_janela(cena: Cena) -> None:
    cena.provedor.escrever("m-0", BOT, conversa="conversa-0002")
    cena.relogio.avancar(timedelta(hours=1))
    cena.provedor.escrever("m-0b", BOT, conversa="conversa-0002")
    cena.varrer()  # a marca passa da hora da mensagem abaixo
    # A mensagem só fica visível agora, com hora antiga, e o aviso dela se perdeu.
    cena.provedor.escrever("m-1", ha=timedelta(minutes=30), altera=False)
    assert cena.varrer().mensagens == 1
    assert cena.fila() == ["m-1"]
    assert cena.alertas() == ["espera_vencida"]


def test_o_que_nao_cabe_na_rodada_fica_para_a_proxima(nova_cena: Callable[..., Cena]) -> None:
    cena = nova_cena(conversas_por_rodada=1, folga=timedelta(seconds=1))
    for n in range(3):
        cena.provedor.escrever(f"m-{n}", conversa=f"conversa-{n}")
        cena.provedor.definir(f"conversa-{n}", cena.relogio(), None)
        cena.relogio.avancar(MINUTO)
    assert not cena.varrer().completa
    cena.varrer()
    cena.varrer()
    assert sorted(cena.fila()) == ["m-0", "m-1", "m-2"]


def test_rodada_que_termina_depois_de_outra_e_descartada(cena: Cena) -> None:
    lenta = ler_varredura(cena.engine, cena.leitura, cena.provedor)
    cena.provedor.escrever("m-1")
    cena.varrer()
    depois = marca(cena.admin)
    assert gravar(cena.engine, cena.leitura, lenta).superada
    assert marca(cena.admin) == depois


def test_hora_do_provedor_no_futuro_nao_faz_a_varredura_pular(cena: Cena) -> None:
    cena.provedor.definir("conversa-0002", INICIO + timedelta(days=30), None)
    cena.varrer()
    assert marca(cena.admin) <= cena.relogio()


@pytest.mark.parametrize("por_aviso", [False, True])
def test_provedor_com_relogio_adiantado_alerta_uma_vez(cena: Cena, por_aviso: bool) -> None:
    ler = cena.avisar if por_aviso else cena.varrer
    cena.provedor.escrever("m-1", ha=-MINUTO)
    ler()
    cena.provedor.escrever("m-2", ha=-MINUTO)
    ler()
    assert cena.alertas() == ["relogio_adiantado"]


def _entregar_alertas(cena: Cena) -> None:
    from core.base.api import transacao
    from core.efeitos.api import EntregaDeAlertas, confirmar_alertas, reservar_alertas

    with transacao(cena.engine, A) as tx:
        reservados = reservar_alertas(
            tx, modulo=MODULO_DO_ALERTA, agora=cena.relogio(), reserva=MINUTO, limite=100
        )
        confirmar_alertas(
            tx,
            EntregaDeAlertas(entregues=tuple(a.id for a in reservados)),
            modulo=MODULO_DO_ALERTA,
            agora=cena.relogio(),
            espera=MINUTO,
        )


def test_relogio_adiantado_ja_entregue_so_repete_depois_do_silencio(cena: Cena) -> None:
    def ler_adiantada(id_mensagem: str) -> int:
        cena.provedor.escrever(id_mensagem, ha=-MINUTO)
        cena.varrer()
        return cena.alertas().count("relogio_adiantado")

    assert ler_adiantada("m-1") == 1
    _entregar_alertas(cena)
    cena.relogio.avancar(30 * MINUTO)
    assert ler_adiantada("m-2") == 0
    cena.relogio.avancar(31 * MINUTO)
    assert ler_adiantada("m-3") == 1


def test_diferenca_de_segundos_dentro_da_margem_nao_alerta(cena: Cena) -> None:
    cena.provedor.escrever("m-1", ha=timedelta(seconds=-4))
    cena.varrer()
    assert cena.alertas() == []


# -- falha não vira silêncio ------------------------------------------------------------------


def test_falha_de_leitura_nao_avanca_a_marca_e_a_varredura_parada_alerta(cena: Cena) -> None:
    antes = marca(cena.admin)
    for _ in range(4):
        cena.provedor.definir("conversa-0002", cena.relogio(), None)
        cena.provedor.leitor.programar_falha(FORA_DO_AR)
        assert not cena.varrer().completa
        assert not vigiar(cena.engine, cena.leitura)
        cena.relogio.avancar(MINUTO)
    assert marca(cena.admin) == antes
    cena.relogio.avancar(MINUTO)
    assert vigiar(cena.engine, cena.leitura)
    assert not vigiar(cena.engine, cena.leitura), "não repete a cada minuto"
    cena.relogio.avancar(timedelta(hours=1))
    assert vigiar(cena.engine, cena.leitura), "repete enquanto durar"
    # Voltou: a marca anda, e uma parada nova alerta de novo no prazo.
    assert cena.varrer().completa
    assert not vigiar(cena.engine, cena.leitura)
    cena.relogio.avancar(6 * MINUTO)
    assert vigiar(cena.engine, cena.leitura)
    assert cena.alertas() == ["varredura_parada"] * 3


def test_canal_que_nunca_foi_varrido_tambem_alerta(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    relogio = Relogio()
    leitura = montar_leitura(chaves, relogio)
    assert not vigiar(banco_ingress, leitura)
    relogio.avancar(6 * MINUTO)
    assert vigiar(banco_ingress, leitura)
    assert alertas(banco_ingress) == ["varredura_parada"]


def test_conversa_que_sempre_falha_alerta_uma_vez_e_nao_segura_as_outras(cena: Cena) -> None:
    cena.provedor.escrever("m-ruim", conversa="conversa-ruim")
    cena.provedor.definir("conversa-ruim", cena.relogio(), None)
    guardadas = cena.provedor.leitor.mensagens["conversa-ruim"]
    cena.provedor.leitor.mensagens["conversa-ruim"] = [
        mensagem("m-ruim", cena.relogio(), conversa="outra-conversa")
    ]
    for n in range(5):
        cena.provedor.escrever(f"m-{n}")
        assert not cena.varrer().completa
        cena.relogio.avancar(3 * MINUTO)  # logo sai da janela das alteradas
    assert cena.fila() == [f"m-{n}" for n in range(5)]
    assert cena.alertas().count("leitura_falhou") == 1
    cena.provedor.leitor.mensagens["conversa-ruim"] = guardadas
    assert cena.varrer().mensagens == 1
    assert "m-ruim" in cena.fila()


def conversa_devida(cena: Cena, conversa: str) -> None:
    """Nasce pelo admin: com id recusado, o contrato já não deixa a leitura criá-la."""
    with cena.admin.begin() as con:
        con.execute(
            text(
                "INSERT INTO core.entrada_leitura "
                "(tenant_id, id, canal_id, conversa, devida_em, reler_desde) "
                "VALUES (:t, gen_random_uuid(), :c, :v, :a, :a)"
            ),
            {"t": A, "c": CANAL_A.id, "v": conversa, "a": cena.relogio()},
        )


def test_conversa_gravada_com_id_recusado_alerta_e_nao_para_o_canal(cena: Cena) -> None:
    """Issue 228: a regra do id (ADR-117) pode ser mais nova que a linha."""
    from core.base.api import transacao

    recusado = "contato@example.com"
    conversa_devida(cena, recusado)

    def a_reler() -> list[str]:
        with transacao(cena.engine, A, somente_leitura=True) as tx:
            return [c.id for c in conversas_a_reler(tx, limite=10)]

    assert a_reler() == []
    for n in range(5):
        cena.provedor.escrever(f"m-{n}")
        assert cena.varrer().mensagens == 1
        cena.relogio.avancar(MINUTO)
    assert cena.fila() == [f"m-{n}" for n in range(5)]
    assert cena.alertas() == ["leitura_falhou"], "um alerta só, sem a varredura parar"
    assert not any(recusado in linha for linha in linhas(cena.admin, "efeitos_"))
    with cena.admin.connect() as con:
        falhas = con.execute(
            text("SELECT falhas FROM core.entrada_leitura WHERE conversa = :v"), {"v": recusado}
        ).scalar_one()
    assert falhas == 5, "segue devida, para ser lida se a regra voltar a aceitá-la"


def test_conversas_de_id_recusado_nao_tomam_a_vaga_das_outras(
    nova_cena: Callable[..., Cena],
) -> None:
    cena = nova_cena(conversas_por_rodada=1, repescagem_por_rodada=1)
    for n in range(3):
        conversa_devida(cena, f"contato-{n}@example.com")
    cena.relogio.avancar(MINUTO)
    conversa_devida(cena, "conversa-devida")  # a que espera há menos tempo: fica atrás delas
    cena.provedor.escrever("m-1", conversa="conversa-devida")
    cena.provedor.leitor.conversas.clear()  # só a linha devida a traz, não a listagem
    assert cena.varrer().mensagens == 1
    assert cena.fila() == ["m-1"]


def test_id_recusado_no_rodizio_nao_abre_vaga_a_mais(nova_cena: Callable[..., Cena]) -> None:
    cena = nova_cena(repescagem_por_rodada=1)
    for n, conversa in enumerate(("contato@example.com", "conversa-1", "conversa-2")):
        conversa_devida(cena, conversa)
        if n:
            cena.provedor.escrever(f"m-{n}", conversa=conversa)
        cena.relogio.avancar(MINUTO)
    cena.provedor.leitor.conversas.clear()  # só o rodízio as traz, não a listagem
    with cena.admin.connect() as con:
        con.execute(text("UPDATE core.entrada_leitura SET falhas = 3, tentada_em = devida_em"))
    assert cena.varrer().mensagens == 1, "uma vaga, uma conversa"
    assert cena.varrer().mensagens == 1


def test_falha_passageira_nao_poe_a_conversa_no_rodizio(nova_cena: Callable[..., Cena]) -> None:
    cena = nova_cena(repescagem_por_rodada=1)
    for n in range(4):
        cena.provedor.escrever(f"m-{n}", conversa=f"conversa-{n}")
    guardadas = dict(cena.provedor.leitor.mensagens)
    for conversa in guardadas:
        cena.provedor.leitor.mensagens[conversa] = [
            mensagem("m-ruim", cena.relogio(), conversa="outra-conversa")
        ]
    assert cena.varrer().mensagens == 0
    cena.provedor.leitor.mensagens.update(guardadas)
    assert cena.varrer().mensagens == 4


def test_gravacao_que_falha_numa_conversa_nao_desfaz_as_outras(
    cena: Cena, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.entrada.servicos.envelopes import gravar_envelope as original

    def gravar_envelope(tx: Any, chave: Any, **campos: Any) -> None:
        if campos["id_evento"] == "m-ruim":
            tx.execute(text("SELECT 1 / 0"))
        original(tx, chave, **campos)

    monkeypatch.setattr("core.entrada.servicos.leitura.gravar_envelope", gravar_envelope)
    cena.provedor.escrever("m-ruim", conversa="conversa-ruim")
    cena.provedor.escrever("m-boa")
    assert not cena.varrer().completa
    assert cena.fila() == ["m-boa"]
    monkeypatch.undo()
    cena.varrer()
    assert sorted(cena.fila()) == ["m-boa", "m-ruim"]


def test_cliente_em_espera_alerta_mesmo_sem_envelope(cena: Cena) -> None:
    cena.provedor.escrever("m-1")
    cena.provedor.leitor.mensagens.pop(CONVERSA)  # o provedor lista, mas não deixa ler
    for _ in range(4):
        cena.varrer()
        cena.relogio.avancar(MINUTO)
    assert cena.alertas() == []
    for _ in range(4):
        cena.relogio.avancar(MINUTO)
        cena.varrer()
    assert contar(cena.admin, "entrada_envelope") == 0
    assert cena.alertas() == ["espera_vencida"]
    # Alguém respondeu e o cliente voltou a esperar: é outra espera.
    cena.provedor.definir(CONVERSA, cena.relogio(), cena.relogio())
    cena.relogio.avancar(6 * MINUTO)
    cena.varrer()
    assert cena.alertas() == ["espera_vencida"] * 2


def test_conversa_longa_demais_entra_com_alerta_e_volta_ao_normal(
    nova_cena: Callable[..., Cena],
) -> None:
    cena = nova_cena(paginas_por_conversa=2)
    for n in range(6):
        cena.provedor.escrever(f"m-{n}")
    assert cena.varrer().mensagens == 4
    assert cena.alertas() == ["leitura_falhou"]
    cena.provedor.escrever("m-6")
    assert cena.varrer().mensagens == 1
    assert cena.alertas() == ["leitura_falhou"]


# -- o que não se responde --------------------------------------------------------------------


def test_primeira_varredura_nao_responde_ao_historico(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    relogio = Relogio()
    provedor = Provedor(relogio)
    leitura = montar_leitura(chaves, relogio)
    for n in range(5):
        provedor.escrever(f"antiga-{n}", ha=(10 - n) * MINUTO)
    assert varrer(banco_ingress, leitura, provedor).mensagens == 0
    assert contar(engine_admin, "entrada_envelope") == 0
    relogio.avancar(MINUTO)
    provedor.escrever("nova")
    assert varrer(banco_ingress, leitura, provedor).mensagens == 1
    [envelope] = pendentes(banco_ingress, chaves, A)
    assert envelope.id_mensagem == "wamid.nova"


def test_espera_do_historico_nao_alerta(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    relogio = Relogio()
    provedor = Provedor(relogio)
    provedor.escrever("antiga", ha=timedelta(days=2), altera=False)
    leitura = montar_leitura(chaves, relogio)
    for _ in range(3):
        varrer(banco_ingress, leitura, provedor)
        relogio.avancar(6 * MINUTO)
    assert alertas(banco_ingress) == []


def test_mensagem_ja_respondida_por_humano_nao_vai_a_turno(cena: Cena) -> None:
    cena.provedor.escrever("m-1", midias=("midia-0001",))
    cena.provedor.escrever("m-2", HUMANO)
    cena.varrer()
    assert cena.fila() == []
    assert contar(cena.admin, "entrada_envelope") == 1  # fica no histórico
    assert contar(cena.admin, "entrada_captura") == 0
    cena.provedor.escrever("m-3")
    cena.varrer()
    assert cena.fila() == ["m-3"]


def test_humano_que_responde_tira_da_fila_tudo_o_que_veio_antes(cena: Cena) -> None:
    for n in range(1, 6):  # mais de uma página de pendentes
        cena.provedor.escrever(f"m-{n}")
    cena.provedor.escrever("de-outra", conversa="conversa-0002")
    cena.varrer()
    assert len(cena.fila()) == 6
    cena.provedor.escrever("m-6", HUMANO)
    cena.provedor.escrever("m-7")
    cena.avisar()
    assert cena.fila() == ["de-outra", "m-7"]


def test_resposta_atrasada_do_celular_nao_tira_da_fila_o_que_o_humano_nao_viu(cena: Cena) -> None:
    for n in range(1, 5):
        cena.provedor.escrever(f"m-{n}")
        cena.relogio.avancar(timedelta(seconds=1))
    cena.varrer()
    # Escrita entre a m-2 e a m-3, registrada só agora. A página lida traz ela e a m-4.
    cena.provedor.escrever("m-5", HUMANO, ha=timedelta(seconds=2, milliseconds=500))
    cena.varrer()
    assert cena.vista() == "m-5"
    assert cena.fila() == ["m-3", "m-4"]


def test_ilegivel_que_um_humano_respondeu_nao_volta_a_fila(cena: Cena) -> None:
    from core.base.api import transacao

    cena.provedor.escrever("m-1")
    cena.varrer()
    [envelope] = pendentes(cena.engine, cena.chaves, A)
    with cena.admin.begin() as con:
        con.execute(text("UPDATE core.entrada_envelope SET ilegivel_em = now()"))
    cena.provedor.escrever("m-2", HUMANO)
    cena.varrer()
    with transacao(cena.engine, A) as tx:
        devolver_a_fila(tx, [envelope.id])
    assert cena.fila() == []


def test_respondida_que_o_worker_segura_nao_deixa_a_vista_avancar(
    cena: Cena, novo_engine: Callable[[], Engine]
) -> None:
    from core.base.api import transacao

    cena.provedor.escrever("m-1")
    cena.varrer()
    [envelope] = pendentes(cena.engine, cena.chaves, A)
    cena.provedor.escrever("m-2", HUMANO)
    with pytest.raises(Falha), transacao(novo_engine(), A) as do_worker:
        assert marcar_consumidos(do_worker, [envelope.id]) == 1
        assert not cena.varrer().completa
        assert cena.vista() == "m-1"
        raise Falha  # o worker cai: a mensagem volta a pendente
    assert cena.fila() == ["m-1"]
    assert cena.varrer().completa
    assert cena.vista() == "m-2"
    assert cena.fila() == []


def test_leitura_velha_nao_tira_da_fila_o_que_entrou_depois_dela(cena: Cena) -> None:
    cena.provedor.escrever("m-1")
    cena.provedor.escrever("m-2", HUMANO)
    velha = ler_varredura(cena.engine, cena.leitura, cena.provedor)
    cena.provedor.escrever("m-3")
    cena.avisar()
    assert cena.fila() == ["m-3"]
    gravar(cena.engine, cena.leitura, velha)
    assert cena.fila() == ["m-3"]


def test_resposta_do_bot_nao_tira_da_fila_a_mensagem_que_ele_nao_viu(cena: Cena) -> None:
    cena.provedor.escrever("m-1")
    cena.provedor.escrever("m-2", BOT)
    cena.varrer()
    assert cena.fila() == ["m-1"]


def test_envelope_ja_consumido_continua_consumido(cena: Cena) -> None:
    from core.base.api import transacao

    cena.provedor.escrever("m-1")
    cena.varrer()
    [envelope] = pendentes(cena.engine, cena.chaves, A)
    with transacao(cena.engine, A) as tx:
        assert marcar_consumidos(tx, [envelope.id]) == 1
    cena.provedor.escrever("m-2", BOT)
    cena.varrer()
    cena.varrer()
    assert cena.fila() == []


# -- o que se grava ---------------------------------------------------------------------------


def test_envelope_leva_a_hora_do_cliente_e_o_contato(cena: Cena) -> None:
    from core.base.api import transacao

    nova = cena.provedor.escrever(
        "m-1", ha=timedelta(seconds=30), contato="contato-secreto", midias=("midia-0001",)
    )
    cena.provedor.escrever("m-2", conversa="conversa-0002", contato=None)
    cena.relogio.avancar(timedelta(hours=1))
    cena.varrer()
    por_id = {e.id_mensagem: e for e in pendentes(cena.engine, cena.chaves, A)}
    envelope = por_id["wamid.m-1"]
    assert envelope.recebido_em == nova.escrita_em
    assert envelope.atrasado
    assert envelope.contato == "contato-secreto"
    assert envelope.conversa == RefConversa(canal=CANAL_A, conversa=CONVERSA)
    assert por_id["wamid.m-2"].contato is None
    with transacao(cena.engine, A, somente_leitura=True) as tx:
        assert [c.envelope_id for c in capturas_pendentes(tx)] == [envelope.id]


def test_nada_pessoal_fica_em_claro_no_banco(cena: Cena) -> None:
    cena.provedor.escrever(
        "m-secreta", texto="texto secreto", contato="contato-secreto", remetente="remetente-secreto"
    )
    cena.varrer()
    gravado = "\n".join(linhas(cena.admin, "entrada_"))
    for claro in ("m-secreta", "texto secreto", "contato-secreto", "remetente-secreto"):
        assert claro not in gravado
        assert claro.encode().hex() not in gravado


def test_reler_com_campos_do_provedor_mudados_nao_alerta_colisao(cena: Cena) -> None:
    original = cena.provedor.escrever("m-1")
    cena.varrer()
    cena.provedor.leitor.mensagens[CONVERSA] = [
        mensagem(
            "m-1",
            original.escrita_em,
            texto="Cliente Teste: editada",
            contato="contato-0002",
            remetente="remetente-0002",
        )
    ]
    cena.varrer()
    assert cena.alertas() == []
    assert contar(cena.admin, "entrada_envelope") == 1


def test_id_reaproveitado_pelo_provedor_alerta_sem_repetir_a_cada_leitura(cena: Cena) -> None:
    original = cena.provedor.escrever("m-1")
    cena.varrer()
    cena.provedor.leitor.mensagens[CONVERSA] = [
        mensagem("m-1", original.escrita_em + timedelta(seconds=5))
    ]
    cena.varrer()
    cena.varrer()
    assert cena.alertas() == ["colisao"]
    assert contar(cena.admin, "entrada_envelope") == 1


def test_ultima_vista_e_a_mais_nova_de_qualquer_autor(cena: Cena) -> None:
    assert cena.vista() is None
    cena.provedor.escrever("m-1")
    cena.provedor.escrever("m-2", BOT)
    cena.varrer()
    assert cena.vista() == "m-2"
    cena.provedor.escrever("m-3")
    cena.provedor.leitor.programar_falha(FORA_DO_AR)
    assert not cena.avisar().completa
    assert cena.vista() == "m-2", "leitura que falhou não conta como vista"
    cena.avisar()
    assert cena.vista() == "m-3"


# -- contas -----------------------------------------------------------------------------------


def test_duas_contas_nao_veem_a_leitura_uma_da_outra(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao

    relogio = Relogio()
    leitura = montar_leitura(chaves, relogio)
    provedores = {A: Provedor(relogio, CANAL_A), B: Provedor(relogio, CANAL_B)}
    for provedor in provedores.values():
        varrer(banco_ingress, leitura, provedor)
    relogio.avancar(MINUTO)
    # Mesmo id de canal, de conversa e de mensagem nas duas contas.
    for conta, provedor in provedores.items():
        provedor.escrever("m-1", texto=f"Cliente Teste {conta}")
        assert varrer(banco_ingress, leitura, provedor).mensagens == 1
    for conta, alheia, canal_alheio in ((A, B, CANAL_B), (B, A, CANAL_A)):
        [envelope] = pendentes(banco_ingress, chaves, conta)
        assert envelope.texto == f"Cliente Teste {conta}"
        with transacao(banco_ingress, conta) as tx:
            for tabela in ("entrada_varredura", "entrada_leitura"):
                donas = tx.execute(text(f"SELECT DISTINCT tenant_id FROM core.{tabela}"))
                assert [str(r[0]) for r in donas] == [conta]
            ref = RefConversa(canal=canal_alheio, conversa=CONVERSA)
            assert ultima_vista(tx, chaves[conta], ref) is None
        feita = ler_varredura(banco_ingress, leitura, provedores[alheia])
        with pytest.raises(ContaDaTransacaoDivergente), transacao(banco_ingress, conta) as tx:
            leitura.gravar(tx, feita)
        with pytest.raises(ContaDaTransacaoDivergente), transacao(banco_ingress, conta) as tx:
            leitura.iniciar(tx, canal_alheio)
        with pytest.raises(ContaDaTransacaoDivergente), transacao(banco_ingress, conta) as tx:
            leitura.vigiar(tx, canal_alheio)
        with pytest.raises(ContaDaTransacaoDivergente), transacao(banco_ingress, conta) as tx:
            leitura.planejar_aviso(tx, provedores[alheia].ref())
    conferir_catalogo(engine_admin, "entrada_", {"entrada_varredura", "entrada_leitura"})
