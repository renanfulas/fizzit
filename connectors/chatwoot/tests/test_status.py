"""A recusa do canal depois do recibo é lida pela porta de status de entrega (ADR-116, #204).

O cliente é o real; só o HTTP é falso. A forma de ``status``, ``external_error`` e da mensagem
apagada segue o código público do Chatwoot (v4.17.1 e v4.20.3). Dados fictícios.
"""

from __future__ import annotations

import logging
import urllib.request
from typing import Any

import pytest

from connectors._testing.contract import verificar_contrato
from connectors.chatwoot.client import ChatwootClient
from connectors.chatwoot.montagem import (
    ConfiguracaoDoChatwoot,
    SegredosDoChatwoot,
    build_chatwoot,
)
from connectors.chatwoot.tests.simulado import (
    CAIXA,
    FALHAS,
    INICIO,
    OUTRA_CAIXA,
    TELEFONE,
    ChatwootSimulado,
    Resposta,
)
from connectors.chatwoot.transport import TransporteChatwoot
from contracts.canal import ConversaNoCanal, DeliveryStatus, DescricaoDoCanal
from contracts.examples.canal import DESCRICAO
from contracts.fakes.status_de_entrega import casos_de_contrato, consulta_de_status_ficticia
from contracts.status_de_entrega import LeitorDeStatusDeEntrega, StatusLido

CONVERSA = 4217
ALHEIA = 4218
CONTATO = str(9000 + CONVERSA)
CODIGO = "131047"


class Bancada:
    """Um Chatwoot falso por transporte, para os ganchos do contrato mexerem no certo."""

    def __init__(self) -> None:
        self.simulados: dict[int, ChatwootSimulado] = {}
        self._vivos: list[TransporteChatwoot] = []

    def novo(self) -> TransporteChatwoot:
        chatwoot = ChatwootSimulado()
        chatwoot.abrir(CONVERSA, hora=INICIO)
        chatwoot.abrir(ALHEIA, hora=INICIO, caixa=OUTRA_CAIXA)
        transporte = transporte_com(chatwoot)
        self.simulados[id(transporte)] = chatwoot
        self._vivos.append(transporte)
        return transporte

    def de(self, impl: object) -> ChatwootSimulado:
        return self.simulados[id(impl)]

    def mensagem(self, impl: object, id_externo: str) -> dict[str, Any]:
        return next(
            m
            for mensagens in self.de(impl).mensagens.values()
            for m in mensagens
            if str(m["id"]) == id_externo
        )


def transporte_com(chatwoot: ChatwootSimulado) -> TransporteChatwoot:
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
    ).transporte


BANCADA = Bancada()


def _falhar(erro: str | None) -> Any:
    def gancho(impl: object, id_externo: str) -> None:
        mensagem = BANCADA.mensagem(impl, id_externo)
        mensagem["status"] = "failed"
        if erro is not None:
            mensagem["content_attributes"] = mensagem["content_attributes"] | {
                "external_error": erro
            }

    return gancho


def _excluir(impl: object, id_externo: str) -> None:
    BANCADA.mensagem(impl, id_externo)["content_attributes"] = {"deleted": True}


def _entregar(impl: object, id_externo: str) -> None:
    BANCADA.mensagem(impl, id_externo)["status"] = "delivered"


CASOS = casos_de_contrato(
    CONTATO,
    provocar_falha_de_entrega=_falhar(f"{CODIGO}: Re-engagement message"),
    codigo_da_falha=CODIGO,
    provocar_falha_sem_codigo=_falhar("Template not found or invalid template name"),
    provocar_falha_de_leitura=lambda impl: BANCADA.de(impl).falhas.append(FALHAS["503"]),
    provocar_exclusao=_excluir,
    contar_enviadas=lambda impl: len(BANCADA.de(impl).posts),
    conversa=str(CONVERSA),
    conversas_de_outra_inbox=(str(ALHEIA), "999"),
    provocar_entrega=_entregar,
)


@pytest.mark.parametrize("caso", CASOS, ids=lambda caso: caso.nome)
def test_passa_o_contrato_do_status_de_entrega(caso: Any) -> None:
    verificar_contrato(BANCADA.novo, [caso])


def test_so_declara_falhou_e_oferece_a_porta() -> None:
    transporte = BANCADA.novo()
    assert isinstance(transporte, LeitorDeStatusDeEntrega)
    assert transporte.descrever().capacidades.status_informados == frozenset(
        {DeliveryStatus.FALHOU}
    )


def ler(
    transporte: TransporteChatwoot, id_externo: str, conversa: int | None = CONVERSA
) -> StatusLido:
    canal = transporte.descrever().canal
    na = None if conversa is None else ConversaNoCanal(canal=canal, id=str(conversa))
    return transporte.ler_status(
        consulta_de_status_ficticia(canal, id_externo, conversa=None if na is None else na.id)
    )


