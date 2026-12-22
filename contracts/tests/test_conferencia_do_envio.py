"""Conferência antes do envio: campos do canal v1 e o que os casos de contrato reprovam (C0.19)."""

from __future__ import annotations

import re
from typing import Any

import pytest
from pydantic import ValidationError

from contracts.canal import (
    CODIGO_CONVERSA_DE_OUTRO_CONTATO,
    CODIGO_CONVERSA_MUDOU,
    CapacidadesDoCanal,
    ChannelTransport,
    DeliveryStatus,
    DescricaoDoCanal,
    Envio,
    ModoDeEnvio,
    PoliticaDeEnvio,
    Recibo,
    RecusadoPeloProvedor,
    Texto,
)
from contracts.examples import canal as exemplos_canal
from contracts.examples import leitura as exemplos
from contracts.fakes.canal import (
    CASO_CONFERE_A_CADA_TENTATIVA,
    CASO_CONFERE_ANTES_DE_ENVIAR,
    CASO_CONFERE_TEMPLATE,
    CASO_CONVERSA_ALHEIA_COM_VISTA,
    CASO_FALHA_AO_CONFERIR,
    CASO_ULTIMA_VISTA_NA_CHAVE,
    CONVERSA_DE_OUTRO_CONTATO,
    CONVERSA_FICTICIA,
    CONVERSAS_ALHEIAS,
    INSTANTE_PADRAO,
    OUTRA_CONVERSA_FICTICIA,
    CasoDeContrato,
    MensagemEnviada,
    TransporteFalso,
    capacidades_completas,
    descricao_ficticia,
)
from contracts.fakes.canal import casos_de_contrato as casos_do_canal
from contracts.leitura import AutorDaMensagem, FalhaDeLeitura


def test_ultima_vista_nao_aparece_no_repr_nem_no_erro_do_envio() -> None:
    envio = Envio.model_validate(exemplos.ENVIO_COM_ULTIMA_VISTA)
    vista = exemplos.MENSAGEM_DO_CLIENTE["id"]
    assert envio.ultima_vista == vista
    assert vista not in repr(envio) + str(envio)
    invalidos: tuple[dict[str, Any], ...] = (
        exemplos.ENVIO_COM_ULTIMA_VISTA | {"ultima_vista": "vista secreta"},
        exemplos_canal.ENVIO_TEXTO | {"ultima_vista": "vista-secreta"},
    )
    for payload in invalidos:
        with pytest.raises(ValidationError) as erro:
            Envio.model_validate(payload)
        assert "secreta" not in str(erro.value) + repr(erro.value)


@pytest.mark.parametrize("valor", [None, False, True])
def test_capacidade_de_conferir_vai_e_volta(valor: bool | None) -> None:
    capacidades = CapacidadesDoCanal.model_validate(
        exemplos_canal.CAPACIDADES_WHATSAPP | {"confere_antes_de_enviar": valor}
    )
    assert capacidades.confere_antes_de_enviar is valor


def _armar_recusa(impl: TransporteFalso) -> None:
    impl.programar_falha(RecusadoPeloProvedor("429", definitivo=False))


def _casos(**ganchos: Any) -> dict[str, CasoDeContrato]:
    todos: dict[str, Any] = {
        "provocar_recusa_transitoria": _armar_recusa,
        "chegar_mensagem": TransporteFalso.chega_mensagem,
    }
    casos = casos_do_canal(
        relogio=lambda: INSTANTE_PADRAO,
        conversa=CONVERSA_FICTICIA,
        outra_conversa=OUTRA_CONVERSA_FICTICIA,
        conversas_alheias=CONVERSAS_ALHEIAS,
        **(todos | ganchos),
    )
    return {caso.nome: caso for caso in casos}


def _reprovacao(caso: CasoDeContrato, impl: ChannelTransport) -> str | None:
    """Por que a implementação não passa no caso, ou ``None`` se passa."""
    try:
        caso.verificar(caso.executar(impl))
    except AssertionError as erro:
        return str(erro)
    return None


CONFERE = descricao_ficticia(
    capacidades=capacidades_completas().model_copy(update={"confere_antes_de_enviar": True})
)
MUDOU = RecusadoPeloProvedor(CODIGO_CONVERSA_MUDOU, definitivo=True)


class _OlhaSoAMaisNova(TransporteFalso):
    """A saudação automática depois da mensagem do cliente a esconde."""

    def _conferir_ultima_vista(self, envio: Envio) -> None:
        assert envio.conversa is not None
        if self.mensagens[envio.conversa.id][-1][1] in (
            AutorDaMensagem.CLIENTE,
            AutorDaMensagem.HUMANO,
        ):
            super()._conferir_ultima_vista(envio)


