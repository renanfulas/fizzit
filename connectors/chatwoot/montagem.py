"""Monta as portas de uma caixa do Chatwoot com a configuração e os segredos da conta."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretBytes, SecretStr

from contracts.canal import DescricaoDoCanal

from .audio import BaixadorChatwoot, Buscar, buscar_http
from .client import AbrirURL, ChatwootClient, conferir_endereco
from .leitura import LeitorChatwoot
from .nota import NotasDoChatwoot
from .transport import LIMITE_DO_TEXTO, TransporteChatwoot
from .webhook import AvisosDoChatwoot

_IdNoChatwoot = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,18}$")]
_Segundos = Annotated[float, Field(gt=0, allow_inf_nan=False)]


class ConfiguracaoDoChatwoot(BaseModel):
    """Configuração da conta, sem segredo. ``inbox_id`` é a caixa do WhatsApp desta conta.

    ``limite_do_texto``: 4096 na API de nuvem do WhatsApp; use 1600 se a caixa é do Twilio.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    base_url: Annotated[str, AfterValidator(conferir_endereco)]
    account_id: _IdNoChatwoot
    inbox_id: _IdNoChatwoot
    marcador_verificado: bool = False
    limite_do_texto: Annotated[int, Field(ge=1, le=LIMITE_DO_TEXTO)] = LIMITE_DO_TEXTO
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
    notas: NotasDoChatwoot
    baixador: BaixadorChatwoot

    def nome_da_caixa(self) -> str:
        """Consulta o nome da caixa configurada com a credencial e o prazo do leitor."""
        return self.leitor.nome_da_caixa()


def build_chatwoot(
    descricao: DescricaoDoCanal,
    configuracao: ConfiguracaoDoChatwoot,
    segredos: SegredosDoChatwoot,
    *,
    abrir: AbrirURL | None = None,
    buscar: Buscar = buscar_http,
) -> CanalChatwoot:
    """``abrir`` troca o HTTP da API nos testes, e ``buscar`` o do arquivo de áudio."""
    client = ChatwootClient(
        configuracao.base_url,
        configuracao.account_id,
        segredos.token.get_secret_value(),
        # Teto de cada chamada. O prazo da operação inteira é do transporte e do leitor.
        timeout=max(configuracao.tempo_limite_do_envio, configuracao.tempo_limite_da_leitura),
        abrir=abrir,
    )
    return CanalChatwoot(
        transporte=TransporteChatwoot(
            client,
            descricao,
            inbox_id=configuracao.inbox_id,
            chave_marcador=segredos.chave_marcador.get_secret_value(),
            marcador_verificado=configuracao.marcador_verificado,
            limite_do_texto=configuracao.limite_do_texto,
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
        notas=NotasDoChatwoot(
            client,
            descricao.canal,
            inbox_id=configuracao.inbox_id,
            chave_marcador=segredos.chave_marcador.get_secret_value(),
            tempo_limite=configuracao.tempo_limite_do_envio,
            tempo_limite_da_leitura=configuracao.tempo_limite_da_leitura,
        ),
        baixador=BaixadorChatwoot(
            client,
            descricao.canal,
            base_url=configuracao.base_url,
            inbox_id=configuracao.inbox_id,
            buscar=buscar,
        ),
    )
