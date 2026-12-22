"""Aceite da C0.19 (ADR-110): leitura de conversas e conferência antes do envio.

Escrito antes do contrato. Diz o que os consumidores (X0.7, C0.20 e C0.21) precisam que valha; não
apague, pule nem afrouxe nenhum destes testes para fazê-los passar.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from contracts.canal import (
    CODIGO_CONVERSA_MUDOU,
    CanalDivergente,
    CapacidadesDoCanal,
    ChaveDeIdempotenciaReutilizada,
    ConteudoNaoSuportado,
    ConversaNoCanal,
    Envio,
    ErroDeCanal,
    Recibo,
    RecusadoPeloProvedor,
)
from contracts.classificacao import ClasseDeDado, classe_do_campo
from contracts.examples import canal as exemplos_canal
from contracts.examples import interpretacao as exemplos_interpretacao
from contracts.fakes import leitura as fake_leitura
from contracts.fakes.canal import (
    CASO_CONFERE_ANTES_DE_ENVIAR,
    CASO_SEM_CONFERENCIA_DECLARADA,
    CONVERSA_FICTICIA,
    CONVERSAS_ALHEIAS,
    OUTRA_CONVERSA_FICTICIA,
    TransporteFalso,
    capacidades_completas,
    casos_de_contrato,
    descricao_ficticia,
)
from contracts.interpretacao import MensagemRecebida
from contracts.leitura import (
    AutorDaMensagem,
    FalhaDeLeitura,
    LeitorDeConversas,
    MensagemLida,
    PaginaDeMensagens,
)

AGORA = datetime.fromisoformat(exemplos_canal.INSTANTE_DO_ENVIO)
CONTATO = "contato-provedor-0001"


def _erro(acao: Callable[[], Any]) -> Exception:
    with pytest.raises(Exception) as capturado:
        acao()
    return capturado.value


# --- compatível com o v1 -------------------------------------------------------------------------


def test_mensagem_e_envio_sem_os_campos_novos_continuam_validos() -> None:
    mensagem = MensagemRecebida.model_validate(exemplos_interpretacao.MENSAGEM)
    envio = Envio.model_validate(exemplos_canal.ENVIO_TEXTO)
    assert mensagem.contato is None
    assert envio.ultima_vista is None
    assert capacidades_completas().confere_antes_de_enviar is None


def test_contato_para_responder_nao_substitui_o_remetente() -> None:
    mensagem = MensagemRecebida.model_validate(
        exemplos_interpretacao.MENSAGEM | {"contato": CONTATO}
    )
    assert mensagem.contato == CONTATO
    assert mensagem.remetente == exemplos_interpretacao.MENSAGEM["remetente"]


def test_ultima_vista_exige_a_conversa_do_envio() -> None:
    with pytest.raises(ValidationError):
        Envio.model_validate(exemplos_canal.ENVIO_TEXTO | {"ultima_vista": "mensagem-0001"})


# --- dado pessoal --------------------------------------------------------------------------------


def test_ids_de_contato_e_de_mensagem_sao_pessoais_e_nao_aparecem() -> None:
    assert classe_do_campo(MensagemRecebida, "contato") is ClasseDeDado.PESSOAL
    assert classe_do_campo(Envio, "ultima_vista") is ClasseDeDado.PESSOAL
    assert classe_do_campo(MensagemLida, "id") is ClasseDeDado.PESSOAL
    lida = MensagemLida(id="mensagem-secreta", autor=AutorDaMensagem.HUMANO, escrita_em=AGORA)
    pagina = PaginaDeMensagens(itens=(lida,))
    for valor in (lida, pagina):
        assert "mensagem-secreta" not in repr(valor) + str(valor)
    for acao in (
        lambda: MensagemLida(id="mensagem secreta", autor=AutorDaMensagem.HUMANO, escrita_em=AGORA),
        lambda: MensagemRecebida.model_validate(
            exemplos_interpretacao.MENSAGEM | {"contato": "contato secreto"}
        ),
    ):
        erro = _erro(acao)
        assert "secret" not in str(erro) + repr(erro)


def test_so_mensagem_de_cliente_traz_conteudo_e_a_hora_tem_fuso() -> None:
    recebida = MensagemRecebida.model_validate(exemplos_interpretacao.MENSAGEM)
    MensagemLida(id="1", autor=AutorDaMensagem.CLIENTE, escrita_em=AGORA, recebida=recebida)
    for autor in set(AutorDaMensagem) - {AutorDaMensagem.CLIENTE}:
        with pytest.raises(ValidationError):
            MensagemLida(id="1", autor=autor, escrita_em=AGORA, recebida=recebida)
    with pytest.raises(ValidationError):
        MensagemLida(id="1", autor=AutorDaMensagem.CLIENTE, escrita_em=AGORA)
    with pytest.raises(ValidationError):
        MensagemLida(id="1", autor=AutorDaMensagem.BOT, escrita_em=AGORA.replace(tzinfo=None))


# --- conferência antes do envio ------------------------------------------------------------------


def _transporte(confere: bool | None = True) -> TransporteFalso:
    capacidades = capacidades_completas().model_copy(update={"confere_antes_de_enviar": confere})
    return TransporteFalso(
        descricao=descricao_ficticia(capacidades=capacidades), relogio=lambda: AGORA
    )


def _envio(transporte: TransporteFalso, vista: str | None, chave: str = "op-0001") -> Envio:
    canal = transporte.descrever().canal
    return Envio.model_validate(
        exemplos_canal.ENVIO_TEXTO
        | {
            "chave_idempotencia": chave,
            "conversa": ConversaNoCanal(canal=canal, id=CONVERSA_FICTICIA),
            "ultima_vista": vista,
        }
    )


def test_envia_quando_nada_mudou_e_a_repeticao_devolve_o_mesmo_recibo() -> None:
    transporte = _transporte()
    vista = transporte.chega_mensagem(CONVERSA_FICTICIA, AutorDaMensagem.CLIENTE)
    envio = _envio(transporte, vista)
    recibo = transporte.enviar(envio)
    transporte.chega_mensagem(CONVERSA_FICTICIA, AutorDaMensagem.CLIENTE)
    assert transporte.enviar(envio) == recibo  # chave já concluída: não confere nem envia
    assert len(transporte.enviadas) == 1


@pytest.mark.parametrize("autor", [AutorDaMensagem.CLIENTE, AutorDaMensagem.HUMANO])
def test_conversa_que_mudou_e_recusa_definitiva_sem_nada_sair(autor: AutorDaMensagem) -> None:
    transporte = _transporte()
    vista = transporte.chega_mensagem(CONVERSA_FICTICIA, AutorDaMensagem.CLIENTE)
    transporte.chega_mensagem(CONVERSA_FICTICIA, autor)
    # A saudação que vem depois não esconde a mensagem que mudou a conversa.
    transporte.chega_mensagem(CONVERSA_FICTICIA, AutorDaMensagem.AUTOMATICA)
    with pytest.raises(RecusadoPeloProvedor) as recusa:
        transporte.enviar(_envio(transporte, vista))
    assert (recusa.value.codigo, recusa.value.definitivo) == (CODIGO_CONVERSA_MUDOU, True)
    assert transporte.enviadas == []


@pytest.mark.parametrize("autor", [AutorDaMensagem.AUTOMATICA, AutorDaMensagem.BOT])
def test_mensagem_automatica_ou_do_bot_nao_muda_a_conversa(autor: AutorDaMensagem) -> None:
    transporte = _transporte()
    vista = transporte.chega_mensagem(CONVERSA_FICTICIA, AutorDaMensagem.CLIENTE)
    transporte.chega_mensagem(CONVERSA_FICTICIA, autor)
    assert isinstance(transporte.enviar(_envio(transporte, vista)), Recibo)


def test_ultima_vista_que_a_conversa_nao_tem_mais_e_conversa_que_mudou() -> None:
    transporte = _transporte()
    transporte.chega_mensagem(CONVERSA_FICTICIA, AutorDaMensagem.CLIENTE)
    with pytest.raises(RecusadoPeloProvedor, match=CODIGO_CONVERSA_MUDOU):
        transporte.enviar(_envio(transporte, "mensagem-que-sumiu"))


def test_ultima_vista_faz_parte_do_envio_registrado() -> None:
    transporte = _transporte()
    vista = transporte.chega_mensagem(CONVERSA_FICTICIA, AutorDaMensagem.CLIENTE)
    transporte.enviar(_envio(transporte, vista))
    for outra in ("mensagem-outra", None):
        with pytest.raises(ChaveDeIdempotenciaReutilizada):
            transporte.enviar(_envio(transporte, outra))


@pytest.mark.parametrize("declarado", [None, False])
def test_canal_que_nao_confere_recusa_em_vez_de_ignorar(declarado: bool | None) -> None:
    transporte = _transporte(declarado)
    vista = transporte.chega_mensagem(CONVERSA_FICTICIA, AutorDaMensagem.CLIENTE)
    with pytest.raises(ConteudoNaoSuportado):
        transporte.enviar(_envio(transporte, vista))
    assert isinstance(transporte.enviar(_envio(transporte, None)), Recibo)


class _EnviaMesmoQueTenhaMudado(TransporteFalso):
    def _conferir_ultima_vista(self, envio: Envio) -> None:
        return None


class _ContaAutomatica(TransporteFalso):
    """Recusa também por saudação automática: o cliente ficaria sem resposta."""

    def _conferir_ultima_vista(self, envio: Envio) -> None:
        vista = envio.ultima_vista
        conversa = envio.conversa
        if vista is None or conversa is None:
            return
        if self.mensagens[conversa.id][-1][0] != vista:
            raise RecusadoPeloProvedor(CODIGO_CONVERSA_MUDOU, definitivo=True)


def _casos_do_canal(**ganchos: Any) -> dict[str, Any]:
    casos = casos_de_contrato(
        relogio=lambda: AGORA,
        provocar_recusa_transitoria=lambda impl: impl.programar_falha(
            RecusadoPeloProvedor("429", definitivo=False)
        ),
        conversa=CONVERSA_FICTICIA,
        outra_conversa=OUTRA_CONVERSA_FICTICIA,
        conversas_alheias=CONVERSAS_ALHEIAS,
        **ganchos,
    )
    return {caso.nome: caso for caso in casos}


def _chega(impl: TransporteFalso, conversa: str, autor: AutorDaMensagem) -> str:
    return impl.chega_mensagem(conversa, autor)


@pytest.mark.parametrize("confere", [None, True])
def test_fake_passa_em_todos_os_casos_nos_dois_modos(confere: bool | None) -> None:
    for caso in _casos_do_canal(chegar_mensagem=_chega).values():
        caso.verificar(caso.executar(_transporte(confere)))


@pytest.mark.parametrize("quebrado", [_EnviaMesmoQueTenhaMudado, _ContaAutomatica])
def test_casos_reprovam_transporte_que_confere_errado(quebrado: type[TransporteFalso]) -> None:
    caso = _casos_do_canal(chegar_mensagem=_chega)[CASO_CONFERE_ANTES_DE_ENVIAR]
    impl = quebrado(descricao=_transporte().descrever(), relogio=lambda: AGORA)
    with pytest.raises(AssertionError):
        caso.verificar(caso.executar(impl))


def test_quem_declara_a_conferencia_sem_o_gancho_reprova_em_vez_de_passar_sem_testar() -> None:
    caso = _casos_do_canal()[CASO_CONFERE_ANTES_DE_ENVIAR]
    with pytest.raises(AssertionError, match="chegar_mensagem"):
        caso.verificar(caso.executar(_transporte()))


def test_caso_reprova_quem_ignora_a_ultima_vista_sem_declarar() -> None:
    class Ignora(TransporteFalso):
        def enviar(self, envio: Envio) -> Recibo:
            return super().enviar(envio.model_copy(update={"ultima_vista": None}))

    caso = _casos_do_canal()[CASO_SEM_CONFERENCIA_DECLARADA]
    with pytest.raises(AssertionError):
        caso.verificar(
            caso.executar(Ignora(descricao=_transporte(None).descrever(), relogio=lambda: AGORA))
        )


# --- leitura de conversas ------------------------------------------------------------------------


def _casos_da_leitura() -> list[Any]:
    return fake_leitura.casos_de_contrato(fake_leitura.cenario_ficticio())


def _reprovados(fabrica: Callable[[], LeitorDeConversas]) -> set[str]:
    nomes = set()
    for caso in _casos_da_leitura():
        try:
            caso.verificar(caso.executar(fabrica()))
        except AssertionError:
            nomes.add(caso.nome)
    return nomes


def test_fake_de_leitura_passa_e_cumpre_o_protocolo() -> None:
    assert isinstance(fake_leitura.LeitorFalso(), LeitorDeConversas)
    assert _reprovados(fake_leitura.LeitorFalso) == set()


def test_cenario_tem_mais_de_uma_pagina_e_todos_os_autores() -> None:
    cenario = fake_leitura.cenario_ficticio()
    leitor = fake_leitura.LeitorFalso()
    primeira = leitor.ler_mensagens(cenario.conversa)
    assert primeira.proxima is not None
    assert {m.autor for m in cenario.mensagens} == set(AutorDaMensagem)
    # Da mais nova para a mais antiga, sem buraco entre páginas.
    assert primeira.itens == cenario.mensagens[: len(primeira.itens)]


class _PulaEntrePaginas(fake_leitura.LeitorFalso):
    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        pagina = super().ler_mensagens(conversa, cursor)
        return pagina if cursor is None else pagina.model_copy(update={"itens": pagina.itens[1:]})


class _TrocaOAutor(fake_leitura.LeitorFalso):
    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        pagina = super().ler_mensagens(conversa, cursor)
        itens = tuple(
            m.model_copy(update={"autor": AutorDaMensagem.BOT})
            if m.autor is AutorDaMensagem.HUMANO
            else m
            for m in pagina.itens
        )
        return pagina.model_copy(update={"itens": itens})


class _HoraDaLeitura(fake_leitura.LeitorFalso):
    """Põe a hora em que leu no lugar da hora em que a mensagem foi escrita."""

    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        pagina = super().ler_mensagens(conversa, cursor)
        agora = datetime.now(UTC)
        return pagina.model_copy(
            update={
                "itens": tuple(m.model_copy(update={"escrita_em": agora}) for m in pagina.itens)
            }
        )


class _FalhaViraVazio(fake_leitura.LeitorFalso):
    """O erro perigoso: a leitura falha e o core acha que não havia mensagem."""

    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        try:
            return super().ler_mensagens(conversa, cursor)
        except FalhaDeLeitura:
            return PaginaDeMensagens(itens=())


class _ListagemEngoleFalha(fake_leitura.LeitorFalso):
    def listar_alteradas(self, desde: datetime, cursor: str | None = None) -> Any:
        try:
            return super().listar_alteradas(desde, cursor)
        except FalhaDeLeitura:
            return super().listar_alteradas(desde + timedelta(days=3650))


class _EsqueceQuemEspera(fake_leitura.LeitorFalso):
    def listar_em_espera(self, cursor: str | None = None) -> Any:
        pagina = super().listar_em_espera(cursor)
        return pagina.model_copy(update={"itens": pagina.itens[1:]})


class _LeOutroCanal(fake_leitura.LeitorFalso):
    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        propria = fake_leitura.cenario_ficticio().conversa.canal
        return super().ler_mensagens(conversa.model_copy(update={"canal": propria}), cursor)


@pytest.mark.parametrize(
    "quebrado",
    [
        _PulaEntrePaginas,
        _TrocaOAutor,
        _HoraDaLeitura,
        _FalhaViraVazio,
        _ListagemEngoleFalha,
        _EsqueceQuemEspera,
        _LeOutroCanal,
    ],
)
def test_casos_reprovam_leitor_quebrado(quebrado: type[fake_leitura.LeitorFalso]) -> None:
    assert _reprovados(quebrado)


def test_cenario_sem_o_que_os_casos_precisam_falha_fechado() -> None:
    cenario = fake_leitura.cenario_ficticio()
    so_bot = tuple(m for m in cenario.mensagens if m.autor is AutorDaMensagem.BOT)
    with pytest.raises(ValueError):
        fake_leitura.casos_de_contrato(replace(cenario, mensagens=so_bot))


def test_falha_de_leitura_e_erro_de_canal_sem_dado_e_diz_se_so_o_operador_resolve() -> None:
    falha = FalhaDeLeitura("credencial-recusada", definitiva=True)
    assert isinstance(falha, ErroDeCanal)
    assert not isinstance(falha, CanalDivergente)
    assert (falha.codigo, falha.definitiva) == ("credencial-recusada", True)


def test_capacidade_nova_e_opcional_nos_canais_ja_declarados() -> None:
    for payload in (exemplos_canal.CAPACIDADES_WHATSAPP, exemplos_canal.CAPACIDADES_SITE):
        assert CapacidadesDoCanal.model_validate(payload).confere_antes_de_enviar is None
