"""Leitura de uma aba pela API do Google Sheets, com conta de serviço. Sem log e sem escrita."""

from __future__ import annotations

import asyncio
import base64
import json
import time
import urllib.parse
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Annotated, Any, NoReturn, Self

import aiohttp
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from pydantic import BaseModel, ConfigDict, Field, model_validator

from contracts.catalogo import FonteIndisponivel

URL_DO_TOKEN = "https://oauth2.googleapis.com/token"
URL_DAS_PLANILHAS = "https://sheets.googleapis.com/v4/spreadsheets/"
ESCOPO = "https://www.googleapis.com/auth/spreadsheets.readonly"
CAMPOS = (
    "properties.locale,sheets(properties.title,"
    "data(startRow,startColumn,rowData.values(effectiveValue,formattedValue)))"
)

MAX_RESPOSTA_BYTES = 64 * 1_048_576
"""Maior resposta lida, já descompactada. São 5 mil itens com todos os textos no limite do contrato
(cerca de 1.100 caracteres de até 4 bytes, no valor e na exibição): 44 MB, mais a estrutura."""

_cronometro = time.monotonic


@dataclass(frozen=True, slots=True)
class Pedido:
    """Cabeçalho, corpo e endereço ficam fora do ``repr``: levam a credencial e a planilha."""

    metodo: str
    url: str = field(repr=False)
    cabecalhos: Mapping[str, str] = field(repr=False)
    corpo: bytes | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class Resposta:
    status: int
    corpo: bytes = field(repr=False)


Enviar = Callable[[Pedido, float], Resposta]
"""Faz um pedido dentro do prazo, em segundos. Sem resposta completa, levanta ``OSError``."""


def enviar_http(pedido: Pedido, prazo: float) -> Resposta:
    """Envio de verdade. O prazo cobre DNS, conexão e corpo; não segue redirecionamento."""

    async def enviar() -> Resposta:
        # `ceil_threshold` maior que o prazo impede o aiohttp de arredondá-lo para cima.
        limite = aiohttp.ClientTimeout(total=prazo, ceil_threshold=prazo + 1)
        async with (
            aiohttp.TCPConnector(resolver=aiohttp.AsyncResolver()) as conector,
            aiohttp.ClientSession(timeout=limite, connector=conector, trust_env=False) as sessao,
            sessao.request(
                pedido.metodo,
                pedido.url,
                data=pedido.corpo,
                headers=dict(pedido.cabecalhos),
                allow_redirects=False,
            ) as resposta,
        ):
            corpo = bytearray()
            if resposta.status == 200:
                async for parte in resposta.content.iter_chunked(64 * 1024):
                    corpo += parte
                    if len(corpo) > MAX_RESPOSTA_BYTES:
                        break  # quem chama recusa pelo tamanho
            return Resposta(resposta.status, bytes(corpo))

    # Thread própria: a porta é síncrona e pode ser chamada de dentro de um loop ativo.
    with suppress(Exception), ThreadPoolExecutor(1, "google-sheets") as executor:
        return executor.submit(lambda: asyncio.run(enviar())).result()
    # Fora do ``except``: a exceção do aiohttp guarda o endereço e o cabeçalho do token.
    raise OSError("sem resposta")


# ---------------------------------------------------------------------------------------------
# Resposta da planilha
# ---------------------------------------------------------------------------------------------


