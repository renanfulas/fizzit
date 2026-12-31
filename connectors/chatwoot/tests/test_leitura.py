"""Leitura de conversas do Chatwoot: contrato, paginação, autor e cada falha (ADR-110)."""

from __future__ import annotations

import logging
import traceback
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from connectors._testing.contract import verificar_contrato
from connectors.chatwoot.client import CAMPO_DO_MARCADOR, ChatwootClient
from connectors.chatwoot.leitura import LeitorChatwoot
from connectors.chatwoot.tests.simulado import (
    ATENDENTE,
    CAIXA,
    DO_FIZZIT,
    FALHAS,
    INICIO,
    OUTRA_CAIXA,
    RESOLVIDA_POR,
    TELEFONE,
    ChatwootSimulado,
    Falha,
    Resposta,
    com_status,
    em,
    sem_resposta,
)
from contracts.canal import CODIGO_CONVERSA_INEXISTENTE, CanalRef, ConversaNoCanal
from contracts.fakes.leitura import CenarioDeLeitura, casos_de_contrato
from contracts.interpretacao import MensagemRecebida
from contracts.leitura import (
    AutorDaMensagem,
    ConversaLida,
    Encerramento,
    FalhaDeLeitura,
    MensagemLida,
    PaginaDeConversas,
)

CANAL = CanalRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="canal-0001")
MARCADOR = "fz-" + "a" * 43
CLIENTE, HUMANO = AutorDaMensagem.CLIENTE, AutorDaMensagem.HUMANO
BOT, AUTOMATICA = AutorDaMensagem.BOT, AutorDaMensagem.AUTOMATICA


def leitor(chatwoot: ChatwootSimulado, **opcoes: Any) -> LeitorChatwoot:
    client = ChatwootClient("https://chatwoot.example.com", "1", "token-ficticio", abrir=chatwoot)
    return LeitorChatwoot(client, CANAL, inbox_id=str(CAIXA), **opcoes)


def ref(ident: int | str) -> ConversaNoCanal:
    return ConversaNoCanal(canal=CANAL, id=str(ident))


@pytest.fixture
def chatwoot() -> ChatwootSimulado:
    simulado = ChatwootSimulado()
    simulado.abrir(1, hora=INICIO)
    return simulado


# Contrato ------------------------------------------------------------------------------------


NAO_FOI_PESSOA = {
    "tempo em dias": "A conversa foi marcada como resolvida pelo sistema por ter 5 dias de "
    "inatividade",
    "tempo em inglês": "Conversation was marked resolved by system due to 1 hours of inactivity",
    "tempo em espanhol": "La conversación fue marcada por el sistema debido a 2 días de "
    "inactividad",
    "regra de automação": "Conversa foi marcada como resolvida por Sistema de Automação",
    "contato": "A conversa foi resolvida por Atendente teste",
    "o próprio Fizzit": RESOLVIDA_POR.format("Fizzit Teste"),
    "nome não reconhecido": RESOLVIDA_POR.format("Pessoa Removida"),
    "robô que contém o nome": RESOLVIDA_POR.format("Atendente Teste Virtual"),
    "Captain por inatividade": RESOLVIDA_POR.format("Atendente Teste") + " por inatividade",
    "Captain com motivo": RESOLVIDA_POR.format("Assistente") + " (agradeceu a Atendente Teste)",
    "Captain por ferramenta": "Conversation was marked resolved by Captain: thanked "
    "Atendente Teste",
    "nome depois de outra frase": "Atendente Teste: " + RESOLVIDA_POR.format("Atendente Teste"),
}


def _povoar(chatwoot: ChatwootSimulado) -> CenarioDeLeitura:
    """Vinte e oito conversas e uma com mais de uma página de mensagens."""
    esperadas: list[MensagemLida] = []
    encerradas: list[tuple[str, int]] = []  # id do registro e mensagens que já existiam

    def encerrar(registro: dict[str, Any]) -> None:
        encerradas.append((str(registro["id"]), len(esperadas)))

    def anotar(m: dict[str, Any], autor: AutorDaMensagem, escrita: float | None = None) -> None:
        recebida = None
        if autor is CLIENTE:
            recebida = MensagemRecebida(
                conversa="1",
                remetente=TELEFONE,
                id_mensagem=m["source_id"] or str(m["id"]),
                texto=m["content"],
                contato="9001",
            )
        esperadas.insert(
            0,
            MensagemLida(
                id=str(m["id"]),
                autor=autor,
                escrita_em=em(m["created_at"] if escrita is None else escrita),
                recebida=recebida,
            ),
        )

    chatwoot.abrir(1, hora=INICIO)
    hora = INICIO
    for n in range(20):
        hora += 10
        anotar(chatwoot.do_cliente(1, hora, content=f"Pergunta {n}"), CLIENTE)
        if n == 1:  # o que não é pessoa, na parte antiga da conversa
            for texto in NAO_FOI_PESSOA.values():
                chatwoot.resolver(1, hora + 1, texto)
        if n == 3:  # no meio da segunda página
            encerrar(chatwoot.resolver(1, hora + 1))
            chatwoot.resolver(1, hora + 2, "Conversa foi reaberta por Atendente Teste", "open")
    anotar(chatwoot.do_cliente(1, hora + 1, content=None), CLIENTE)
    anotar(chatwoot.do_cliente(1, hora + 2, source_id=None), CLIENTE)
    do_bot = {"sender": ATENDENTE, "content_attributes": {CAMPO_DO_MARCADOR: MARCADOR}}
    anotar(chatwoot.escrever(1, hora + 3, **do_bot), BOT)
    chatwoot.escrever(1, hora + 4, sender=ATENDENTE, private=True)  # nota interna
    chatwoot.escrever(1, hora + 5, message_type=2, content="Conversa atribuída")
    anotar(chatwoot.escrever(1, hora + 6, sender=ATENDENTE), HUMANO)
    # Resposta pelo celular: sem remetente e escrita antes da vizinha mais antiga.
    atrasada = chatwoot.escrever(
        1,
        hora + 7,
        content_attributes={"external_echo": True, "external_created_at": hora - 60},
    )
    anotar(atrasada, HUMANO, hora - 60)
    anotar(chatwoot.do_cliente(1, hora + 8), CLIENTE)
    anotar(chatwoot.escrever(1, hora + 9, message_type=3), AUTOMATICA)
    encerrar(chatwoot.resolver(1, hora + 10))

    for ident in range(2, 30):
        chatwoot.abrir(ident, hora=INICIO - 100 * ident)
        chatwoot.do_cliente(ident, INICIO - 100 * ident)
    chatwoot.abrir(50, hora=INICIO - 9000)
    chatwoot.do_cliente(50, INICIO - 9000)
    chatwoot.abrir(60, hora=INICIO + 5, caixa=OUTRA_CAIXA)
    chatwoot.do_cliente(60, INICIO + 5)

    def lida(ident: int) -> ConversaLida:
        conversa = chatwoot.conversas[ident]
        return ConversaLida(
            conversa=ref(ident),
            alterada_em=em(conversa["last_activity_at"]),
            esperando_desde=em(conversa["waiting_since"]),
        )

    dentro = [lida(ident) for ident in range(1, 30)]
    return CenarioDeLeitura(
        conversa=ref(1),
        encerramentos=tuple(
            Encerramento(id=ident, mais_novas=len(esperadas) - antes)
            for ident, antes in reversed(encerradas)
        ),
        mensagens=tuple(esperadas),
        sem_origem=str(atrasada["id"]),
        desde=em(INICIO - 2900),
        alteradas=tuple(dentro),
        em_espera=(lida(50), *reversed(dentro)),
        alheia=lida(60),
    )


