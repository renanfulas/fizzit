"""Monta as três portas de uma caixa do Chatwoot com a configuração e os segredos da conta."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, SecretBytes, SecretStr

from contracts.canal import DescricaoDoCanal

from .client import AbrirURL, ChatwootClient
from .leitura import LeitorChatwoot
from .transport import TransporteChatwoot
from .webhook import AvisosDoChatwoot

_IdNoChatwoot = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,18}$")]
_Segundos = Annotated[float, Field(gt=0, allow_inf_nan=False)]


class ConfiguracaoDoChatwoot(BaseModel):
    """Configuração da conta, sem segredo. ``inbox_id`` é a caixa do WhatsApp desta conta."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    base_url: str
    account_id: _IdNoChatwoot
    inbox_id: _IdNoChatwoot
    marcador_verificado: bool = False
    tempo_limite_do_envio: _Segundos = 5.0
    tempo_limite_da_leitura: _Segundos = 5.0


class SegredosDoChatwoot(BaseModel):
    """O que vem do cofre da conta (ADR-45). ``segredos_do_aviso``: dois só durante a troca."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    token: SecretStr
    chave_marcador: SecretBytes
    segredos_do_aviso: Annotated[tuple[SecretStr, ...], Field(min_length=1, max_length=2)]


@dataclass(frozen=True, slots=True)
class CanalChatwoot:
    """Uma caixa do Chatwoot pronta para o ``bootstrap/`` ligar."""

    transporte: TransporteChatwoot
    leitor: LeitorChatwoot
    avisos: AvisosDoChatwoot


def build_chatwoot(
    descricao: DescricaoDoCanal,
    configuracao: ConfiguracaoDoChatwoot,
    segredos: SegredosDoChatwoot,
    *,
    abrir: AbrirURL | None = None,
) -> CanalChatwoot:
    """``abrir`` troca o HTTP nos testes; sem ele, a rede de verdade."""
    client = ChatwootClient(
        configuracao.base_url,
        configuracao.account_id,
        segredos.token.get_secret_value(),
        abrir=abrir,
    )
    return CanalChatwoot(
        transporte=TransporteChatwoot(
            client,
            descricao,
            inbox_id=configuracao.inbox_id,
            chave_marcador=segredos.chave_marcador.get_secret_value(),
            marcador_verificado=configuracao.marcador_verificado,
            tempo_limite_do_envio=configuracao.tempo_limite_do_envio,
        ),
        leitor=LeitorChatwoot(
            client,
            descricao.canal,
            inbox_id=configuracao.inbox_id,
            tempo_limite=configuracao.tempo_limite_da_leitura,
        ),
        avisos=AvisosDoChatwoot(
            descricao.canal,
            inbox_id=configuracao.inbox_id,
            segredos=[segredo.get_secret_value() for segredo in segredos.segredos_do_aviso],
        ),
    )
