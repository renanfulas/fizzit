"""A conversa mudou antes do envio: o transporte recusa sem nenhum POST (ADR-110)."""

from __future__ import annotations

import logging
import traceback
import urllib.request
from typing import Any

import pytest

from connectors.chatwoot.client import CAMPO_DO_MARCADOR, ChatwootClient
from connectors.chatwoot.montagem import (
    CanalChatwoot,
    ConfiguracaoDoChatwoot,
    SegredosDoChatwoot,
    build_chatwoot,
)
from connectors.chatwoot.tests.simulado import (
    ATENDENTE,
    CAIXA,
    FALHAS,
    INICIO,
    OUTRA_CAIXA,
    TELEFONE,
    ChatwootSimulado,
    Falha,
    Resposta,
    em,
)
from connectors.chatwoot.transport import MAX_PAGINAS_DA_CONFERENCIA, TransporteChatwoot
from contracts.canal import (
    CODIGO_CONVERSA_DE_OUTRO_CONTATO,
    CODIGO_CONVERSA_MUDOU,
    DescricaoDoCanal,
    Envio,
    RecusadoPeloProvedor,
)
from contracts.examples.canal import DESCRICAO, ENVIO_TEXTO
from contracts.leitura import MensagemLida

DO_BOT = {"sender": ATENDENTE, "content_attributes": {CAMPO_DO_MARCADOR: "fz-" + "a" * 43}}


def canal_com(chatwoot: ChatwootSimulado) -> CanalChatwoot:
    return build_chatwoot(
        DescricaoDoCanal.model_validate(DESCRICAO),
        ConfiguracaoDoChatwoot(
            base_url="https://chatwoot.example.com", account_id="1", inbox_id=str(CAIXA)
        ),
        SegredosDoChatwoot.model_validate(
            {
                "token": "token-ficticio",
                "chave_marcador": b"marcador-sintetico-" * 3,
                "segredos_do_aviso": ("segredo-ficticio-0001",),
            }
        ),
        abrir=chatwoot,
    )


@pytest.fixture
def chatwoot() -> ChatwootSimulado:
    simulado = ChatwootSimulado()
    simulado.abrir(1, hora=INICIO)
    simulado.do_cliente(1, INICIO + 1, content="Quero dois pães")
    return simulado


@pytest.fixture
def canal(chatwoot: ChatwootSimulado) -> CanalChatwoot:
    return canal_com(chatwoot)


def ultima(canal: CanalChatwoot, conversa: int = 1) -> MensagemLida:
    ref = canal.transporte.descrever().canal
    return canal.leitor.ler_mensagens(_conversa(ref, conversa)).itens[0]


def _conversa(ref: Any, ident: int) -> Any:
    return Envio.model_validate(
        ENVIO_TEXTO | {"conversa": {"canal": ref, "id": str(ident)}}
    ).conversa


def resposta(lida: MensagemLida, **mudancas: Any) -> Envio:
    """A resposta a ``lida``, montada só com o que a leitura entregou."""
    assert lida.recebida is not None
    ref = ENVIO_TEXTO["destinatario"]["canal"]
    return Envio.model_validate(
        ENVIO_TEXTO
        | {
            "destinatario": {"canal": ref, "id_no_canal": lida.recebida.contato},
            "conversa": {"canal": ref, "id": lida.recebida.conversa},
            "ultima_entrada_em": lida.escrita_em,
            "ultima_vista": lida.id,
        }
        | mudancas
    )


@pytest.fixture(autouse=True)
def _dentro_da_janela(monkeypatch: pytest.MonkeyPatch, canal: CanalChatwoot) -> None:
    monkeypatch.setattr(canal.transporte, "_relogio", lambda: em(INICIO + 60))


def recusa(canal: CanalChatwoot, envio: Envio) -> RecusadoPeloProvedor:
    with pytest.raises(RecusadoPeloProvedor) as erro:
        canal.transporte.enviar(envio)
    return erro.value


def test_o_que_a_leitura_entrega_basta_para_responder_na_conversa_certa(
    chatwoot: ChatwootSimulado, canal: CanalChatwoot
) -> None:
    chatwoot.abrir(2, hora=INICIO)
    recibo = canal.transporte.enviar(resposta(ultima(canal)))
    assert [post["conversa"] for post in chatwoot.posts] == [1]
    assert recibo.id_externo == str(chatwoot.mensagens[1][-1]["id"])