@pytest.mark.parametrize("falha", FALHAS.values(), ids=FALHAS)
def test_passa_nos_casos_de_leitura_do_contrato(falha: Falha) -> None:
    cenario = _povoar(ChatwootSimulado())
    simulados: dict[int, ChatwootSimulado] = {}

    def novo() -> LeitorChatwoot:
        chatwoot = ChatwootSimulado()
        _povoar(chatwoot)
        criado = leitor(chatwoot)
        simulados[id(criado)] = chatwoot
        novo.vivos.append(criado)  # type: ignore[attr-defined]
        return criado

    novo.vivos = []  # type: ignore[attr-defined]
    verificar_contrato(
        novo,
        casos_de_contrato(cenario, lambda impl: simulados[id(impl)].falhas.append(falha)),
    )


# Conversas -----------------------------------------------------------------------------------


def _listagens(porta: LeitorChatwoot, desde: int) -> dict[str, Callable[[], PaginaDeConversas]]:
    return {
        "alteradas": lambda: porta.listar_alteradas(em(desde)),
        "em_espera": lambda: porta.listar_em_espera(),
    }


def _todas(ler: Callable[[str | None], Any]) -> list[Any]:
    itens: list[Any] = []
    cursor: str | None = None
    for _ in range(20):
        pagina = ler(cursor)
        itens += pagina.itens
        cursor = pagina.proxima
        if cursor is None:
            return itens
    raise AssertionError("a leitura não terminou")


@pytest.mark.parametrize("por_pagina", [1, 10, 25, 100])
def test_o_tamanho_da_pagina_do_chatwoot_nao_encurta_a_lista(por_pagina: int) -> None:
    """``CONVERSATION_RESULTS_PER_PAGE`` é da instalação: página curta não é o fim."""
    chatwoot = ChatwootSimulado()
    chatwoot.por_pagina = por_pagina
    for ident in range(1, 13):
        chatwoot.abrir(ident, hora=INICIO + ident)
        chatwoot.do_cliente(ident, INICIO + ident)
    porta = leitor(chatwoot)
    desde = em(INICIO)
    assert len(_todas(lambda c: porta.listar_alteradas(desde, c))) == 12
    assert len(_todas(porta.listar_em_espera)) == 12


def test_conversa_resolvida_ou_adiada_tambem_e_listada(chatwoot: ChatwootSimulado) -> None:
    chatwoot.conversas[1]["status"] = "resolved"
    chatwoot.abrir(2, hora=INICIO)
    chatwoot.conversas[2]["status"] = "snoozed"
    porta = leitor(chatwoot)
    assert len(_todas(lambda c: porta.listar_alteradas(em(INICIO), c))) == 2


def test_quem_nao_espera_fica_fora_da_lista_de_espera(chatwoot: ChatwootSimulado) -> None:
    chatwoot.do_cliente(1, INICIO + 1)
    chatwoot.escrever(1, INICIO + 2, message_type=3)
    porta = leitor(chatwoot)
    (espera,) = _todas(porta.listar_em_espera)
    assert espera.esperando_desde == em(INICIO + 1)  # a saudação não encerra a espera
    chatwoot.escrever(1, INICIO + 3, sender=ATENDENTE)
    assert _todas(porta.listar_em_espera) == []


def test_desde_com_fracao_inclui_a_conversa_daquele_segundo(chatwoot: ChatwootSimulado) -> None:
    chatwoot.conversas[1]["last_activity_at"] = INICIO + 0.7
    desde = em(INICIO) + timedelta(seconds=0.5)
    assert len(leitor(chatwoot).listar_alteradas(desde).itens) == 1


def test_desde_vale_em_qualquer_fuso_e_sem_fuso_e_erro(chatwoot: ChatwootSimulado) -> None:
    porta = leitor(chatwoot)
    local = em(INICIO).astimezone(timezone(timedelta(hours=-3)))
    assert len(porta.listar_alteradas(local).itens) == 1
    with pytest.raises(ValueError, match="fuso"):
        porta.listar_alteradas(datetime(2027, 1, 1))
    assert len(chatwoot.pedidos) == 1


def test_conversa_que_chega_no_meio_nao_omite_as_paradas() -> None:
    chatwoot = ChatwootSimulado()
    for ident in range(1, 51):
        chatwoot.abrir(ident, hora=INICIO + ident)
    novas = iter(range(100, 110))

    def chega() -> None:
        ident = next(novas)
        chatwoot.abrir(ident, hora=INICIO + 1000 + ident)

    chatwoot.ao_pedir = chega
    porta = leitor(chatwoot)
    lidas = {c.conversa.id for c in _todas(lambda c: porta.listar_alteradas(em(INICIO), c))}
    assert lidas >= {str(ident) for ident in range(1, 51)}


@pytest.mark.parametrize("listagem", ["alteradas", "em_espera"])
def test_textos_longos_dos_clientes_nao_derrubam_a_listagem(
    chatwoot: ChatwootSimulado, listagem: str
) -> None:
    """Cada conversa traz quatro vezes o texto da última mensagem: a página passa de 6 MB."""
    for ident in range(1, 26):
        chatwoot.abrir(ident, hora=INICIO)
        chatwoot.do_cliente(ident, INICIO + 1, content="\U0001f35e" * 16_384)
    assert len(_listagens(leitor(chatwoot), INICIO)[listagem]().itens) == 25


