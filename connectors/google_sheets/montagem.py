"""Monta a fonte de catálogo de uma loja com a configuração e os segredos da conta."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress
from typing import Annotated

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr, model_validator

from contracts.catalogo import CargaDeCatalogo, CargaRecusada, EscopoDoCatalogo
from contracts.modelo import ModeloImutavel, SemEntradaNoErro

from .client import ClienteGoogleSheets, Enviar, enviar_http
from .formato import interpretar


def _abrir_chave(pem: str) -> RSAPrivateKey:
    chave = None
    with suppress(Exception):  # a mensagem original pode descrever a chave
        chave = load_pem_private_key(pem.encode(), password=None)
    if not isinstance(chave, RSAPrivateKey):
        raise ValueError("chave privada inválida")
    return chave


def _chave_valida(chave: SecretStr) -> SecretStr:
    _abrir_chave(chave.get_secret_value())
    return chave


def _email_valido(email: SecretStr) -> SecretStr:
    usuario, arroba, dominio = email.get_secret_value().partition("@")
    if not (usuario and arroba and dominio) or not email.get_secret_value().isascii():
        raise ValueError("e-mail da conta de serviço inválido")
    return email


class ConfiguracaoDoGoogleSheets(BaseModel):
    """Configuração da loja, sem segredo.

    ``id_da_planilha``: o trecho entre ``/d/`` e ``/edit`` do endereço. ``aba``: o nome exato dela.
    ``tempo_limite``: segundos para a leitura inteira.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    id_da_planilha: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
    aba: Annotated[str, Field(min_length=1, max_length=100, pattern=r"^\P{C}+$")]
    tempo_limite: Annotated[float, Field(gt=0, le=60, allow_inf_nan=False)] = 15.0


class SegredosDoGoogleSheets(SemEntradaNoErro, ModeloImutavel):
    """``client_email`` e ``private_key`` da conta de serviço, do cofre da conta (ADR-45).

    O erro de validação não traz o que foi recebido (``SemEntradaNoErro``), e cópia ou construção
    sem validar não deixa a chave como texto comum (``ModeloImutavel``).
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    email_da_conta: Annotated[SecretStr, AfterValidator(_email_valido)]
    chave_privada: Annotated[SecretStr, AfterValidator(_chave_valida)]

    @model_validator(mode="before")
    @classmethod
    def _so_campos_conhecidos(cls, dados: object) -> object:
        # O erro de campo extra cita o nome dele, que pode ser o segredo no lugar errado.
        if isinstance(dados, Mapping) and not dados.keys() <= cls.model_fields.keys():
            raise ValueError("campo desconhecido na credencial")
        return dados


class FonteGoogleSheets:
    """``FonteDeCatalogo`` v1 sobre uma aba de uma planilha."""

    def __init__(
        self,
        cliente: ClienteGoogleSheets,
        escopo: EscopoDoCatalogo,
        configuracao: ConfiguracaoDoGoogleSheets,
    ) -> None:
        self._cliente = cliente
        self._escopo = escopo
        self._configuracao = configuracao

    def ler(self) -> CargaDeCatalogo | CargaRecusada:
        c = self._configuracao
        aba = self._cliente.ler_aba(c.id_da_planilha, c.aba, c.tempo_limite)
        return interpretar(aba, self._escopo)


def build_google_sheets(
    escopo: EscopoDoCatalogo,
    configuracao: ConfiguracaoDoGoogleSheets,
    segredos: SegredosDoGoogleSheets,
    *,
    enviar: Enviar = enviar_http,
) -> FonteGoogleSheets:
    """``escopo`` vem do servidor, nunca da planilha. ``enviar`` troca o HTTP nos testes."""
    cliente = ClienteGoogleSheets(
        segredos.email_da_conta.get_secret_value(),
        _abrir_chave(segredos.chave_privada.get_secret_value()),
        enviar,
    )
    return FonteGoogleSheets(cliente, escopo, configuracao)
