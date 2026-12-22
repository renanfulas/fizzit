"""Fake da leitura de conversas v1 e o que os casos de contrato reprovam (C0.19)."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pytest

from contracts.canal import (
    CODIGO_CONVERSA_INEXISTENTE,
    CanalDivergente,
    CanalRef,
    ConversaNoCanal,
)
from contracts.fakes.canal import INSTANTE_PADRAO
from contracts.fakes.leitura import (
    CASO_ALTERADAS,
    CASO_EM_ESPERA,
    CASO_FALHA_DE_LEITURA,
    CASO_MENSAGENS,
    CASO_OUTRA_CAIXA,
    CASO_OUTRO_CANAL,
    CenarioDeLeitura,
    LeitorFalso,
    casos_de_contrato,
    cenario_ficticio,
)
from contracts.interpretacao import MensagemInvalida
from contracts.leitura import (
    AutorDaMensagem,
    FalhaDeLeitura,
    LeitorDeConversas,
    MensagemLida,
    PaginaDeConversas,
    PaginaDeMensagens,
)

CENARIO = cenario_ficticio()


def _reprovados(fabrica: Callable[[], LeitorDeConversas], **ganchos: Any) -> set[str]:
    nomes = set()
    for caso in casos_de_contrato(CENARIO, **ganchos):
        try:
            caso.verificar(caso.executar(fabrica()))
        except AssertionError:
            nomes.add(caso.nome)
    return nomes


# --- fake ----------------------------------------------------------------------------------------


def test_conversa_inexistente_e_falha_e_nunca_pagina_vazia() -> None:
    sumida = CENARIO.conversa.model_copy(update={"id": "conversa-que-sumiu"})
    with pytest.raises(FalhaDeLeitura) as falha:
        LeitorFalso().ler_mensagens(sumida)
    assert (falha.value.codigo, falha.value.definitiva) == (CODIGO_CONVERSA_INEXISTENTE, False)


def test_desde_sem_fuso_e_erro_de_quem_chama() -> None:
    with pytest.raises(ValueError):
        LeitorFalso().listar_alteradas(CENARIO.desde.replace(tzinfo=None))


def test_leitor_de_outra_conta_nao_ve_a_conversa() -> None:
    leitor = LeitorFalso(canal=CanalRef(tenant_id="empresa-bbbb", id=CENARIO.conversa.canal.id))
    with pytest.raises(CanalDivergente):
        leitor.ler_mensagens(CENARIO.conversa)
    assert leitor.leituras == 0


def test_falha_programada_para_o_meio_da_listagem_vale_uma_leitura() -> None:
    leitor = LeitorFalso()
    leitor.programar_falha(FalhaDeLeitura("503", definitiva=False), depois_de=1)
    primeira = leitor.listar_alteradas(CENARIO.desde)
    with pytest.raises(FalhaDeLeitura):
        leitor.listar_alteradas(CENARIO.desde, primeira.proxima)
    assert leitor.listar_alteradas(CENARIO.desde, primeira.proxima).itens


def test_cursor_invalido_e_falha_sem_repetir_o_cursor() -> None:
    leitor = LeitorFalso()
    leituras: tuple[Callable[[str], Any], ...] = (
        lambda cursor: leitor.ler_mensagens(CENARIO.conversa, cursor),
        lambda cursor: leitor.listar_alteradas(CENARIO.desde, cursor),
        leitor.listar_em_espera,
    )
    for ler in leituras:
        with pytest.raises(FalhaDeLeitura) as falha:
            ler("id-secreto")
        assert "secreto" not in str(falha.value) + repr(falha.value)
        assert falha.value.__cause__ is None and falha.value.__context__ is None


def test_conversa_apagada_no_meio_desloca_outra_e_a_lista_de_espera_a_recupera() -> None:
    """Documenta o limite de ``listar_alteradas`` com paginação por posição."""
    leitor = LeitorFalso()
    primeira = leitor.listar_alteradas(CENARIO.desde)
    leitor.conversas.remove(primeira.itens[1])
    segunda = leitor.listar_alteradas(CENARIO.desde, primeira.proxima)
    deslocada = CENARIO.alteradas[-1]
    assert deslocada not in primeira.itens + segunda.itens
    assert deslocada in leitor.listar_em_espera().itens


def test_mensagem_que_chega_no_meio_da_leitura_nao_faz_pular_outra() -> None:
    leitor = LeitorFalso()
    primeira = leitor.ler_mensagens(CENARIO.conversa)
    nova = MensagemLida(id="nova", autor=AutorDaMensagem.AUTOMATICA, escrita_em=INSTANTE_PADRAO)
    leitor.mensagens[CENARIO.conversa.id].insert(0, nova)
    segunda = leitor.ler_mensagens(CENARIO.conversa, primeira.proxima)
    assert primeira.itens + segunda.itens == CENARIO.mensagens[:4]


def test_conversa_que_muda_no_meio_da_listagem_volta_na_seguinte() -> None:
    """A regra da marca em ``listar_alteradas``: o maior ``alterada_em`` da primeira página."""
    leitor = LeitorFalso()
    primeira = leitor.listar_alteradas(CENARIO.desde)
    mudou = CENARIO.alteradas[-1]
    leitor.conversas.remove(mudou)
    leitor.conversas.append(mudou.model_copy(update={"alterada_em": INSTANTE_PADRAO}))
    segunda = leitor.listar_alteradas(CENARIO.desde, primeira.proxima)
    vistas = [c.conversa for c in primeira.itens + segunda.itens]
    assert mudou.conversa not in vistas  # foi para o topo, já lido
    assert set(vistas) == {c.conversa for c in CENARIO.alteradas[:-1]}  # as paradas, todas
    seguinte = leitor.listar_alteradas(primeira.itens[0].alterada_em)
    assert mudou.conversa in {c.conversa for c in seguinte.itens}


# --- casos da leitura ----------------------------------------------------------------------------


class _LimiteExclusivo(LeitorFalso):
    def listar_alteradas(self, desde: datetime, cursor: str | None = None) -> PaginaDeConversas:
        return super().listar_alteradas(desde + timedelta(seconds=1), cursor)


class _IgnoraDesde(LeitorFalso):
    def listar_alteradas(self, desde: datetime, cursor: str | None = None) -> PaginaDeConversas:
        return super().listar_alteradas(desde - timedelta(days=30), cursor)


class _OrdemCrescente(LeitorFalso):
    def listar_alteradas(self, desde: datetime, cursor: str | None = None) -> PaginaDeConversas:
        self.leituras += 1
        achadas = sorted(
            (c for c in self.conversas if c.alterada_em >= desde), key=lambda c: c.alterada_em
        )
        return self._pagina_de_conversas(achadas, cursor)


class _SoAPrimeiraPagina(LeitorFalso):
    """Trunca em silêncio: a segunda página que falha vira o fim da listagem."""

    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        try:
            return super().ler_mensagens(conversa, cursor)
        except FalhaDeLeitura:
            if cursor is None:
                raise
            return PaginaDeMensagens(itens=())


class _LeAntesDeConferirOCanal(LeitorFalso):
    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        self._ler()
        return super().ler_mensagens(conversa, cursor)


class _ConsomeOQueLe(LeitorFalso):
    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        pagina = super().ler_mensagens(conversa, cursor)
        if pagina.proxima is None:
            self.mensagens[conversa.id] = []
        return pagina


class _NuncaTermina(LeitorFalso):
    """Ignora o cursor: quem lê ficaria em laço na primeira página."""

    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        return super().ler_mensagens(conversa)


def _sem_filtro_de_caixa_nas_listagens() -> LeitorFalso:
    return LeitorFalso(conversas=[*CENARIO.alteradas, CENARIO.em_espera[0], CENARIO.alheia])


def _le_a_outra_caixa() -> LeitorFalso:
    """Filtra as listagens, mas lê qualquer conversa que a credencial vê."""
    return LeitorFalso(alheias=[])


class _InexistenteViraVazia(LeitorFalso):
    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        if conversa.id not in self.mensagens:
            return PaginaDeMensagens(itens=())
        return super().ler_mensagens(conversa, cursor)


class _TrocaMensagens(LeitorFalso):
    """Base dos leitores que montam errado as mensagens de uma página."""

    def _trocar(self, mensagens: list[MensagemLida]) -> list[MensagemLida]:
        raise NotImplementedError

    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        certas = self.mensagens
        self.mensagens = {id_: self._trocar(mensagens) for id_, mensagens in certas.items()}
        try:
            return super().ler_mensagens(conversa, cursor)
        finally:
            self.mensagens = certas


class _OrigemDesconhecidaViraBot(_TrocaMensagens):
    """O bot falaria por cima de quem respondeu pelo celular."""

    def _trocar(self, mensagens: list[MensagemLida]) -> list[MensagemLida]:
        return [
            m.model_copy(update={"autor": AutorDaMensagem.BOT}) if m.id == CENARIO.sem_origem else m
            for m in mensagens
        ]


class _OrdenaPelaHoraEscrita(_TrocaMensagens):
    """A resposta atrasada do humano iria para trás da última vista."""

    def _trocar(self, mensagens: list[MensagemLida]) -> list[MensagemLida]:
        return sorted(mensagens, key=lambda m: m.escrita_em, reverse=True)


class _OmiteSemConteudo(_TrocaMensagens):
    """O cliente que manda só a localização ficaria sem resposta e sem alerta."""

    def _trocar(self, mensagens: list[MensagemLida]) -> list[MensagemLida]:
        return [m for m in mensagens if m.recebida is None or m.recebida.texto or m.recebida.midias]


class _SemIdDeOrigemEscapaInvalida(LeitorFalso):
    """Uma mensagem sem id de origem derrubaria a leitura da conversa inteira."""

    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        pagina = super().ler_mensagens(conversa, cursor)
        if any(m.recebida and m.recebida.id_mensagem == m.id for m in pagina.itens):
            raise MensagemInvalida("id_mensagem")
        return pagina


class _EncadeiaOCorpo(LeitorFalso):
    """``raise ... from None`` esconde a cadeia na impressão, mas o ``__context__`` fica."""

    def _ler(self) -> None:
        self.leituras += 1
        if self._falhas.pop(self.leituras, None) is not None:
            try:
                json.loads('{"content": "Cliente Teste mora na rua fictícia"')
            except json.JSONDecodeError:
                raise FalhaDeLeitura("resposta_ilegivel", definitiva=False) from None


class _SaudacaoEncerraAEspera(LeitorFalso):
    """Copia a espera do provedor, que a mensagem automática zerou."""

    def listar_em_espera(self, cursor: str | None = None) -> PaginaDeConversas:
        todas = self.conversas
        self.conversas = [
            c
            for c in todas
            if self.mensagens.get(c.conversa.id, [None])[0] is None
            or self.mensagens[c.conversa.id][0].autor is not AutorDaMensagem.AUTOMATICA
        ]
        try:
            return super().listar_em_espera(cursor)
        finally:
            self.conversas = todas


@pytest.mark.parametrize(
    ("quebrado", "caso"),
    [
        (_LimiteExclusivo, CASO_ALTERADAS),
        (_IgnoraDesde, CASO_ALTERADAS),
        (_OrdemCrescente, CASO_ALTERADAS),
        (_SoAPrimeiraPagina, CASO_FALHA_DE_LEITURA),
        (_LeAntesDeConferirOCanal, CASO_OUTRO_CANAL),
        (_ConsomeOQueLe, CASO_MENSAGENS),
        (_NuncaTermina, CASO_MENSAGENS),
        (lambda: LeitorFalso(por_pagina=50), CASO_MENSAGENS),
        (_sem_filtro_de_caixa_nas_listagens, CASO_OUTRA_CAIXA),
        (_le_a_outra_caixa, CASO_OUTRA_CAIXA),
        (_InexistenteViraVazia, CASO_OUTRA_CAIXA),
        (_OrigemDesconhecidaViraBot, CASO_MENSAGENS),
        (_OrdenaPelaHoraEscrita, CASO_MENSAGENS),
        (_OmiteSemConteudo, CASO_MENSAGENS),
        (_SemIdDeOrigemEscapaInvalida, CASO_MENSAGENS),
        (_EncadeiaOCorpo, CASO_FALHA_DE_LEITURA),
        (_SaudacaoEncerraAEspera, CASO_EM_ESPERA),
    ],
)
def test_casos_da_leitura_reprovam(quebrado: Callable[[], LeitorFalso], caso: str) -> None:
    assert caso in _reprovados(quebrado)


class _RepeteConversa(LeitorFalso):
    """Cada página repete a última conversa da anterior: o contrato permite."""

    def _pagina_de_conversas(self, achadas: Any, cursor: str | None) -> PaginaDeConversas:
        pagina = super()._pagina_de_conversas(achadas, cursor)
        if cursor is None:
            return pagina
        return pagina.model_copy(update={"itens": (achadas[int(cursor) - 1], *pagina.itens)})


def test_reprovacao_pela_cadeia_nao_mostra_o_corpo() -> None:
    (caso,) = [c for c in casos_de_contrato(CENARIO) if c.nome == CASO_FALHA_DE_LEITURA]
    with pytest.raises(AssertionError) as erro:
        caso.verificar(caso.executar(_EncadeiaOCorpo()))
    assert "JSONDecodeError" in str(erro.value)
    assert "Cliente Teste" not in str(erro.value)


def test_repetir_conversa_entre_paginas_e_permitido() -> None:
    assert _reprovados(_RepeteConversa) == set()


class _SemGancho:
    """Um leitor real: não tem ``programar_falha``."""

    def __init__(self) -> None:
        self._leitor = LeitorFalso()
        self.fora_do_ar = False

    def _conferir(self) -> None:
        if self.fora_do_ar:
            raise FalhaDeLeitura("503", definitiva=False)

    def listar_alteradas(self, desde: datetime, cursor: str | None = None) -> PaginaDeConversas:
        self._conferir()
        return self._leitor.listar_alteradas(desde, cursor)

    def listar_em_espera(self, cursor: str | None = None) -> PaginaDeConversas:
        self._conferir()
        return self._leitor.listar_em_espera(cursor)

    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        if conversa.canal == self._leitor.canal:
            self._conferir()
        return self._leitor.ler_mensagens(conversa, cursor)


def test_leitor_real_passa_com_o_gancho_e_reprova_sem_ele() -> None:
    def derrubar(impl: _SemGancho) -> None:
        impl.fora_do_ar = True

    assert _reprovados(_SemGancho, provocar_falha=derrubar) == set()
    assert _reprovados(_SemGancho) == {CASO_FALHA_DE_LEITURA, CASO_OUTRO_CANAL}


ANTES = CENARIO.desde - timedelta(minutes=1)


def _sem(ordem: int) -> tuple[MensagemLida, ...]:
    """As mensagens sem uma: a automática mais nova (7), a segunda de humano (4), a de cliente
    sem conteúdo (2) ou a sem id de origem (1)."""
    return tuple(m for m in CENARIO.mensagens if m.id != f"mensagem-{ordem:04d}")


def _na_mesma_hora() -> tuple[MensagemLida, ...]:
    """Sem uma mensagem escrita antes da vizinha mais antiga, ordenar pela hora passaria."""
    return tuple(m.model_copy(update={"escrita_em": ANTES}) for m in CENARIO.mensagens)


@pytest.mark.parametrize(
    "cenario",
    [
        replace(CENARIO, mensagens=()),
        replace(CENARIO, mensagens=CENARIO.mensagens + CENARIO.mensagens[:1]),
        replace(CENARIO, conversa=CENARIO.conversa.model_copy(update={"id": "outra"})),
        replace(CENARIO, alteradas=CENARIO.alteradas[:1]),
        replace(CENARIO, alteradas=CENARIO.alteradas[::-1]),
        replace(CENARIO, desde=INSTANTE_PADRAO),
        replace(CENARIO, desde=CENARIO.desde.replace(tzinfo=None)),
        replace(CENARIO, em_espera=CENARIO.em_espera[::-1]),
        replace(CENARIO, em_espera=CENARIO.alteradas),
        replace(CENARIO, em_espera=CENARIO.em_espera[:2]),
        replace(CENARIO, sem_origem=CENARIO.mensagens[0].id),
        replace(CENARIO, alheia=CENARIO.alteradas[0]),
        replace(CENARIO, alheia=CENARIO.alheia.model_copy(update={"esperando_desde": None})),
        replace(CENARIO, alheia=CENARIO.alheia.model_copy(update={"alterada_em": ANTES})),
        *(replace(CENARIO, mensagens=_sem(n)) for n in (7, 4, 2, 1)),
        replace(CENARIO, mensagens=_na_mesma_hora()),
    ],
)
def test_cenario_insuficiente(cenario: CenarioDeLeitura) -> None:
    with pytest.raises(ValueError, match="cenário insuficiente"):
        casos_de_contrato(cenario)
