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
from .cliente import Abrir, ClienteMercadoPago, Disjuntor, abrir_pela_rede
from .leitura import ConsultaMercadoPago, ContaNoProvedor, ListagemMercadoPago
from .provedor import ProvedorMercadoPago


def _legivel(segredo: SecretStr) -> SecretStr:
    valor = segredo.get_secret_value()
    # Quebra de linha colada no token impede todo pedido e parece queda de rede.
    if not valor or any(not "!" <= letra <= "~" for letra in valor):
        raise ValueError("segredo vazio ou com caractere inválido")
    return segredo


_Segredo = Annotated[SecretStr, AfterValidator(_legivel)]


class ConfiguracaoDoMercadoPago(BaseModel):
    """Configuração da empresa, sem segredo.

    - ``recebedor``: id do usuário do Mercado Pago que recebe (``collector_id``).
    - ``producao``: o ``live_mode`` que toda cobrança lida precisa ter.
    - ``tempo_limite``: segundos para uma operação comum, e teto de cada chamada HTTP na lista.
    - ``tempo_limite_listagem``: segundos para a conferência completa, somando páginas e leituras.
    - ``falhas_seguidas`` e ``pausa``: depois de quantas falhas do provedor o conector para de
      chamar, e por quantos segundos.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    empresa: EmpresaRef
    recebedor: Annotated[str, Field(pattern=r"^[0-9]{1,20}$")]
    producao: Annotated[bool, Field(strict=True)]
    tempo_limite: Annotated[float, Field(gt=0, le=30, allow_inf_nan=False)]
    tempo_limite_listagem: Annotated[float, Field(gt=0, le=300, allow_inf_nan=False)] = 60.0
    falhas_seguidas: Annotated[int, Field(ge=1, le=100)]
    pausa: Annotated[float, Field(gt=0, le=3600, allow_inf_nan=False)]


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
    listagem: ListagemMercadoPago
    avisos: AvisosMercadoPago


def _agora() -> datetime:
    return datetime.now(UTC)


def build_mercadopago(
    configuracao: ConfiguracaoDoMercadoPago,
    segredos: SegredosDoMercadoPago,
    *,
    ligada: Callable[[], bool],
    abrir: Abrir = abrir_pela_rede,
    relogio: Callable[[], datetime] = _agora,
) -> PagamentoMercadoPago:
    """Uma instância por empresa e processo: o disjuntor e as chaves lembradas vivem nela.

    ``ligada`` é lida a cada cobrança nova, para desligar a empresa sem reiniciar. ``abrir`` e
    ``relogio`` trocam a rede e a hora nos testes.
    """
    leitura, escrita = (
        Disjuntor(configuracao.falhas_seguidas, configuracao.pausa) for _ in range(2)
    )
    cliente = ClienteMercadoPago(segredos.token, abrir, leitura=leitura, escrita=escrita)
    limite = configuracao.tempo_limite
    conta = ContaNoProvedor(
        configuracao.empresa, configuracao.recebedor, producao=configuracao.producao
    )
    consulta = ConsultaMercadoPago(cliente, conta, tempo_limite=limite, relogio=relogio)
    listagem = ListagemMercadoPago(
        cliente,
        consulta,
        conta,
        tempo_limite=limite,
        tempo_limite_listagem=configuracao.tempo_limite_listagem,
        relogio=relogio,
    )
    return PagamentoMercadoPago(
        provedor=ProvedorMercadoPago(
            cliente, consulta, conta, ligada=ligada, tempo_limite=limite, relogio=relogio
        ),
        consulta=consulta,
        listagem=listagem,
        avisos=AvisosMercadoPago(segredos.segredos_do_aviso),
    )
