"""Aceites sintéticos do transporte Chatwoot."""

from __future__ import annotations

import base64
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any, cast

import pytest

from connectors.chatwoot import transport as modulo_do_transporte
from connectors.chatwoot.client import CAMPO_DO_MARCADOR, ChatwootClient, ErroChatwoot
from connectors.chatwoot.transport import TransporteChatwoot
from contracts.canal import (
    CODIGO_CONVERSA_DE_OUTRO_CONTATO,
    ChaveDeIdempotenciaReutilizada,
    ConteudoNaoSuportado,
    DeliveryStatus,
    DescricaoDoCanal,
    Envio,
    ForaDaJanela,
    RecusadoPeloProvedor,
    ResultadoDesconhecido,
)
from contracts.examples.canal import DESCRICAO, ENVIO_TEXTO
from contracts.examples.reconciliacao import CONSULTA, CONSULTA_COM_CONVERSA
from contracts.fakes.canal import INSTANTE_PADRAO
from contracts.fakes.canal import casos_de_contrato as casos_canal
from contracts.fakes.reconciliacao import casos_de_contrato as casos_reconciliacao
from contracts.leitura import AutorDaMensagem
from contracts.reconciliacao import (
    ConsultaDeReconciliacao,
    ResultadoDaReconciliacao,
    SituacaoDoEnvio,
)


def mensagem(message_id: Any, marcador: Any = None, conversa: str = "4217") -> dict[str, Any]:
    """Mensagem como a leitura do Chatwoot a devolve, já entregue ao canal.

    O marcador fica em ``content_attributes``; o ``source_id`` é do provedor, com o id do canal.
    """
    atributos = {} if marcador is None else {CAMPO_DO_MARCADOR: marcador}
    return {
        "id": message_id,
        "inbox_id": "inbox-01",
        "conversation_id": conversa,
        "created_at": 1_800_000_000 + (message_id if isinstance(message_id, int) else 0),
        "source_id": "wamid.ficticio-0001",
        "content_attributes": atributos,
        "message_type": 1,
        "private": False,
        "status": "sent",
    }