class _ComparaPelaOrdemDoId(TransporteFalso):
    """Procura só ids maiores que o da última vista: não nota que ela não está na conversa."""

    def _conferir_ultima_vista(self, envio: Envio) -> None:
        assert envio.conversa is not None and envio.ultima_vista is not None
        for id_mensagem, autor in self.mensagens[envio.conversa.id]:
            if id_mensagem > envio.ultima_vista and autor in (
                AutorDaMensagem.CLIENTE,
                AutorDaMensagem.HUMANO,
            ):
                raise MUDOU


class _HumanoNaoConta(TransporteFalso):
    def _conferir_ultima_vista(self, envio: Envio) -> None:
        originais = self.mensagens
        self.mensagens = {
            conversa: [m for m in mensagens if m[1] is not AutorDaMensagem.HUMANO]
            for conversa, mensagens in originais.items()
        }
        try:
            super()._conferir_ultima_vista(envio)
        finally:
            self.mensagens = originais


class _ContaOProprioBot(TransporteFalso):
    def _conferir_ultima_vista(self, envio: Envio) -> None:
        super()._conferir_ultima_vista(envio)
        assert envio.conversa is not None
        if self.mensagens[envio.conversa.id][-1][1] is AutorDaMensagem.BOT:
            raise MUDOU


class _RecusaTransitoria(TransporteFalso):
    def _conferir_ultima_vista(self, envio: Envio) -> None:
        try:
            super()._conferir_ultima_vista(envio)
        except RecusadoPeloProvedor:
            raise RecusadoPeloProvedor(CODIGO_CONVERSA_MUDOU, definitivo=False) from None


class _ConfereAntesDaChave(TransporteFalso):
    """A repetição de um envio concluído vira recusa: o core refaria uma resposta já entregue."""

    def enviar(self, envio: Envio) -> Recibo:
        self._conferir_ultima_vista(envio)
        return super().enviar(envio)


class _ConfereUmaVezPorChave(TransporteFalso):
    """Lembra que a chave já passou na conferência: a tentativa depois do 429 não confere."""

    def _conferir_ultima_vista(self, envio: Envio) -> None:
        conferidas: set[str] = self.__dict__.setdefault("conferidas", set())
        if envio.chave_idempotencia not in conferidas:
            super()._conferir_ultima_vista(envio)
            conferidas.add(envio.chave_idempotencia)


class _LembraAChaveAntesDeConferir(TransporteFalso):
    """A leitura falha, um humano responde, e a nova tentativa da chave envia sem conferir."""

    def _conferir_ultima_vista(self, envio: Envio) -> None:
        vistas: set[str] = self.__dict__.setdefault("vistas", set())
        if envio.chave_idempotencia not in vistas:
            vistas.add(envio.chave_idempotencia)
            super()._conferir_ultima_vista(envio)


class _SoLeAPaginaQuandoPrecisa(TransporteFalso):
    """Correto: se a mais nova é a própria última vista, nada mudou e não há o que ler."""

    def _conferir_ultima_vista(self, envio: Envio) -> None:
        assert envio.conversa is not None
        mensagens = self.mensagens.get(envio.conversa.id, [])
        if not mensagens or mensagens[-1][0] != envio.ultima_vista:
            super()._conferir_ultima_vista(envio)


class _FalhaAoConferirVirouNaoMudou(TransporteFalso):
    def _conferir_ultima_vista(self, envio: Envio) -> None:
        try:
            super()._conferir_ultima_vista(envio)
        except RecusadoPeloProvedor as recusa:
            if recusa.definitivo:
                raise


class _FalhaDeLeituraEscapa(TransporteFalso):
    """Quem chama a toma por resultado desconhecido, e a resposta fica presa na reconciliação."""

    def _conferir_ultima_vista(self, envio: Envio) -> None:
        try:
            super()._conferir_ultima_vista(envio)
        except RecusadoPeloProvedor as recusa:
            if recusa.definitivo:
                raise
            raise FalhaDeLeitura(recusa.codigo, definitiva=False) from None


class _ImpressaoSemVista(TransporteFalso):
    def _impressao(self, envio: Envio) -> str:
        return super()._impressao(envio.model_copy(update={"ultima_vista": None}))


class _SoConfereTexto(TransporteFalso):
    def _conferir_ultima_vista(self, envio: Envio) -> None:
        if isinstance(envio.conteudo, Texto):
            super()._conferir_ultima_vista(envio)