def test_telefone_no_lugar_do_id_do_contato_e_recusado(
    chatwoot: ChatwootSimulado, canal: CanalChatwoot
) -> None:
    lida = ultima(canal)
    ref = ENVIO_TEXTO["destinatario"]["canal"]
    trocado = resposta(lida, destinatario={"canal": ref, "id_no_canal": TELEFONE})
    assert recusa(canal, trocado).codigo == CODIGO_CONVERSA_DE_OUTRO_CONTATO
    assert chatwoot.posts == []


@pytest.mark.parametrize(
    "campos",
    [
        {"message_type": 0},
        {"sender": ATENDENTE},
        {},
        {"content_attributes": {"external_echo": True}},
        {"sender": ATENDENTE, "content_attributes": {"external_created_at": INICIO - 60}},
        {"sender": {"id": 4, "type": "agent_bot"}},
    ],
    ids=["cliente", "atendente", "sem-remetente", "celular", "celular-atrasado", "outro-robo"],
)
@pytest.mark.parametrize("saudacoes", [0, 1, 25])
def test_mensagem_de_cliente_ou_humano_recusa_sem_post(
    chatwoot: ChatwootSimulado, canal: CanalChatwoot, campos: dict[str, Any], saudacoes: int
) -> None:
    """A saudação por cima não a esconde, nem quando enche a página mais nova."""
    lida = ultima(canal)
    chatwoot.escrever(1, INICIO + 2, **campos)
    for n in range(saudacoes):
        chatwoot.escrever(1, INICIO + 3 + n, message_type=3)
    erro = recusa(canal, resposta(lida))
    assert (erro.codigo, erro.definitivo) == (CODIGO_CONVERSA_MUDOU, True)
    assert chatwoot.posts == []


@pytest.mark.parametrize(
    "campos",
    [
        {"message_type": 3},
        {"content_attributes": {"automation_rule_id": 5}},
        DO_BOT,
        {"private": True, "sender": ATENDENTE},
        {"message_type": 2, "content": "Conversa atribuída"},
    ],
    ids=["saudacao", "automacao", "bot", "nota-interna", "atividade"],
)
@pytest.mark.parametrize("quantas", [1, 25])
def test_automatica_do_bot_ou_interna_nao_recusa(
    chatwoot: ChatwootSimulado, canal: CanalChatwoot, campos: dict[str, Any], quantas: int
) -> None:
    lida = ultima(canal)
    for n in range(quantas):
        chatwoot.escrever(1, INICIO + 2 + n, **campos)
    canal.transporte.enviar(resposta(lida))
    assert len(chatwoot.posts) == 1


def test_ultima_vista_que_nao_esta_na_conversa_recusa(
    chatwoot: ChatwootSimulado, canal: CanalChatwoot
) -> None:
    for vista in ("99999", "mensagem-0001"):
        erro = recusa(canal, resposta(ultima(canal), ultima_vista=vista))
        assert erro.codigo == CODIGO_CONVERSA_MUDOU
    assert chatwoot.posts == []


@pytest.mark.parametrize("falha", FALHAS.values(), ids=FALHAS)
@pytest.mark.parametrize("pagina", [1, 2])
def test_falha_ao_conferir_e_recusa_transitoria_e_nunca_envio(
    chatwoot: ChatwootSimulado, canal: CanalChatwoot, falha: Falha, pagina: int
) -> None:
    lida = ultima(canal)
    for n in range(25):
        chatwoot.escrever(1, INICIO + 2 + n, message_type=3)
    chatwoot.falhas = [None] * pagina + [falha]  # a primeira requisição é a da conversa
    erro = recusa(canal, resposta(lida))
    assert (erro.codigo, erro.definitivo) == ("conferencia-indisponivel", False)
    assert chatwoot.posts == []
    chatwoot.falhas = []
    canal.transporte.enviar(resposta(lida))
    assert len(chatwoot.posts) == 1