def test_numero_gigante_num_formulario_nao_deixa_a_caixa_ilegivel(
    chatwoot: ChatwootSimulado,
) -> None:
    """O Python recusa inteiro com mais de 4.300 dígitos, e a resposta inteira iria junto."""

    def abrir(request: urllib.request.Request, timeout: float) -> Resposta:
        return Resposta(chatwoot(request, timeout).read().replace(b'"NUMERO"', b"9" * 5000))

    chatwoot.do_cliente(1, INICIO + 1)
    chatwoot.abrir(2, hora=INICIO)
    chatwoot.do_cliente(2, INICIO + 1, content_attributes={"whatsapp_flow_response": "NUMERO"})
    client = ChatwootClient("https://chatwoot.example.com", "1", "token-ficticio", abrir=abrir)
    porta = LeitorChatwoot(client, CANAL, inbox_id=str(CAIXA))
    for ler in _listagens(porta, INICIO).values():
        assert {c.conversa.id for c in ler().itens} == {"1", "2"}
    (lida,) = porta.ler_mensagens(ref(2)).itens
    assert lida.autor is CLIENTE


@pytest.mark.parametrize("listagem", ["alteradas", "em_espera"])
def test_usuario_sem_acesso_a_caixa_e_falha_e_nao_lista_vazia(
    chatwoot: ChatwootSimulado, listagem: str
) -> None:
    """O Chatwoot devolve 200 com lista vazia ao usuário que não é da caixa."""
    porta = leitor(chatwoot)
    ler = _listagens(porta, INICIO)[listagem]
    chatwoot.caixas_visiveis = {OUTRA_CAIXA}
    with pytest.raises(FalhaDeLeitura) as erro:
        ler()
    assert erro.value.definitiva
    chatwoot.caixas_visiveis = {CAIXA}
    del chatwoot.conversas[1]
    assert ler().itens == ()  # com acesso e sem conversa, a lista é mesmo vazia


@pytest.mark.parametrize("falha", FALHAS.values(), ids=FALHAS)
def test_falha_ao_conferir_o_acesso_nao_vira_lista_vazia(falha: Falha) -> None:
    chatwoot = ChatwootSimulado()
    chatwoot.falhas = [None, falha]
    with pytest.raises(FalhaDeLeitura):
        leitor(chatwoot).listar_em_espera()
    assert chatwoot.pedidos == ["conversations", f"inboxes/{CAIXA}"]


def _pagina(conversas: list[dict[str, Any]], total: Any) -> Falha:
    corpo = {"data": {"meta": {"all_count": total}, "payload": conversas}}
    return lambda request: Resposta(corpo)


def _conversa(**campos: Any) -> dict[str, Any]:
    base = {"id": 1, "inbox_id": CAIXA, "last_activity_at": INICIO, "waiting_since": INICIO}
    return base | campos


@pytest.mark.parametrize(
    "resposta",
    [
        _pagina([], 3),
        _pagina([_conversa()], None),
        _pagina([_conversa(inbox_id=OUTRA_CAIXA)], 1),
        _pagina([_conversa(inbox_id=None)], 1),
        _pagina([_conversa(last_activity_at=0)], 1),
        _pagina([_conversa(last_activity_at="ontem")], 1),
        _pagina([_conversa(waiting_since=None)], 1),
        _pagina([_conversa(waiting_since=False)], 1),
        _pagina([_conversa(id=True)], 1),
        _pagina(
            [
                _conversa(id=1, last_activity_at=INICIO, waiting_since=INICIO + 9),
                _conversa(id=2, last_activity_at=INICIO + 9, waiting_since=INICIO),
            ],
            2,
        ),
        lambda request: Resposta({"data": {}}),
        lambda request: Resposta([]),
        lambda request: Resposta({}),
        lambda request: Resposta({"data": {"meta": {"all_count": 0}, "payload": {}}}),
    ],
    ids=[
        "vazia-com-total",
        "sem-total",
        "outra-caixa",
        "sem-caixa",
        "sem-hora",
        "hora-em-texto",
        "sem-espera",
        "espera-invalida",
        "id-invalido",
        "fora-de-ordem",
        "sem-pagina",
        "lista",
        "vazio",
        "payload-objeto",
    ],
)
def test_lista_que_nao_se_entende_e_falha(resposta: Falha) -> None:
    chatwoot = ChatwootSimulado()
    porta = leitor(chatwoot)
    chatwoot.falhas = [resposta, resposta]
    for ler in _listagens(porta, INICIO - 1).values():
        with pytest.raises(FalhaDeLeitura) as erro:
            ler()
        assert (erro.value.codigo, erro.value.definitiva) == ("resposta-ilegivel", False)


def test_ultima_pagina_vazia_antes_do_total_e_falha() -> None:
    chatwoot = ChatwootSimulado()
    chatwoot.falhas = [_pagina([_conversa()], 2), _pagina([], 2)]
    porta = leitor(chatwoot)
    primeira = porta.listar_alteradas(em(INICIO))
    with pytest.raises(FalhaDeLeitura):
        porta.listar_alteradas(em(INICIO), primeira.proxima)


