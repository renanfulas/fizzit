"""A resposta chega ao canal uma vez, dentro do prazo, e o timeout se resolve por leitura (#194).

O cliente é o real; só o HTTP é falso. ``ChatwootSimulado`` segue as duas regras do código público
do Chatwoot (v4.17.1 e v4.20.3) que o transporte precisa respeitar:

- mensagem de saída criada com ``source_id`` é tratada como vinda do canal e não é entregue
  (``Base::SendOnChannelService``), embora a API responda 200;
- depois de entregar, o Chatwoot grava no ``source_id`` o id do canal
  (``Whatsapp::SendOnWhatsappService``).
"""

from __future__ import annotations

import io
import json
import urllib.request
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from connectors.chatwoot.client import CAMPO_DO_MARCADOR, ChatwootClient
from connectors.chatwoot.transport import TransporteChatwoot
from contracts.canal import (
    DescricaoDoCanal,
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

CONVERSA = "4217"


class Resposta(io.BytesIO):
    status = 200


class ChatwootSimulado:
    def __init__(self) -> None:
        self.corpos: list[dict[str, Any]] = []
        self.mensagens: list[dict[str, Any]] = []
        self.entregues: list[int] = []
        self.leituras = 0
        self.tempo_esgotado_antes_de_criar = False
        self.tempo_esgotado_depois_de_entregar = False
        self.entrega_so_na_leitura: int | None = None
        self.agora = 0.0
        self.demora = 0.0
        self.prazos: list[float] = []

    def __call__(self, request: urllib.request.Request, timeout: float) -> Resposta:
        self.prazos.append(timeout)
        self.agora += self.demora
        url = urlsplit(request.full_url)
        if not url.path.endswith("/messages"):
            assert url.path.endswith(f"/conversations/{CONVERSA}")
            contato = ENVIO_TEXTO["destinatario"]["id_no_canal"]
            return self._json({"inbox_id": "inbox-01", "meta": {"sender": {"id": contato}}})
        if request.get_method() == "GET":
            return self._listar(parse_qs(url.query).get("before"))
        assert isinstance(request.data, bytes)
        return self._criar(json.loads(request.data))

    @staticmethod
    def _json(corpo: dict[str, Any]) -> Resposta:
        return Resposta(json.dumps(corpo).encode())

    def _criar(self, corpo: dict[str, Any]) -> Resposta:
        self.corpos.append(corpo)
        if self.tempo_esgotado_antes_de_criar:
            raise TimeoutError
        mensagem = {
            "id": len(self.mensagens) + 1,
            "source_id": corpo.get("source_id"),
            "content_attributes": corpo.get("content_attributes") or {},
            "message_type": 1 if corpo.get("message_type", "outgoing") == "outgoing" else 0,
            "private": corpo.get("private", False),
            "status": "sent",
        }
        self.mensagens.append(mensagem)
        if self.entrega_so_na_leitura is None:
            self._entregar(mensagem)
        if self.tempo_esgotado_depois_de_entregar:
            raise TimeoutError
        return self._json(mensagem)

    def _entregar(self, mensagem: dict[str, Any]) -> None:
        if mensagem["source_id"]:
            return
        self.entregues.append(mensagem["id"])
        mensagem["source_id"] = f"wamid.ficticio-{mensagem['id']:04d}"

    def _listar(self, before: list[str] | None) -> Resposta:
        self.leituras += 1
        if self.leituras == self.entrega_so_na_leitura:
            for mensagem in self.mensagens:
                self._entregar(mensagem)
        limite = int(before[0]) if before else len(self.mensagens) + 1
        pagina = [m for m in reversed(self.mensagens) if m["id"] < limite][:20]
        return self._json({"payload": pagina})


@pytest.fixture
def chatwoot() -> ChatwootSimulado:
    return ChatwootSimulado()


@pytest.fixture
def cliente(chatwoot: ChatwootSimulado) -> ChatwootClient:
    return ChatwootClient("https://chatwoot.example.com", "1", "token-ficticio", abrir=chatwoot)


@pytest.fixture
def transporte(chatwoot: ChatwootSimulado, cliente: ChatwootClient) -> TransporteChatwoot:
    return TransporteChatwoot(
        cliente,
        DescricaoDoCanal.model_validate(DESCRICAO),
        inbox_id="inbox-01",
        chave_marcador=b"marcador-sintetico-" * 3,
        marcador_verificado=True,
        relogio=lambda: INSTANTE_PADRAO,
        tempo_limite_do_envio=4.0,
        tempo_limite_da_leitura=5.0,
        cronometro=lambda: chatwoot.agora,
    )


@pytest.fixture
def envio() -> Envio:
    conversa = {"canal": ENVIO_TEXTO["destinatario"]["canal"], "id": CONVERSA}
    return Envio.model_validate(
        ENVIO_TEXTO | {"conversa": conversa, "ultima_entrada_em": INSTANTE_PADRAO}
    )


def ler(transporte: TransporteChatwoot, envio: Envio) -> ResultadoDaReconciliacao:
    return transporte.reconciliar(
        ConsultaDeReconciliacao.model_validate(
            CONSULTA
            | {
                "chave_idempotencia": envio.chave_idempotencia,
                "conversa": CONSULTA_COM_CONVERSA["conversa"],
            }
        )
    )


def test_simulado_reproduz_o_defeito_do_source_id(
    chatwoot: ChatwootSimulado, cliente: ChatwootClient
) -> None:
    caminho = f"/api/v1/accounts/1/conversations/{CONVERSA}/messages"
    aceita = cliente._request("POST", caminho, {"content": "Olá.", "source_id": "fz-marcador"})
    assert aceita["id"] == 1  # a API aceita e devolve id
    assert chatwoot.entregues == []  # e o cliente final não recebe nada


def test_corpo_do_post_nunca_leva_source_id(
    chatwoot: ChatwootSimulado, transporte: TransporteChatwoot, envio: Envio
) -> None:
    transporte.enviar(envio)
    (corpo,) = chatwoot.corpos
    assert corpo.keys() == {"content", "message_type", "private", "content_attributes"}
    assert corpo["content_attributes"] == {
        CAMPO_DO_MARCADOR: transporte._marcador(str(envio.chave_idempotencia))
    }


def test_resposta_e_entregue_ao_canal_uma_vez(
    chatwoot: ChatwootSimulado, transporte: TransporteChatwoot, envio: Envio
) -> None:
    recibo = transporte.enviar(envio)
    assert transporte.enviar(envio) == recibo
    assert chatwoot.entregues == [1]
    lida = ler(transporte, envio)
    assert lida.situacao is SituacaoDoEnvio.EFETIVADO
    assert lida.id_externo == recibo.id_externo


def test_timeout_depois_da_entrega_e_achado_pela_leitura(
    chatwoot: ChatwootSimulado, transporte: TransporteChatwoot, envio: Envio
) -> None:
    chatwoot.tempo_esgotado_depois_de_entregar = True
    with pytest.raises(ResultadoDesconhecido):
        transporte.enviar(envio)
    lida = ler(transporte, envio)
    assert lida.situacao is SituacaoDoEnvio.EFETIVADO
    assert lida.id_externo == "1"
    assert chatwoot.entregues == [1]
    assert len(chatwoot.corpos) == 1


def test_marcador_ausente_fica_indeterminado_e_nao_autoriza_reenvio(
    chatwoot: ChatwootSimulado, transporte: TransporteChatwoot, envio: Envio
) -> None:
    chatwoot.tempo_esgotado_antes_de_criar = True
    with pytest.raises(ResultadoDesconhecido):
        transporte.enviar(envio)
    assert ler(transporte, envio) == ResultadoDaReconciliacao.indeterminado()
    assert len(chatwoot.corpos) == 1


@pytest.mark.parametrize("leitura", [1, 2])
def test_entrega_que_termina_durante_a_leitura_nao_atrapalha(
    chatwoot: ChatwootSimulado, transporte: TransporteChatwoot, envio: Envio, leitura: int
) -> None:
    """O ``source_id`` muda sozinho quando a entrega termina; não é mudança na lista.

    Vale também para a mensagem de um atendente, que não tem marcador.
    """
    chatwoot.entrega_so_na_leitura = leitura
    transporte.enviar(envio)
    chatwoot.mensagens.append({"id": 2, "source_id": None, "content_attributes": {}})
    assert chatwoot.entregues == []
    lida = ler(transporte, envio)
    assert lida.situacao is SituacaoDoEnvio.EFETIVADO
    assert lida.id_externo == "1"
    assert chatwoot.entregues == [1, 2]


@pytest.mark.parametrize(
    "atributos",
    [{"deleted": True}, {}, None],
    ids=["apagada-no-painel", "vazio", "nulo"],
)
def test_marcador_perdido_fica_indeterminado(
    chatwoot: ChatwootSimulado, transporte: TransporteChatwoot, envio: Envio, atributos: Any
) -> None:
    transporte.enviar(envio)
    chatwoot.mensagens[0]["content_attributes"] = atributos
    assert ler(transporte, envio) == ResultadoDaReconciliacao.indeterminado()


@pytest.mark.parametrize(
    "atributos",
    [[CAMPO_DO_MARCADOR], "fora do formato", {CAMPO_DO_MARCADOR: 7}],
    ids=["lista", "texto", "marcador-numerico"],
)
def test_atributos_ilegiveis_de_outra_mensagem_invalidam_a_leitura(
    chatwoot: ChatwootSimulado, transporte: TransporteChatwoot, envio: Envio, atributos: Any
) -> None:
    """Página que o conector não entende não serve de prova, mesmo com o marcador à vista."""
    transporte.enviar(envio)
    chatwoot.mensagens.append({"id": 2, "source_id": None, "content_attributes": atributos})
    assert ler(transporte, envio) == ResultadoDaReconciliacao.indeterminado()


def test_conferencia_e_envio_repartem_um_prazo_so(
    chatwoot: ChatwootSimulado, transporte: TransporteChatwoot, envio: Envio
) -> None:
    chatwoot.demora = 1.0
    transporte.enviar(envio)
    assert chatwoot.prazos == [2.0, 3.0]  # metade para conferir; o que resta para o POST


def test_prazo_vencido_antes_do_post_e_recusa_sem_enviar(
    chatwoot: ChatwootSimulado, transporte: TransporteChatwoot, envio: Envio
) -> None:
    chatwoot.demora = 4.0
    with pytest.raises(RecusadoPeloProvedor) as error:
        transporte.enviar(envio)
    assert not error.value.definitivo
    assert chatwoot.corpos == []


def test_leitura_inteira_tem_prazo_e_vence_como_indeterminado(
    chatwoot: ChatwootSimulado, transporte: TransporteChatwoot, envio: Envio
) -> None:
    transporte.enviar(envio)
    assert ler(transporte, envio).situacao is SituacaoDoEnvio.EFETIVADO
    chatwoot.prazos.clear()
    chatwoot.demora = 2.0
    assert ler(transporte, envio) == ResultadoDaReconciliacao.indeterminado()
    assert chatwoot.prazos == [5.0, 3.0, 1.0]


@pytest.mark.parametrize(
    ("campo", "valor"),
    [
        ("status", "failed"),
        ("status", None),
        ("private", True),
        ("private", None),
        ("message_type", 0),
        ("message_type", None),
    ],
)
def test_registro_que_nao_chegou_ao_cliente_nao_e_efetivado(
    chatwoot: ChatwootSimulado,
    transporte: TransporteChatwoot,
    envio: Envio,
    campo: str,
    valor: object,
) -> None:
    """A mensagem e o marcador ficam no Chatwoot, mas isso não prova que o cliente recebeu."""
    chatwoot.tempo_esgotado_depois_de_entregar = True
    with pytest.raises(ResultadoDesconhecido):
        transporte.enviar(envio)
    assert ler(transporte, envio).situacao is SituacaoDoEnvio.EFETIVADO
    chatwoot.mensagens[0][campo] = valor
    assert ler(transporte, envio) == ResultadoDaReconciliacao.indeterminado()