def test_conferencia_sem_fim_e_recusa_transitoria(
    chatwoot: ChatwootSimulado, canal: CanalChatwoot
) -> None:
    lida = ultima(canal)
    for n in range(20 * MAX_PAGINAS_DA_CONFERENCIA + 1):
        chatwoot.escrever(1, INICIO + 2 + n, message_type=3)
    chatwoot.pedidos.clear()
    assert not recusa(canal, resposta(lida)).definitivo
    assert len(chatwoot.pedidos) == 1 + MAX_PAGINAS_DA_CONFERENCIA
    assert chatwoot.posts == []


def test_a_conferencia_e_a_ultima_consulta_antes_do_post(
    chatwoot: ChatwootSimulado, canal: CanalChatwoot
) -> None:
    lida = ultima(canal)
    chatwoot.pedidos.clear()
    canal.transporte.enviar(resposta(lida))
    assert chatwoot.pedidos == [
        "conversations/1",
        "conversations/1/messages",
        "conversations/1/messages",
    ]


def test_conferencia_lenta_nao_gasta_o_tempo_do_post(chatwoot: ChatwootSimulado) -> None:
    """Conferir usa no máximo metade do prazo: POST sem tempo vira resultado desconhecido."""
    agora, prazos = [0.0], list[float]()

    def abrir(request: urllib.request.Request, timeout: float) -> Resposta:
        prazos.append(timeout)
        agora[0] += 1.5
        return chatwoot(request, timeout)

    lida = ultima(canal_com(chatwoot))
    client = ChatwootClient("https://chatwoot.example.com", "1", "token-ficticio", abrir=abrir)
    transporte = TransporteChatwoot(
        client,
        DescricaoDoCanal.model_validate(DESCRICAO),
        inbox_id=str(CAIXA),
        chave_marcador=b"marcador-sintetico-" * 3,
        relogio=lambda: em(INICIO + 60),
        tempo_limite_do_envio=4.0,
        cronometro=lambda: agora[0],
    )
    transporte.enviar(resposta(lida))
    assert prazos == [2.0, 0.5, 1.0]  # conversa, mensagens e POST


def test_sem_ultima_vista_nao_le_as_mensagens(
    chatwoot: ChatwootSimulado, canal: CanalChatwoot
) -> None:
    lida = ultima(canal)
    chatwoot.do_cliente(1, INICIO + 2)
    chatwoot.pedidos.clear()
    canal.transporte.enviar(resposta(lida, ultima_vista=None))
    assert chatwoot.pedidos == ["conversations/1", "conversations/1/messages"]


def test_conversa_de_outra_caixa_nao_recebe_a_resposta(
    chatwoot: ChatwootSimulado, canal: CanalChatwoot
) -> None:
    lida = ultima(canal)
    chatwoot.conversas[1]["inbox_id"] = OUTRA_CAIXA
    assert recusa(canal, resposta(lida)).codigo == CODIGO_CONVERSA_DE_OUTRO_CONTATO
    assert chatwoot.posts == []


def test_recusa_nao_mostra_id_texto_nem_telefone(
    chatwoot: ChatwootSimulado, canal: CanalChatwoot, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    lida = ultima(canal)
    vistos: list[str] = []
    for falha in (FALHAS["truncada"], None):
        if falha is None:
            chatwoot.do_cliente(1, INICIO + 2, content="Mudei de ideia")
        chatwoot.falhas = [None, falha]
        erro = recusa(canal, resposta(lida))
        assert erro.__cause__ is None
        assert erro.__context__ is None
        vistos += traceback.format_exception(erro)
    vistos += [registro.getMessage() for registro in caplog.records]
    vistos += [repr(canal), repr(resposta(lida))]
    for segredo in (TELEFONE, "wamid.", "pães", "Mudei de ideia", "token-ficticio", "sintetico-"):
        assert not any(segredo in visto for visto in vistos), segredo


def test_resolucao_depois_da_ultima_vista_nao_recusa_o_envio(
    chatwoot: ChatwootSimulado, canal: CanalChatwoot
) -> None:
    """O registro de resolução é atividade: não é mensagem da conversa (ADR-115)."""
    envio = resposta(ultima(canal))
    chatwoot.resolver(1, INICIO + 2)
    canal.transporte.enviar(envio)
    assert len(chatwoot.posts) == 1