# Mensagens -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("campos", "autor"),
    [
        ({"message_type": 0}, CLIENTE),
        ({"sender": ATENDENTE}, HUMANO),
        ({}, HUMANO),
        ({"content_attributes": {"external_echo": True}}, HUMANO),
        ({"content_attributes": None}, HUMANO),
        ({"sender": ATENDENTE, "content_attributes": {CAMPO_DO_MARCADOR: MARCADOR}}, BOT),
        ({"content_attributes": {CAMPO_DO_MARCADOR: MARCADOR}, "status": "failed"}, BOT),
        ({"sender": ATENDENTE, "content_attributes": {CAMPO_DO_MARCADOR: "outro"}}, HUMANO),
        ({"sender": ATENDENTE, "content_attributes": {CAMPO_DO_MARCADOR: 7}}, HUMANO),
        ({"sender": ATENDENTE, "content_attributes": {"deleted": True}}, HUMANO),
        ({"content_attributes": {"automation_rule_id": 5}}, AUTOMATICA),
        ({"sender": ATENDENTE, "content_attributes": {"automation_rule_id": 5}}, HUMANO),
        ({"message_type": 3}, AUTOMATICA),
        ({"message_type": 3, "content_attributes": {CAMPO_DO_MARCADOR: MARCADOR}}, AUTOMATICA),
        ({"message_type": 3, "content_type": "input_csat"}, AUTOMATICA),
        ({"message_type": 3, "sender": ATENDENTE}, HUMANO),
        ({"sender": {"id": 4, "type": "agent_bot"}}, HUMANO),
        ({"sender": {"id": 4, "type": "captain_assistant"}}, HUMANO),
        ({"private": True, "sender": ATENDENTE}, None),
        ({"private": True, "content_attributes": {"automation_rule_id": 5}}, None),
        ({"message_type": 2}, None),
    ],
    ids=[
        "cliente",
        "atendente",
        "celular-sem-remetente",
        "celular",
        "sem-atributos",
        "bot",
        "bot-com-falha",
        "marcador-alheio",
        "marcador-numerico",
        "apagada",
        "regra-de-automacao",
        "automacao-com-remetente",
        "saudacao",
        "saudacao-com-marcador",
        "pesquisa",
        "template-com-remetente",
        "outro-robo",
        "assistente-do-chatwoot",
        "nota-interna",
        "nota-de-automacao",
        "atividade",
    ],
)
def test_autor_de_cada_mensagem(
    chatwoot: ChatwootSimulado, campos: dict[str, Any], autor: AutorDaMensagem | None
) -> None:
    entrada = campos.get("message_type") == 0
    (chatwoot.do_cliente if entrada else chatwoot.escrever)(1, INICIO + 1, **campos)
    lidas = leitor(chatwoot).ler_mensagens(ref(1)).itens
    assert [lida.autor for lida in lidas] == ([] if autor is None else [autor])


def _uma(chatwoot: ChatwootSimulado) -> MensagemLida:
    (lida,) = leitor(chatwoot).ler_mensagens(ref(1)).itens
    return lida


def _recebida(chatwoot: ChatwootSimulado) -> MensagemRecebida:
    recebida = _uma(chatwoot).recebida
    assert recebida is not None
    return recebida


def test_contato_e_o_id_do_chatwoot_e_remetente_e_o_telefone(chatwoot: ChatwootSimulado) -> None:
    mensagem = chatwoot.do_cliente(1, INICIO + 1, content="Quero dois pães")
    recebida = _recebida(chatwoot)
    assert recebida.contato == "9001"
    assert recebida.remetente == TELEFONE
    assert recebida.conversa == "1"
    assert recebida.texto == "Quero dois pães"
    assert recebida.id_mensagem == mensagem["source_id"] != str(mensagem["id"])


@pytest.mark.parametrize("texto", ["Confirmar", "confirmar:pedido-0001:2"], ids=["rotulo", "id"])
def test_texto_digitado_igual_ao_rotulo_ou_id_da_opcao_continua_texto(
    chatwoot: ChatwootSimulado, texto: str
) -> None:
    chatwoot.do_cliente(1, INICIO + 1, content=texto)
    recebida = _recebida(chatwoot)
    assert recebida.texto == texto
    assert recebida.opcao_id is None


@pytest.mark.parametrize("texto", [None, "Confirmar"], ids=["sem-texto", "com-rotulo"])
@pytest.mark.parametrize(
    "campos",
    [
        {"content_attributes": {"opcao_id": "confirmar:pedido-0001:2"}},
        {
            "content_attributes": {
                "submitted_values": [{"title": "Confirmar", "value": "confirmar:pedido-0001:2"}]
            }
        },
        {"content_attributes": {"button": {"text": "Confirmar", "payload": "q7mx"}}},
        {"button": {"text": "Confirmar", "payload": "q7mx"}},
    ],
    ids=["opcao-id", "submitted-values", "button-nos-atributos", "button-na-mensagem"],
)
def test_campos_sem_suporte_na_leitura_nao_viram_escolha(
    chatwoot: ChatwootSimulado, campos: dict[str, Any], texto: str | None
) -> None:
    # Variações sintéticas da mensagem relida, sem presumir o formato de um toque real.
    chatwoot.do_cliente(1, INICIO + 1, content=texto, **campos)
    recebida = _recebida(chatwoot)
    assert recebida.texto == texto
    assert recebida.opcao_id is None


@pytest.mark.parametrize(
    ("contato", "remetente"),
    [
        ({"phone_number": None, "identifier": "identidade-0001"}, "identidade-0001"),
        ({"phone_number": "", "identifier": None}, "9001"),
    ],
)
def test_contato_sem_telefone_continua_legivel(
    chatwoot: ChatwootSimulado, contato: dict[str, Any], remetente: str
) -> None:
    chatwoot.conversas[1]["contato"] |= contato
    chatwoot.do_cliente(1, INICIO + 1)
    recebida = _recebida(chatwoot)
    assert (recebida.remetente, recebida.contato) == (remetente, "9001")


@pytest.mark.parametrize("origem", [None, "", "com espaço", 7, "x" * 2000])
def test_id_de_origem_ausente_ou_fora_do_formato_repete_o_id(
    chatwoot: ChatwootSimulado, origem: Any
) -> None:
    chatwoot.do_cliente(1, INICIO + 1, source_id=origem)
    lida = _uma(chatwoot)
    assert lida.recebida is not None
    assert lida.recebida.id_mensagem == lida.id


@pytest.mark.parametrize(
    "campos",
    [
        {"content": None},
        {"content": ""},
        {"content": "aviso", "content_attributes": {"is_unsupported": True}},
        {"content": "aviso", "content_attributes": {"deleted": True}},
        {"content": "aviso", "content_attributes": {"whatsapp_flow_response": {"name": "x"}}},
        {"content": "Voice Call", "content_type": "voice_call"},
    ],
    ids=["nulo", "vazio", "nao-suportada", "apagada", "formulario", "ligacao"],
)
def test_texto_que_o_cliente_nao_escreveu_nao_passa_por_dele(
    chatwoot: ChatwootSimulado, campos: dict[str, Any]
) -> None:
    chatwoot.do_cliente(1, INICIO + 1, **campos)
    assert _recebida(chatwoot).texto is None