class _DoGoogle(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore", hide_input_in_errors=True)


class Valor(_DoGoogle):
    """``ExtendedValue``: exatamente um dos tipos. Tipo que não se conhece não vira célula vazia."""

    texto: Annotated[str | None, Field(alias="stringValue", repr=False)] = None
    numero: Annotated[Decimal | None, Field(alias="numberValue", repr=False)] = None
    logico: Annotated[bool | None, Field(alias="boolValue", repr=False)] = None
    erro: Annotated[dict[str, Any] | None, Field(alias="errorValue", repr=False)] = None

    @model_validator(mode="after")
    def _um_so(self) -> Self:
        if sum(v is not None for v in (self.texto, self.numero, self.logico, self.erro)) != 1:
            raise ValueError("célula sem um valor conhecido")
        return self


class Celula(_DoGoogle):
    valor: Annotated[Valor | None, Field(alias="effectiveValue")] = None
    exibido: Annotated[str, Field(alias="formattedValue", repr=False)] = ""


class Linha(_DoGoogle):
    celulas: Annotated[tuple[Celula, ...], Field(alias="values")] = ()


class _Grade(_DoGoogle):
    linha_inicial: Annotated[int, Field(alias="startRow", ge=0, le=0)] = 0
    coluna_inicial: Annotated[int, Field(alias="startColumn", ge=0, le=0)] = 0
    linhas: Annotated[tuple[Linha, ...], Field(alias="rowData")] = ()


class _Titulo(_DoGoogle):
    title: Annotated[str, Field(repr=False)]


class _Aba(_DoGoogle):
    properties: _Titulo
    data: Annotated[tuple[_Grade, ...], Field(min_length=1, max_length=1)]


class _Localidade(_DoGoogle):
    locale: str


class _Planilha(_DoGoogle):
    properties: _Localidade
    sheets: Annotated[tuple[_Aba, ...], Field(min_length=1, max_length=1)]


@dataclass(frozen=True, slots=True)
class AbaLida:
    """Todas as linhas da aba, desde a primeira, inclusive as ocultas e as filtradas."""

    localidade: str
    linhas: tuple[Linha, ...] = field(repr=False)


def _recusar_constante(_: str) -> NoReturn:
    raise ValueError("número fora do JSON")


def _abrir_json(corpo: bytes) -> dict[str, Any] | None:
    # Número com casas vira ``Decimal`` direto do texto: preço nunca passa por ``float``.
    with suppress(
        ValueError, ArithmeticError, RecursionError
    ):  # ``Decimal`` recusa expoente gigante
        lido = json.loads(corpo, parse_float=Decimal, parse_constant=_recusar_constante)
        return lido if isinstance(lido, dict) else None
    return None


# ---------------------------------------------------------------------------------------------
# Cliente
# ---------------------------------------------------------------------------------------------


def _base64(dados: bytes) -> str:
    return base64.urlsafe_b64encode(dados).rstrip(b"=").decode()


class ClienteGoogleSheets:
    def __init__(self, email: str, chave: RSAPrivateKey, enviar: Enviar) -> None:
        self._email = email
        self._chave = chave
        self._enviar = enviar

    def ler_aba(self, planilha: str, aba: str, tempo_limite: float) -> AbaLida:
        """Lê a aba inteira numa só resposta. ``tempo_limite`` vale para as duas chamadas juntas.

        Levanta ``FonteIndisponivel``.
        """
        fim = _cronometro() + tempo_limite
        token = self._pedir_token(fim)
        consulta = urllib.parse.urlencode(
            {
                "ranges": "'" + aba.replace("'", "''") + "'",
                "fields": CAMPOS,
                "prettyPrint": "false",
            }
        )
        dados = self._pedir(
            Pedido(
                "GET",
                f"{URL_DAS_PLANILHAS}{urllib.parse.quote(planilha, safe='')}?{consulta}",
                {"Authorization": f"Bearer {token}", "Accept": "application/json"},
            ),
            fim,
        )
        lida: _Planilha | None = None
        with suppress(ValueError):
            lida = _Planilha.model_validate(dados)
        if lida is None or lida.sheets[0].properties.title != aba:
            raise FonteIndisponivel("resposta-ilegivel", definitiva=False)
        return AbaLida(lida.properties.locale, lida.sheets[0].data[0].linhas)

    def _pedir_token(self, fim: float) -> str:
        agora = int(time.time())
        partes = (
            {"alg": "RS256", "typ": "JWT"},
            {
                "iss": self._email,
                "scope": ESCOPO,
                "aud": URL_DO_TOKEN,
                "iat": agora,
                "exp": agora + 600,
            },
        )
        texto = ".".join(_base64(json.dumps(parte).encode()) for parte in partes)
        assinatura = self._chave.sign(texto.encode(), padding.PKCS1v15(), hashes.SHA256())
        corpo = urllib.parse.urlencode(
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": f"{texto}.{_base64(assinatura)}",
            }
        ).encode()
        cabecalhos = {"Content-Type": "application/x-www-form-urlencoded"}
        dados = self._pedir(Pedido("POST", URL_DO_TOKEN, cabecalhos, corpo), fim, "credencial-")
        token = dados.get("access_token")
        # Espaço ou quebra de linha não cabem no cabeçalho.
        if not isinstance(token, str) or not token or not all("!" <= c <= "~" for c in token):
            raise FonteIndisponivel("credencial-resposta-ilegivel", definitiva=False)
        return token

    def _pedir(self, pedido: Pedido, fim: float, etapa: str = "") -> dict[str, Any]:
        """O JSON da resposta. Todo erro sai fora de ``except``, sem a exceção original."""
        resposta: Resposta | None = None
        prazo = fim - _cronometro()
        if prazo > 0:
            with suppress(OSError):  # inclui ``TimeoutError``
                resposta = self._enviar(pedido, prazo)
        if resposta is None:
            raise FonteIndisponivel(f"{etapa}sem-resposta", definitiva=False)
        if resposta.status != 200:
            raise FonteIndisponivel(
                f"{etapa}http-{resposta.status}", definitiva=resposta.status in {400, 401, 403, 404}
            )
        if len(resposta.corpo) > MAX_RESPOSTA_BYTES:
            raise FonteIndisponivel(f"{etapa}resposta-grande", definitiva=True)
        dados = _abrir_json(resposta.corpo)
        if dados is None:
            raise FonteIndisponivel(f"{etapa}resposta-ilegivel", definitiva=False)
        return dados