class _ConfereAntesDaConversa(TransporteFalso):
    """Esconde o risco à LGPD: a conversa trocada vira um ``conversa_mudou`` comum."""

    def _conferir_conversa(self, envio: Envio) -> None:
        self._conferir_ultima_vista(envio)
        super()._conferir_conversa(envio)


class _EnviaERecusa(TransporteFalso):
    """Confere depois do POST: a recusa mente que nada foi enviado."""

    def _conferir_ultima_vista(self, envio: Envio) -> None:
        try:
            super()._conferir_ultima_vista(envio)
        except RecusadoPeloProvedor:
            self._entregar(MensagemEnviada(envio, self._novo_id_externo(), confirmada=False))
            raise


@pytest.mark.parametrize(
    ("quebrado", "caso"),
    [
        (_OlhaSoAMaisNova, CASO_CONFERE_ANTES_DE_ENVIAR),
        (_ComparaPelaOrdemDoId, CASO_CONFERE_ANTES_DE_ENVIAR),
        (_HumanoNaoConta, CASO_CONFERE_ANTES_DE_ENVIAR),
        (_ContaOProprioBot, CASO_CONFERE_ANTES_DE_ENVIAR),
        (_RecusaTransitoria, CASO_CONFERE_ANTES_DE_ENVIAR),
        (_EnviaERecusa, CASO_CONFERE_ANTES_DE_ENVIAR),
        (_ConfereUmaVezPorChave, CASO_CONFERE_A_CADA_TENTATIVA),
        (_LembraAChaveAntesDeConferir, CASO_FALHA_AO_CONFERIR),
        (_FalhaAoConferirVirouNaoMudou, CASO_FALHA_AO_CONFERIR),
        (_FalhaDeLeituraEscapa, CASO_FALHA_AO_CONFERIR),
        (_ConfereAntesDaChave, CASO_ULTIMA_VISTA_NA_CHAVE),
        (_ImpressaoSemVista, CASO_ULTIMA_VISTA_NA_CHAVE),
        (_SoConfereTexto, CASO_CONFERE_TEMPLATE),
        (_ConfereAntesDaConversa, CASO_CONVERSA_ALHEIA_COM_VISTA),
    ],
)
def test_casos_da_conferencia_reprovam(quebrado: type[TransporteFalso], caso: str) -> None:
    assert _reprovacao(_casos()[caso], TransporteFalso(descricao=CONFERE)) is None
    assert _reprovacao(_casos()[caso], quebrado(descricao=CONFERE))


def test_quem_so_le_a_pagina_quando_precisa_passa() -> None:
    for caso in _casos().values():
        assert _reprovacao(caso, _SoLeAPaginaQuandoPrecisa(descricao=CONFERE)) is None


def test_reprovacao_mostra_o_tipo_da_saida_e_nao_o_valor() -> None:
    class PoeOIdNoCodigo(TransporteFalso):
        def _conferir_ultima_vista(self, envio: Envio) -> None:
            raise RecusadoPeloProvedor(f"mudou depois de {envio.ultima_vista}", definitivo=True)

    motivo = _reprovacao(_casos()[CASO_CONFERE_ANTES_DE_ENVIAR], PoeOIdNoCodigo(descricao=CONFERE))
    assert motivo is not None and "recusa definitiva" in motivo
    assert "mensagem-0001" not in motivo


def test_canal_que_so_admite_template_tambem_e_conferido() -> None:
    politica = PoliticaDeEnvio(
        fora_da_janela=ModoDeEnvio.SO_TEMPLATE, envio_proativo=ModoDeEnvio.SO_TEMPLATE
    )
    capacidades = CONFERE.capacidades.model_copy(update={"politica": politica})
    descricao = CONFERE.model_copy(update={"capacidades": capacidades})
    for caso in _casos().values():
        assert _reprovacao(caso, TransporteFalso(descricao=descricao)) is None
    caso = _casos()[CASO_CONFERE_ANTES_DE_ENVIAR]
    assert _reprovacao(caso, _HumanoNaoConta(descricao=descricao))


class _SemOsMetodosDoFake:
    """Um conector real: declara a conferência e não tem ``enviadas`` nem ``programar_*``."""

    def __init__(self) -> None:
        self.interno = TransporteFalso(descricao=CONFERE)

    def descrever(self) -> DescricaoDoCanal:
        return self.interno.descrever()

    def enviar(self, envio: Envio) -> Recibo:
        return self.interno.enviar(envio)


GANCHOS_DO_CONECTOR: dict[str, Any] = {
    "provocar_recusa_transitoria": lambda impl: _armar_recusa(impl.interno),
    "chegar_mensagem": lambda impl, conversa, autor: impl.interno.chega_mensagem(conversa, autor),
    "provocar_falha_ao_conferir": lambda impl: impl.interno.programar_falha_ao_conferir(),
    "contar_enviadas": lambda impl: len(impl.interno.enviadas),
}