def test_midias_sao_ids_opacos_e_so_de_arquivo(chatwoot: ChatwootSimulado) -> None:
    anexos = [
        {"id": 11, "file_type": "image", "data_url": "https://chatwoot.example.com/a"},
        {"id": 12, "file_type": "audio", "data_url": "https://chatwoot.example.com/b"},
        {"id": 13, "file_type": "location", "coordinates_lat": 1.0},
        {"id": 14, "file_type": "contact", "fallback_title": TELEFONE},
    ]
    mensagem = chatwoot.do_cliente(1, INICIO + 1, content=None, attachments=anexos)
    recebida = _recebida(chatwoot)
    assert recebida.midias == (f"{mensagem['id']}-11", f"{mensagem['id']}-12")
    assert recebida.texto is None


@pytest.mark.parametrize(
    ("informada", "vale"),
    [
        (INICIO - 60, True),
        (str(INICIO - 60), True),
        (em(INICIO - 60).isoformat(), True),
        (INICIO + 3600, False),
        ((INICIO - 60) * 1000, False),
        ("2027-01-01T10:39:00", False),
        ("ontem", False),
        (True, False),
        ([], False),
        (None, False),
    ],
)
def test_hora_da_origem_vale_so_quando_e_legivel_e_anterior_ao_registro(
    chatwoot: ChatwootSimulado, informada: Any, vale: bool
) -> None:
    atributos = {"external_created_at": informada}
    chatwoot.do_cliente(1, INICIO + 1, content_attributes=atributos)
    assert _uma(chatwoot).escrita_em == em(INICIO - 60 if vale else INICIO + 1)


@pytest.mark.parametrize("quantas", [0, 1, 19, 20, 21, 37, 38, 60])
def test_nenhuma_mensagem_e_pulada_nem_repetida(chatwoot: ChatwootSimulado, quantas: int) -> None:
    ids = [str(chatwoot.do_cliente(1, INICIO + n)["id"]) for n in range(quantas)]
    porta = leitor(chatwoot)
    assert [m.id for m in _todas(lambda c: porta.ler_mensagens(ref(1), c))] == ids[::-1]


def test_ids_trocados_na_virada_da_pagina_nao_perdem_mensagem(chatwoot: ChatwootSimulado) -> None:
    """O Chatwoot corta por id e ordena por hora; duas gravações simultâneas trocam as ordens."""
    mensagens = [chatwoot.do_cliente(1, INICIO + n) for n in range(30)]
    for virada in range(5, 15):
        a, b = mensagens[virada], mensagens[virada + 1]
        a["id"], b["id"] = b["id"], a["id"]
        porta = leitor(chatwoot)
        lidas = [m.id for m in _todas(lambda c, p=porta: p.ler_mensagens(ref(1), c))]  # type: ignore[misc]
        assert lidas == [str(m["id"]) for m in reversed(mensagens)]
        a["id"], b["id"] = b["id"], a["id"]


def test_mensagem_que_chega_no_meio_nao_faz_pular_outra(chatwoot: ChatwootSimulado) -> None:
    ids = {str(chatwoot.do_cliente(1, INICIO + n)["id"]) for n in range(45)}
    hora = iter(range(INICIO + 100, INICIO + 200))

    def chega() -> None:
        chatwoot.do_cliente(1, next(hora))

    chatwoot.ao_pedir = chega
    porta = leitor(chatwoot)
    lidas = [m.id for m in _todas(lambda c: porta.ler_mensagens(ref(1), c))]
    assert set(lidas) == ids
    assert len(lidas) == len(ids)


def _mensagens(*mensagens: Any) -> Falha:
    return lambda request: Resposta({"meta": {}, "payload": list(mensagens)})


def _mensagem(**campos: Any) -> dict[str, Any]:
    return {
        "id": 5,
        "content": "Texto de teste",
        "inbox_id": CAIXA,
        "conversation_id": 1,
        "message_type": 0,
        "content_attributes": {},
        "created_at": INICIO,
        "private": False,
        "source_id": "wamid.ficticio-0001",
        "sender": {"id": 9001, "type": "contact", "phone_number": TELEFONE},
    } | campos


@pytest.mark.parametrize(
    "resposta",
    [
        _mensagens(None),
        _mensagens(_mensagem(id=None)),
        _mensagens(_mensagem(id="5")),
        _mensagens(_mensagem(), _mensagem()),
        _mensagens(_mensagem(message_type=9)),
        _mensagens(_mensagem(message_type="incoming")),
        _mensagens(_mensagem(private=None)),
        _mensagens(_mensagem(created_at=None)),
        _mensagens(_mensagem(content_attributes=[])),
        _mensagens(_mensagem(inbox_id=None)),
        _mensagens(_mensagem(conversation_id=2)),
        _mensagens(_mensagem(sender=None)),
        _mensagens(_mensagem(sender={"id": 9001, "type": "user"})),
        _mensagens(_mensagem(content=7)),
        _mensagens(_mensagem(id=6, created_at=INICIO + 9), _mensagem(id=5)),
        _mensagens(*(_mensagem(id=n) for n in range(1, 22))),
        lambda request: Resposta({}),
        lambda request: Resposta({"payload": {}}),
    ],
    ids=[
        "nula",
        "sem-id",
        "id-em-texto",
        "id-repetido",
        "tipo-desconhecido",
        "tipo-em-texto",
        "sem-privada",
        "sem-hora",
        "atributos-em-lista",
        "sem-caixa",
        "outra-conversa",
        "sem-contato",
        "contato-que-e-usuario",
        "texto-numerico",
        "fora-de-ordem",
        "mais-de-vinte",
        "sem-payload",
        "payload-objeto",
    ],
)
def test_pagina_que_nao_se_entende_e_falha_e_nunca_lista_vazia(
    chatwoot: ChatwootSimulado, resposta: Falha
) -> None:
    chatwoot.falhas = [resposta]
    with pytest.raises(FalhaDeLeitura) as erro:
        leitor(chatwoot).ler_mensagens(ref(1))
    assert (erro.value.codigo, erro.value.definitiva) == ("resposta-ilegivel", False)


def test_pagina_seguinte_com_mensagem_depois_do_corte_e_falha(chatwoot: ChatwootSimulado) -> None:
    chatwoot.falhas = [_mensagens(_mensagem(id=50))]
    with pytest.raises(FalhaDeLeitura):
        leitor(chatwoot).ler_mensagens(ref(1), "50")


