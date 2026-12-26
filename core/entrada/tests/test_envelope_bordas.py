"""Bordas do envelope da C0.6 (além dos aceites): formato da mensagem, `repr`, código HTTP,
evento sem mensagem e interpretador fora do contrato."""

from __future__ import annotations

import uuid
from typing import Any, cast

import pytest
from sqlalchemy import Engine

from contracts.rotas import OrigemAutenticada
from core.entrada.api import (
    Admitida,
    Duplicada,
    EmQuarentena,
    MensagemInvalida,
    MensagemRecebida,
    Recusada,
    codigo_http,
)
from core.entrada.tests.apoio_ingress import (
    INBOX_A,
    NS_A,
    A,
    contar,
    corpo,
    linhas,
    montar,
    pendentes,
    receber,
    requisicao,
    wamid_sintetico,
)


def test_codigo_http_so_200_para_ack() -> None:
    assert codigo_http(Admitida()) == 200
    assert codigo_http(Duplicada()) == 200
    assert codigo_http(EmQuarentena()) == 200
    for invalido in (None, object(), 200, "Admitida"):
        with pytest.raises(TypeError):
            codigo_http(invalido)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "ajuste",
    [
        {"conversa": ""},
        {"conversa": "com espaço"},
        {"conversa": "x" * 257},
        {"remetente": ""},
        {"remetente": 5511},
        {"id_mensagem": "wamid com espaço"},
        {"id_mensagem": "w" * 513},
        {"texto": b"bytes"},
        {"midias": ["lista"]},
        {"midias": tuple(f"midia-{i}" for i in range(33))},
        {"midias": ("midia com espaço",)},
    ],
)
def test_mensagem_fora_do_formato_recusada_sem_eco(ajuste: dict[str, Any]) -> None:
    campos: dict[str, Any] = {
        "conversa": "conversa-0001",
        "remetente": "remetente-0001",
        "id_mensagem": wamid_sintetico("borda-0001"),
        "texto": "Cliente Teste",
        "midias": (),
    }
    campos.update(ajuste)
    with pytest.raises(MensagemInvalida) as erro:
        MensagemRecebida(**campos)
    for valor in ajuste.values():
        if isinstance(valor, str) and len(valor) > 3:
            assert valor not in str(erro.value)


def test_repr_da_mensagem_sem_campo() -> None:
    mensagem = MensagemRecebida(
        conversa="conversa-0001",
        remetente="remetente-0001",
        id_mensagem=wamid_sintetico("repr-0001"),
        texto="Cliente Teste MARCADOR",
        midias=("midia-0001",),
    )
    for campo in ("conversa-0001", "remetente-0001", "repr-0001", "MARCADOR", "midia-0001"):
        assert campo not in repr(mensagem) and campo not in str(mensagem)


class _SemMensagem:
    def __init__(self) -> None:
        self.chamadas = 0

    def interpretar(self, origem: object, corpo: bytes) -> None:
        self.chamadas += 1
        return None


class _ForaDoContrato:
    def interpretar(self, origem: object, corpo: bytes) -> object:
        return {"conversa": "conversa-0001"}