def com_mensagem(**campos: Any) -> tuple[TransporteChatwoot, str]:
    transporte = BANCADA.novo()
    mensagem = BANCADA.de(transporte).escrever(CONVERSA, INICIO + 1, **campos)
    return transporte, str(mensagem["id"])


@pytest.mark.parametrize(
    ("erro", "codigo"),
    [
        ("131047: Re-engagement message", "131047"),
        ("(#131030) Recipient phone number not in allowed list", "131030"),
        ("Template not found or invalid template name", None),
        ("1234567: longo demais", None),
        ("Cliente Teste: 131047", None),
        ("", None),
        (None, None),
        (131047, None),
    ],
)
def test_so_o_codigo_do_erro_sai_do_conector(erro: object, codigo: str | None) -> None:
    transporte, ident = com_mensagem(status="failed", content_attributes={"external_error": erro})
    assert ler(transporte, ident) == StatusLido.falhou(codigo)


@pytest.mark.parametrize("status", ["sent", "delivered", "read"])
def test_aceita_ou_confirmada_sai_como_enviada(status: str) -> None:
    transporte, ident = com_mensagem(status=status)
    assert ler(transporte, ident) == StatusLido(status=DeliveryStatus.ENVIADA)


@pytest.mark.parametrize(
    "campos",
    [
        {"status": None},
        {"status": "progress"},
        {"status": {}},
        {"private": True, "status": "failed"},
        {"message_type": 0, "status": "failed"},
        {"content_attributes": {"deleted": True}},
        {"content_attributes": "ilegivel"},
        {"inbox_id": OUTRA_CAIXA, "status": "failed"},
        {"conversation_id": ALHEIA, "status": "failed"},
    ],
)
def test_sem_leitura_confiavel_e_indeterminado(campos: dict[str, Any]) -> None:
    transporte, ident = com_mensagem()
    BANCADA.mensagem(transporte, ident).update(campos)  # como o Chatwoot a devolveria depois
    assert ler(transporte, ident) == StatusLido.indeterminado()


def test_texto_do_provedor_nao_vai_para_log_nem_retorno(
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    erro = f"131026: Cliente Teste {TELEFONE} fora do alcance"
    transporte, ident = com_mensagem(status="failed", content_attributes={"external_error": erro})
    with caplog.at_level(logging.DEBUG):
        lido = ler(transporte, ident)
    assert lido == StatusLido.falhou("131026")
    assert "Cliente Teste" not in repr(lido) and TELEFONE not in repr(lido)
    assert caplog.records == []
    assert capsys.readouterr() == ("", "")


def test_falha_em_conversa_de_outra_caixa_nao_e_lida() -> None:
    transporte = BANCADA.novo()
    mensagem = BANCADA.de(transporte).escrever(ALHEIA, INICIO + 1, status="failed")
    assert ler(transporte, str(mensagem["id"]), conversa=ALHEIA) == StatusLido.indeterminado()


def test_mensagem_que_falhou_e_foi_apagada_continua_falha() -> None:
    transporte, ident = com_mensagem(status="failed", content_attributes={"deleted": True})
    assert ler(transporte, ident) == StatusLido.falhou()


def test_le_mensagem_antiga_numa_consulta_so() -> None:
    transporte, ident = com_mensagem(status="failed")
    chatwoot = BANCADA.de(transporte)
    for hora in range(2, 30):
        chatwoot.escrever(CONVERSA, INICIO + hora)
    chatwoot.pedidos.clear()
    assert ler(transporte, ident) == StatusLido.falhou()
    assert chatwoot.pedidos == [f"conversations/{CONVERSA}/messages"]


@pytest.mark.parametrize("ident", ["abc", "0", "-1", "1234567890"])
def test_id_fora_do_formato_nem_consulta(ident: str) -> None:
    transporte = BANCADA.novo()
    assert ler(transporte, ident) == StatusLido.indeterminado()
    assert BANCADA.de(transporte).pedidos == []


@pytest.mark.parametrize("falha", FALHAS)
def test_falha_do_chatwoot_e_indeterminado_sem_log(
    falha: str, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    transporte, ident = com_mensagem(status="failed")
    BANCADA.de(transporte).falhas.append(FALHAS[falha])
    with caplog.at_level(logging.DEBUG):
        assert ler(transporte, ident) == StatusLido.indeterminado()
    assert caplog.records == []
    assert capsys.readouterr() == ("", "")


def test_a_consulta_tem_tempo_limite() -> None:
    prazos: list[float] = []

    def abrir(request: urllib.request.Request, timeout: float) -> Resposta:
        prazos.append(timeout)
        raise TimeoutError

    transporte = TransporteChatwoot(
        ChatwootClient("https://chatwoot.example.com", "1", "token-ficticio", abrir=abrir),
        DescricaoDoCanal.model_validate(DESCRICAO),
        inbox_id=str(CAIXA),
        chave_marcador=b"marcador-sintetico-" * 3,
        tempo_limite_da_leitura=2.0,
        cronometro=lambda: 0.0,
    )
    assert ler(transporte, "101") == StatusLido.indeterminado()
    assert prazos == [2.0]
