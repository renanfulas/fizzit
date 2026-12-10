"""Bordas do envelope da C0.6, além dos testes de aceite (`test_ingress.py`).

- `MensagemRecebida` recusa formato fora do contrato sem repetir o valor no erro e não mostra
  nenhum campo no `repr`.
- Interpretador que devolve `None` (evento sem mensagem do cliente): a deduplicação vale e nenhum
  envelope nasce. Interpretador que devolve outra coisa desfaz a admissão inteira (sem 200).
- Entregar duas vezes o mesmo evento na conta não duplica o envelope nem a captura.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine

from contracts.rotas import OrigemAutenticada, RotaResolvida
from core.entrada.api import (
    Admitida,
    Duplicada,
    Entrada,
    Envelopes,
    EventoAdmitido,
    MensagemInvalida,
    MensagemRecebida,
    codigo_http,
    conversas_pendentes,
    envelopes_pendentes,
)
from core.entrada.tests.apoio import CifraFalsa
from core.entrada.tests.apoio_ingress import (
    CELULA,
    INBOX_A,
    NS_A,
    A,
    AutenticadorDoIngress,
    Relogio,
    SoResolver,
    contar,
    corpo,
    limites,
    montar,
    receber,
    requisicao,
)


def test_mensagem_recebida_recusa_formato_sem_repetir_o_valor() -> None:
    segredo = "Cliente Teste MARCADOR-0001"
    casos: list[dict[str, Any]] = [
        {"conversa": "conversa com espaço " + segredo},
        {"conversa": ""},
        {"remetente": ""},
        {"remetente": "r" * 257},
        {"id_mensagem": ""},
        {"texto": b"bytes"},
        {"midias": ["midia-0001"]},
        {"midias": tuple(f"midia-{i:04d}" for i in range(33))},
        {"midias": ("midia com espaço " + segredo,)},
    ]
    for ajuste in casos:
        valores: dict[str, Any] = {
            "conversa": "conversa-0001",
            "remetente": "remetente-0001",
            "id_mensagem": "wamid.ficticio-0001",
            "texto": "oi",
        }
        valores.update(ajuste)
        with pytest.raises(MensagemInvalida) as erro:
            MensagemRecebida(**valores)
        assert segredo not in str(erro.value)


def test_mensagem_recebida_sem_campo_no_repr() -> None:
    mensagem = MensagemRecebida(
        conversa="conversa-0001",
        remetente="remetente-0001",
        id_mensagem="wamid.ficticio-0001",
        texto="Cliente Teste MARCADOR-0001",
        midias=("midia-0001",),
    )
    for valor in ("conversa-0001", "remetente-0001", "wamid.ficticio-0001", "MARCADOR-0001"):
        assert valor not in repr(mensagem)
        assert valor not in str(mensagem)


def test_codigo_http_recusa_resultado_desconhecido() -> None:
    with pytest.raises(TypeError):
        codigo_http(object())  # type: ignore[arg-type]


class _SemMensagem:
    def __init__(self) -> None:
        self.chamadas = 0

    def interpretar(self, origem: OrigemAutenticada, corpo: bytes) -> MensagemRecebida | None:
        self.chamadas += 1
        return None


class _Errado:
    def interpretar(self, origem: OrigemAutenticada, corpo: bytes) -> Any:
        return {"texto": "Cliente Teste"}


def _entrada(chaves: dict[str, Any], interpretador: Any) -> Entrada:
    from contracts.fakes.rotas import DiretorioFalso
    from core.entrada.tests.apoio_ingress import CANAL_A

    diretorio = DiretorioFalso(
        vinculos=[(OrigemAutenticada(namespace=NS_A, conexao=INBOX_A), CANAL_A)], celula=CELULA
    )
    envelopes = Envelopes(chaves=lambda conta: chaves[conta], interpretador=interpretador)
    return Entrada(
        celula=CELULA,
        diretorio=SoResolver(diretorio),
        autenticador=AutenticadorDoIngress(),
        cifra=CifraFalsa(),
        limites=limites(),
        relogio=Relogio(),
        entregar=envelopes.entregar,
    )


@pytest.mark.banco
def test_evento_sem_mensagem_deduplica_sem_envelope(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao

    interpretador = _SemMensagem()
    entrada = _entrada(chaves, interpretador)
    req = requisicao("evento-status-0001", corpo())
    for esperado in (Admitida, Duplicada):
        preparado = entrada.preparar(req)
        with transacao(banco_ingress, A) as tx:
            assert isinstance(entrada.gravar(tx, preparado), esperado)  # type: ignore[arg-type]
    assert interpretador.chamadas == 1
    assert contar(engine_admin, "entrada_evento") == 1
    assert contar(engine_admin, "entrada_envelope") == 0


@pytest.mark.banco
def test_interpretador_fora_do_contrato_desfaz_a_admissao(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao

    entrada = _entrada(chaves, _Errado())
    preparado = entrada.preparar(requisicao("evento-0001", corpo()))
    with pytest.raises(TypeError), transacao(banco_ingress, A) as tx:
        entrada.gravar(tx, preparado)  # type: ignore[arg-type]
    assert contar(engine_admin, "entrada_evento") == 0
    assert contar(engine_admin, "entrada_envelope") == 0


@pytest.mark.banco
def test_entregar_de_novo_o_mesmo_evento_nao_duplica(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao

    ingress = montar(chaves)
    rota = ingress.diretorio.resolver(OrigemAutenticada(namespace=NS_A, conexao=INBOX_A))
    assert isinstance(rota, RotaResolvida)
    evento = EventoAdmitido(
        rota=rota,
        id_evento="evento-0001",
        corpo=corpo(midias=("midia-0001",)),
        recebido_em=ingress.relogio(),
        atrasado=False,
    )
    for _ in range(2):
        with transacao(banco_ingress, A) as tx:
            ingress.envelopes.entregar(tx, evento)
    assert contar(engine_admin, "entrada_envelope") == 1
    assert contar(engine_admin, "entrada_captura") == 1


@pytest.mark.banco
def test_limite_da_fila_fora_do_intervalo(banco_ingress: Engine, chaves: dict[str, Any]) -> None:
    from core.base.api import transacao

    ingress = montar(chaves)
    assert receber(banco_ingress, ingress, requisicao("evento-0001", corpo())).status == 200
    with transacao(banco_ingress, A, somente_leitura=True) as tx:
        [ref] = conversas_pendentes(tx, limite=1)
        for limite in (0, 1001, True):
            with pytest.raises(ValueError):
                envelopes_pendentes(tx, chaves[A], ref, limite=limite)
