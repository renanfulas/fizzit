"""Monta as três portas de pagamento de uma empresa com a configuração e os segredos dela."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    SecretStr,
    ValidationError,
    model_validator,
)

from contracts.conta import EmpresaRef

from .aviso import AvisosMercadoPago
from .cliente import Abrir, ClienteMercadoPago, abrir_pela_rede
from .leitura import ConsultaMercadoPago
from .provedor import ProvedorMercadoPago


def _legivel(segredo: SecretStr) -> SecretStr:
    valor = segredo.get_secret_value()
    # Quebra de linha colada no token impede todo pedido e parece queda de rede.
    if not valor or any(not "!" <= letra <= "~" for letra in valor):
        raise ValueError("segredo vazio ou com caractere inválido")
    return segredo


_Segredo = Annotated[SecretStr, AfterValidator(_legivel)]


class ConfiguracaoDoMercadoPago(BaseModel):
    """Configuração da empresa, sem segredo. ``tempo_limite`` vale para a operação inteira."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    empresa: EmpresaRef
    tempo_limite: Annotated[float, Field(gt=0, le=30, allow_inf_nan=False)]


class SegredosDoMercadoPago(BaseModel):
    """O que vem do cofre da empresa (ADR-45). ``segredos_do_aviso``: dois só durante a troca."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    token: _Segredo
    segredos_do_aviso: Annotated[tuple[_Segredo, ...], Field(min_length=1, max_length=2)]

    @model_validator(mode="wrap")
    @classmethod
    def _erro_sem_entrada(cls, dados: Any, validar: ModelWrapValidatorHandler[Self]) -> Self:
        """``hide_input_in_errors`` só limpa o texto; ``errors()`` ainda traria o segredo."""
        try:
            return validar(dados)
        except ValidationError as erro:
            campos = [linha["loc"] for linha in erro.errors(include_input=False)]
        raise ValidationError.from_exception_data(
            cls.__name__,
            [
                {
                    "type": "value_error",
                    "loc": campo,
                    "input": None,
                    "ctx": {"error": "segredo ausente ou inválido"},
                }
                for campo in campos
            ],
            hide_input=True,
        )


@dataclass(frozen=True, slots=True)
class PagamentoMercadoPago:
    """As portas de uma empresa, prontas para o ``bootstrap/`` ligar."""

    provedor: ProvedorMercadoPago
    consulta: ConsultaMercadoPago
    avisos: AvisosMercadoPago


def _agora() -> datetime:
    return datetime.now(UTC)


def build_mercadopago(
    configuracao: ConfiguracaoDoMercadoPago,
    segredos: SegredosDoMercadoPago,
    *,
    abrir: Abrir = abrir_pela_rede,
    relogio: Callable[[], datetime] = _agora,
) -> PagamentoMercadoPago:
    """``abrir`` e ``relogio`` trocam a rede e a hora nos testes."""
    cliente = ClienteMercadoPago(segredos.token, abrir)
    limite = configuracao.tempo_limite
    consulta = ConsultaMercadoPago(
        cliente, configuracao.empresa, tempo_limite=limite, relogio=relogio
    )
    return PagamentoMercadoPago(
        provedor=ProvedorMercadoPago(
            cliente, consulta, configuracao.empresa, tempo_limite=limite, relogio=relogio
        ),
        consulta=consulta,
        avisos=AvisosMercadoPago(segredos.segredos_do_aviso),
    )
