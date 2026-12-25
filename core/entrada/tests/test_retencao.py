"""Retenção da entrada (issue #230; ADR-39, ADR-49, ADR-129).

As linhas envelhecem pelo admin, para uma data fixa no passado: o gatilho do banco usa o relógio
real, e o teste não pode depender do dia em que roda.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from core.entrada.api import (
    LimitesDaLeitura,
    LimitesDaRetencao,
    RefConversa,
    RetencaoDaEntrada,
    envelopes_pendentes,
    marcar_consumidos,
)
from core.entrada.dominio.leitura import namespace_do_atendente
from core.entrada.tests.apoio_ingress import (
    CANAL_A,
    CANAL_B,
    A,
    B,
    Relogio,
    contar,
    montar,
    receber,
    requisicao,
)
from core.entrada.tests.apoio_leitura import (
    CONVERSA,
    HUMANO,
    MINUTO,
    ControleAnotado,
    Provedor,
    alertas,
    montar_leitura,
    varrer,
)

ANTIGA = datetime(2025, 1, 1, tzinfo=UTC)


def retencao(
    chaves: dict[str, Any], relogio: Relogio, **da_conta: LimitesDaRetencao
) -> RetencaoDaEntrada:
    limites = {A: da_conta.get("a"), B: da_conta.get("b")}
    return RetencaoDaEntrada(
        chaves=lambda conta: chaves[conta],
        relogio=relogio,
        limites=lambda conta: limites[conta] or LimitesDaRetencao(),
    )


def limpar(engine: Engine, da_entrada: RetencaoDaEntrada, conta: str = A) -> list[bool]:
    from core.base.api import transacao

    cheias = []
    for etapa in da_entrada.etapas:
        with transacao(engine, conta) as tx:
            cheias.append(etapa(tx))
    return cheias


def atrasada(engine: Engine, da_entrada: RetencaoDaEntrada, conta: str = A) -> bool:
    from core.base.api import transacao

    with transacao(engine, conta, somente_leitura=True) as tx:
        return da_entrada.atrasada(tx)


def envelhecer(admin: Engine, tabela: str, coluna: str, quando: datetime = ANTIGA) -> None:
    with admin.begin() as con:
        con.execute(
            text(f"UPDATE core.{tabela} SET {coluna} = :q WHERE {coluna} IS NOT NULL"),
            {"q": quando},
        )


class Cena:
    """Uma mensagem com mídia em cada conta, lida do canal e já consumida por um turno."""

    def __init__(self, engine: Engine, admin: Engine, chaves: dict[str, Any]) -> None:
        self.engine, self.admin, self.chaves = engine, admin, chaves
        self.relogio = Relogio()
        self.controle = ControleAnotado()
        self.leitura = montar_leitura(chaves, self.relogio, controle=self.controle)
        self.provedores = {
            A: Provedor(self.relogio),
            B: Provedor(self.relogio, canal=CANAL_B),
        }
        for provedor in self.provedores.values():
            varrer(engine, self.leitura, provedor)
        self.relogio.avancar(MINUTO)
        for conta in (A, B):
            self.chega("m-1", conta, midias=("midia-0001",))
            self.consumir(conta)

    def chega(self, id_mensagem: str, conta: str = A, **campos: Any) -> int:
        self.provedores[conta].escrever(id_mensagem, **campos)
        return self.varrer(conta)

    def quem(self) -> list[str]:
        """As trocas de controle, na ordem."""
        return [quem for _, quem in self.controle.trocas]

    def varrer(self, conta: str = A) -> int:
        return int(varrer(self.engine, self.leitura, self.provedores[conta]).mensagens)

    def ids(self, conta: str = A) -> list[Any]:
        from core.base.api import transacao

        canal = {A: CANAL_A, B: CANAL_B}[conta]
        ref = RefConversa(canal=canal, conversa=CONVERSA)
        with transacao(self.engine, conta, somente_leitura=True) as tx:
            return [e.id for e in envelopes_pendentes(tx, self.chaves[conta], ref, limite=10)]

    def consumir(self, conta: str = A) -> None:
        from core.base.api import transacao

        ids = self.ids(conta)
        with transacao(self.engine, conta) as tx:
            assert marcar_consumidos(tx, ids) == len(ids)

    def contas_em(self, tabela: str) -> list[str]:
        with self.admin.connect() as con:
            return list(
                con.execute(text(f"SELECT tenant_id FROM core.{tabela} ORDER BY 1")).scalars()
            )


@pytest.fixture
def cena(banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]) -> Cena:
    return Cena(banco_ingress, engine_admin, chaves)


@pytest.mark.banco
def test_nada_no_prazo_sai(cena: Cena) -> None:
    da_entrada = retencao(cena.chaves, cena.relogio)
    assert limpar(cena.engine, da_entrada) == [False] * 4
    assert not atrasada(cena.engine, da_entrada)
    for tabela in ("entrada_envelope", "entrada_captura", "entrada_evento"):
        assert cena.contas_em(tabela) == [A, B]


@pytest.mark.banco
def test_consumido_sai_com_a_captura_e_a_mensagem_nao_volta(cena: Cena) -> None:
    envelhecer(cena.admin, "entrada_envelope", "consumido_em")
    da_entrada = retencao(cena.chaves, cena.relogio)
    assert atrasada(cena.engine, da_entrada)
    limpar(cena.engine, da_entrada)
    assert not atrasada(cena.engine, da_entrada)
    # Só a conta da transação: a outra segue como estava.
    assert cena.contas_em("entrada_envelope") == [B] == cena.contas_em("entrada_captura")
    assert cena.contas_em("entrada_evento") == [A, B]
    # A página da conversa ainda mostra a mensagem, e o registro dela impede a repetição.
    assert cena.chega("m-2") == 1
    assert len(cena.ids()) == 1


@pytest.mark.banco
def test_pendente_e_ilegivel_nunca_saem(cena: Cena) -> None:
    cena.chega("m-ilegivel")
    with cena.admin.begin() as con:
        con.execute(
            text("UPDATE core.entrada_envelope SET ilegivel_em = :q WHERE consumido_em IS NULL"),
            {"q": ANTIGA},
        )
    cena.chega("m-pendente")
    envelhecer(cena.admin, "entrada_envelope", "admitido_em")
    envelhecer(cena.admin, "entrada_envelope", "recebido_em")
    da_entrada = retencao(cena.chaves, cena.relogio)
    limpar(cena.engine, da_entrada)
    assert not atrasada(cena.engine, da_entrada)
    assert contar(cena.admin, "entrada_envelope") == 4


@pytest.mark.banco
def test_registro_apagado_nao_faz_responder_de_novo_a_mensagem_antiga(cena: Cena) -> None:
    """A última página de uma conversa parada há meses ainda mostra a mensagem antiga."""
    envelhecer(cena.admin, "entrada_envelope", "consumido_em")
    envelhecer(cena.admin, "entrada_evento", "recebido_em")
    cena.relogio.avancar(timedelta(days=200))
    da_entrada = retencao(cena.chaves, cena.relogio)
    limpar(cena.engine, da_entrada)
    assert cena.contas_em("entrada_evento") == [B] == cena.contas_em("entrada_envelope")

    assert cena.chega("m-2") == 1, "só a nova entra"
    assert len(cena.ids()) == 1
    assert cena.contas_em("entrada_evento") == [A, B]


@pytest.mark.banco
@pytest.mark.parametrize("canal", ["canal-x", "canal-" + "x" * 200], ids=["direto", "resumo"])
def test_registro_do_atendente_nao_sai_nem_conta_como_atraso(cena: Cena, canal: str) -> None:
    """Apagado, o que o atendente fez voltaria a contar como novo e trocaria quem atende (#244)."""
    from core.base.api import transacao

    envelhecer(cena.admin, "entrada_evento", "recebido_em")
    with cena.admin.begin() as con:
        con.execute(
            text("UPDATE core.entrada_evento SET namespace = :n"),
            {"n": namespace_do_atendente(canal)},
        )
    da_entrada = retencao(cena.chaves, cena.relogio)
    assert not atrasada(cena.engine, da_entrada)
    limpar(cena.engine, da_entrada)
    # O filtro da limpeza não é a única barreira: quem o esquecer para no banco, até o papel dono.
    apagar = text("DELETE FROM core.entrada_evento")
    recusa = "registro do atendente não se apaga"
    with pytest.raises(DBAPIError, match=recusa), transacao(cena.engine, A) as tx:
        tx.execute(apagar)
    with pytest.raises(DBAPIError, match=recusa), cena.admin.begin() as con:
        con.execute(apagar)
    assert cena.contas_em("entrada_evento") == [A, B]


@pytest.mark.banco
@pytest.mark.parametrize("dono", ["bot", "humano"])
def test_limpeza_nao_troca_quem_atende_quando_a_conversa_e_relida(cena: Cena, dono: str) -> None:
    """Meses depois, o último sinal some do provedor e o anterior volta a ser o último. Ele já foi
    visto e não vale de novo, mesmo com a limpeza no meio (#244, critério 5)."""
    provedor = cena.provedores[A]
    provedor.leitor.por_pagina = 10  # a releitura alcança a conversa inteira
    cena.relogio.avancar(MINUTO)
    cena.chega("h-1", autor=HUMANO)
    provedor.leitor.encerrar(CONVERSA)
    cena.relogio.avancar(MINUTO)
    cena.chega("m-2")
    if dono == "humano":
        cena.relogio.avancar(MINUTO)
        cena.chega("h-2", autor=HUMANO)
    antes = cena.quem()
    assert antes == ["humano", "bot", "humano"][: 2 if dono == "bot" else 3]
    cena.consumir()

    envelhecer(cena.admin, "entrada_envelope", "consumido_em")
    envelhecer(cena.admin, "entrada_evento", "recebido_em")
    cena.relogio.avancar(timedelta(days=200))
    limpar(cena.engine, retencao(cena.chaves, cena.relogio))
    # Saíram as mensagens do cliente; ficou um registro por ato do atendente.
    assert cena.contas_em("entrada_evento") == [*[A] * len(antes), B]

    if dono == "bot":
        provedor.sumir_com_encerramentos()
    else:
        provedor.apagar("h-2")
    assert cena.chega("m-3") == 1, "só a nova entra"
    assert cena.quem() == antes


@pytest.mark.banco
@pytest.mark.parametrize(
    ("tabela", "coluna"),
    [("entrada_evento", "recebido_em"), ("entrada_quarentena_descarte", "descartado_em")],
)
def test_o_banco_recusa_apagar_a_trilha_no_prazo(cena: Cena, tabela: str, coluna: str) -> None:
    from core.base.api import transacao

    if tabela == "entrada_quarentena_descarte":
        _descarte(cena.admin)
    no_prazo = datetime.now(UTC) - timedelta(days=89)
    envelhecer(cena.admin, tabela, coluna, no_prazo)
    with (
        pytest.raises(DBAPIError, match="no prazo de retenção"),
        transacao(cena.engine, A) as tx,
    ):
        tx.execute(text(f"DELETE FROM core.{tabela}"))
    envelhecer(cena.admin, tabela, coluna, no_prazo - timedelta(days=2))
    with transacao(cena.engine, A) as tx:
        tx.execute(text(f"DELETE FROM core.{tabela}"))
    assert A not in cena.contas_em(tabela)


def _descarte(admin: Engine) -> None:
    with admin.begin() as con:
        con.execute(
            text(
                "INSERT INTO core.entrada_quarentena_descarte (tenant_id, id, namespace, conexao, "
                "id_evento_cifrado, id_evento_indice, recebido_em, descartado_em, motivo) "
                "SELECT tenant_id, id, namespace, conexao, id_evento_cifrado, id_evento_indice, "
                "recebido_em, recebido_em, 'interpretacao' FROM core.entrada_evento"
            )
        )


@pytest.mark.banco
def test_cada_conta_tem_o_seu_prazo(cena: Cena) -> None:
    cena.relogio.agora = datetime.now(UTC)  # o prazo do envelope vale também no relógio do banco
    envelhecer(
        cena.admin, "entrada_envelope", "consumido_em", cena.relogio.agora - timedelta(days=10)
    )
    da_entrada = retencao(
        cena.chaves, cena.relogio, a=LimitesDaRetencao(envelope=timedelta(days=5))
    )
    for conta in (A, B):
        limpar(cena.engine, da_entrada, conta)
    assert cena.contas_em("entrada_envelope") == [B]


@pytest.mark.banco
def test_relogio_do_processo_adiantado_nao_apaga_o_que_acabou_de_sair_da_fila(cena: Cena) -> None:
    from core.base.api import transacao

    cena.relogio.avancar(timedelta(days=3650))
    da_entrada = retencao(cena.chaves, cena.relogio)
    with transacao(cena.engine, A) as tx:
        assert not da_entrada.etapas[1](tx)
    with pytest.raises(DBAPIError, match="no prazo de retenção"):  # nas trilhas, o gatilho segura
        limpar(cena.engine, da_entrada)
    assert cena.contas_em("entrada_envelope") == [A, B] == cena.contas_em("entrada_captura")


@pytest.mark.banco
def test_apaga_em_lotes_e_diz_se_ha_mais(cena: Cena) -> None:
    for n in range(2, 4):
        cena.chega(f"m-{n}")
    cena.consumir()
    _descarte(cena.admin)
    for tabela, coluna in (
        ("entrada_envelope", "consumido_em"),
        ("entrada_evento", "recebido_em"),
        ("entrada_quarentena_descarte", "descartado_em"),
    ):
        envelhecer(cena.admin, tabela, coluna)
    da_entrada = retencao(cena.chaves, cena.relogio, a=LimitesDaRetencao(lote=2))
    assert limpar(cena.engine, da_entrada) == [False, True, True, True]
    assert contar(cena.admin, "entrada_envelope") == 2
    assert limpar(cena.engine, da_entrada) == [False] * 4
    for tabela in ("entrada_envelope", "entrada_evento", "entrada_quarentena_descarte"):
        assert cena.contas_em(tabela) == [B]


@pytest.mark.banco
def test_quarentena_vencida_da_conta_sai_so_com_a_chave_dela(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    ingress = montar(chaves)
    receber(banco_ingress, ingress, requisicao("evento-veneno-0001", b"nao e json"))
    da_entrada = retencao(chaves, ingress.relogio)
    ingress.relogio.avancar(timedelta(days=31))
    assert not atrasada(banco_ingress, da_entrada), "venceu há pouco: dentro da tolerância"
    ingress.relogio.avancar(timedelta(days=1))
    assert atrasada(banco_ingress, da_entrada)
    limpar(banco_ingress, da_entrada)
    assert not atrasada(banco_ingress, da_entrada)
    assert contar(engine_admin, "entrada_quarentena") == 0
    assert contar(engine_admin, "entrada_quarentena_descarte") == 1
    assert alertas(banco_ingress) == ["interpretacao", "descarte"]


@pytest.mark.parametrize(
    "monta",
    [
        lambda: LimitesDaRetencao(lote=0),
        lambda: LimitesDaRetencao(envelope=timedelta(hours=23)),
        lambda: LimitesDaRetencao(tolerancia=timedelta(0)),
        lambda: LimitesDaRetencao(evento=timedelta(days=90)),
        lambda: LimitesDaRetencao(descarte=timedelta(days=90)),
        lambda: LimitesDaLeitura(idade_maxima=timedelta(days=60)),
    ],
    ids=["lote", "envelope", "tolerancia", "evento", "descarte", "leitura"],
)
def test_prazo_que_deixaria_repetir_ou_falhar_sempre_e_recusado(monta: Callable[[], Any]) -> None:
    with pytest.raises(ValueError):
        monta()
