"""Google falso: serviço de token e planilha, com o formato público da API v4. Dados fictícios."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from connectors.google_sheets import (
    ConfiguracaoDoGoogleSheets,
    FonteGoogleSheets,
    SegredosDoGoogleSheets,
    build_google_sheets,
)
from connectors.google_sheets.client import URL_DO_TOKEN, Pedido, Resposta
from contracts.fakes.catalogo import escopo_ficticio

EMAIL = "leitor@example.com"
PLANILHA = "planilha-ficticia-0001"
ABA = "Cardápio d'hoje"
TOKEN = "acesso-ficticio-0001"
CONFIGURACAO: dict[str, Any] = {"id_da_planilha": PLANILHA, "aba": ABA}

FORMATO = ("formato", "catalogo-1", "moeda", "BRL")
COLUNAS = (
    "id",
    "nome",
    "preço",
    "disponibilidade",
    "grupo",
    "variação",
    "categoria",
    "descrição",
)
TORTA_P = (
    "P",
    "Torta pequena",
    "R$ 13,50",
    "esgotado",
    "Torta",
    "Pequena",
    "Doces",
    "Serve quatro fatias",
)
TORTA_G = ("G", "Torta grande", "1.234,50", "disponível", "Torta", "Grande", "Doces")
SUCO = ("S", "Suco", "7,50", "Disponível")


@dataclass(frozen=True)
class Numero:
    """Célula numérica: o valor como o JSON o traz e o texto que a planilha mostra."""

    valor: str
    exibido: str


@dataclass(frozen=True)
class Crua:
    """Célula com o JSON dado, para tipos que não são texto nem número."""

    dados: dict[str, Any]


Celula = str | Numero | Crua | None


def _celula(celula: Celula) -> str:
    if celula is None:
        return "{}"
    if isinstance(celula, Crua):
        return json.dumps(celula.dados)
    if isinstance(celula, Numero):
        exibido = json.dumps(celula.exibido)
        return f'{{"effectiveValue":{{"numberValue":{celula.valor}}},"formattedValue":{exibido}}}'
    return json.dumps({"effectiveValue": {"stringValue": celula}, "formattedValue": celula})


def planilha(
    *itens: Sequence[Celula],
    formato: Sequence[Celula] = FORMATO,
    colunas: Sequence[Celula] = COLUNAS,
    localidade: str = "pt_BR",
    aba: str = ABA,
) -> bytes:
    """Resposta de ``spreadsheets.get``: linha 1 com o formato, linha 2 com as colunas."""
    linhas = ",".join(
        '{"values":[' + ",".join(_celula(c) for c in linha) + "]}" if linha else "{}"
        for linha in (formato, colunas, *itens)
    )
    cabeca = json.dumps({"locale": localidade})
    titulo = json.dumps({"title": aba})
    return (
        f'{{"properties":{cabeca},"sheets":[{{"properties":{titulo},'
        f'"data":[{{"rowData":[{linhas}]}}]}}]}}'
    ).encode()


@cache
def chave() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@cache
def chave_em_texto() -> str:
    return (
        chave()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )


def _abrir_base64(parte: str) -> bytes:
    return base64.urlsafe_b64decode(parte + "=" * (-len(parte) % 4))


class GoogleSimulado:
    """``enviar`` do conector. Confere a assinatura e o acesso como o Google; guarda os pedidos."""

    def __init__(
        self,
        corpo: bytes,
        *,
        no_token: Callable[[], Resposta] | None = None,
        na_planilha: Callable[[], Resposta] | None = None,
    ) -> None:
        self._corpo = corpo
        self._no_token = no_token
        self._na_planilha = na_planilha
        self.pedidos: list[Pedido] = []
        self.prazos: list[float] = []

    def __call__(self, pedido: Pedido, prazo: float) -> Resposta:
        self.pedidos.append(pedido)
        self.prazos.append(prazo)
        if pedido.url == URL_DO_TOKEN:
            return self._no_token() if self._no_token else self._token(pedido)
        return self._na_planilha() if self._na_planilha else self._planilha(pedido)

    def _token(self, pedido: Pedido) -> Resposta:
        assert pedido.metodo == "POST" and pedido.corpo is not None
        campos = parse_qs(pedido.corpo.decode())
        assert campos["grant_type"] == ["urn:ietf:params:oauth:grant-type:jwt-bearer"]
        cabeca, dados, assinatura = campos["assertion"][0].split(".")
        chave().public_key().verify(
            _abrir_base64(assinatura),
            f"{cabeca}.{dados}".encode(),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
        assert json.loads(_abrir_base64(cabeca)) == {"alg": "RS256", "typ": "JWT"}
        lido = json.loads(_abrir_base64(dados))
        assert lido["iss"] == EMAIL and lido["aud"] == URL_DO_TOKEN
        assert lido["scope"] == "https://www.googleapis.com/auth/spreadsheets.readonly"
        assert abs(lido["iat"] - time.time()) < 60 and 0 < lido["exp"] - lido["iat"] <= 3600
        return Resposta(200, json.dumps({"access_token": TOKEN, "expires_in": 3599}).encode())

    def _planilha(self, pedido: Pedido) -> Resposta:
        endereco = urlsplit(pedido.url)
        assert (pedido.metodo, pedido.corpo) == ("GET", None)
        assert endereco.scheme == "https" and endereco.hostname == "sheets.googleapis.com"
        assert endereco.path == f"/v4/spreadsheets/{PLANILHA}"
        assert parse_qs(endereco.query)["ranges"] == ["'Cardápio d''hoje'"]
        assert pedido.cabecalhos["Authorization"] == f"Bearer {TOKEN}"
        return Resposta(200, self._corpo)


@cache
def segredos() -> SegredosDoGoogleSheets:
    return SegredosDoGoogleSheets.model_validate(
        {"email_da_conta": EMAIL, "chave_privada": chave_em_texto()}
    )


def fonte(corpo: bytes | GoogleSimulado, **configuracao: Any) -> FonteGoogleSheets:
    return build_google_sheets(
        escopo_ficticio(),
        ConfiguracaoDoGoogleSheets.model_validate(CONFIGURACAO | configuracao),
        segredos(),
        enviar=corpo if isinstance(corpo, GoogleSimulado) else GoogleSimulado(corpo),
    )