@pytest.mark.banco
def test_evento_sem_mensagem_deduplica_sem_envelope(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.entrada import api

    ingress = montar(chaves)
    sem_mensagem = _SemMensagem()
    ingress.entrada._entregar = api.Envelopes(
        chaves=lambda conta: chaves[conta], interpretador=sem_mensagem
    ).entregar
    req = requisicao("evento-status-0001", corpo())
    assert isinstance(receber(banco_ingress, ingress, req).resultado, Admitida)
    assert isinstance(receber(banco_ingress, ingress, req).resultado, Duplicada)
    assert sem_mensagem.chamadas == 1
    assert contar(engine_admin, "entrada_evento") == 1
    assert contar(engine_admin, "entrada_envelope") == 0
    assert pendentes(banco_ingress, chaves, A) == []


@pytest.mark.banco
def test_interpretador_fora_do_contrato_vai_para_a_quarentena_da_conta(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.entrada import api

    ingress = montar(chaves)
    ingress.entrada._entregar = api.Envelopes(
        chaves=lambda conta: chaves[conta], interpretador=cast(Any, _ForaDoContrato())
    ).entregar
    # Objeto fora do contrato é falha do interpretador (A1 do #69): nenhum evento nem envelope;
    # a cópia fica na quarentena da própria conta e o 200 vem depois do commit dela (ADR-100).
    resposta = receber(banco_ingress, ingress, requisicao("evento-0001", corpo()))
    assert resposta.resultado == EmQuarentena(motivo="interpretacao")
    assert resposta.status == 200
    assert contar(engine_admin, "entrada_evento") == 0
    assert contar(engine_admin, "entrada_envelope") == 0
    assert contar(engine_admin, "entrada_quarentena") == 1


@pytest.mark.banco
def test_marcar_consumidos_e_limites_da_fila(banco_ingress: Engine, chaves: dict[str, Any]) -> None:
    from core.base.api import transacao
    from core.entrada import api

    ingress = montar(chaves)
    for numero in range(3):
        receber(
            banco_ingress,
            ingress,
            requisicao(
                f"evento-{numero:04d}",
                corpo(id_mensagem=wamid_sintetico(f"fila-{numero}")),
            ),
        )
    with transacao(banco_ingress, A) as tx:
        [ref] = api.conversas_pendentes(tx, limite=10)
        primeiros = api.envelopes_pendentes(tx, chaves[A], ref, limite=2)
        assert len(primeiros) == 2
        assert api.marcar_consumidos(tx, []) == 0
        assert api.marcar_consumidos(tx, [uuid.uuid4()]) == 0
        assert api.marcar_consumidos(tx, [e.id for e in primeiros]) == 2
        [ultimo] = api.envelopes_pendentes(tx, chaves[A], ref, limite=10)
        assert ultimo.id not in {e.id for e in primeiros}
        # Consumido continua legível pelo id (histórico), fora da fila.
        assert api.ler_envelope(tx, chaves[A], primeiros[0].id) is not None
        for invalido in (0, -1, True):
            with pytest.raises(ValueError):
                api.conversas_pendentes(tx, limite=invalido)
        with pytest.raises(TypeError):
            api.marcar_consumidos(tx, ["nao-e-uuid"])  # type: ignore[list-item]


def test_recusada_nunca_200() -> None:
    from typing import get_args

    from core.entrada.api import MotivoDeRecusa

    for motivo in get_args(MotivoDeRecusa):
        assert codigo_http(Recusada(motivo)) != 200


def _cadeia(erro: BaseException) -> list[BaseException]:
    vistas: list[BaseException] = []
    atual: BaseException | None = erro
    while atual is not None and atual not in vistas:
        vistas.append(atual)
        atual = atual.__cause__ or atual.__context__
    return vistas


@pytest.mark.parametrize("campo", ["texto", "remetente"])
def test_surrogate_isolado_recusado_sem_o_valor_na_excecao(campo: str) -> None:
    valor = "MARCADOR-SURROGATE-" + "\ud83d"
    campos: dict[str, Any] = {
        "conversa": "conversa-0001",
        "remetente": "remetente-0001",
        "id_mensagem": wamid_sintetico("surrogate-0001"),
        "texto": "Cliente Teste",
    }
    campos[campo] = valor
    with pytest.raises(MensagemInvalida) as erro:
        MensagemRecebida(**campos)
    for excecao in _cadeia(erro.value):
        assert not isinstance(excecao, UnicodeError)
        assert "MARCADOR-SURROGATE" not in repr(excecao) + str(excecao) + repr(excecao.args)


@pytest.mark.banco
@pytest.mark.parametrize("campo", ["texto", "remetente"])
def test_surrogate_isolado_no_json_nao_vira_envelope_nem_vaza(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any], campo: str
) -> None:
    import json

    ingress = montar(chaves)
    dados = json.loads(corpo())
    dados[campo] = "MARCADOR-SURROGATE-" + "\ud83d"
    conteudo = json.dumps(dados).encode()  # o JSON escapa o surrogate: chega como \\ud83d
    # Pela borda: falha do interpretador não vira evento nem envelope (A1 do #69); a cópia fica
    # cifrada na quarentena da conta, sem o valor em claro (ADR-100).
    resposta = receber(banco_ingress, ingress, requisicao("evento-surrogate", conteudo))
    assert resposta.resultado == EmQuarentena(motivo="interpretacao") and resposta.status == 200
    assert contar(engine_admin, "entrada_evento") == 0
    assert contar(engine_admin, "entrada_envelope") == 0
    assert contar(engine_admin, "entrada_quarentena") == 1
    assert all("MARCADOR-SURROGATE" not in linha for linha in linhas(engine_admin, "entrada_"))
    # Direto no `entregar`: a exceção é genérica e nenhuma da cadeia traz o valor (A4).
    from core.base.api import transacao
    from core.entrada.api import EventoAdmitido

    rota = ingress.diretorio.resolver(OrigemAutenticada(namespace=NS_A, conexao=INBOX_A))
    evento = EventoAdmitido(
        rota=cast(Any, rota),
        id_evento="evento-surrogate",
        corpo=conteudo,
        recebido_em=ingress.relogio(),
        atrasado=False,
    )
    with pytest.raises(MensagemInvalida) as erro, transacao(banco_ingress, A) as tx:
        ingress.envelopes.entregar(tx, evento)
    for excecao in _cadeia(erro.value):
        assert not isinstance(excecao, UnicodeError)
        assert "MARCADOR-SURROGATE" not in repr(excecao) + str(excecao) + repr(excecao.args)
    assert erro.value.__cause__ is None and erro.value.__context__ is None


@pytest.mark.parametrize(
    ("campo", "valor", "texto_do_erro"),
    [
        ("conversa", "+" + "55" + "11" + "9" * 9, "conversa"),
        ("conversa", "55" + "11" + "9" * 9, "conversa"),
        ("conversa", "1" * 10, "conversa"),
        ("conversa", "1" * 16, "conversa"),
        ("conversa", "conversa-" + "1" * 12, "conversa"),
        ("conversa", "cliente@example.com", "conversa"),
        ("conversa", wamid_sintetico("b4-0003"), "conversa"),
        ("midias", ("https://example.com/midia-0001",), "midia"),
        ("midias", ("s3://troque-aqui/midia-0001",), "midia"),
    ],
)
def test_conversa_com_forma_de_telefone_e_midia_url_recusadas_sem_eco(
    campo: str, valor: Any, texto_do_erro: str
) -> None:
    campos: dict[str, Any] = {
        "conversa": "conversa-0001",
        "remetente": "remetente-0001",
        "id_mensagem": wamid_sintetico("b4-0001"),
        "texto": "Cliente Teste",
    }
    campos[campo] = valor
    with pytest.raises(MensagemInvalida) as erro:
        MensagemRecebida(**campos)
    assert texto_do_erro in str(erro.value)
    for item in valor if isinstance(valor, tuple) else (valor,):
        assert item not in repr(erro.value)


def test_ids_opacos_com_digitos_seguem_aceitos() -> None:
    for conversa in ("123", "1" * 9, "conversa-" + "1" * 9, "a0000000-0000-4000-8000-00000000000b"):
        MensagemRecebida(
            conversa=conversa,
            remetente="+" + "55" + "11" + "9" * 9,
            id_mensagem=wamid_sintetico("b4-0002"),
            texto=None,
            midias=("midia-0001", "123456"),
        )
