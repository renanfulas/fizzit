"""Fake da leitura de conversas v1 e o que os casos de contrato reprovam (C0.19, C0.24)."""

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
    CASO_ENCERRAMENTOS,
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
    Encerramento,
    FalhaDeLeitura,
    LeitorDeConversas,
    MensagemLida,
    PaginaDeConversas,
    PaginaDeMensagens,
)

CENARIO = cenario_ficticio()


def _reprovados(
    fabrica: Callable[[], LeitorDeConversas],
    cenario: CenarioDeLeitura = CENARIO,
    **ganchos: Any,
) -> set[str]:
    nomes = set()
    for caso in casos_de_contrato(cenario, **ganchos):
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
    leitor = LeitorFalso(
        canal=CanalRef(tenant_id="conta-bbbbbbbbbbbbbbbbr", id=CENARIO.conversa.canal.id)
    )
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


# --- encerramentos no fake -----------------------------------------------------------------------

CONVERSA = CENARIO.conversa.id


def _automatica(id_mensagem: str) -> MensagemLida:
    return MensagemLida(
        id=id_mensagem, autor=AutorDaMensagem.AUTOMATICA, escrita_em=INSTANTE_PADRAO
    )


def _com_mensagens(*ids: str, por_pagina: int = 10) -> LeitorFalso:
    return LeitorFalso(mensagens={CONVERSA: [_automatica(i) for i in ids]}, por_pagina=por_pagina)


def _lugares(leitor: LeitorFalso) -> list[tuple[str, int]]:
    pagina = leitor.ler_mensagens(CENARIO.conversa)
    return [(e.id, e.mais_novas) for e in pagina.encerramentos]


def test_atendente_encerra_agora_e_o_que_chega_depois_e_mais_novo() -> None:
    leitor = _com_mensagens("m1")
    assert _lugares(leitor) == []
    primeiro = leitor.encerrar(CONVERSA)
    assert _lugares(leitor) == [(primeiro, 0)]
    leitor.mensagens[CONVERSA].insert(0, _automatica("m3"))
    segundo = leitor.encerrar(CONVERSA)
    assert _lugares(leitor) == [(segundo, 0), (primeiro, 1)]
    # Atrasada, fica visível atrás de uma já lida; depois, a que existia ao encerrar é apagada.
    leitor.mensagens[CONVERSA].insert(1, _automatica("m2"))
    assert _lugares(leitor) == [(segundo, 0), (primeiro, 2)]
    del leitor.mensagens[CONVERSA][2]
    assert _lugares(leitor) == [(segundo, 0), (primeiro, 2)]


def test_encerra_antes_das_ultimas_mensagens_e_em_conversa_sem_mensagem() -> None:
    leitor = _com_mensagens("m2", "m1")
    antigo = leitor.encerrar(CONVERSA, mais_novas=2)
    meio = leitor.encerrar(CONVERSA, mais_novas=1)
    assert _lugares(leitor) == [(meio, 1), (antigo, 2)]
    vazia = _com_mensagens()
    assert _lugares(vazia) == []
    unico = vazia.encerrar(CONVERSA)
    assert _lugares(vazia) == [(unico, 0)]


def test_encerrar_fora_da_conversa_e_erro_do_teste() -> None:
    leitor = _com_mensagens("m1")
    for mais_novas in (-1, 2):
        with pytest.raises(ValueError):
            leitor.encerrar(CONVERSA, mais_novas=mais_novas)
    with pytest.raises(KeyError):
        leitor.encerrar("conversa-que-sumiu")


def test_encerramento_na_borda_vem_nas_duas_paginas_com_o_mesmo_id() -> None:
    leitor = _com_mensagens("m3", "m2", "m1", por_pagina=2)
    ident = leitor.encerrar(CONVERSA, mais_novas=2)
    primeira = leitor.ler_mensagens(CENARIO.conversa)
    segunda = leitor.ler_mensagens(CENARIO.conversa, primeira.proxima)
    assert primeira.encerramentos == (Encerramento(id=ident, mais_novas=2),)
    assert segunda.encerramentos == (Encerramento(id=ident, mais_novas=0),)


def test_encerramento_no_meio_da_leitura_aparece_so_na_seguinte() -> None:
    leitor = _com_mensagens("m3", "m2", "m1", por_pagina=2)
    primeira = leitor.ler_mensagens(CENARIO.conversa)
    ident = leitor.encerrar(CONVERSA)
    assert leitor.ler_mensagens(CENARIO.conversa, primeira.proxima).encerramentos == ()
    assert _lugares(leitor) == [(ident, 0)]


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


class _TrocaEncerramentos(LeitorFalso):
    """Base dos leitores que só erram os encerramentos de uma página."""

    def _trocar(self, pagina: PaginaDeMensagens, antes: int) -> list[tuple[str, int]]:
        """``antes``: quantas mensagens vieram nas páginas anteriores."""
        raise NotImplementedError

    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        pagina = super().ler_mensagens(conversa, cursor)
        ids = [m.id for m in self.mensagens[conversa.id]]
        antes = 0 if cursor is None else ids.index(cursor) + 1
        trocados = tuple(
            Encerramento(id=ident, mais_novas=min(lugar, len(pagina.itens)))
            for ident, lugar in self._trocar(pagina, antes)
        )
        return pagina.model_copy(update={"encerramentos": trocados})


class _NaoInformaEncerramento(_TrocaEncerramentos):
    def _trocar(self, pagina: PaginaDeMensagens, antes: int) -> list[tuple[str, int]]:
        return []


