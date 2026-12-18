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
        self.page_requests: list[tuple[str, str | None]] = []
        self.post_error: Exception | None = None
        self.active_posts = 0
        self.max_active_posts = 0
        self.post_guard = threading.Lock()

    def obter_conversa(self, conversation_id: str) -> dict[str, Any]:
        if conversation_id == "conversa-alheia-0001":
            raise ErroChatwoot(404, definitiva=True)
        if conversation_id == "conversa-ficticia-0003":
            return {
                "inbox_id": "inbox-01",
                "meta": {"sender": {"id": "contato-ficticio-0002"}},
            }
        return self.conversa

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
        return {"id": 17}

    def listar_mensagens(
        self, conversation_id: str, *, before: str | None = None
    ) -> dict[str, Any]:
        self.page_requests.append((conversation_id, before))
        if self.page_error is not None:
            error = self.page_error
            self.page_error = None
            raise error
        return self.pages.pop(0)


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
    client.pages = [
        {"payload": [{"id": 10, "source_id": "outro"}], "meta": {"before": "cursor-1"}},
        {"payload": [{"id": 17, "source_id": source_id}], "meta": {"before": None}},
    ]
    query_data = CONSULTA | {
        "chave_idempotencia": message.chave_idempotencia,
        "conversa": CONSULTA_COM_CONVERSA["conversa"],
    }
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(query_data))
    assert result.situacao is SituacaoDoEnvio.EFETIVADO
    assert result.id_externo == "17"
    assert client.pages == []


def test_reconciliacao_sem_cursor_terminal_fica_indeterminada() -> None:
    connector, client = transporte(marker=True)
    client.pages = [{"payload": [], "meta": {}}]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()


def test_falha_de_leitura_fica_indeterminada() -> None:
    connector, client = transporte(marker=True)
    client.page_error = ErroChatwoot(503)
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()
    assert client.page_requests == [("4217", None)]


@pytest.mark.parametrize(
    "items",
    [
        lambda source_id: [
            {"id": 17, "source_id": source_id},
            {"id": 18, "source_id": source_id},
        ],
        lambda source_id: [{"id": 17, "source_id": "marcador-sobrescrito"}],
    ],
    ids=["marcador-duplicado", "marcador-sobrescrito"],
)
def test_marcador_duplicado_ou_sobrescrito_fica_indeterminado(items: Any) -> None:
    connector, client = transporte(marker=True)
    source_id = connector._source_id(envio())
    client.pages = [{"payload": items(source_id), "meta": {"before": None}}]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()


def test_cursor_repetido_fica_indeterminado() -> None:
    connector, client = transporte(marker=True)
    client.pages = [
        {"payload": [], "meta": {"before": "cursor-repetido"}},
        {"payload": [], "meta": {"before": "cursor-repetido"}},
    ]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()
    assert client.page_requests == [("4217", None), ("4217", "cursor-repetido")]


def test_limite_de_paginas_fica_indeterminado() -> None:
    connector, client = transporte(marker=True)
    client.pages = [{"payload": [], "meta": {"before": f"cursor-{index}"}} for index in range(100)]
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
    client.pages = [
        {"payload": [{"id": 17, "source_id": client.posts[0][2]}], "meta": {"before": None}}
    ]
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
