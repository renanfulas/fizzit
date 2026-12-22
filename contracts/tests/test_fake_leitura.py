"""Fake da leitura de conversas v1 e o que os casos de contrato reprovam (C0.19)."""

from __future__ import annotations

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
    CASO_FALHA_DE_LEITURA,
    CASO_MENSAGENS,
    CASO_OUTRO_CANAL,
    CenarioDeLeitura,
    LeitorFalso,
    casos_de_contrato,
    cenario_ficticio,
)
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
    ],
)
def test_cenario_insuficiente(cenario: CenarioDeLeitura) -> None:
    with pytest.raises(ValueError, match="cenário insuficiente"):
        casos_de_contrato(cenario)