class _PerdeODaBorda(_TrocaEncerramentos):
    """A conversa encerrada bem entre duas páginas nunca voltaria ao bot."""

    def _trocar(self, pagina: PaginaDeMensagens, antes: int) -> list[tuple[str, int]]:
        return [
            (e.id, e.mais_novas)
            for e in pagina.encerramentos
            if 0 < e.mais_novas < len(pagina.itens)
        ]


class _ContaDaConversaInteira(_TrocaEncerramentos):
    def _trocar(self, pagina: PaginaDeMensagens, antes: int) -> list[tuple[str, int]]:
        return [(e.id, antes + e.mais_novas) for e in pagina.encerramentos]


class _SempreNoTopoDaPagina(_TrocaEncerramentos):
    """O bot responderia mensagem anterior ao encerramento."""

    def _trocar(self, pagina: PaginaDeMensagens, antes: int) -> list[tuple[str, int]]:
        return [(e.id, 0) for e in pagina.encerramentos]


class _UmaMensagemAtras(_TrocaEncerramentos):
    def _trocar(self, pagina: PaginaDeMensagens, antes: int) -> list[tuple[str, int]]:
        return [(e.id, e.mais_novas + 1) for e in pagina.encerramentos]


class _InventaEncerramento(_TrocaEncerramentos):
    """O automático, por tempo ou por regra, devolveria ao bot a conversa do atendente."""

    def _trocar(self, pagina: PaginaDeMensagens, antes: int) -> list[tuple[str, int]]:
        automatico = [] if antes else [("encerramento-automatico", 0)]
        return automatico + [(e.id, e.mais_novas) for e in pagina.encerramentos]


class _RepeteEmOutroLugar(_TrocaEncerramentos):
    """Relê registros da página anterior e os conta como se fossem desta."""

    def _trocar(self, pagina: PaginaDeMensagens, antes: int) -> list[tuple[str, int]]:
        repetido = [("encerramento-0001", 0)] if antes == 4 else []
        return repetido + [(e.id, e.mais_novas) for e in pagina.encerramentos]


@pytest.mark.parametrize(
    "quebrado",
    [
        _NaoInformaEncerramento,
        _PerdeODaBorda,
        _ContaDaConversaInteira,
        _SempreNoTopoDaPagina,
        _UmaMensagemAtras,
        _InventaEncerramento,
        _RepeteEmOutroLugar,
    ],
)
def test_caso_dos_encerramentos_reprova_sem_mostrar_o_id(quebrado: type[LeitorFalso]) -> None:
    assert _reprovados(quebrado) == {CASO_ENCERRAMENTOS}
    (caso,) = [c for c in casos_de_contrato(CENARIO) if c.nome == CASO_ENCERRAMENTOS]
    with pytest.raises(AssertionError) as erro:
        caso.verificar(caso.executar(quebrado()))
    assert "encerramento-" not in str(erro.value)


class _BordaNumaPaginaSo(_TrocaEncerramentos):
    """Informa o da borda só na página seguinte: o contrato permite."""

    def _trocar(self, pagina: PaginaDeMensagens, antes: int) -> list[tuple[str, int]]:
        return [
            (e.id, e.mais_novas) for e in pagina.encerramentos if e.mais_novas < len(pagina.itens)
        ]


def test_borda_pode_vir_numa_pagina_so() -> None:
    assert _reprovados(_BordaNumaPaginaSo) == set()


def test_cenario_sem_encerramentos_exige_que_o_leitor_nao_invente() -> None:
    sem = replace(CENARIO, encerramentos=())
    assert _reprovados(_NaoInformaEncerramento, sem) == set()
    assert _reprovados(LeitorFalso, sem) == {CASO_ENCERRAMENTOS}


def test_dois_no_mesmo_lugar_vem_do_mais_novo_para_o_mais_antigo() -> None:
    def leitor() -> LeitorFalso:
        impl = LeitorFalso()
        impl.encerrar(CONVERSA, mais_novas=3)
        return impl

    segundo, primeiro = CENARIO.encerramentos
    terceiro = Encerramento(id="encerramento-0003", mais_novas=3)
    certo = replace(CENARIO, encerramentos=(segundo, terceiro, primeiro))
    trocado = replace(CENARIO, encerramentos=(segundo, primeiro, terceiro))
    assert _reprovados(leitor, certo) == set()
    assert _reprovados(leitor, trocado) == {CASO_ENCERRAMENTOS}


def test_encerramento_so_na_borda_nao_exercita_a_posicao() -> None:
    def leitor() -> LeitorFalso:
        impl = LeitorFalso(mensagens={CONVERSA: [*CENARIO.mensagens, _automatica("m0")]})
        impl.encerrar(CONVERSA, mais_novas=2)
        return impl

    na_borda = Encerramento(id="encerramento-0001", mais_novas=2)
    cenario = replace(
        CENARIO, mensagens=(*CENARIO.mensagens, _automatica("m0")), encerramentos=(na_borda,)
    )
    (caso,) = [c for c in casos_de_contrato(cenario) if c.nome == CASO_ENCERRAMENTOS]
    with pytest.raises(AssertionError, match="não exercitada"):
        caso.verificar(caso.executar(leitor()))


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
        replace(CENARIO, encerramentos=CENARIO.encerramentos[::-1]),
        replace(CENARIO, encerramentos=CENARIO.encerramentos[:1] * 2),
        replace(CENARIO, encerramentos=(Encerramento(id="alem", mais_novas=8),)),
    ],
)
def test_cenario_insuficiente(cenario: CenarioDeLeitura) -> None:
    with pytest.raises(ValueError, match="cenário insuficiente"):
        casos_de_contrato(cenario)