def marcador_de(connector: TransporteChatwoot, origem: Envio | ConsultaDeReconciliacao) -> str:
    return connector._marcador(str(origem.chave_idempotencia))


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
        self.id_resposta: Any | None = None
        self.post_error: Exception | None = None
        self.conversa_error: Exception | None = None
        self.caixa_error: Exception | None = None
        self.conversation_reads = 0
        self.active_posts = 0
        self.max_active_posts = 0
        self.post_guard = threading.Lock()
        self.post_iniciado = threading.Event()
        self.liberar_post = threading.Event()
        self.liberar_post.set()
        self.liberar_conversa = threading.Event()
        self.liberar_conversa.set()

    def obter_caixa(self, inbox_id: str, *, prazo: float | None = None) -> dict[str, Any]:
        if self.caixa_error is not None:
            raise self.caixa_error
        return {"id": inbox_id}

    def obter_conversa(self, conversation_id: str, *, prazo: float | None = None) -> dict[str, Any]:
        self.conversation_reads += 1
        assert self.liberar_conversa.wait(timeout=5)
        if self.conversa_error is not None:
            error = self.conversa_error
            self.conversa_error = None
            raise error
        if conversation_id == "conversa-alheia-0001":
            raise ErroChatwoot(404, definitiva=True)
        return self.conversas[conversation_id]

    def criar_mensagem(
        self, conversation_id: str, content: str, marcador: str, *, prazo: float | None = None
    ) -> dict[str, Any]:
        self.posts.append((conversation_id, content, marcador))
        self.post_iniciado.set()
        assert self.liberar_post.wait(timeout=5)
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
        message_id = self.proximo_id if self.id_resposta is None else self.id_resposta
        self.proximo_id += 1
        nova = mensagem(message_id, marcador, conversation_id)
        self.mensagens.setdefault(conversation_id, []).append(nova)
        return {"id": message_id}

    def listar_mensagens(
        self, conversation_id: str, *, before: int | None = None, prazo: float | None = None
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
        return {"payload": messages[:20][::-1]}  # a mais antiga primeiro, como o Chatwoot

    def programar_falha_de_leitura(self) -> None:
        self.page_error = ErroChatwoot(503)

    def duplicar_mensagem(self, conversation_id: str, marcador: str) -> None:
        for message in self.mensagens.get(conversation_id, []):
            if message["content_attributes"].get(CAMPO_DO_MARCADOR) == marcador:
                copia = mensagem(self.proximo_id, marcador, conversation_id)
                self.mensagens[conversation_id].append(copia)
                self.proximo_id += 1
                return
        raise AssertionError("mensagem do marcador de contrato não encontrada")

    def sobrescrever_marcador(self, message_id: str) -> None:
        """Como o painel ao apagar a mensagem: os atributos dela são trocados."""
        for messages in self.mensagens.values():
            for message in messages:
                if str(message.get("id")) == message_id:
                    message["content_attributes"] = {"deleted": True}
                    return
        raise AssertionError("id de mensagem de contrato não encontrado")

    def chegar_mensagem(self, conversation_id: str, autor: AutorDaMensagem) -> str:
        """A de humano vem sem remetente nem marca, como a resposta dada pelo celular."""
        nova = mensagem(self.proximo_id, None, conversation_id)
        self.proximo_id += 1
        if autor is AutorDaMensagem.CLIENTE:
            nova["message_type"] = 0
        elif autor is AutorDaMensagem.AUTOMATICA:
            nova["message_type"] = 3
        elif autor is AutorDaMensagem.BOT:
            nova["content_attributes"] = {CAMPO_DO_MARCADOR: "fz-" + "a" * 43}
        self.mensagens.setdefault(conversation_id, []).append(nova)
        return str(nova["id"])

    def abrir_conversa(self) -> str:
        number = len(self.conversas) + 1
        conversation_id = f"conversa-ficticia-{number:04d}"
        self.conversas[conversation_id] = self.conversa
        return conversation_id


def transporte(
    *, marker: bool = False, tempo_limite_do_envio: float = 5.0
) -> tuple[TransporteChatwoot, ClientFake]:
    client = ClientFake()
    channel = TransporteChatwoot(
        cast(ChatwootClient, client),
        DescricaoDoCanal.model_validate(DESCRICAO),
        inbox_id="inbox-01",
        chave_marcador=b"marcador-sintetico-" * 3,
        marcador_verificado=marker,
        relogio=lambda: INSTANTE_PADRAO,
        tempo_limite_do_envio=tempo_limite_do_envio,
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


def casos_de_contrato_chatwoot() -> list[Any]:
    def duplicar_mensagem(impl: TransporteChatwoot, message: Envio) -> None:
        conversa = message.conversa
        if conversa is None:
            raise ValueError("caso de contrato exige Envio.conversa")
        cast(ClientFake, impl.client).duplicar_mensagem(conversa.id, marcador_de(impl, message))

    return casos_canal(
        relogio=lambda: INSTANTE_PADRAO,
        conversa="conversa-ficticia-0001",
        outra_conversa="conversa-ficticia-0002",
        conversas_alheias=("conversa-alheia-0001", "conversa-ficticia-0003"),
        provocar_recusa_transitoria=lambda impl: setattr(
            cast(TransporteChatwoot, impl).client, "conversa_error", ErroChatwoot(503)
        ),
        chegar_mensagem=lambda impl, conversa, autor: cast(
            ClientFake, cast(TransporteChatwoot, impl).client
        ).chegar_mensagem(conversa, autor),
        provocar_falha_ao_conferir=lambda impl: cast(
            ClientFake, cast(TransporteChatwoot, impl).client
        ).programar_falha_de_leitura(),
        contar_enviadas=lambda impl: len(
            cast(ClientFake, cast(TransporteChatwoot, impl).client).posts
        ),
    ) + casos_reconciliacao(
        conversa="conversa-ficticia-0001",
        relogio=lambda: INSTANTE_PADRAO,
        provocar_falha_de_leitura=lambda impl: cast(
            ClientFake, cast(TransporteChatwoot, impl).client
        ).programar_falha_de_leitura(),
        provocar_duplicata=duplicar_mensagem,
        provocar_marcador_sobrescrito=lambda impl, message_id: cast(
            ClientFake, cast(TransporteChatwoot, impl).client
        ).sobrescrever_marcador(str(message_id)),
        provocar_nova_conversa=lambda impl: cast(
            ClientFake, cast(TransporteChatwoot, impl).client
        ).abrir_conversa(),
        conversas_de_outra_inbox=("conversa-alheia-0001",),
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


def test_repeticao_depois_da_janela_fechada_retorna_recibo_existente() -> None:
    connector, client = transporte()
    message = envio()
    first = connector.enviar(message)
    connector._relogio = lambda: INSTANTE_PADRAO + timedelta(days=2)

    assert connector.enviar(message) == first
    assert len(client.posts) == 1


def test_envio_novo_depois_da_janela_fechada_e_recusado() -> None:
    connector, client = transporte()
    connector._relogio = lambda: INSTANTE_PADRAO + timedelta(days=2)
    message = envio()

    with pytest.raises(ForaDaJanela):
        connector.enviar(message)
    assert client.posts == []


def test_recibo_id_externo_opaco_curto_sem_wamid_ou_telefone() -> None:
    connector, _ = transporte()
    recibo = connector.enviar(envio())
    assert recibo.id_externo == "17"
    assert recibo.id_externo.isascii()
    assert recibo.id_externo.isdigit()
    assert len(recibo.id_externo) <= 8


@pytest.mark.parametrize(
    "external_id",
    ["wamid.ficticio-0001", "02079460011", True, "", "123456789"],
    ids=["wamid", "telefone-ficticio", "booleano", "vazio", "nove-digitos"],
)
def test_id_externo_invalido_falha_fechado_sem_memorizar(
    external_id: Any,
) -> None:
    connector, client = transporte()
    client.id_resposta = external_id
    message = envio()

    with pytest.raises(ResultadoDesconhecido):
        connector.enviar(message)

    assert message.chave_idempotencia not in connector._recibos
    client.id_resposta = 18
    recibo = connector.enviar(message)
    assert recibo.id_externo == "18"
    assert len(client.posts) == 2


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


def test_marcador_opaco_deriva_da_chave_sem_pii() -> None:
    connector, _ = transporte()
    marcador = marcador_de(connector, envio())
    assert marcador.startswith("fz-")
    assert len(marcador) == 46
    assert len(base64.urlsafe_b64decode(marcador[3:] + "==")) == 32
    assert "contato-ficticio" not in marcador
    assert "outbox-0001" not in marcador


def test_capacidades_nao_verificadas_ficam_sem_suporte() -> None:
    connector, _ = transporte()
    capacidades = connector.descrever().capacidades
    assert capacidades.max_botoes == 0
    assert capacidades.max_opcoes_lista == 0
    assert capacidades.tipos_de_midia == frozenset()
    assert capacidades.templates is False
    assert capacidades.status_informados == frozenset({DeliveryStatus.FALHOU})


@pytest.mark.parametrize("declarada", [None, False, True])
def test_conferencia_antes_do_envio_e_do_conector_e_nao_da_configuracao(
    declarada: bool | None,
) -> None:
    descricao = DescricaoDoCanal.model_validate(DESCRICAO)
    capacidades = descricao.capacidades.model_copy(update={"confere_antes_de_enviar": declarada})
    connector = TransporteChatwoot(
        cast(ChatwootClient, ClientFake()),
        descricao.model_copy(update={"capacidades": capacidades}),
        inbox_id="inbox-01",
        chave_marcador=b"marcador-sintetico-" * 3,
    )
    assert connector.descrever().capacidades.confere_antes_de_enviar is True


@pytest.mark.parametrize(
    "conteudo",
    [
        {"tipo": "escolha", "corpo": "Escolha", "opcoes": [{"id": "opcao-1", "rotulo": "Sim"}]},
        {
            "tipo": "midia",
            "midia": {
                "tenant_id": "conta-aaaaaaaaaaaaaaaag",
                "id": "midia-0001",
                "tipo_de_midia": "audio",
            },
        },
        {"tipo": "template", "nome": "aviso", "idioma": "pt_BR"},
        {"tipo": "texto", "corpo": " \n\t"},
    ],
    ids=["escolha", "midia", "template", "texto-em-branco"],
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
    assert connector._locks == {}


def test_locks_de_destinatarios_inativos_sao_removidos() -> None:
    connector, client = transporte()
    original = envio()
    assert original.conversa is not None

    for numero in range(2, 5):
        contato = f"contato-ficticio-{numero:04d}"
        conversa = f"conversa-ficticia-{numero:04d}"
        client.conversas[conversa] = {
            "inbox_id": "inbox-01",
            "meta": {"sender": {"id": contato}},
        }
        message = original.model_copy(
            update={
                "chave_idempotencia": f"outbox-{numero:04d}",
                "destinatario": original.destinatario.model_copy(update={"id_no_canal": contato}),
                "conversa": original.conversa.model_copy(update={"id": conversa}),
            }
        )

        connector.enviar(message)

    assert connector._locks == {}


def test_mesma_chave_concorrente_em_destinatarios_diferentes_so_envia_uma_vez() -> None:
    connector, client = transporte()
    first = envio()
    assert first.conversa is not None
    second = first.model_copy(
        update={
            "destinatario": first.destinatario.model_copy(
                update={"id_no_canal": "contato-ficticio-0002"}
            ),
            "conversa": first.conversa.model_copy(update={"id": "conversa-ficticia-0003"}),
        }
    )

    def tentar(message: Envio) -> str:
        try:
            connector.enviar(message)
        except ChaveDeIdempotenciaReutilizada:
            return "reutilizada"
        return "enviada"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(tentar, (first, second)))

    assert sorted(outcomes) == ["enviada", "reutilizada"]
    assert len(client.posts) == 1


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
    marcador = marcador_de(connector, message)
    first_page = [mensagem(message_id, "outro") for message_id in range(40, 20, -1)]
    second_page = [mensagem(20, marcador)]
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


def test_mensagem_unica_recompoe_recibo_e_multiplas_falham_fechado() -> None:
    connector, client = transporte(marker=True)
    consulta = ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA)
    marcador = marcador_de(connector, consulta)
    client.mensagens["4217"] = [mensagem(17, marcador)]

    recibo = connector.reconciliar(consulta)
    assert recibo.situacao is SituacaoDoEnvio.EFETIVADO
    assert recibo.id_externo == "17"

    client.mensagens["4217"].append(mensagem(18, marcador))
    assert connector.reconciliar(consulta) == ResultadoDaReconciliacao.indeterminado()


def test_recibo_nao_confunde_envio_com_status_do_inbox() -> None:
    connector, client = transporte()
    recibo = connector.enviar(envio())
    assert recibo.status.value == "enviada"
    assert client.conversa["inbox_id"] == "inbox-01"
    assert len(client.posts) == 1


def test_reconciliacao_lista_vazia_fica_indeterminada() -> None:
    connector, client = transporte(marker=True)
    client.pages = [{"payload": []}, {"payload": []}]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()


@pytest.mark.parametrize("count", [0, 20, 21])
def test_paginacao_varre_zero_vinte_e_vinte_e_uma_mensagens(count: int) -> None:
    connector, client = transporte(marker=True)
    marcador = marcador_de(connector, ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    client.mensagens["4217"] = [
        mensagem(message_id, marcador if message_id == 1 else "outro")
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
    client.pages = [{"payload": [mensagem(bad_id, "marker")]}]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()


def test_pagina_com_mais_de_vinte_mensagens_falha_fechado() -> None:
    connector, client = transporte(marker=True)
    client.pages = [{"payload": [mensagem(i) for i in range(1, 22)]}]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()


def test_lista_que_muda_entre_leituras_fica_indeterminada() -> None:
    connector, client = transporte(marker=True)
    marcador = marcador_de(connector, ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    client.pages = [
        {"payload": [mensagem(17, marcador)]},
        {"payload": [mensagem(17, "marcador-alterado")]},
    ]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()


def test_marcador_em_conversa_de_outra_inbox_nao_e_efetivado() -> None:
    connector, client = transporte(marker=True)
    consulta = ConsultaDeReconciliacao.model_validate(
        CONSULTA_COM_CONVERSA
        | {"conversa": CONSULTA_COM_CONVERSA["conversa"] | {"id": "conversa-outra-inbox"}}
    )
    marcador = marcador_de(connector, consulta)
    client.mensagens["conversa-outra-inbox"] = [mensagem(17, marcador)]
    result = connector.reconciliar(consulta)
    assert result == ResultadoDaReconciliacao.indeterminado()
    assert client.page_requests == []


def test_revalida_vinculo_atual_antes_de_cada_post() -> None:
    connector, client = transporte()
    connector.enviar(envio())
    client.conversa["meta"]["sender"]["id"] = "contato-ficticio-0002"
    second = envio().model_copy(update={"chave_idempotencia": "outbox-0002"})
    with pytest.raises(RecusadoPeloProvedor) as error:
        connector.enviar(second)
    assert error.value.codigo == CODIGO_CONVERSA_DE_OUTRO_CONTATO
    assert error.value.definitivo
    assert client.conversation_reads == 2
    assert len(client.posts) == 1


def test_falha_de_leitura_fica_indeterminada() -> None:
    connector, client = transporte(marker=True)
    client.page_error = ErroChatwoot(503)
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()
    assert client.page_requests == [("4217", None)]


@pytest.mark.parametrize(
    "messages",
    [
        lambda marcador: [
            mensagem(17, marcador),
            mensagem(18, marcador),
        ],
        lambda marcador: [mensagem(17, "marcador-sobrescrito")],
    ],
    ids=["marcador-duplicado", "marcador-sobrescrito"],
)
def test_marcador_duplicado_ou_sobrescrito_fica_indeterminado(messages: Any) -> None:
    connector, client = transporte(marker=True)
    marcador = marcador_de(connector, envio())
    client.mensagens["4217"] = messages(marcador)
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()


def test_cursor_repetido_fica_indeterminado() -> None:
    connector, client = transporte(marker=True)
    page = [mensagem(message_id) for message_id in range(20, 0, -1)]
    client.pages = [{"payload": page}, {"payload": page}]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()
    assert client.page_requests == [("4217", None), ("4217", 1)]


def test_limite_de_paginas_fica_indeterminado() -> None:
    connector, client = transporte(marker=True)
    client.mensagens["4217"] = [mensagem(message_id) for message_id in range(1, 2002)]
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(CONSULTA_COM_CONVERSA))
    assert result == ResultadoDaReconciliacao.indeterminado()
    assert len(client.page_requests) == 100


def test_timeout_sem_visibilidade_comprovada_nao_reenvia() -> None:
    connector, client = transporte(marker=False)
    client.post_error = ErroChatwoot(None)
    message = envio()
    with pytest.raises(ResultadoDesconhecido):
        connector.enviar(message)
    # O chamador não faz uma segunda chamada sem prova de nao_efetivado.
    assert len(client.posts) == 1
    query_data = CONSULTA | {
        "chave_idempotencia": message.chave_idempotencia,
        "conversa": CONSULTA_COM_CONVERSA["conversa"],
    }
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(query_data))
    assert result == ResultadoDaReconciliacao.indeterminado()


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirect_no_post_fica_desconhecido_e_sem_retry_interno(status: int) -> None:
    connector, client = transporte()
    client.post_error = ErroChatwoot(status, definitiva=False)
    message = envio()

    with pytest.raises(ResultadoDesconhecido):
        connector.enviar(message)
    assert len(client.posts) == 1


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422, 429, 503])
def test_status_sem_prova_de_nao_admissao_fica_desconhecido(status: int) -> None:
    connector, client = transporte()
    client.post_error = ErroChatwoot(status, definitiva=status in {400, 401, 403, 404, 422})
    with pytest.raises(ResultadoDesconhecido):
        connector.enviar(envio())
    assert len(client.posts) == 1


def test_resultado_desconhecido_nao_memoriza_chave_de_tentativa_autorizada() -> None:
    connector, client = transporte()
    client.post_error = ErroChatwoot(None)
    message = envio()
    with pytest.raises(ResultadoDesconhecido):
        connector.enviar(message)
    assert client.mensagens == {}  # o fake provou que a tentativa não foi efetivada

    recibo = connector.enviar(message)
    assert recibo.id_externo == "17"
    assert len(client.posts) == 2


def test_reconciliacao_efetivada_nao_registra_chave_no_transporte() -> None:
    connector, client = transporte(marker=True)
    message = envio()
    client.mensagens["4217"] = [mensagem(17, marcador_de(connector, message))]
    client.proximo_id = 18
    query_data = CONSULTA | {
        "chave_idempotencia": message.chave_idempotencia,
        "conversa": CONSULTA_COM_CONVERSA["conversa"],
    }
    result = connector.reconciliar(ConsultaDeReconciliacao.model_validate(query_data))
    assert result.situacao is SituacaoDoEnvio.EFETIVADO

    altered = message.model_copy(
        update={"conteudo": message.conteudo.model_copy(update={"corpo": "Outro texto."})}
    )
    assert connector.enviar(altered).id_externo == "18"
    assert len(client.posts) == 1


@pytest.mark.parametrize("marker", [False, True], ids=["sem-marcador", "com-marcador"])
def test_passa_todos_os_casos_do_contrato_sem_rede(marker: bool) -> None:
    from connectors._testing.contract import verificar_contrato

    verificar_contrato(
        lambda: transporte(marker=marker)[0],
        casos_de_contrato_chatwoot(),
    )


@pytest.mark.parametrize("ilegivel", [None, "", True, {}], ids=["nulo", "vazio", "bool", "objeto"])
@pytest.mark.parametrize("campo", ["inbox", "contato"])
def test_conferencia_sem_id_legivel_e_recusa_transitoria(campo: str, ilegivel: Any) -> None:
    """Sem o id não há prova de conversa trocada, que é o código de alerta de dado pessoal."""
    connector, client = transporte()
    if campo == "inbox":
        client.conversa["inbox_id"] = ilegivel
    else:
        client.conversa["meta"]["sender"]["id"] = ilegivel
    with pytest.raises(RecusadoPeloProvedor) as error:
        connector.enviar(envio())
    assert error.value.codigo == "conferencia-indeterminada"
    assert not error.value.definitivo
    assert client.posts == []


@pytest.mark.parametrize("mesma_chave", [True, False], ids=["mesma-chave", "mesmo-destinatario"])
def test_espera_pela_vez_tem_prazo(mesma_chave: bool) -> None:
    """Mesma chave: a outra chamada pode ter enviado. Outra chave: nada desta saiu."""
    connector, client = transporte(tempo_limite_do_envio=0.2)
    first = envio()
    second = (
        first if mesma_chave else first.model_copy(update={"chave_idempotencia": "outbox-0002"})
    )
    client.liberar_post.clear()
    with ThreadPoolExecutor(max_workers=1) as pool:
        em_andamento = pool.submit(connector.enviar, first)
        try:
            assert client.post_iniciado.wait(timeout=5)
            inicio = time.monotonic()
            with pytest.raises((ResultadoDesconhecido, RecusadoPeloProvedor)) as error:
                connector.enviar(second)
            assert time.monotonic() - inicio < 2
        finally:
            client.liberar_post.set()
        em_andamento.result()
    if mesma_chave:
        assert isinstance(error.value, ResultadoDesconhecido)
    else:
        assert isinstance(error.value, RecusadoPeloProvedor)
        assert not error.value.definitivo
    assert len(client.posts) == 1
    assert connector._locks == {}
    assert connector._locks_idempotencia == {}


def test_memoria_de_recibos_tem_teto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(modulo_do_transporte, "MAX_RECIBOS", 2)
    connector, _ = transporte()
    for numero in range(1, 5):
        connector.enviar(envio().model_copy(update={"chave_idempotencia": f"outbox-{numero:04d}"}))
    assert list(connector._recibos) == ["outbox-0003", "outbox-0004"]


def test_impressao_do_envio_depende_do_segredo() -> None:
    connector, _ = transporte()
    outro, _ = transporte()
    outro._hmac_key = b"outro-segredo-sintetico-" * 2
    assert connector._impressao(envio()) != outro._impressao(envio())


@pytest.mark.parametrize("limite", [0.0, -1.0, float("inf"), float("nan")])
def test_tempo_limite_invalido_e_recusado(limite: float) -> None:
    with pytest.raises(ValueError, match="tempo-limite"):
        transporte(tempo_limite_do_envio=limite)


def esperar_usos(connector: TransporteChatwoot, usos: int) -> None:
    """Espera ``usos`` chamadas da chave padrão estarem dentro de ``enviar``."""
    limite = time.monotonic() + 2
    while (vez := connector._locks_idempotencia.get("outbox-0001")) is None or vez.usos < usos:
        assert time.monotonic() < limite
        time.sleep(0.001)


@pytest.mark.parametrize("conferencia_falha", [False, True], ids=["conferiria", "falharia"])
def test_quem_espera_a_mesma_chave_herda_o_resultado_desconhecido(conferencia_falha: bool) -> None:
    """A primeira pode ter enviado: a segunda não faz outro POST nem diz que nada saiu."""
    connector, client = transporte()
    client.liberar_post.clear()
    client.post_error = ErroChatwoot(None)
    with ThreadPoolExecutor(max_workers=2) as pool:
        primeira = pool.submit(connector.enviar, envio())
        try:
            assert client.post_iniciado.wait(timeout=5)
            segunda = pool.submit(connector.enviar, envio())
            esperar_usos(connector, 2)
            if conferencia_falha:
                client.conversa_error = ErroChatwoot(503)
        finally:
            client.liberar_post.set()
        for chamada in (primeira, segunda):
            with pytest.raises(ResultadoDesconhecido):
                chamada.result()
    assert len(client.posts) == 1
    assert connector._locks_idempotencia == {}
    client.conversa_error = None
    assert connector.enviar(envio()).id_externo == "17"  # sozinha, depois da leitura, é tentada


@pytest.mark.parametrize("status", [404, 502, None])
def test_404_de_quem_esta_na_frente_do_chatwoot_nao_e_conversa_inexistente(
    status: int | None,
) -> None:
    connector, client = transporte()
    client.conversa_error = ErroChatwoot(404)
    client.caixa_error = ErroChatwoot(status)
    with pytest.raises(RecusadoPeloProvedor) as error:
        connector.enviar(envio())
    assert (error.value.codigo, error.value.definitivo) == ("conferencia-indisponivel", False)
    assert client.posts == []


def test_200_que_nao_e_a_caixa_nao_prova_conversa_inexistente(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector, client = transporte()
    client.conversa_error = ErroChatwoot(404)
    monkeypatch.setattr(client, "obter_caixa", lambda *_, **__: {"status": "ok"})
    with pytest.raises(RecusadoPeloProvedor) as error:
        connector.enviar(envio())
    assert (error.value.codigo, error.value.definitivo) == ("conferencia-indisponivel", False)


def test_conversa_que_o_chatwoot_diz_nao_poder_responder_e_recusada() -> None:
    """Ele aceitaria o texto com 200 e o marcaria como ``failed`` depois do recibo."""
    connector, client = transporte()
    client.conversa["can_reply"] = False
    with pytest.raises(ForaDaJanela):
        connector.enviar(envio())
    assert client.posts == []
    client.conversa["can_reply"] = True
    connector.enviar(envio())


@pytest.mark.parametrize(
    ("corpo", "sai"),
    [
        ("a" * 4096, True),
        ("a" * 4097, False),
        ("*" * 4096, True),  # a barra não chega ao cliente
        ("{" * 2049, False),  # o caractere invisível chega
        ("\U0001f35e" * 2049, False),
        ("a \r\n" * 2048, True),  # o espaço no fim da linha não chega
    ],
    ids=["no-limite", "acima", "marcacao", "chaves", "emoji", "espacos"],
)
def test_texto_acima_do_limite_do_whatsapp_nao_sai(corpo: str, sai: bool) -> None:
    connector, client = transporte()
    message = Envio.model_validate(
        envio().model_dump() | {"conteudo": {"tipo": "texto", "corpo": corpo}}
    )
    if sai:
        connector.enviar(message)
    else:
        with pytest.raises(RecusadoPeloProvedor) as error:
            connector.enviar(message)
        assert (error.value.codigo, error.value.definitivo) == ("texto-acima-do-limite", True)
    assert len(client.posts) == sai


@pytest.mark.parametrize("falta", ["inbox", "contato"])
def test_id_que_nao_bate_prova_conversa_trocada_sem_o_outro(falta: str) -> None:
    connector, client = transporte()
    if falta == "inbox":
        client.conversa.update(inbox_id=None, meta={"sender": {"id": "contato-ficticio-0002"}})
    else:
        client.conversa.update(inbox_id="inbox-02", meta={"sender": {}})
    with pytest.raises(RecusadoPeloProvedor) as error:
        connector.enviar(envio())
    assert error.value.codigo == CODIGO_CONVERSA_DE_OUTRO_CONTATO
    assert error.value.definitivo


def test_quem_espera_a_mesma_chave_tenta_depois_de_uma_recusa() -> None:
    """A primeira foi recusada antes do POST: nada saiu, e a segunda segue normal."""
    connector, client = transporte()
    client.liberar_conversa.clear()
    client.conversa_error = ErroChatwoot(503)
    with ThreadPoolExecutor(max_workers=2) as pool:
        primeira = pool.submit(connector.enviar, envio())
        try:
            esperar_usos(connector, 1)
            segunda = pool.submit(connector.enviar, envio())
            esperar_usos(connector, 2)
        finally:
            client.liberar_conversa.set()
        resultados = [chamada.exception() or chamada.result() for chamada in (primeira, segunda)]
    assert sorted(type(resultado).__name__ for resultado in resultados) == [
        "Recibo",
        "RecusadoPeloProvedor",
    ]
    assert len(client.posts) == 1