def test_conector_que_passa_os_ganchos_passa() -> None:
    for caso in _casos(**GANCHOS_DO_CONECTOR).values():
        assert _reprovacao(caso, _SemOsMetodosDoFake()) is None


@pytest.mark.parametrize(
    ("falta", "caso"),
    [
        ("chegar_mensagem", CASO_CONFERE_ANTES_DE_ENVIAR),
        ("contar_enviadas", CASO_CONFERE_ANTES_DE_ENVIAR),
        ("provocar_falha_ao_conferir", CASO_FALHA_AO_CONFERIR),
        ("provocar_recusa_transitoria", CASO_CONFERE_A_CADA_TENTATIVA),
    ],
)
@pytest.mark.filterwarnings("ignore::contracts.fakes.canal.CasosDeNovaTentativaNaoExercitados")
def test_gancho_que_falta_reprova_e_diz_qual(falta: str, caso: str) -> None:
    ganchos = {nome: gancho for nome, gancho in GANCHOS_DO_CONECTOR.items() if nome != falta}
    if falta in ("chegar_mensagem", "provocar_recusa_transitoria"):
        ganchos[falta] = None
    assert falta in (_reprovacao(_casos(**ganchos)[caso], _SemOsMetodosDoFake()) or "")


def test_falha_transitoria_permite_repetir_a_chave_e_confere_de_novo() -> None:
    fake = TransporteFalso(descricao=CONFERE)
    vista = fake.chega_mensagem(CONVERSA_FICTICIA, AutorDaMensagem.CLIENTE)
    conversa = {"canal": exemplos_canal.CANAL, "id": CONVERSA_FICTICIA}
    envio = Envio.model_validate(
        exemplos_canal.ENVIO_TEXTO | {"conversa": conversa, "ultima_vista": vista}
    )
    fake.programar_falha(RecusadoPeloProvedor("conferencia-indisponivel", definitivo=False))
    with pytest.raises(RecusadoPeloProvedor, match="conferencia-indisponivel"):
        fake.enviar(envio)
    fake.chega_mensagem(CONVERSA_FICTICIA, AutorDaMensagem.CLIENTE)
    with pytest.raises(RecusadoPeloProvedor, match=CODIGO_CONVERSA_MUDOU):
        fake.enviar(envio)
    assert fake.enviadas == []


def test_envio_feito_entra_na_conversa_como_mensagem_do_bot() -> None:
    fake = TransporteFalso()
    conversa = {"canal": exemplos_canal.CANAL, "id": CONVERSA_FICTICIA}
    recibo = fake.enviar(Envio.model_validate(exemplos_canal.ENVIO_TEXTO | {"conversa": conversa}))
    assert recibo.status is DeliveryStatus.ENVIADA
    assert fake.mensagens == {CONVERSA_FICTICIA: [(recibo.id_externo, AutorDaMensagem.BOT)]}


def test_conversa_alheia_com_ultima_vista_mantem_o_codigo_da_conversa() -> None:
    fake = TransporteFalso(descricao=CONFERE)
    conversa = {"canal": exemplos_canal.CANAL, "id": CONVERSA_DE_OUTRO_CONTATO}
    envio = exemplos_canal.ENVIO_TEXTO | {"conversa": conversa, "ultima_vista": "mensagem-0001"}
    with pytest.raises(RecusadoPeloProvedor, match=CODIGO_CONVERSA_DE_OUTRO_CONTATO):
        fake.enviar(Envio.model_validate(envio))


def test_limite_mensagem_visivel_atras_da_ultima_vista_nao_e_detectada() -> None:
    """Documenta o limite do item 8: quem recupera a mensagem atrasada é a varredura."""
    fake = TransporteFalso(descricao=CONFERE)
    vista = fake.chega_mensagem(CONVERSA_FICTICIA, AutorDaMensagem.CLIENTE)
    fake.mensagens[CONVERSA_FICTICIA].insert(0, ("eco-atrasado", AutorDaMensagem.HUMANO))
    conversa = {"canal": exemplos_canal.CANAL, "id": CONVERSA_FICTICIA}
    envio = exemplos_canal.ENVIO_TEXTO | {"conversa": conversa, "ultima_vista": vista}
    assert isinstance(fake.enviar(Envio.model_validate(envio)), Recibo)


def test_codigo_da_conversa_que_mudou_cabe_no_formato_da_outbox() -> None:
    assert re.fullmatch(r"[a-z_]+", CODIGO_CONVERSA_MUDOU)
