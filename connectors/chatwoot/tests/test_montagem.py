"""``build_chatwoot``: as três portas da mesma caixa, sem segredo à vista."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from connectors.chatwoot import (
    AvisosDoChatwoot,
    ConfiguracaoDoChatwoot,
    LeitorChatwoot,
    SegredosDoChatwoot,
    TransporteChatwoot,
    build_chatwoot,
)
from contracts.canal import ChannelTransport, DescricaoDoCanal
from contracts.examples.canal import DESCRICAO
from contracts.leitura import LeitorDeConversas
from contracts.reconciliacao import ReconciliadorDeEnvio

CONFIGURACAO = {"base_url": "https://chatwoot.example.com", "account_id": "1", "inbox_id": "7"}
SEGREDOS: dict[str, Any] = {
    "token": "token-ficticio",
    "chave_marcador": b"marcador-sintetico-" * 3,
    "segredos_do_aviso": ("segredo-ficticio-0001",),
}


def test_monta_as_portas_do_contrato_sem_mostrar_segredo() -> None:
    segredos = SegredosDoChatwoot.model_validate(SEGREDOS)
    canal = build_chatwoot(
        DescricaoDoCanal.model_validate(DESCRICAO),
        ConfiguracaoDoChatwoot.model_validate(CONFIGURACAO),
        segredos,
    )
    assert isinstance(canal.transporte, TransporteChatwoot)
    assert isinstance(canal.transporte, ChannelTransport)
    assert isinstance(canal.transporte, ReconciliadorDeEnvio)
    assert isinstance(canal.leitor, LeitorChatwoot)
    assert isinstance(canal.leitor, LeitorDeConversas)
    assert isinstance(canal.avisos, AvisosDoChatwoot)
    for visto in (repr(canal), repr(segredos), segredos.model_dump_json()):
        assert not any(s in visto for s in ("token-ficticio", "sintetico-", "segredo-ficticio"))


@pytest.mark.parametrize(
    "campos",
    [
        {"inbox_id": "caixa"},
        {"inbox_id": "0"},
        {"account_id": "../2"},
        {"tempo_limite_do_envio": 0},
        {"tempo_limite_da_leitura": float("nan")},
        {"token": "token-ficticio"},
    ],
)
def test_configuracao_invalida_e_recusada_sem_eco(campos: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as erro:
        ConfiguracaoDoChatwoot.model_validate(CONFIGURACAO | campos)
    assert "token-ficticio" not in str(erro.value)


@pytest.mark.parametrize("quantos", [0, 3])
def test_segredos_do_aviso_sao_um_ou_dois(quantos: int) -> None:
    segredos = ("segredo-ficticio-0001",) * quantos
    with pytest.raises(ValidationError):
        SegredosDoChatwoot.model_validate(SEGREDOS | {"segredos_do_aviso": segredos})
