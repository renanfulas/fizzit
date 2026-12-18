"""Aceites sintéticos do transporte Chatwoot."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, cast

import pytest

from connectors.chatwoot.client import ChatwootClient, ErroChatwoot
from connectors.chatwoot.transport import TransporteChatwoot
from contracts.canal import (
    CODIGO_CONVERSA_DE_OUTRO_CONTATO,
    ChaveDeIdempotenciaReutilizada,
    ConteudoNaoSuportado,
    Envio,
    RecusadoPeloProvedor,
    ResultadoDesconhecido,
)
from contracts.examples.canal import DESCRICAO, ENVIO_TEXTO
from contracts.examples.reconciliacao import CONSULTA, CONSULTA_COM_CONVERSA
from contracts.fakes.canal import INSTANTE_PADRAO
from contracts.reconciliacao import (
    ConsultaDeReconciliacao,
    ResultadoDaReconciliacao,
    SituacaoDoEnvio,
)


class ClientFake:
    def __init__(self) -> None:
        self.conversa: dict[str, Any] = {
            "inbox_id": "inbox-01",
            "meta": {"sender": {"id": "contato-ficticio-0001"}},
        }
        self.posts: list[tuple[str, str, str]] = []
        self.pages: list[dict[str, Any]] = []
        self.page_error: Exception | None = None
        self.page_requests: list[tuple[str, int | None]] = []
        self.conversas: dict[str, dict[str, Any]] = {
            "4217": self.conversa,
            "conversa-ficticia-0001": self.conversa,
            "conversa-ficticia-0002": self.conversa,
            "conversa-ficticia-0003": {
                "inbox_id": "inbox-01",
                "meta": {"sender": {"id": "contato-ficticio-0002"}},
            },
            "conversa-outra-inbox": {
                "inbox_id": "inbox-02",
                "meta": {"sender": {"id": "contato-ficticio-0001"}},
            },
        }
        self.mensagens: dict[str, list[dict[str, Any]]] = {}
        self.proximo_id = 17
        self.post_error: Exception | None = None
        self.active_posts = 0
        self.max_active_posts = 0
        self.post_guard = threading.Lock()

    def obter_conversa(self, conversation_id: str) -> dict[str, Any]:
        if conversation_id == "conversa-alheia-0001":
            raise ErroChatwoot(404, definitiva=True)
        return self.conversas[conversation_id]

    def criar_mensagem(self, conversation_id: str, content: str, source_id: str) -> dict[str, Any]:
        self.posts.append((conversation_id, content, source_id))
        with self.post_guard:
            self.active_posts += 1
            self.max_active_posts = max(self.max_active_posts, self.active_posts)
        time.sleep(0.01)
        with self.post_guard:
            self.active_posts -= 1
        if self.post_error is not None:
            error = self.post_error
            self.post_error = None
            raise error
        message_id = self.proximo_id
        self.proximo_id += 1
        self.mensagens.setdefault(conversation_id, []).append(
            {"id": message_id, "source_id": source_id}
        )
        return {"id": message_id}

    def listar_mensagens(
        self, conversation_id: str, *, before: int | None = None
    ) -> dict[str, Any]:
        self.page_requests.append((conversation_id, before))
        if self.page_error is not None:
            error = self.page_error
            self.page_error = None
            raise error
        if self.pages:
            return self.pages.pop(0)
        messages = sorted(
            self.mensagens.get(conversation_id, []),
            key=lambda message: message["id"],
            reverse=True,
        )
        if before is not None:
            messages = [message for message in messages if message["id"] < before]
        return {"payload": messages[:20]}

    def programar_falha_de_leitura(self) -> None:
        self.page_error = ErroChatwoot(503)

    def duplicar_mensagem(self, conversation_id: str, source_id: str) -> None:
        for message in self.mensagens.get(conversation_id, []):
            if message.get("source_id") == source_id:
                duplicate = dict(message)
                duplicate["id"] = self.proximo_id
                self.proximo_id += 1
                self.mensagens[conversation_id].append(duplicate)
                return
        raise AssertionError("mensagem do source_id de contrato não encontrada")

    def sobrescrever_marcador(self, message_id: str) -> None:
        for messages in self.mensagens.values():
            for message in messages:
                if str(message.get("id")) == message_id:
                    message["source_id"] = "wamid.ficticio-0001"
                    return
        raise AssertionError("id de mensagem de contrato não encontrado")

    def abrir_conversa(self) -> str:
        number = len(self.conversas) + 1
        conversation_id = f"conversa-ficticia-{number:04d}"
        self.conversas[conversation_id] = self.conversa
        return conversation_id


def transporte(*, marker: bool = False) -> tuple[TransporteChatwoot, ClientFake]:
    client = ClientFake()
    channel = TransporteChatwoot(
        cast(ChatwootClient, client),
        __import__(
            "contracts.canal", fromlist=["DescricaoDoCanal"]
        ).DescricaoDoCanal.model_validate(DESCRICAO),
        inbox_id="inbox-01",
        chave_marcador=b"marcador-sintetico-" * 3,
        marcador_verificado=marker,
        relogio=lambda: INSTANTE_PADRAO,
    )
    return channel, client


def envio() -> Envio:
    return Envio.model_validate(
        ENVIO_TEXTO
        | {
            "conversa": {"canal": ENVIO_TEXTO["destinatario"]["canal"], "id": "4217"},
            "ultima_entrada_em": INSTANTE_PADRAO,
        }
    )


def test_envia_apenas_na_conversa_registrada_e_repeticao_nao_faz_post() -> None:
    connector, client = transporte()
    message = envio()
    first = connector.enviar(message)
    second = connector.enviar(message)
    assert first == second
    assert len(client.posts) == 1
    assert client.posts[0][0] == "4217"
    assert client.posts[0][2].startswith("fz-")
    assert len(client.posts[0][2]) <= 48
    assert first.id_externo == "17"
    assert len(first.id_externo) <= 8
    assert first.status.value == "enviada"


def test_reutilizacao_da_chave_com_outro_envio_e_recusada() -> None:
    connector, client = transporte()
    message = envio()
    connector.enviar(message)
    altered = message.model_copy(
        update={"conteudo": message.conteudo.model_copy(update={"corpo": "Outro texto."})}
    )
    with pytest.raises(ChaveDeIdempotenciaReutilizada):
        connector.enviar(altered)
    assert len(client.posts) == 1


def test_source_id_opaco_deriva_da_chave_sem_pii() -> None:
    connector, _ = transporte()
    source_id = connector._source_id(envio())
    assert source_id.startswith("fz-")
    assert len(source_id) == 43
    assert "contato-ficticio" not in source_id
    assert "outbox-0001" not in source_id


def test_capacidades_nao_verificadas_ficam_sem_suporte() -> None:
    connector, _ = transporte()
    capacidades = connector.descrever().capacidades
    assert capacidades.max_botoes == 0
    assert capacidades.max_opcoes_lista == 0
    assert capacidades.tipos_de_midia == frozenset()
    assert capacidades.templates is False
    assert capacidades.status_informados == frozenset()


@pytest.mark.parametrize(
    "conteudo",
    [
        {"tipo": "escolha", "corpo": "Escolha", "opcoes": [{"id": "opcao-1", "rotulo": "Sim"}]},
        {"tipo": "midia", "midia": {"tenant_id": "empresa-aaaa", "id": "midia-0001", "tipo_de_midia": "audio"}},
        {"tipo": "template", "nome": "aviso", "idioma": "pt_BR"},
    ],
    ids=["escolha", "midia", "template"],
)
def test_conteudo_fora_das_capacidades_usa_erro_do_contrato(conteudo: dict[str, Any]) -> None:
    connector, client = transporte()
    message = envio().model_copy(update={"conteudo": conteudo})
    with pytest.raises(ConteudoNaoSuportado):
        connector.enviar(message)
    assert client.posts == []


def test_envios_ao_mesmo_destinatario_sao_serializados() -> None:
    connector, client = transporte()
    first = envio()
    second = first.model_copy(update={"chave_idempotencia": "outbox-0002"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(connector.enviar, item) for item in (first, second)]
        [future.result() for future in futures]
    assert client.max_active_posts == 1
    assert len(client.posts) == 2


def test_conversa_de_outro_contato_e_recusada_antes_do_post() -> None:
    connector, client = transporte()
    client.conversa["meta"]["sender"]["id"] = "contato-ficticio-0002"
    with pytest.raises(RecusadoPeloProvedor) as error:
        connector.enviar(envio())
    assert error.value.codigo == CODIGO_CONVERSA_DE_OUTRO_CONTATO
    assert error.value.definitivo
    assert client.posts == []


def test_sem_conversa_falha_antes_do_post() -> None:
    connector, client = transporte()
    with pytest.raises(RecusadoPeloProvedor):
        connector.enviar(Envio.model_validate(ENVIO_TEXTO | {"ultima_entrada_em": INSTANTE_PADRAO}))
    assert client.posts == []


def test_reconciliacao_sem_marcador_verificado_e_indeterminada() -> None:
    connector, client = transporte(marker=False)
    query = ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA)
    result = connector.reconciliar(query)
    assert result == ResultadoDaReconciliacao.indeterminado()
    assert client.pages == []


def test_reconciliacao_percorre_todas_as_paginas() -> None:
    connector, client = transporte(marker=True)
    message = envio()
    source_id = connector._source_id(message)
    first_page = [{"id": message_id, "source_id": "outro"} for message_id in range(40, 20, -1)]
    second_page = [{"id": 20, "source_id": source_id}]
    client.pages = [
        {"payload": first_page},
        {"payload": second_page},
        {"payload": first_page},
        {"payload": second_page},
    ]
    query_data = CONSULTA | {
        "chave_idempotencia": message.chave_idempotencia,
        "conversa": CONSULTA_COM_CONVERSA["conversa"],
    }
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(query_data))
    assert result.situacao is SituacaoDoEnvio.EFETIVADO
    assert result.id_externo == "20"
    assert client.pages == []
    assert client.page_requests == [
        ("4217", None),
        ("4217", 21),
        ("4217", None),
        ("4217", 21),
    ]


def test_reconciliacao_lista_vazia_fica_indeterminada() -> None:
    connector, client = transporte(marker=True)
    client.pages = [{"payload": []}, {"payload": []}]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()


@pytest.mark.parametrize("count", [0, 20, 21])
def test_paginacao_varre_zero_vinte_e_vinte_e_uma_mensagens(count: int) -> None:
    connector, client = transporte(marker=True)
    source_id = connector._source_id_from_key(
        ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA)
    )
    client.mensagens["4217"] = [
        {"id": message_id, "source_id": source_id if message_id == 1 else "outro"}
        for message_id in range(1, count + 1)
    ]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    if count == 0:
        assert result == ResultadoDaReconciliacao.indeterminado()
    else:
        assert result.situacao is SituacaoDoEnvio.EFETIVADO
        assert result.id_externo == "1"
    if count == 21:
        assert [before for _, before in client.page_requests] == [None, 2, None, 2]
    elif count == 20:
        assert [before for _, before in client.page_requests] == [None, 1, None, 1]
    else:
        assert [before for _, before in client.page_requests] == [None, None]


@pytest.mark.parametrize("bad_id", [0, -1, True, "17", 1.5])
def test_id_de_mensagem_invalido_falha_fechado(bad_id: Any) -> None:
    connector, client = transporte(marker=True)
    client.pages = [{"payload": [{"id": bad_id, "source_id": "marker"}]}]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()


def test_pagina_com_mais_de_vinte_mensagens_falha_fechado() -> None:
    connector, client = transporte(marker=True)
    client.pages = [{"payload": [{"id": i, "source_id": None} for i in range(1, 22)]}]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()


def test_lista_que_muda_entre_leituras_fica_indeterminada() -> None:
    connector, client = transporte(marker=True)
    source_id = connector._source_id_from_key(
        ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA)
    )
    client.pages = [
        {"payload": [{"id": 17, "source_id": source_id}]},
        {"payload": [{"id": 17, "source_id": "marcador-alterado"}]},
    ]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()


def test_marcador_em_conversa_de_outra_inbox_nao_e_efetivado() -> None:
    connector, client = transporte(marker=True)
    consulta = ConsultaDeReconciliacao.model_validate(
        CONSULTA_COM_CONVERSA
        | {"conversa": CONSULTA_COM_CONVERSA["conversa"] | {"id": "conversa-outra-inbox"}}
    )
    source_id = connector._source_id_from_key(consulta)
    client.mensagens["conversa-outra-inbox"] = [{"id": 17, "source_id": source_id}]
    result = connector.reconciliar(consulta)
    assert result == ResultadoDaReconciliacao.indeterminado()
    assert client.page_requests == []


def test_invalidar_cache_apos_restore_forca_nova_conferencia() -> None:
    connector, client = transporte()
    connector.enviar(envio())
    client.conversa["meta"]["sender"]["id"] = "contato-ficticio-0002"
    second = envio().model_copy(update={"chave_idempotencia": "outbox-0002"})
    connector.enviar(second)  # cache positivo ativo antes da restauração
    connector.invalidar_cache()
    third = envio().model_copy(update={"chave_idempotencia": "outbox-0003"})
    with pytest.raises(RecusadoPeloProvedor):
        connector.enviar(third)
    assert len(client.posts) == 2


def test_falha_de_leitura_fica_indeterminada() -> None:
    connector, client = transporte(marker=True)
    client.page_error = ErroChatwoot(503)
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()
    assert client.page_requests == [("4217", None)]


@pytest.mark.parametrize(
    "messages",
    [
        lambda source_id: [
            {"id": 17, "source_id": source_id},
            {"id": 18, "source_id": source_id},
        ],
        lambda source_id: [{"id": 17, "source_id": "marcador-sobrescrito"}],
    ],
    ids=["marcador-duplicado", "marcador-sobrescrito"],
)
def test_marcador_duplicado_ou_sobrescrito_fica_indeterminado(messages: Any) -> None:
    connector, client = transporte(marker=True)
    source_id = connector._source_id(envio())
    client.mensagens["4217"] = messages(source_id)
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()


def test_cursor_repetido_fica_indeterminado() -> None:
    connector, client = transporte(marker=True)
    page = [{"id": message_id, "source_id": None} for message_id in range(20, 0, -1)]
    client.pages = [{"payload": page}, {"payload": page}]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()
    assert client.page_requests == [("4217", None), ("4217", 1)]


def test_limite_de_paginas_fica_indeterminado() -> None:
    connector, client = transporte(marker=True)
    client.mensagens["4217"] = [
        {"id": message_id, "source_id": None} for message_id in range(1, 2002)
    ]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()
    assert len(client.page_requests) == 100


def test_timeout_sem_visibilidade_comprovada_nao_reenvia() -> None:
    connector, client = transporte(marker=False)
    client.post_error = ErroChatwoot(None)
    message = envio()
    with pytest.raises(ResultadoDesconhecido):
        connector.enviar(message)
    with pytest.raises(ResultadoDesconhecido):
        connector.enviar(message)
    assert len(client.posts) == 1
    query_data = CONSULTA | {
        "chave_idempotencia": message.chave_idempotencia,
        "conversa": CONSULTA_COM_CONVERSA["conversa"],
    }
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(query_data))
    assert result == ResultadoDaReconciliacao.indeterminado()


def test_mensagem_unica_recompõe_recibo_depois_da_reconciliação() -> None:
    connector, client = transporte(marker=True)
    client.post_error = ErroChatwoot(None)
    message = envio()
    with pytest.raises(ResultadoDesconhecido):
        connector.enviar(message)
    query_data = CONSULTA | {
        "chave_idempotencia": message.chave_idempotencia,
        "conversa": CONSULTA_COM_CONVERSA["conversa"],
    }
    client.mensagens["4217"] = [{"id": 17, "source_id": client.posts[0][2]}]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(query_data))
    assert result.situacao is SituacaoDoEnvio.EFETIVADO
    assert connector.enviar(message).id_externo == result.id_externo
    assert len(client.posts) == 1


def test_passa_casos_de_conversa_do_contrato_sem_rede() -> None:
    from connectors._testing.contract import verificar_contrato
    from contracts.fakes.canal import CASO_CHAVE_EM_OUTRA_CONVERSA, CASO_CONVERSA_ALHEIA

    connector, _ = transporte()
    casos = connector.casos_de_contrato()
    # Os demais casos do fake montam envios sem Envio.conversa. O conector deve recusá-los;
    # a equipe Claude precisa alinhar o fake comum com ADR-108 para rodar a lista inteira.
    nomes_necessarios = {CASO_CHAVE_EM_OUTRA_CONVERSA, CASO_CONVERSA_ALHEIA}
    casos_de_conversa = [caso for caso in casos if caso.nome in nomes_necessarios]
    assert {caso.nome for caso in casos_de_conversa} == nomes_necessarios

    def factory() -> TransporteChatwoot:
        return transporte()[0]

    verificar_contrato(factory, casos_de_conversa)


def test_casos_reconciliacao_com_conversa() -> None:
    from connectors._testing.contract import verificar_contrato

    connector, _ = transporte(marker=True)
    casos = connector.casos_de_contrato()
    nomes_reconciliacao = {
        "chave nunca enviada não é efetivada",
        "envio com recibo nunca é não efetivado",
        "leitura é estável e sem efeito",
        "recusa consulta de outro canal ou conta",
        "consulta sem dado pessoal",
        "falha de leitura vira indeterminado",
        "sem a conversa a leitura é indeterminada",
        "lê só a conversa da consulta",
        "conversa de outra inbox é indeterminada",
        "marcador repetido é indeterminado",
        "marcador sobrescrito nunca vira não efetivado",
    }
    casos_reconciliacao = [caso for caso in casos if caso.nome in nomes_reconciliacao]
    assert {caso.nome for caso in casos_reconciliacao} == nomes_reconciliacao

    def factory() -> TransporteChatwoot:
        return transporte(marker=True)[0]

    verificar_contrato(factory, casos_reconciliacao)