@pytest.mark.parametrize("cursor", ["", "abc", "0.1.2", "1.2.", "-3", "9" * 40])
def test_cursor_que_nao_e_deste_leitor_e_falha_sem_consultar(
    chatwoot: ChatwootSimulado, cursor: str
) -> None:
    porta = leitor(chatwoot)
    chamadas: list[Callable[[], object]] = [
        lambda: porta.listar_alteradas(em(INICIO), cursor),
        lambda: porta.listar_em_espera(cursor),
        lambda: porta.ler_mensagens(ref(1), cursor),
    ]
    for ler in chamadas:
        with pytest.raises(FalhaDeLeitura) as erro:
            ler()
        assert erro.value.codigo == "cursor-invalido"
    assert chatwoot.pedidos == []


# Falhas --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("falha", "codigo", "definitiva"),
    [
        (com_status(401), "http-401", True),
        (com_status(403), "http-403", True),
        (com_status(302), "http-302", False),
        (com_status(429), "http-429", False),
        (com_status(500), "http-500", False),
        (com_status(503), "http-503", False),
        (sem_resposta, "sem-resposta", False),
        (FALHAS["truncada"], "resposta-ilegivel", False),
        (FALHAS["acima-do-limite"], "resposta-ilegivel", False),
    ],
)
def test_definitiva_so_quando_so_o_operador_resolve(
    chatwoot: ChatwootSimulado, falha: Falha, codigo: str, definitiva: bool
) -> None:
    porta = leitor(chatwoot)
    chatwoot.falhas = [falha] * 3
    for ler in (
        lambda: porta.listar_alteradas(em(INICIO)),
        porta.listar_em_espera,
        lambda: porta.ler_mensagens(ref(1)),
    ):
        with pytest.raises(FalhaDeLeitura) as erro:
            ler()
        assert (erro.value.codigo, erro.value.definitiva) == (codigo, definitiva)


def test_conta_que_nao_existe_e_definitiva_na_listagem(chatwoot: ChatwootSimulado) -> None:
    chatwoot.falhas = [com_status(404)]
    with pytest.raises(FalhaDeLeitura) as erro:
        leitor(chatwoot).listar_em_espera()
    assert (erro.value.codigo, erro.value.definitiva) == ("http-404", True)


@pytest.mark.parametrize("com_mensagem", [False, True])
def test_conversa_inexistente_ou_de_outra_caixa(
    chatwoot: ChatwootSimulado, com_mensagem: bool
) -> None:
    chatwoot.abrir(2, hora=INICIO, caixa=OUTRA_CAIXA)
    if com_mensagem:
        chatwoot.do_cliente(2, INICIO)
    for alvo in (2, 404):
        with pytest.raises(FalhaDeLeitura) as erro:
            leitor(chatwoot).ler_mensagens(ref(alvo))
        assert erro.value.codigo == CODIGO_CONVERSA_INEXISTENTE
        assert not erro.value.definitiva


@pytest.mark.parametrize(
    ("da_caixa", "codigo", "definitiva"),
    [(com_status(404), "http-404", False), (com_status(401), "http-401", True)],
)
def test_404_de_quem_esta_na_frente_do_chatwoot_nao_e_conversa_inexistente(
    chatwoot: ChatwootSimulado, da_caixa: Falha, codigo: str, definitiva: bool
) -> None:
    """Conversa inexistente é dada por lida: um proxy sem o Chatwoot atrás não pode dizer isso."""
    chatwoot.falhas = [com_status(404), da_caixa]
    with pytest.raises(FalhaDeLeitura) as erro:
        leitor(chatwoot).ler_mensagens(ref(1))
    assert (erro.value.codigo, erro.value.definitiva) == (codigo, definitiva)


@pytest.mark.parametrize("falha", FALHAS.values(), ids=FALHAS)
def test_conversa_sem_mensagem_so_e_vazia_depois_de_conferir_a_caixa(
    chatwoot: ChatwootSimulado, falha: Falha
) -> None:
    assert leitor(chatwoot).ler_mensagens(ref(1)).itens == ()
    assert chatwoot.pedidos == ["conversations/1/messages", "conversations/1"]
    chatwoot.falhas = [None, falha]
    with pytest.raises(FalhaDeLeitura):
        leitor(chatwoot).ler_mensagens(ref(1))


def test_a_chamada_inteira_tem_um_prazo_so(chatwoot: ChatwootSimulado) -> None:
    agora = [0.0]

    def demora() -> None:
        agora[0] += 3.0

    chatwoot.ao_pedir = demora
    porta = leitor(chatwoot, tempo_limite=3.0, cronometro=lambda: agora[0])
    with pytest.raises(FalhaDeLeitura) as erro:  # a página gastou o prazo da conferência da caixa
        porta.ler_mensagens(ref(1))
    assert erro.value.codigo == "sem-resposta"
    assert chatwoot.pedidos == ["conversations/1/messages"]


@pytest.mark.parametrize("limite", [0.0, -1.0, float("nan"), float("inf")])
def test_tempo_limite_invalido_e_recusado(chatwoot: ChatwootSimulado, limite: float) -> None:
    with pytest.raises(ValueError, match="tempo-limite"):
        leitor(chatwoot, tempo_limite=limite)


def test_nada_pessoal_em_erro_repr_nem_log(
    chatwoot: ChatwootSimulado, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    segredos = (TELEFONE, "Texto de teste", "wamid.", "token-ficticio", "Cliente Teste")
    porta = leitor(chatwoot)
    chatwoot.do_cliente(1, INICIO + 1)
    pagina = porta.ler_mensagens(ref(1))
    vistos = [repr(porta), repr(pagina), str(pagina), repr(pagina.itens[0])]
    ruins = [
        FALHAS["truncada"],
        FALHAS["acima-do-limite"],
        _mensagens(_mensagem(sender={"id": 9001, "type": TELEFONE})),
        _mensagens(_mensagem(content=[TELEFONE])),
    ]
    for ruim in ruins:
        chatwoot.falhas = [ruim]
        with pytest.raises(FalhaDeLeitura) as erro:
            porta.ler_mensagens(ref(1))
        assert erro.value.__cause__ is None
        assert erro.value.__context__ is None
        vistos += traceback.format_exception(erro.value)
    vistos += [registro.getMessage() for registro in caplog.records]
    assert not [s for s in segredos if any(s in visto for visto in vistos)]


def test_hora_lida_tem_fuso_utc(chatwoot: ChatwootSimulado) -> None:
    chatwoot.do_cliente(1, INICIO + 1)
    assert _uma(chatwoot).escrita_em.tzinfo is UTC


# Encerramentos -------------------------------------------------------------------------------


def _encerrados(chatwoot: ChatwootSimulado) -> list[tuple[str, int]]:
    """Id e lugar de cada encerramento na conversa inteira, contado em mensagens mais novas."""
    porta = leitor(chatwoot)
    lugares: dict[str, int] = {}
    cursor: str | None = None
    antes = 0
    for _ in range(20):
        pagina = porta.ler_mensagens(ref(1), cursor)
        for e in pagina.encerramentos:
            assert lugares.setdefault(e.id, antes + e.mais_novas) == antes + e.mais_novas
        antes += len(pagina.itens)
        cursor = pagina.proxima
        if cursor is None:
            return list(lugares.items())
    raise AssertionError("a leitura não terminou")


@pytest.mark.parametrize(
    "texto",
    [
        "Conversa foi marcada como resolvida por Atendente Teste",
        "Conversation was marked resolved by Atendente Teste",
        "La conversación fue marcada por Atendente Teste",
    ],
    ids=["pt", "en", "es"],
)
def test_pessoa_da_conta_encerra_nos_idiomas_conhecidos(
    chatwoot: ChatwootSimulado, texto: str
) -> None:
    chatwoot.do_cliente(1, INICIO + 1)
    registro = chatwoot.resolver(1, INICIO + 2, texto)
    assert _encerrados(chatwoot) == [(str(registro["id"]), 0)]


def test_idioma_fora_da_lista_nao_encerra(chatwoot: ChatwootSimulado) -> None:
    chatwoot.resolver(1, INICIO + 1, "La conversation a été résolue par Atendente Teste")
    assert _encerrados(chatwoot) == []


@pytest.mark.parametrize("texto", NAO_FOI_PESSOA.values(), ids=NAO_FOI_PESSOA)
def test_resolucao_que_nao_e_de_pessoa_nao_encerra(chatwoot: ChatwootSimulado, texto: str) -> None:
    chatwoot.do_cliente(1, INICIO + 1)
    chatwoot.resolver(1, INICIO + 2, texto)
    assert _encerrados(chatwoot) == []


@pytest.mark.parametrize(
    ("nome", "texto"),
    [
        ("tividade", NAO_FOI_PESSOA["tempo em dias"]),
        ("sistema", NAO_FOI_PESSOA["tempo em dias"]),
        ("system", NAO_FOI_PESSOA["tempo em inglês"]),
        ("Ana", RESOLVIDA_POR.format("Anabela")),
        ("Ana", RESOLVIDA_POR.format("Robô Ana")),
        ("Sistema", NAO_FOI_PESSOA["regra de automação"]),
        ("Sistema de Automação", NAO_FOI_PESSOA["regra de automação"]),
        ("Automation System", "Conversation was marked resolved by Automation System"),
    ],
)
def test_nome_que_so_aparece_no_texto_nao_encerra(
    chatwoot: ChatwootSimulado, nome: str, texto: str
) -> None:
    chatwoot.pessoas = [{"id": 5, "name": nome}]
    chatwoot.resolver(1, INICIO + 1, texto)
    assert _encerrados(chatwoot) == []


@pytest.mark.parametrize(
    "texto",
    [
        "A conversa foi resolvida por Atendente teste",
        "Conversa foi resolvida por Atendente Teste",
        "Conversation was resolved by Atendente Teste",
        "Conversación fue resuelta por Atendente Teste",
    ],
    ids=["pt_BR", "pt", "en", "es"],
)
def test_contato_com_nome_de_pessoa_da_conta_nao_encerra(
    chatwoot: ChatwootSimulado, texto: str
) -> None:
    """A frase de quando o contato resolve é outra, em cada idioma."""
    chatwoot.conversas[1]["contato"]["name"] = "Atendente Teste"
    chatwoot.resolver(1, INICIO + 1, texto)
    assert _encerrados(chatwoot) == []
    chatwoot.resolver(1, INICIO + 2)  # a pessoa de mesmo nome continua podendo encerrar
    assert len(_encerrados(chatwoot)) == 1


@pytest.mark.parametrize(
    ("atributo", "outro"),
    [
        ("perfil", {"id": 4, "name": "Atendente Teste"}),
        ("robos", [{"id": 1, "name": "Atendente Teste"}]),
    ],
    ids=["usuário do Fizzit", "robô"],
)
def test_nome_igual_ao_de_quem_nao_e_pessoa_nao_encerra(
    chatwoot: ChatwootSimulado, atributo: str, outro: Any
) -> None:
    setattr(chatwoot, atributo, outro)
    chatwoot.resolver(1, INICIO + 1)
    assert _encerrados(chatwoot) == []


def test_robo_sem_nome_nao_trava_a_leitura(chatwoot: ChatwootSimulado) -> None:
    chatwoot.robos = [{"id": 1, "name": None}]
    chatwoot.resolver(1, INICIO + 1)
    assert len(_encerrados(chatwoot)) == 1


def test_so_o_registro_de_resolvida_encerra(chatwoot: ChatwootSimulado) -> None:
    texto = RESOLVIDA_POR.format("Atendente Teste")
    marca = {"activity": {"type": "conversation_status_changed", "status": "resolved"}}
    chatwoot.resolver(1, INICIO + 1, texto, "open")
    chatwoot.resolver(1, INICIO + 2, texto, "snoozed")
    chatwoot.escrever(1, INICIO + 3, message_type=2, content=texto)  # atividade sem a marca
    chatwoot.do_cliente(1, INICIO + 4, content=texto, content_attributes=marca)
    chatwoot.escrever(
        1, INICIO + 5, sender=ATENDENTE, private=True, content=texto, content_attributes=marca
    )
    assert _encerrados(chatwoot) == []


@pytest.mark.parametrize("mais_novas", [*range(0, 46, 3), 16, 17, 18, 19, 20, 45])
def test_encerramento_fica_no_lugar_em_qualquer_pagina(
    chatwoot: ChatwootSimulado, mais_novas: int
) -> None:
    antes = 45 - mais_novas
    for n in range(antes):
        chatwoot.do_cliente(1, INICIO + n)
    registro = chatwoot.resolver(1, INICIO + antes)
    for n in range(mais_novas):
        chatwoot.do_cliente(1, INICIO + antes + 1 + n)
    assert _encerrados(chatwoot) == [(str(registro["id"]), mais_novas)]


def test_as_pessoas_so_sao_pedidas_quando_ha_resolucao(chatwoot: ChatwootSimulado) -> None:
    chatwoot.do_cliente(1, INICIO + 1)
    leitor(chatwoot).ler_mensagens(ref(1))
    assert chatwoot.pedidos == ["conversations/1/messages"]
    chatwoot.resolver(1, INICIO + 2)
    chatwoot.pedidos.clear()
    leitor(chatwoot).ler_mensagens(ref(1))
    assert chatwoot.pedidos == ["conversations/1/messages", "profile", "agents", "agent_bots"]


def test_a_consulta_de_pessoas_divide_o_mesmo_prazo(chatwoot: ChatwootSimulado) -> None:
    chatwoot.resolver(1, INICIO + 1)
    agora = [0.0]

    def demora() -> None:
        agora[0] += 10

    chatwoot.ao_pedir = demora
    with pytest.raises(FalhaDeLeitura) as erro:
        leitor(chatwoot, cronometro=lambda: agora[0]).ler_mensagens(ref(1))
    assert erro.value.codigo == "sem-resposta"
    assert chatwoot.pedidos == ["conversations/1/messages"]


@pytest.mark.parametrize("rota", [1, 2, 3], ids=["perfil", "pessoas", "robôs"])
@pytest.mark.parametrize("falha", [*FALHAS.values(), com_status(401)], ids=[*FALHAS, "401"])
def test_falha_na_consulta_de_pessoas_e_falha_da_leitura(
    chatwoot: ChatwootSimulado, falha: Falha, rota: int
) -> None:
    chatwoot.do_cliente(1, INICIO + 1)
    chatwoot.resolver(1, INICIO + 2)
    chatwoot.falhas = [None] * rota + [falha]
    with pytest.raises(FalhaDeLeitura) as erro:
        leitor(chatwoot).ler_mensagens(ref(1))
    assert erro.value.definitiva is (erro.value.codigo == "http-401")
    assert erro.value.__cause__ is None and erro.value.__context__ is None


@pytest.mark.parametrize(
    ("atributo", "resposta"),
    [
        ("perfil", {}),
        ("perfil", {"id": 4, "name": None}),
        ("pessoas", {"payload": [ATENDENTE]}),
        ("pessoas", ["Atendente Teste"]),
        ("pessoas", [{"name": "Atendente Teste"}]),
        ("pessoas", [{"id": 3, "name": ["Atendente Teste"]}]),
        ("robos", [{"id": 1, "name": 5}]),
        ("robos", ["Atendente Teste"]),
    ],
)
def test_resposta_de_pessoas_que_nao_se_entende_e_falha(
    chatwoot: ChatwootSimulado, atributo: str, resposta: Any
) -> None:
    setattr(chatwoot, atributo, resposta)
    chatwoot.resolver(1, INICIO + 1)
    with pytest.raises(FalhaDeLeitura) as erro:
        leitor(chatwoot).ler_mensagens(ref(1))
    assert erro.value.codigo == "resposta-ilegivel"


@pytest.mark.parametrize(
    "campos",
    [{"sender": ATENDENTE}, {"content_attributes": {"external_echo": True}}],
    ids=["pelo painel", "pelo celular"],
)
def test_mensagem_de_atendente_apagada_continua_no_lugar_e_de_humano(
    chatwoot: ChatwootSimulado, campos: dict[str, Any]
) -> None:
    chatwoot.do_cliente(1, INICIO + 1)
    enviada = chatwoot.escrever(1, INICIO + 2, **campos)
    chatwoot.do_cliente(1, INICIO + 3)
    antes = leitor(chatwoot).ler_mensagens(ref(1)).itens
    # Aqui não havia hora externa antes da exclusão simulada.
    enviada |= {"content": "Esta mensagem foi apagada", "content_attributes": {"deleted": True}}
    assert leitor(chatwoot).ler_mensagens(ref(1)).itens == antes


@pytest.mark.parametrize("preserva_hora", [True, False], ids=["mantem-hora", "perde-hora"])
def test_releitura_do_eco_apagado_sem_o_nome_de_quem_encerrou(
    chatwoot: ChatwootSimulado, preserva_hora: bool
) -> None:
    """Dois retornos sintéticos. A preservação da hora no WhatsApp depende da P0.2 (#256)."""
    porta = leitor(chatwoot)
    antiga = chatwoot.do_cliente(1, INICIO + 1)
    externa = {"external_created_at": INICIO - 60}
    eco = chatwoot.escrever(1, INICIO + 2, content_attributes={"external_echo": True, **externa})
    fim = chatwoot.resolver(1, INICIO + 3)
    nova = chatwoot.do_cliente(1, INICIO + 4)
    antes = porta.ler_mensagens(ref(1))
    assert antes.encerramentos == (Encerramento(id=str(fim["id"]), mais_novas=1),)
    assert [m.id for m in antes.itens] == [str(m["id"]) for m in (nova, eco, antiga)]
    assert antes.itens[1] == MensagemLida(
        id=str(eco["id"]), autor=HUMANO, escrita_em=em(INICIO - 60)
    )

    chatwoot.pessoas = [{**ATENDENTE, "name": "Outro Nome"}, DO_FIZZIT]
    sem_nome = porta.ler_mensagens(ref(1))
    assert sem_nome.encerramentos == ()
    assert sem_nome.itens == antes.itens

    eco["content"] = "Esta mensagem foi apagada"
    eco["content_attributes"] = {"deleted": True, **(externa if preserva_hora else {})}
    depois = porta.ler_mensagens(ref(1))
    assert depois.encerramentos == ()
    hora = INICIO - 60 if preserva_hora else INICIO + 2
    esperado = MensagemLida(id=str(eco["id"]), autor=HUMANO, escrita_em=em(hora))
    assert depois.itens == (antes.itens[0], esperado, antes.itens[2])


def test_nome_de_atendente_nao_aparece_em_log_repr_nem_erro(
    chatwoot: ChatwootSimulado, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    chatwoot.do_cliente(1, INICIO + 1)
    chatwoot.resolver(1, INICIO + 2)
    porta = leitor(chatwoot)
    pagina = porta.ler_mensagens(ref(1))
    assert pagina.encerramentos
    vistos = [repr(porta), repr(pagina), str(pagina), repr(pagina.encerramentos[0])]
    chatwoot.falhas = [None, None, FALHAS["truncada"]]
    with pytest.raises(FalhaDeLeitura) as erro:
        porta.ler_mensagens(ref(1))
    vistos += traceback.format_exception(erro.value)
    vistos += [registro.getMessage() for registro in caplog.records]
    assert not [v for v in vistos if "Atendente" in v or "Fizzit Teste" in v]
