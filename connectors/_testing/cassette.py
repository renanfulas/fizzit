"""Gravação sanitizada e replay offline de chamadas HTTP de conectores.

Este módulo é para testes, nunca para o caminho de produção. O gravador redige credenciais e PII
conforme a chave e o conteúdo, com exceções escalares estritas para os campos necessários ao replay.
Fixtures usam exclusivamente valores sintéticos. O replay não faz conexões de rede e consome cada
chamada gravada uma única vez.
"""

from __future__ import annotations

import ast
import base64
import binascii
import contextvars
import hashlib
import hmac
import ipaddress
import json
import math
import re
import secrets
import unicodedata
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

from contracts.privacidade import (
    achar_cartoes,
    contem_cartao,
    parece_numero_de_cartao,
    redigir_cartoes,
)

_SEGMENTOS_RESTRITOS = frozenset(
    {
        "authorization",
        "cookie",
        "token",
        "secret",
        "password",
        "senha",
        "card",
        "pan",
        "email",
        "phone",
        "telefone",
        "api_key",
        "key",
        "signature",
        "sig",
        "credential",
        "address",
        "endereco",
        "endereço",
        "cpf",
        "cnpj",
        "name",
        "nome",
        "customer",
        "cliente",
        "recipient",
        "recebedor",
        "document",
        "tax_id",
        "cep",
        "birth_date",
        "username",
        "ip",
        "wamid",
        "tokens",
        "csrf",
        "jwt",
        "hmac",
        "otp",
        "pin",
        "ticket",
        "sessionid",
        "jsessionid",
    }
)
_CHAVES_URL_SENSIVEIS_EXATAS = frozenset(
    {"sig", "code", "auth_code", "oauth_code", "authorization_code", "verification_code"}
)
_CHAVES_EXATAS_SENSIVEIS = frozenset(
    {
        "sig",
        "auth_code",
        "oauth_code",
        "authorization_code",
        "verification_code",
        "pwd",
        "passwd",
        "pass",
        "passphrase",
        "cvv",
        "cvc",
        "security_code",
    }
)
_FRAGMENTOS_DE_CHAVE_SENSIVEIS = (
    "token",
    "secret",
    "password",
    "senha",
    "apikey",
    "credential",
    "signature",
)
_FRAGMENTOS_PII_DE_CHAVE = (
    "name",
    "nome",
    "phone",
    "telefone",
    "email",
    "address",
    "endereco",
    "cpf",
    "cnpj",
    "customer",
    "cliente",
    "recipient",
    "cookie",
    "authorization",
        "recebedor",
        "passcode",
        "pass_code",
)
_CHAVES_RESTRITAS_EXATAS = frozenset(
    {
        "x_auth",
        "x_session",
        "x_csrf",
        "session_id",
        "tax_id",
        "birth_date",
        "authentication_info",
        "proxy_authentication_info",
    }
)
_CHAVES_DE_NEGOCIO_PRESERVADAS = frozenset(
    {"id", "from", "to", "wa_id", "idempotency_key", "customer_id", "recipient_type", "token_type"}
)
_CHAVES_PII_ESTRUTURADAS = frozenset(
    {
        "wamid",
        "phone",
        "telefone",
        "email",
        "name",
        "nome",
        "address",
        "endereco",
        "endereço",
        "customer",
        "recipient",
        "document",
        "tax_id",
        "cpf",
        "cnpj",
        "cep",
        "birth_date",
        "username",
        "ip",
        "identification",
        "number",
    }
)
_CHAVES_TEXTO_LIVRE = frozenset(
    {
        "body",
        "text",
        "caption",
        "message",
        "mensagem",
        "texto",
        "content",
        "description",
        "details",
        "note",
        "notas",
        "observacao",
        "comment",
        "title",
        "summary",
        "error_description",
        "display_text",
    }
)
_CHAVES_URL_ESTRUTURADAS = frozenset({"url", "location", "href"})
_EMAIL = re.compile(r"\b[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63})*\.[A-Za-z]{2,63}\b")
_EMAIL_CODIFICADO = re.compile(
    r"(?i)(?<![\w.+%-])[\w.+%-]{1,64}%(?:40|2[eE])"
    r"[\w.%-]{1,253}(?:%2[eE]|\.)[A-Z]{2,63}(?![\w.-])"
)
_CPF_FORMATO = re.compile(r"(?<!\d)(?:\d{3}\.\d{3}\.\d{3}-\d{2}|\d{11})(?!\d)")
_CNPJ_FORMATO = re.compile(r"(?<!\d)(?:\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}|\d{14})(?!\d)")
_CEP_FORMATO = re.compile(r"(?<!\d)\d{5}-\d{3}(?!\d)")
_IPV4 = re.compile(
    r"(?<![\w.])(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
    r"(?:\.(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}(?![\w.])"
)
_TRECHO_IPv6 = re.compile(r"[0-9A-Fa-f:.]{3,}")
_TELEFONE_INTERNACIONAL = re.compile(
    r"(?<![\w+])\+(?:[0-9][ .()-]{0,10}){6,14}[0-9]"
    r"(?P<continuação>[0-9]*+)(?!\w)"
)
_TELEFONE = re.compile(
    r"(?<!\w)(?:\+\d{10,15}|(?:\+\d{1,3}[ .-]?)?"
    r"(?:\(?\d{2,3}\)?[ .-]?)\d{4,5}[ .-]\d{4})(?!\w)"
)
_TELEFONE_BR_COMPACTO = re.compile(r"(?<!\d)(?:55)?\d{10,11}(?!\d)")
_TELEFONE_SEM_MAIS_ROTULADO = re.compile(
    r"(?i)(?P<rotulo>\b(?:telefone|phone|telephone|ligue)(?:\s+de\s+exemplo)?\b\s*[:=]?\s*)"
    r"(?P<numero>(?:\d{10,15}|\d{5}[ .-]\d{4}))(?!\d)"
)
# 67 Códigos Nacionais em uso segundo a tabela da Anatel (lista citada no README do kit).
_DDDS_BR = frozenset(
    {
        "11",
        "12",
        "13",
        "14",
        "15",
        "16",
        "17",
        "18",
        "19",
        "21",
        "22",
        "24",
        "27",
        "28",
        "31",
        "32",
        "33",
        "34",
        "35",
        "37",
        "38",
        "41",
        "42",
        "43",
        "44",
        "45",
        "46",
        "47",
        "48",
        "49",
        "51",
        "53",
        "54",
        "55",
        "61",
        "62",
        "63",
        "64",
        "65",
        "66",
        "67",
        "68",
        "69",
        "71",
        "73",
        "74",
        "75",
        "77",
        "79",
        "81",
        "82",
        "83",
        "84",
        "85",
        "86",
        "87",
        "88",
        "89",
        "91",
        "92",
        "93",
        "94",
        "95",
        "96",
        "97",
        "98",
        "99",
    }
)
_PORTADOR = re.compile(
    r"\b(?P<tipo>Bearer|Basic)(?P<espaco>\s+)(?P<token>[A-Za-z0-9._~+/=-]+)",
    re.IGNORECASE,
)
_TOKENS_SECRET = re.compile(
    r"(?:sk_(?:live|test)_|rk_(?:live|test)_|sk-proj-|sk-ant-api\d+-|whsec_|"
    r"xox[baprs]-|gh[pousr]_|glpat-|github_pat_|AKIA|sk-)[A-Za-z0-9_-]{4,}\b|"
    r"EAA[A-Za-z0-9]{20,}\b|APP_USR-[A-Za-z0-9_-]{20,}\b|TEST-[A-Za-z0-9_-]{24,}\b|"
    r"AIza[A-Za-z0-9_-]{20,}\b|ASIA[A-Z0-9]{12,}\b|xapp-[A-Za-z0-9_-]{12,}\b|"
    r"shpat_[A-Za-z0-9_-]{12,}\b|npm_[A-Za-z0-9_-]{12,}\b|pypi-[A-Za-z0-9_-]{12,}\b|"
    r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}"
    r"(?:\.[A-Za-z0-9_-]{6,})?\b",
    re.IGNORECASE,
)
_WAMID = re.compile(r"(?i)(?<!\w)wamid\.[A-Za-z0-9._~+/\-]{8,}={0,2}")
_WAMID_REAL_EM_CAMPO_PRESERVADO = re.compile(
    r"(?i)(?<![A-Za-z0-9])wamid\.[A-Za-z0-9+/_=-]{24,}"
)
_SEGMENTOS_URL_RESTRITOS = frozenset({"auth", "contact", "user", "tenant", "inbox"})
_SEGMENTOS_URL_PUBLICOS = frozenset(
    {
        ".",
        "..",
        "access_token",
        "api",
        "callback",
        "cardapio",
        "contacts",
        "direct",
        "events",
        "hook",
        "inboxes",
        "items",
        "login",
        "messages",
        "orders",
        "path",
        "payments",
        "pedidos",
        "pizzas",
        "receipts",
        "redirect",
        "reset",
        "text",
        "users",
        "fizzit",
        "webhooks",
    }
)
_PARAMETRO_SENSIVEL_EM_CAMINHO = re.compile(r"^(?P<chave>[^=:]+)(?P<separador>=|:)(?P<valor>.*)$")
_SEGMENTO_OPACO = re.compile(
    r"^(?:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}|[A-Za-z0-9._~-]{32,})$",
    re.IGNORECASE,
)
_URL_EM_TEXTO = re.compile(
    r"\b[a-z][a-z0-9+.-]{1,31}://[^\s<>\"']+|(?<![\w:/])(?:\.\.?/|/)[^\s<>\"'?#]+"
    r"(?:\?[^\s<>\"'#]*)?",
    re.IGNORECASE,
)
_PONTUACAO_FINAL_URL = ".,;:!?)]}"
_MARCADOR_URL = quote("<redigido>", safe="")
_ATRIBUICAO_SENSIVEL = re.compile(
    r"(?P<chave>(?<![A-Za-z0-9])(?:--)?[A-Za-z0-9_-]{0,48}?"
    r"(?:auth[_-]?code|oauth[_-]?code|authorization[_-]?code|verification[_-]?code|"
    r"access[_-]?token|refresh[_-]?token|client[_-]?secret|token|secret|password|senha|"
    r"passwd|passphrase|passcode|pass[_-]code|pass|pwd|api[_-]?key|key|authorization|"
    r"credential|signature|sig|x[_-]?auth|x[_-]?session|x[_-]?csrf|session(?:[_-]?id)?|"
    r"phpsessid|jsessionid|csrf(?:[_-]?token)?|jwt|hmac|otp|pin|ticket)"
    r"(?![A-Za-z0-9_-]))(?P<sep>\s*[=:]\s*)"
    r"(?P<aspas>[\"']?)(?P<valor>[^\s,;&\"']+)(?P=aspas)",
    re.IGNORECASE,
)
_ESQUEMAS_AUTORIZACAO_PRESERVADOS = frozenset(
    {"basic", "bearer", "bot", "digest", "hawk", "negotiate", "ntlm", "oauth", "token"}
)
_PROSA_PUBLICA_AUTORIZACAO = frozenset(
    {
        "was approved.",
        "is documented by the api.",
        "is documented by the api; there is no header pair here",
        "is described in the documentation.",
        "is described in documentation.",
        "is described by the api.",
        "is required for requests.",
        "is required for this request.",
        "is required to send the request.",
        "is available in the response.",
        "is available to clients.",
        "uses the standard header.",
        "uses username and nonce fields.",
        "uses a bearer token.",
    }
)
_CABECALHOS_AUTORIZACAO_REPR = frozenset({"authorization", "proxy-authorization"})
_VERBOS_DE_PROSA_DIGEST = (
    "is|are|uses|use|means|denotes|refers|describes|described|specifies|"
    "supports|provides|requires|allows|identifies|indicates"
)
_ATRIBUTOS_DE_CREDENCIAL_DIGEST = (
    "username|nonce|response|realm|uri|algorithm|qop|nc|cnonce|opaque"
)
_PROSA_PUBLICA_DIGEST = frozenset(
    {
        "digest is a challenge response scheme.",
        "digest uses username and nonce fields.",
        "digest is described in the documentation.",
        "digest is described in documentation.",
        "digest provides a way to authenticate requests.",
        "digest is described; username= is the field name.",
        "digest is described; response= is the field name.",
        "digest is described username= is the field name",
        "digest is described response= is the field name",
        "digest is described username= is the field name.",
        "digest is described response= is the field name.",
    }
)
_ATRIBUTO_DIGEST_COM_VALOR = (
    rf"\b(?:{_ATRIBUTOS_DE_CREDENCIAL_DIGEST})\s*="
    r"(?!(?:[ \t]+|(?:\r\n|\r|\n)[ \t]+)is[ \t]+the[ \t]+field[ \t]+name\b)"
    r"(?:[ \t]+|(?:\r\n|\r|\n)[ \t]+)*"
    r"(?:\"[^\"\r\n]+\"|'[^'\r\n]+'|[^\s,;\r\n]+)"
)
_ATRIBUTO_DIGEST_EM_TEXTO = re.compile(
    rf"(?i)(?P<prefix>\b(?:{_ATRIBUTOS_DE_CREDENCIAL_DIGEST})\s*="
    r"(?!(?:[ \t]+|(?:\r\n|\r|\n)[ \t]+)is[ \t]+the[ \t]+field[ \t]+name\b)"
    r"(?P<ows>(?:[ \t]+|(?:\r\n|\r|\n)[ \t]+)*)"
    r"(?:\"[^\"\r\n]+\"|'[^'\r\n]+'|[^\s,;\r\n]+))"
)
_ATRIBUTO_DIGEST_NOME = re.compile(
    rf"(?i)\b(?:{_ATRIBUTOS_DE_CREDENCIAL_DIGEST})\b"
)
_CABECALHO_DIGEST_DOBRADO = re.compile(
    r"(?i)(?P<prefix>(?<![A-Za-z0-9_-])(?:Proxy-)?Authorization\s*:\s*)Digest\b"
)
_CABECALHO_AUTORIZACAO = re.compile(
    r"(?i)(?P<prefix>(?<![A-Za-z0-9_-])(?:Proxy-)?Authorization"
    r"(?:[ \t]*:[ \t]*|[ \t]*=[ \t]*|[ \t]+(?!(?:failed)[ \t]*:)(?=\S)))"
    r"(?P<valor>[^\r\n]*+(?:(?:\r?\n[ \t]+[^\r\n]*+)|"
    r"(?:\r(?!\n)(?![A-Za-z0-9-]+[ \t]*:)[^\r\n]*+))*)"
)
_CABECALHO_INFO_AUTENTICACAO = re.compile(
    r"(?im)(?P<prefix>(?<![A-Za-z0-9_-])(?:Proxy-)?Authentication-Info[ \t]*:[ \t]*)"
    r"[^\r\n]*+(?:(?:\r?\n[ \t]+[^\r\n]*+)|(?:\r(?!\n)[^\r\n]*+))*"
)
_TIPO_CHAVE_PRIVADA_PEM = r"(?:[A-Z]{2,12} ){0,2}PRIVATE KEY"
_CHAVE_PRIVADA_PEM = re.compile(
    rf"-----BEGIN (?P<tipo>{_TIPO_CHAVE_PRIVADA_PEM})-----"
    rf"(?:[\s\S]*?-----END (?P=tipo)-----|[\s\S]*\Z)",
    re.IGNORECASE,
)
_PROPRIEDADE_JSON_SENSIVEL = re.compile(
    r'(?P<chave>"(?:auth[_-]?code|oauth[_-]?code|authorization[_-]?code|verification[_-]?code|'
    r"access[_-]?token|refresh[_-]?token|client[_-]?secret|token|secret|password|"
    r"senha|passwd|pwd|api[_-]?key|key|authorization|credential|signature|sig|jwt|hmac|otp|"
    r'pin|ticket|session(?:[_-]?id)?|jsessionid|csrf(?:[_-]?token)?)"\s*:\s*)"(?P<valor>(?:\\.|[^"\\])*)"',
    re.IGNORECASE,
)
_MULTIPART_DISPOSITION = re.compile(
    r"content-disposition\s*:\s*form-data\b[^\r\n]{0,256}?\bname\s*=\s*"
    r"(?:\"(?P<quoted>[^\"]{1,128})\"|(?P<bare>[^;\s]{1,128}))",
    re.IGNORECASE,
)
_DIGEST_RESPONSE = re.compile(
    r"(?i)(\bDigest\b[^\r\n]{0,512}?\bresponse\s*=(?:\s*(?=[\"']))?)"
    r"(?:\"[^\"\r\n]+\"|'[^'\r\n]+'|[^\s,;\r\n]+)"
)
_CABECALHO_COOKIE = re.compile(r"(?im)(?P<prefix>\b(?:cookie|set-cookie)\s*:)\s*[^\r\n]*")
_DISPOSICAO_FORM_DATA = re.compile(r"(?i)\A\s*content-disposition\s*:\s*form-data\b")
_TAMANHO_MAXIMO_JSON_EMBUTIDO = 1_000_000
_TAMANHO_MAXIMO_TEXTO = 200_000
_TAMANHO_MAXIMO_CASSETE_COMPACTO = 1_000_000
_TAMANHO_MAXIMO_CASSETE_ARQUIVO = 2_000_000
_PROFUNDIDADE_MAXIMA_JSON = 64
_MAXIMO_SEGMENTOS_URL = 512
_MAXIMO_JSON_EMBUTIDO = 256
_DIGITOS_TOTAIS_POR_DDI = {
    "351": (12, 12),
    "55": (12, 13),
    "49": (8, 15),
    "44": (12, 12),
    "33": (11, 11),
    "1": (11, 11),
}
_PROFUNDIDADE_URL_EMBUTIDA: contextvars.ContextVar[int] = contextvars.ContextVar(
    "profundidade_url_embutida", default=0
)


def sanitizar(valor: Any, *, chave: str = "", pai_chave: str = "", _nivel: int = 0) -> Any:
    """Redige por chave sensível e conteúdo; preserva somente exceções explícitas de replay."""
    if _nivel > _PROFUNDIDADE_MAXIMA_JSON:
        return "<redigido>"
    if chave and _chave_de_credencial(chave):
        return "<redigido>"
    if isinstance(valor, dict):
        _rejeitar_pan_em_campo_estruturado(valor)
        resultado: dict[str, Any] = {}
        for chave_filha, valor_filho in valor.items():
            nome_original = str(chave_filha)
            nome = _sanitizar_nome_chave(nome_original)
            if nome in resultado:
                raise ValueError("chaves do cassete colidem após sanitização")
            if _excecao_replay(pai_chave, valor, nome_original):
                if isinstance(valor_filho, (dict, list, tuple)):
                    resultado[nome] = _sanitizar_valor(
                        valor_filho,
                        chave=nome_original,
                        pai_chave=pai_chave,
                        texto_livre=True,
                        nivel=_nivel + 1,
                    )
                elif _escalar_replay(valor_filho):
                    resultado[nome] = _sanitizar_escalar_replay(valor_filho)
                else:
                    raise TypeError("tipo não escalar inválido em campo preservado de replay")
            elif (
                pai_chave == "error" and _normalizar_chave(nome) == "code"
            ) or _chave_de_credencial(nome_original):
                resultado[nome] = "<redigido>"
            else:
                resultado[nome] = _sanitizar_valor(
                    valor_filho,
                    chave=nome_original,
                    pai_chave=pai_chave,
                    texto_livre=True,
                    nivel=_nivel + 1,
                )
        return resultado
    if isinstance(valor, list):
        _rejeitar_pan_em_campo_estruturado(valor)
        return [_sanitizar_valor(item, texto_livre=True, nivel=_nivel + 1) for item in valor]
    if isinstance(valor, tuple):
        _rejeitar_pan_em_campo_estruturado(valor)
        return [_sanitizar_valor(item, texto_livre=True, nivel=_nivel + 1) for item in valor]
    return _sanitizar_valor(valor, chave=chave, texto_livre=True)


def _sanitizar_nome_chave(chave: str) -> str:
    """Redige PII/credenciais embutidas no nome de uma chave sem ecoá-lo."""
    return _sanitizar_texto(chave, texto_livre=True)


def _chave_de_credencial(chave: str) -> bool:
    """Classifica credenciais e PII em nomes de chave compactos ou compostos."""
    normalizada = _normalizar_chave(chave)
    if normalizada in _CHAVES_DE_NEGOCIO_PRESERVADAS:
        return False
    return (
        _chave_restrita(chave)
        or normalizada in _CHAVES_EXATAS_SENSIVEIS
        or normalizada in _CHAVES_PII_ESTRUTURADAS
    )


def _excecao_replay(pai_chave: str, pai: dict[Any, Any], chave: str) -> bool:
    normalizada = _normalizar_chave(chave)
    if normalizada in _CHAVES_DE_NEGOCIO_PRESERVADAS:
        return True
    if normalizada == "code" and pai_chave == "error":
        valor = pai.get(chave)
        return isinstance(valor, int) and not isinstance(valor, bool)
    if normalizada == "name" and pai_chave == "template":
        return True
    return normalizada == "code" and pai_chave == "language"


def _escalar_replay(valor: Any) -> bool:
    return (
        valor is None
        or isinstance(valor, str)
        or (isinstance(valor, int) and not isinstance(valor, bool))
    )


def _sanitizar_escalar_replay(valor: Any) -> Any:
    if isinstance(valor, str):
        # Exceção de replay preserva a chave/campo, não dispensa a redação de PII textual.
        # PAN continua fora desta passagem: ADR-95 não varre identificadores estruturados.
        return _redigir_documentos(_sanitizar_texto(valor, texto_livre=False))
    return valor


def _rejeitar_pan_em_campo_estruturado(
    valor: Any,
    *,
    chave: str = "",
    preservado_replay: bool = False,
    nivel: int = 0,
) -> None:
    """Falha fechado para PANs estruturados e WAMIDs reais preservados.

    PANs textuais são redigidos; campos estruturados com PAN falham fechado, inclusive
    escalares preservados para replay. WAMID só é rejeitado nos escalares preservados, pois
    os demais campos passam pela sanitização textual.
    """
    if nivel > _PROFUNDIDADE_MAXIMA_JSON:
        return
    normalizada = _normalizar_chave(chave)
    if chave:
        if normalizada in _CHAVES_TEXTO_LIVRE or normalizada in _CHAVES_URL_ESTRUTURADAS:
            return
        if (
            _chave_de_credencial(chave)
            and normalizada not in {"number", "identification"}
            and not preservado_replay
        ):
            return
    if isinstance(valor, dict):
        for chave_filha, valor_filho in valor.items():
            chave_filha_texto = str(chave_filha)
            eh_escalar_preservado = _escalar_replay(valor_filho) and _excecao_replay(
                chave, valor, chave_filha_texto
            )
            _rejeitar_pan_em_campo_estruturado(
                valor_filho,
                chave=chave_filha_texto,
                preservado_replay=eh_escalar_preservado,
                nivel=nivel + 1,
            )
        return
    if isinstance(valor, (list, tuple)):
        for item in valor:
            _rejeitar_pan_em_campo_estruturado(item, nivel=nivel + 1)
        return
    if isinstance(valor, str) and contem_cartao(valor):
        raise ValueError("cassete contém PAN em campo estruturado")
    if (
        isinstance(valor, str)
        and preservado_replay
        and _WAMID_REAL_EM_CAMPO_PRESERVADO.search(valor)
    ):
        raise ValueError("cassete contém WAMID real em campo preservado")
    if (
        isinstance(valor, int)
        and not isinstance(valor, bool)
        and valor >= 0
        and parece_numero_de_cartao(str(valor))
    ):
        raise ValueError("cassete contém PAN em campo estruturado")


def _sanitizar_valor(
    valor: Any,
    *,
    chave: str = "",
    pai_chave: str = "",
    texto_livre: bool,
    nivel: int = 0,
) -> Any:
    """Sanitiza um escalar segundo o campo que o contém, sem perder tipos públicos."""
    if chave and _chave_de_credencial(chave):
        return "<redigido>"
    if isinstance(valor, dict):
        return sanitizar(valor, pai_chave=chave, _nivel=nivel)
    if isinstance(valor, (list, tuple)):
        return [
            _sanitizar_valor(
                item, pai_chave=pai_chave, texto_livre=texto_livre, nivel=nivel + 1
            )
            for item in valor
        ]
    if isinstance(valor, str):
        return _sanitizar_texto(valor, texto_livre=texto_livre)
    if (
        texto_livre
        and isinstance(valor, int)
        and not isinstance(valor, bool)
        and valor >= 0
        and parece_numero_de_cartao(str(valor))
    ):
        return "<redigido>"
    return valor


def _fim_literal_repr(texto: str, inicio: int) -> int | None:
    """Localiza o fim de um literal Python balanceado sem executar código."""
    fechamento_por_abertura = {"(": ")", "[": "]", "{": "}"}
    abertura_por_fechamento = {valor: chave for chave, valor in fechamento_por_abertura.items()}
    pilha: list[str] = []
    aspas: str | None = None
    escape = False
    for indice in range(inicio, len(texto)):
        caractere = texto[indice]
        if aspas is not None:
            if escape:
                escape = False
            elif caractere == "\\":
                escape = True
            elif caractere == aspas:
                aspas = None
            continue
        if caractere in {"'", '"'}:
            aspas = caractere
        elif caractere in fechamento_por_abertura:
            pilha.append(caractere)
        elif caractere in abertura_por_fechamento:
            if not pilha or pilha.pop() != abertura_por_fechamento[caractere]:
                return None
            if not pilha:
                return indice + 1
    return None


def _eh_cabecalho_autorizacao_repr(chave: object) -> bool:
    if isinstance(chave, str):
        return chave.strip().casefold() in _CABECALHOS_AUTORIZACAO_REPR
    if isinstance(chave, bytes):
        return chave.strip().lower() in {b"authorization", b"proxy-authorization"}
    return False


def _fim_cadeia_repr(texto: str, inicio: int) -> int | None:
    """Localiza o fim de uma string entre aspas com escapes Python."""
    if inicio >= len(texto) or texto[inicio] not in {"'", '"'}:
        return None
    aspa = texto[inicio]
    escape = False
    for indice in range(inicio + 1, len(texto)):
        caractere = texto[indice]
        if escape:
            escape = False
        elif caractere == "\\":
            escape = True
        elif caractere == aspa:
            return indice + 1
    return None


def _normalizar_continuacoes_linha_repr(texto: str) -> str:
    """Remove apenas continuacoes de linha Python fora de barras escapadas."""
    partes: list[str] = []
    indice = 0
    while indice < len(texto):
        if texto[indice] != "\\":
            partes.append(texto[indice])
            indice += 1
            continue
        inicio = indice
        while indice < len(texto) and texto[indice] == "\\":
            indice += 1
        barras = indice - inicio
        if indice < len(texto) and texto[indice] in "\r\n" and barras % 2 == 1:
            partes.append("\\" * (barras - 1))
            if (
                texto[indice] == "\r"
                and indice + 1 < len(texto)
                and texto[indice + 1] == "\n"
            ):
                indice += 2
            else:
                indice += 1
            continue
        partes.append("\\" * barras)
    return "".join(partes)


def _normalizar_escapes_repr_para_busca(texto: str) -> str:
    """Decodifica escapes Python comuns sem executar o repr."""
    texto = _normalizar_continuacoes_linha_repr(texto)
    partes: list[str] = []
    indice = 0
    while indice < len(texto):
        if texto[indice] != "\\":
            partes.append(texto[indice])
            indice += 1
            continue

        inicio_barras = indice
        while indice < len(texto) and texto[indice] == "\\":
            indice += 1
        barras = indice - inicio_barras
        if indice >= len(texto):
            partes.append("\\" * barras)
            break
        if barras % 2 == 0:
            partes.append("\\" * (barras // 2))
            continue

        partes.append("\\" * (barras // 2))
        tipo_escape = texto[indice]
        indice += 1
        if tipo_escape in {"x", "u", "U"}:
            quantidade = {"x": 2, "u": 4, "U": 8}[tipo_escape]
            inicio_hex = indice
            while (
                indice < len(texto)
                and indice - inicio_hex < quantidade
                and texto[indice] in "0123456789abcdefABCDEF"
            ):
                indice += 1
            if indice - inicio_hex == quantidade:
                codigo = int(texto[inicio_hex:indice], 16)
                if codigo <= 0x10FFFF:
                    partes.append(chr(codigo))
            continue
        if tipo_escape in "nrtvfb":
            continue
        partes.append(tipo_escape)
    normalizado = "".join(partes)
    return normalizado.replace("\\n", "").replace("\\r", "")


def _variantes_cabecalho_autorizacao_repr() -> dict[str, tuple[str, ...]]:
    variantes: set[str] = set()
    for nome in _CABECALHOS_AUTORIZACAO_REPR:
        variantes.add(nome)
        for primeiro in range(len(nome)):
            uma_omissao = nome[:primeiro] + nome[primeiro + 1 :]
            variantes.add(uma_omissao)
            for segundo in range(primeiro + 1, len(nome)):
                variantes.add(uma_omissao[: segundo - 1] + uma_omissao[segundo:])
    por_inicio: dict[str, list[str]] = {}
    for variante in variantes:
        por_inicio.setdefault(variante[0], []).append(variante)
    return {
        inicio: tuple(sorted(nomes, key=len, reverse=True))
        for inicio, nomes in por_inicio.items()
    }


def _repr_valor_autorizacao_tem_credencial(valor: str) -> bool:
    valor = valor.lstrip(" \t\r\n'\"([{")
    valor = valor[:512]
    if re.match(r"digest\b", valor):
        return re.search(_ATRIBUTO_DIGEST_COM_VALOR, valor) is not None
    return (
        re.match(
            r"(?:basic|bearer|token|bot|oauth)\s+[a-z0-9._~+/-=]{8,}(?:$|[\s,;)\]}])",
            valor,
        )
        is not None
    )


def _repr_aberto_tem_credencial_autorizacao(texto: str) -> bool:
    """Detecta valor de credencial em chave aberta após padding ou escapes."""
    normalizado = _normalizar_escapes_repr_para_busca(texto).casefold()
    if not any(
        marcador in normalizado
        for marcador in (
            "username=",
            "nonce=",
            "response=",
            "basic ",
            "bearer ",
            "token ",
            "bot ",
            "oauth ",
        )
    ):
        return False
    por_inicio = _variantes_cabecalho_autorizacao_repr()
    indice = 0
    while indice < len(normalizado):
        for nome in por_inicio.get(normalizado[indice], ()):
            if not normalizado.startswith(nome, indice):
                continue
            cursor = indice + len(nome)
            while cursor < len(normalizado) and normalizado[cursor].isspace():
                cursor += 1
            if cursor >= len(normalizado) or normalizado[cursor] not in {",", ":"}:
                continue
            if _repr_valor_autorizacao_tem_credencial(normalizado[cursor + 1 :]):
                return True
        indice += 1
    return False


def _chave_repr_escape_aproxima_cabecalho(prefixo: str) -> bool:
    """Reconhece chave de cabeçalho truncada ou quase completa após escape hex/Unicode."""
    # Um escape malformado pode consumir letras seguintes e ocultar uma ou duas
    # posições do nome; as alternativas continuam ancoradas no prefixo do cabeçalho.
    partes: list[str] = []
    tem_escape_hex_unicode = False
    indice = 0
    while indice < len(prefixo):
        if prefixo[indice] != "\\" or indice + 1 >= len(prefixo):
            partes.append(prefixo[indice])
            indice += 1
            continue

        tipo_escape = prefixo[indice + 1]
        if tipo_escape in {"x", "u", "U"}:
            tem_escape_hex_unicode = True
            quantidade = {"x": 2, "u": 4, "U": 8}[tipo_escape]
            inicio_digitos = indice + 2
            fim_digitos = inicio_digitos
            while (
                fim_digitos < len(prefixo)
                and fim_digitos - inicio_digitos < quantidade
                and prefixo[fim_digitos] in "0123456789abcdefABCDEF"
            ):
                fim_digitos += 1

            if fim_digitos - inicio_digitos == quantidade:
                codigo = int(prefixo[inicio_digitos:fim_digitos], 16)
                if codigo <= 0x10FFFF:
                    partes.append(chr(codigo))
                indice = fim_digitos
                continue

            indice = fim_digitos
            continue

        if tipo_escape in "nrtvfb":
            partes.append(
                {"n": "\n", "r": "\r", "t": "\t", "v": "\v", "f": "\f", "b": "\b"}[
                    tipo_escape
                ]
            )
            indice += 2
            continue
        if tipo_escape in {"\\", "'", '"'}:
            partes.append(tipo_escape)
            indice += 2
            continue

        partes.extend(("\\", tipo_escape))
        indice += 2

    if not tem_escape_hex_unicode:
        return False

    sem_escapes = re.sub(
        r"\\(?:x[0-9a-fA-F]{0,2}|u[0-9a-fA-F]{0,4}|U[0-9a-fA-F]{0,8})",
        "",
        prefixo,
    )
    candidatos = (partes, sem_escapes)
    for partes_candidato in candidatos:
        parcial = "".join("".join(partes_candidato).split()).casefold()
        if not parcial:
            continue
        for nome in _CABECALHOS_AUTORIZACAO_REPR:
            formas = {nome}
            for indice_omitido in range(len(nome)):
                uma_omissao = nome[:indice_omitido] + nome[indice_omitido + 1 :]
                formas.add(uma_omissao)
                for segundo in range(indice_omitido + 1, len(nome)):
                    formas.add(uma_omissao[: segundo - 1] + uma_omissao[segundo:])
            if any(forma.startswith(parcial) for forma in formas):
                return True
    return False


def _chave_autorizacao_repr_iniciada(texto: str, inicio: int) -> tuple[bool, int | None]:
    fim = _fim_cadeia_repr(texto, inicio)
    if fim is None:
        # Repr truncado pode deixar a chave e os parâmetros Digest dentro da mesma
        # string aberta. Decodifique só o primeiro token da chave, sem percorrer nem
        # tentar interpretar o restante da credencial.
        restante = _normalizar_continuacoes_linha_repr(
            texto[inicio + 1 : inicio + 257]
        )
        limite = re.search(r"[\s,;:\]\)}]", restante)
        fim_prefixo = limite.start() if limite is not None else len(restante)
        prefixo = restante[:fim_prefixo]
        if not prefixo:
            return False, None
        aspa = texto[inicio]
        try:
            chave_incompleta = ast.literal_eval(aspa + prefixo + aspa)
        except (RecursionError, SyntaxError, TypeError, ValueError):
            prefixo_sem_barras = prefixo.rstrip("\\")
            if prefixo_sem_barras and prefixo_sem_barras != prefixo:
                try:
                    chave_incompleta = ast.literal_eval(aspa + prefixo_sem_barras + aspa)
                except (RecursionError, SyntaxError, TypeError, ValueError):
                    if _chave_repr_escape_aproxima_cabecalho(prefixo_sem_barras):
                        return True, None
                    return False, None
            elif _chave_repr_escape_aproxima_cabecalho(prefixo):
                return True, None
            else:
                return False, None
        if _eh_cabecalho_autorizacao_repr(chave_incompleta):
            return True, None
        if isinstance(chave_incompleta, str):
            parcial = (
                chave_incompleta.replace("\\r\\n", "")
                .replace("\\n", "")
                .replace("\\r", "")
            )
            parcial = "".join(parcial.split()).rstrip("\\").casefold()
            if parcial and any(
                nome.startswith(parcial) for nome in _CABECALHOS_AUTORIZACAO_REPR
            ):
                return True, None
            return _chave_repr_escape_aproxima_cabecalho(prefixo), None
        if isinstance(chave_incompleta, bytes):
            parcial_bytes = (
                chave_incompleta.replace(b"\\r\\n", b"")
                .replace(b"\\n", b"")
                .replace(b"\\r", b"")
            )
            parcial_bytes = b"".join(parcial_bytes.split()).rstrip(b"\\").lower()
            if not parcial_bytes:
                return False, None
            return (
                any(
                    nome.encode("ascii").startswith(parcial_bytes)
                    for nome in _CABECALHOS_AUTORIZACAO_REPR
                ),
                None,
            )
        return False, None

    trecho = texto[inicio:fim]
    try:
        chave = ast.literal_eval(trecho)
    except (RecursionError, SyntaxError, TypeError, ValueError):
        return False, fim
    if _eh_cabecalho_autorizacao_repr(chave):
        return True, fim
    if _chave_repr_escape_aproxima_cabecalho(trecho[1:-1]):
        return True, fim
    if isinstance(chave, str):
        parcial = chave.rstrip(" \t\r\n,;:")
        return _eh_cabecalho_autorizacao_repr(parcial), fim
    if isinstance(chave, bytes):
        parcial_bytes = chave.rstrip(b" \t\r\n,;:")
        return _eh_cabecalho_autorizacao_repr(parcial_bytes), fim
    return False, fim


def _tem_chave_autorizacao_repr(texto: str) -> bool:
    indice = 0
    barras_anteriores = 0
    while indice < len(texto):
        caractere = texto[indice]
        if caractere not in {"'", '"'}:
            barras_anteriores = barras_anteriores + 1 if caractere == "\\" else 0
            indice += 1
            continue
        if barras_anteriores % 2 == 1:
            barras_anteriores = 0
            indice += 1
            continue
        if _rotulo_autorizacao_repr_iniciado(texto, indice):
            return True
        encontrou, fim = _chave_autorizacao_repr_iniciada(texto, indice)
        if (
            encontrou
            and fim is None
            and _repr_aberto_tem_credencial_autorizacao(texto[indice + 1 : indice + 257])
        ):
            return True
        if fim is None:
            break
        indice = fim
        barras_anteriores = 0
    return _repr_aberto_tem_credencial_autorizacao(texto)


def _valor_redigido_repr(valor: object, indice: int | None = None) -> object:
    if isinstance(valor, bytes):
        marcador = "<redigido>" if indice is None else f"<redigido-{indice}>"
        return marcador.encode("ascii")
    if isinstance(valor, str):
        return "<redigido>" if indice is None else f"<redigido-{indice}>"
    if isinstance(valor, bool):
        return False if indice is None else bool(indice % 2)
    if valor is None:
        return None
    if isinstance(valor, int):
        return 0 if indice is None else indice
    if isinstance(valor, float):
        return 0.0 if indice is None else float(indice)
    if isinstance(valor, complex):
        return 0j if indice is None else complex(indice)
    raise ValueError("tipo de valor de cabeçalho não suportado")


def _sanitizar_literal_repr(valor: object, nivel: int = 0) -> tuple[object, bool]:
    """Redige pares de cabeçalho e reprs aninhados sem trocar tipos públicos."""
    if nivel > _PROFUNDIDADE_MAXIMA_JSON:
        return "<redigido>", True
    if isinstance(valor, dict):
        resultado: dict[object, object] = {}
        alterado = False
        for chave, item in valor.items():
            if _eh_cabecalho_autorizacao_repr(chave):
                resultado[chave] = _valor_redigido_repr(item)
                alterado = True
            else:
                item_seguro, item_alterado = _sanitizar_literal_repr(item, nivel + 1)
                resultado[chave] = item_seguro
                alterado = alterado or item_alterado
        return resultado, alterado
    if isinstance(valor, (list, tuple)):
        if (
            len(valor) == 2
            and _eh_cabecalho_autorizacao_repr(valor[0])
        ):
            par_seguro = [valor[0], _valor_redigido_repr(valor[1])]
            return (tuple(par_seguro) if isinstance(valor, tuple) else par_seguro), True
        itens_seguros: list[object] = []
        alterado = False
        for item in valor:
            item_seguro, item_alterado = _sanitizar_literal_repr(item, nivel + 1)
            itens_seguros.append(item_seguro)
            alterado = alterado or item_alterado
        return (tuple(itens_seguros) if isinstance(valor, tuple) else itens_seguros), alterado
    if isinstance(valor, set):
        itens_originais = sorted(valor, key=repr)
        itens_conjunto: list[object] = []
        alterado = False
        for item in itens_originais:
            item_seguro, item_alterado = _sanitizar_literal_repr(item, nivel + 1)
            itens_conjunto.append(item_seguro)
            alterado = alterado or item_alterado
        try:
            resultado_set = set(itens_conjunto)
        except TypeError:
            return "<redigido>", True
        if len(resultado_set) != len(itens_conjunto):
            itens_unicos: list[object] = []
            for indice, item in enumerate(itens_originais):
                if (
                    isinstance(item, tuple)
                    and len(item) == 2
                    and _eh_cabecalho_autorizacao_repr(item[0])
                ):
                    itens_unicos.append(
                        (item[0], _valor_redigido_repr(item[1], indice))
                    )
                else:
                    item_seguro, _ = _sanitizar_literal_repr(item, nivel + 1)
                    itens_unicos.append(item_seguro)
            try:
                resultado_set = set(itens_unicos)
            except TypeError:
                return "<redigido>", True
            if len(resultado_set) != len(itens_unicos):
                return "<redigido>", True
            return resultado_set, True
        return resultado_set, alterado
    if isinstance(valor, str):
        texto_seguro = _sanitizar_representacoes_cabecalho(valor)
        reconhecido = _tem_chave_autorizacao_repr(valor)
        return texto_seguro, texto_seguro != valor or reconhecido
    if isinstance(valor, bytes):
        try:
            texto = valor.decode("utf-8")
        except UnicodeDecodeError:
            return b"<redigido>", True
        texto_seguro = _sanitizar_representacoes_cabecalho(texto)
        return texto_seguro.encode("utf-8"), texto_seguro != texto
    return valor, False


def _rotulo_autorizacao_repr_iniciado(texto: str, inicio: int) -> bool:
    if inicio >= len(texto) or texto[inicio] not in {"'", '"'}:
        return False
    trecho = texto[inicio : inicio + 256]
    cursor = 1
    while cursor < len(trecho) and trecho[cursor].isspace():
        cursor += 1
    if cursor >= len(trecho):
        return False
    primeiro = trecho[cursor]
    comeca_escape_unicode = (
        primeiro == "\\"
        and cursor + 1 < len(trecho)
        and trecho[cursor + 1] in {"x", "u", "U", "N", "n"}
    )
    if primeiro.casefold() not in {"a", "p"} and not comeca_escape_unicode:
        return False

    encontrou, fim = _chave_autorizacao_repr_iniciada(trecho, 0)
    if fim is None:
        return encontrou and _repr_aberto_tem_credencial_autorizacao(trecho[1:])

    conteudo_chave = trecho[1 : fim - 1].rstrip()
    if not encontrou and not _chave_repr_escape_aproxima_cabecalho(conteudo_chave):
        return False
    separador_antes_do_fim = conteudo_chave.endswith((",", ":"))
    if separador_antes_do_fim:
        return True
    cursor = fim
    while cursor < len(trecho) and trecho[cursor].isspace():
        cursor += 1
    if cursor < len(trecho) and trecho[cursor] in {",", ":"}:
        cursor += 1
        while cursor < len(trecho) and trecho[cursor].isspace():
            cursor += 1
    else:
        return False

    proximo = trecho[cursor : cursor + 1]
    if proximo in {"'", '"', "(", "[", "{", "+", "-"} or proximo.isdigit():
        return True
    if trecho[cursor : cursor + 2].casefold() in {"b'", 'b"'}:
        return True
    return any(
        trecho[cursor : cursor + len(marcador)] == marcador
        and (
            cursor + len(marcador) == len(trecho)
            or not trecho[cursor + len(marcador)].isalnum()
        )
        for marcador in ("True", "False", "None")
    )


def _sanitizar_representacoes_cabecalho(texto: str) -> str:
    """Redige pares Authorization serializados como repr, inclusive dentro de texto livre."""
    normalizado = texto.casefold()
    partes: list[str] = []
    cursor = 0
    indice = 0
    candidatos = 0
    encontrou_cabecalho = False
    rotulo_nao_coberto = False
    alterou = False
    barras_anteriores = 0
    while indice < len(texto):
        caractere = texto[indice]
        aspa_escapada = (
            caractere in {"'", '"'} and barras_anteriores % 2 == 1
        )
        if caractere not in "([{" or (
            indice > 0
            and not texto[indice - 1].isspace()
            and texto[indice - 1] not in ":=,'\""
        ):
            if caractere in {"'", '"'} and not aspa_escapada:
                rotulo_nao_coberto = rotulo_nao_coberto or _rotulo_autorizacao_repr_iniciado(
                    texto, indice
                )
            barras_anteriores = barras_anteriores + 1 if caractere == "\\" else 0
            indice += 1
            continue

        fim = _fim_literal_repr(texto, indice)
        if fim is None or candidatos >= _MAXIMO_JSON_EMBUTIDO:
            # O prefixo pode conter uma credencial já substituída em partes.
            # Devolver o original aqui desfaria a redação anterior.
            if (
                alterou
                or encontrou_cabecalho
                or rotulo_nao_coberto
                or _tem_chave_autorizacao_repr(texto[indice:])
            ):
                return "<redigido>"
            return texto
        candidato = texto[indice:fim]
        candidatos += 1
        suspeito = _tem_chave_autorizacao_repr(candidato)

        substituto = candidato
        try:
            # Objetos e listas JSON também podem ser literais Python. Manter
            # o formato permite sanear cada campo antes de proteger o bloco.
            try:
                literal = json.loads(candidato)
            except json.JSONDecodeError:
                literal = ast.literal_eval(candidato)
                eh_json = False
            else:
                try:
                    _validar_json(literal)
                except (TypeError, ValueError, RecursionError):
                    return "<redigido>"
                eh_json = True
            literal_seguro, tem_cabecalho = _sanitizar_literal_repr(literal)
        except (RecursionError, SyntaxError, TypeError, ValueError):
            if suspeito:
                substituto = "<redigido>"
        else:
            if tem_cabecalho:
                encontrou_cabecalho = True
                substituto = (
                    json.dumps(literal_seguro, ensure_ascii=False)
                    if eh_json
                    else repr(literal_seguro)
                )
            elif suspeito:
                substituto = "<redigido>"

        if substituto != candidato:
            partes.extend((texto[cursor:indice], substituto))
            cursor = fim
            alterou = True
        indice = fim
        barras_anteriores = 0

    if rotulo_nao_coberto:
        return "<redigido>"
    if alterou:
        partes.append(texto[cursor:])
        return "".join(partes)
    if encontrou_cabecalho:
        return texto
    if (
        _CABECALHO_AUTORIZACAO.search(texto)
        or ("authorization failed:" in normalizado and _PORTADOR.search(texto))
    ):
        return texto
    if _tem_chave_autorizacao_repr(texto):
        return "<redigido>"
    return texto


def _sanitizar_texto(valor: str, *, texto_livre: bool, camadas_json: int = 0) -> str:
    """Redige credenciais, e-mails e telefones em qualquer string."""
    if len(valor) >= _TAMANHO_MAXIMO_TEXTO:
        return "<redigido>"
    # Em uma string JSON as aspas do par estão escapadas. Sanear o conteúdo
    # decodificado evita perder o cabeçalho ou inserir aspas sem escape.
    if valor.lstrip().startswith('"'):
        try:
            interior = json.loads(valor)
        except json.JSONDecodeError:
            pass  # Prosa ou literal Python começando com aspas.
        except (TypeError, ValueError, RecursionError):
            return "<redigido>"
        else:
            if camadas_json >= 3:
                return "<redigido>"
            seguro = _sanitizar_texto(
                interior, texto_livre=texto_livre, camadas_json=camadas_json + 1
            )
            return valor if seguro == interior else json.dumps(seguro, ensure_ascii=False)
    valor = _redigir_cabecalhos_digest_dobrados(valor)
    valor = _sanitizar_representacoes_cabecalho(valor)
    sufixos_telefone_protegidos: dict[str, str] = {}
    ipv6_protegidos: dict[str, str] = {}
    autorizacoes_protegidas: dict[str, str] = {}

    def _substituir_telefone_internacional(encontro: re.Match[str]) -> str:
        if texto_livre:
            fim_pan = _fim_pan_sobreposto_ao_telefone(encontro.group(0))
            candidato_com_sufixo = encontro.group(0)
            if fim_pan is not None:
                return "<redigido>" + candidato_com_sufixo[fim_pan:]
        resultado = _redigir_telefone_internacional(encontro)
        marcador = "<redigido>"
        if not resultado.startswith(marcador):
            return resultado
        sufixo = resultado[len(marcador) :]
        if not sufixo:
            return resultado
        aleatorio = secrets.token_hex(16)
        token = "FZQ" + "".join(chr(ord("a") + int(item, 16)) for item in aleatorio) + "QZF"
        sufixos_telefone_protegidos[token] = sufixo
        return marcador + token

    def _restaurar_sufixos_telefone(texto_sanitizado: str) -> str:
        for token, sufixo in sufixos_telefone_protegidos.items():
            texto_sanitizado = texto_sanitizado.replace(token, sufixo)
        sufixos_telefone_protegidos.clear()
        return texto_sanitizado

    texto = _sanitizar_multipart(valor)
    texto = _sanitizar_json_embutido(texto)
    alocador_ipv6 = _AlocadorSentinelas(texto)
    texto = _proteger_ipv6(texto, ipv6_protegidos, alocador_ipv6)
    json_protegidos: dict[str, str] = {}
    alocador_json = _AlocadorSentinelas(texto, ipv6_protegidos)
    texto = _proteger_json_embutido_sanitizado(texto, json_protegidos, alocador_json)
    texto = _CHAVE_PRIVADA_PEM.sub("<redigido>", texto)
    alocador_autorizacao = _AlocadorSentinelas(texto, ipv6_protegidos, json_protegidos)

    def digest_e_prosa_publica(valor_digest: str) -> bool:
        normalizado = re.sub(r"\r\n?[ \t]*|\n[ \t]*", " ", valor_digest)
        normalizado = " ".join(normalizado.split()).strip(" \t'\"").casefold()
        while normalizado:
            if normalizado.startswith("authorization: "):
                normalizado = normalizado[len("authorization: ") :]
                continue
            if normalizado.startswith("proxy-authorization: "):
                normalizado = normalizado[len("proxy-authorization: ") :]
                continue
            for frase in sorted(_PROSA_PUBLICA_DIGEST, key=len, reverse=True):
                if normalizado.startswith(frase):
                    normalizado = normalizado[len(frase) :].lstrip()
                    break
            else:
                return False
        return True

    def autorizacao_e_prosa_publica(valor_autorizacao: str) -> bool:
        normalizado = re.sub(r"\r\n?[ \t]*|\n[ \t]*", " ", valor_autorizacao)
        normalizado = " ".join(normalizado.split()).strip(" \t'\"").casefold()
        return normalizado in _PROSA_PUBLICA_AUTORIZACAO

    def proteger_autorizacao(encontro: re.Match[str]) -> str:
        valor = encontro.group("valor")
        esquema = re.match(r"[!#$%&'*+.^_\x60|~A-Za-z0-9-]+", valor)
        esquema_publico = ""
        sufixo_publico = ""
        if autorizacao_e_prosa_publica(valor):
            marcador = alocador_autorizacao.novo("ZZAUTORIZACAO")
            autorizacoes_protegidas[marcador] = encontro.group(0)
            return marcador
        if (
            esquema is not None
            and esquema.group(0).casefold() == "digest"
            and digest_e_prosa_publica(valor)
        ):
            marcador = alocador_autorizacao.novo("ZZAUTORIZACAO")
            autorizacoes_protegidas[marcador] = encontro.group(0)
            return marcador
        if (
            esquema is not None
            and esquema.group(0).casefold() in _ESQUEMAS_AUTORIZACAO_PRESERVADOS
            and esquema.group(0).casefold() != "digest"
        ):
            esquema_publico = f"{esquema.group(0)} "
        # O vetor compartilhado inclui uma mensagem pública após um JWT sintético.
        # Mantemos somente esse status conhecido, depois de reconhecer a forma completa
        # de JWT; qualquer outra cauda, inclusive continuação dobrada, é redigida.
        if re.fullmatch(
            r"(?i)Bearer[ \t]+(?:[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|<redigido>)"
            r"[ \t]+recusado[ \t]*",
            valor,
        ):
            sufixo_publico = " recusado"
        marcador = alocador_autorizacao.novo("ZZAUTORIZACAO")
        autorizacoes_protegidas[marcador] = (
            f"{encontro.group('prefix')}{esquema_publico}<redigido>{sufixo_publico}"
        )
        return marcador

    texto = _CABECALHO_AUTORIZACAO.sub(proteger_autorizacao, texto)

    def proteger_info_autenticacao(encontro: re.Match[str]) -> str:
        marcador = alocador_autorizacao.novo("ZZAUTORIZACAO")
        autorizacoes_protegidas[marcador] = f"{encontro.group('prefix')}<redigido>"
        return marcador

    texto = _CABECALHO_INFO_AUTENTICACAO.sub(proteger_info_autenticacao, texto)
    texto = _PORTADOR.sub(_sanitizar_portador, texto)
    texto = _redigir_cabecalhos_digest_dobrados(texto)
    texto = _CABECALHO_COOKIE.sub(lambda match: f"{match.group('prefix')} <redigido>", texto)
    texto = _PROPRIEDADE_JSON_SENSIVEL.sub(
        lambda match: f'{match.group("chave")}"<redigido>"', texto
    )
    texto = _DIGEST_RESPONSE.sub(r"\1<redigido>", texto)
    texto = _redigir_atributos_digest_em_texto(texto)
    texto = _TOKENS_SECRET.sub("<redigido>", texto)
    texto = _URL_EM_TEXTO.sub(_sanitizar_url_embutida, texto)
    texto = _ATRIBUICAO_SENSIVEL.sub(_sanitizar_atribuicao, texto)
    texto = _EMAIL_CODIFICADO.sub("<redigido>", texto)
    texto = _EMAIL.sub("<redigido>", texto)
    texto = _TELEFONE_INTERNACIONAL.sub(_substituir_telefone_internacional, texto)
    texto = _TELEFONE.sub("<redigido>", texto)
    texto = _TELEFONE_BR_COMPACTO.sub(_redigir_telefone_br, texto)
    texto = _TELEFONE_SEM_MAIS_ROTULADO.sub(r"\g<rotulo><redigido>", texto)
    if texto_livre:
        texto = _WAMID.sub("<redigido>", texto)
        texto = _restaurar_sufixos_telefone(texto)
        texto = redigir_cartoes(texto).replace("<cartao-redigido>", "<redigido>")
        texto = _redigir_documentos(texto)
        texto = _CEP_FORMATO.sub("<redigido>", texto)
        texto = _IPV4.sub("<redigido>", texto)
    texto = _restaurar_sufixos_telefone(texto)
    texto = _restaurar_marcadores(texto, autorizacoes_protegidas)
    texto = _restaurar_marcadores(texto, json_protegidos)
    texto = _restaurar_marcadores(texto, ipv6_protegidos)
    return texto


def _redigir_atributos_digest_em_texto(texto: str) -> str:
    """Redige atributos Digest com valor em cada linha em uma única varredura."""
    partes: list[str] = []
    linhas = texto.splitlines(keepends=True)
    indice = 0
    while indice < len(linhas):
        linha = linhas[indice]
        if "digest" in linha.casefold() and re.match(
            r"(?i)^\s*(?:www|proxy)-authenticate\s*:", linha
        ) is None:
            fim = indice + 1
            while fim < len(linhas) and linhas[fim].startswith((" ", "\t")):
                fim += 1
            bloco = "".join(linhas[indice:fim])
            bloco = _ATRIBUTO_DIGEST_EM_TEXTO.sub(
                lambda encontro: f"{encontro.group('prefix')}{encontro.group('ows')}<redigido>",
                bloco,
            )
            partes.append(bloco)
            indice = fim
            continue
        partes.append(linha)
        indice += 1
    return "".join(partes)


def _redigir_cabecalhos_digest_dobrados(texto: str) -> str:
    """Redige Digest em header dobrado sem consumir o próximo header."""
    linhas = texto.splitlines(keepends=True)
    partes: list[str] = []
    indice = 0
    while indice < len(linhas):
        linha = linhas[indice]
        cabecalho = _CABECALHO_DIGEST_DOBRADO.search(linha)
        if cabecalho is None:
            partes.append(linha)
            indice += 1
            continue

        fim = indice + 1
        while fim < len(linhas) and linhas[fim].startswith((" ", "\t")):
            fim += 1
        if fim == indice + 1 or re.search(
            _ATRIBUTO_DIGEST_COM_VALOR,
            "".join(linhas[indice:fim]),
            re.IGNORECASE,
        ) is None:
            partes.extend(linhas[indice:fim])
            indice = fim
            continue

        ultima_linha = linhas[fim - 1]
        terminador = (
            "\r\n"
            if ultima_linha.endswith("\r\n")
            else ultima_linha[-1:]
            if ultima_linha.endswith(("\r", "\n"))
            else ""
        )
        partes.append(
            f"{linha[: cabecalho.start()]}{cabecalho.group('prefix')}<redigido>{terminador}"
        )
        indice = fim
    return "".join(partes)


def _redigir_telefone_internacional(encontro: re.Match[str]) -> str:
    """Redige telefones internacionais conhecidos sem engolir dígitos vizinhos."""
    candidato = encontro.group(0)
    digitos = re.sub(r"\D", "", candidato)
    faixa = _faixa_telefone_por_ddi(digitos)
    minimo, maximo = faixa
    if len(digitos) < minimo:
        return candidato
    if len(digitos) <= maximo:
        return "<redigido>"
    vistos = 0
    fim = 0
    for indice, caractere in enumerate(candidato):
        if caractere.isascii() and caractere.isdigit():
            vistos += 1
            if vistos == maximo:
                fim = indice + 1
                break
    return "<redigido>" + candidato[fim:]


def _faixa_telefone_por_ddi(digitos: str) -> tuple[int, int]:
    return next(
        (limites for ddi, limites in _DIGITOS_TOTAIS_POR_DDI.items() if digitos.startswith(ddi)),
        (7, 15),
    )


def _fim_pan_sobreposto_ao_telefone(candidato: str) -> int | None:
    """Retorna o fim do PAN que começa no telefone e avança sobre dígitos vizinhos."""
    posicoes_digitos: list[int] = []
    for indice, caractere in enumerate(candidato):
        if caractere.isascii() and caractere.isdigit():
            posicoes_digitos.append(indice)
            if len(posicoes_digitos) == 34:
                break
    digitos = "".join(candidato[indice] for indice in posicoes_digitos)
    corte_telefone = _faixa_telefone_por_ddi(digitos)[1]
    for inicio in range(min(corte_telefone, len(digitos))):
        trecho = digitos[inicio : inicio + 19]
        for pan in achar_cartoes(trecho):
            fim = inicio + pan.fim
            if inicio < corte_telefone < fim:
                return posicoes_digitos[fim - 1] + 1
    return None


def _sanitizar_json_embutido(texto: str, *, profundidade: int = 0) -> str:
    """Sanitiza JSON inteiro, encapsulado ou precedido por texto dentro de uma string."""
    if len(texto) > _TAMANHO_MAXIMO_JSON_EMBUTIDO or profundidade > 3:
        return "<redigido>"
    try:
        documento = json.loads(texto)
    except json.JSONDecodeError:
        return _sanitizar_json_com_prefixo(texto, profundidade=profundidade)
    except (TypeError, ValueError, RecursionError):
        return "<redigido>"
    if isinstance(documento, (dict, list)):
        try:
            return json.dumps(sanitizar(documento), ensure_ascii=False)
        except (TypeError, ValueError, RecursionError):
            return "<redigido>"
    if isinstance(documento, str) and profundidade < 3:
        interior = _sanitizar_json_embutido(documento, profundidade=profundidade + 1)
        if interior != documento:
            return json.dumps(interior, ensure_ascii=False)
    return texto


def _proxima_aspa_json_nao_escapada(texto: str, cursor: int) -> int:
    """Encontra a próxima aspa JSON sem reler trechos inteiros do texto."""
    inicio = texto.find('"', cursor)
    while inicio >= 0:
        barras = 0
        anterior = inicio - 1
        while anterior >= 0 and texto[anterior] == "\\":
            barras += 1
            anterior -= 1
        if barras % 2 == 0:
            return inicio
        inicio = texto.find('"', inicio + 1)
    return -1


def _sanitizar_json_com_prefixo(texto: str, *, profundidade: int = 0) -> str:
    """Sanitiza valores JSON embutidos, inclusive strings serializadas, com orçamento fixo."""
    decodificador = json.JSONDecoder()
    if _digest_credencial_em_string_json_aberta(texto):
        return "<redigido>"
    cursor = 0  # início do texto ainda não consumido pela saída
    busca = 0  # posição onde procurar o próximo candidato JSON
    tentativas = 0
    partes: list[str] = []
    while True:
        candidatos = [
            pos
            for pos in (
                texto.find("{", busca),
                texto.find("[", busca),
                _proxima_aspa_json_nao_escapada(texto, busca),
            )
            if pos >= 0
        ]
        if not candidatos:
            partes.append(texto[cursor:])
            return "".join(partes)
        inicio = min(candidatos)
        tentativas += 1
        if tentativas > _MAXIMO_JSON_EMBUTIDO:
            return "<redigido>"
        try:
            documento, fim = decodificador.raw_decode(texto, inicio)
        except json.JSONDecodeError as erro:
            if erro.pos - inicio > 4096:
                return "<redigido>"
            busca = inicio + 1
            continue
        except (TypeError, ValueError, RecursionError):
            return "<redigido>"
        if isinstance(documento, str):
            if profundidade >= 3:
                if (
                    _tem_chave_autorizacao_repr(documento)
                    or _CABECALHO_AUTORIZACAO.search(documento)
                    or _PORTADOR.search(documento)
                ):
                    return "<redigido>"
                cursor = fim
                busca = fim
                continue
            interior = _sanitizar_texto(
                documento,
                texto_livre=True,
                camadas_json=profundidade + 1,
            )
            if interior != documento:
                partes.extend(
                    (texto[cursor:inicio], json.dumps(interior, ensure_ascii=False))
                )
            else:
                partes.append(texto[cursor:fim])
            cursor = fim
            busca = fim
            continue
        if not isinstance(documento, (dict, list)):
            busca = fim
            continue
        try:
            seguro = json.dumps(sanitizar(documento), ensure_ascii=False)
        except (TypeError, ValueError, RecursionError):
            return "<redigido>"
        partes.extend((texto[cursor:inicio], seguro))
        cursor = fim
        busca = fim


def _proteger_json_embutido_sanitizado(
    texto: str, protegidos: dict[str, str], alocador: _AlocadorSentinelas | None = None
) -> str:
    """Protege JSON já saneado das expressões que processam o texto ao redor."""
    if alocador is None:
        alocador = _AlocadorSentinelas(texto, protegidos)
    decodificador = json.JSONDecoder()
    cursor = 0
    busca = 0
    tentativas = 0
    partes: list[str] = []
    while True:
        candidatos = [pos for pos in (texto.find("{", busca), texto.find("[", busca)) if pos >= 0]
        if not candidatos:
            partes.append(texto[cursor:])
            return "".join(partes)
        inicio = min(candidatos)
        tentativas += 1
        if tentativas > _MAXIMO_JSON_EMBUTIDO:
            return "<redigido>"
        try:
            documento, fim = decodificador.raw_decode(texto, inicio)
        except json.JSONDecodeError as erro:
            if erro.pos - inicio > 4096:
                return "<redigido>"
            busca = inicio + 1
            continue
        except (TypeError, ValueError, RecursionError):
            return "<redigido>"
        if not isinstance(documento, (dict, list)):
            busca = inicio + 1
            continue
        marcador = alocador.novo("ZZJSONSANITIZADO")
        protegidos[marcador] = texto[inicio:fim]
        partes.extend((texto[cursor:inicio], marcador))
        cursor = fim
        busca = fim


def _sanitizar_atribuicao(encontro: re.Match[str]) -> str:
    """Redige atribuição sensível e deixa marcador já aplicado idempotente."""
    if unquote(encontro.group("valor")) == "<redigido>":
        return encontro.group(0)
    restante = encontro.string[encontro.end() : encontro.end() + 512]
    if (
        _normalizar_chave(encontro.group("chave"))
        in {"authorization", "proxy_authorization"}
        and encontro.group("valor").casefold() == "digest"
        and re.match(
            rf"\s+(?:{_VERBOS_DE_PROSA_DIGEST})\b",
            restante,
            re.IGNORECASE,
        )
        and re.search(
            _ATRIBUTO_DIGEST_COM_VALOR,
            restante,
            re.IGNORECASE,
        )
        is None
    ):
        return encontro.group(0)
    return (
        f"{encontro.group('chave')}{encontro.group('sep')}"
        f"{encontro.group('aspas')}<redigido>{encontro.group('aspas')}"
    )


def _validar_json(valor: Any) -> None:
    """Rejeita tipos fora de JSON sem incluir chaves ou valores na mensagem de erro."""
    tamanho = [0]
    _validar_json_nivel(valor, 0, tamanho)


def _validar_json_nivel(valor: Any, nivel: int, tamanho: list[int]) -> None:
    if nivel > _PROFUNDIDADE_MAXIMA_JSON:
        raise ValueError("cassete excede a profundidade JSON permitida")
    if valor is None:
        _somar_tamanho_json(tamanho, 4)
        return
    if isinstance(valor, bool):
        _somar_tamanho_json(tamanho, 5 if valor else 6)
        return
    if isinstance(valor, str):
        _somar_tamanho_json(tamanho, len(valor.encode("utf-8")) + 2)
        return
    if isinstance(valor, int):
        try:
            tamanho_valor = len(str(valor))
        except ValueError:
            raise ValueError("cassete excede o tamanho permitido") from None
        _somar_tamanho_json(tamanho, tamanho_valor)
        return
    if isinstance(valor, float):
        if math.isfinite(valor):
            _somar_tamanho_json(tamanho, 32)
            return
        raise TypeError("cassete aceita apenas valores JSON finitos")
    if isinstance(valor, list):
        _somar_tamanho_json(tamanho, 2 + max(0, len(valor) - 1))
        for item in valor:
            _validar_json_nivel(item, nivel + 1, tamanho)
        return
    if isinstance(valor, dict):
        _somar_tamanho_json(tamanho, 2 + max(0, len(valor) - 1))
        for chave, item in valor.items():
            if not isinstance(chave, str):
                raise TypeError("cassete aceita apenas chaves JSON textuais")
            _somar_tamanho_json(tamanho, len(chave.encode("utf-8")) + 3)
            _validar_json_nivel(item, nivel + 1, tamanho)
        return
    raise TypeError("cassete aceita apenas valores JSON")


def _somar_tamanho_json(tamanho: list[int], adicional: int) -> None:
    tamanho[0] += adicional
    if tamanho[0] > _TAMANHO_MAXIMO_CASSETE_COMPACTO:
        raise ValueError("cassete excede o tamanho permitido")


def _tamanho_json_compacto(valor: Any) -> int:
    """Conta bytes exatos do JSON compacto para limitar dados já sanitizados."""
    return len(
        json.dumps(valor, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    )


def _sanitizar_multipart(texto: str) -> str:
    """Redige o conteúdo de partes form-data cujo nome identifica dado sensível."""
    linhas = texto.splitlines(keepends=True)
    boundary: str | None = None
    if linhas:
        primeira = linhas[0].rstrip("\r\n")
        if primeira.startswith("--") and len(primeira) > 2 and not primeira.endswith("--"):
            boundary = primeira
    resultado: list[str] = []
    indice = 0
    while indice < len(linhas):
        linha = linhas[indice]
        disposicao = _MULTIPART_DISPOSITION.search(linha) if len(linha) <= 2048 else None
        nome = (disposicao.group("quoted") or disposicao.group("bare")) if disposicao else None
        cabecalho_malformado = disposicao is None and _DISPOSICAO_FORM_DATA.match(linha)
        if not cabecalho_malformado and (not nome or not _chave_restrita(nome)):
            resultado.append(linha)
            indice += 1
            continue

        resultado.append(linha)
        indice += 1
        while indice < len(linhas) and linhas[indice].strip():
            resultado.append(linhas[indice])
            indice += 1
        if indice < len(linhas):
            resultado.append(linhas[indice])
            indice += 1

        terminador = ""
        while indice < len(linhas):
            linha_sem_quebra = linhas[indice].rstrip("\r\n")
            if boundary is not None and linha_sem_quebra in {boundary, f"{boundary}--"}:
                break
            terminador = "\r\n" if linhas[indice].endswith("\r\n") else "\n"
            indice += 1
        resultado.append("<redigido>" + terminador)
    return "".join(resultado)


def _sanitizar_portador(encontro: re.Match[str]) -> str:
    """Redige credenciais prováveis sem transformar palavras em inglês em token."""
    token = encontro.group("token")
    prefixo = encontro.string[max(0, encontro.start() - 40) : encontro.start()]
    contexto_autorizacao = re.search(r"\bAuthorization\s+failed\s*:\s*$", prefixo, re.IGNORECASE)
    basic_com_credenciais = False
    if encontro.group("tipo").casefold() == "basic":
        try:
            basic_com_credenciais = b":" in base64.b64decode(token, validate=True)
        except (ValueError, binascii.Error):
            basic_com_credenciais = False
    parece_credencial = (
        len(token) >= 16
        or any(not char.isalpha() for char in token)
        or contexto_autorizacao is not None
        or basic_com_credenciais
    )
    if parece_credencial:
        return f"{encontro.group('tipo')}{encontro.group('espaco')}<redigido>"
    return encontro.group(0)


def _palavras_da_chave(chave: str) -> set[str]:
    """Divide nomes snake_case, kebab-case e camelCase em palavras exatas."""
    normalizada = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", chave)
    return {palavra.casefold() for palavra in re.findall(r"[A-Za-zÀ-ÿ0-9]+", normalizada)}


def _normalizar_chave(chave: str) -> str:
    """Normaliza camelCase e separadores para comparar nomes sensíveis completos."""
    com_separadores = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", chave)
    return re.sub(r"[-\s]+", "_", com_separadores).casefold()


def _chave_restrita(chave: str, *, incluir_pii_compacta: bool = True) -> bool:
    palavras = _palavras_da_chave(chave)
    normalizada = _normalizar_chave(chave)
    compacta = "".join(
        caractere
        for caractere in unicodedata.normalize("NFKD", normalizada)
        if caractere.isascii() and caractere.isalpha()
    )
    if normalizada in _CHAVES_DE_NEGOCIO_PRESERVADAS:
        return False
    return (
        bool(palavras & _SEGMENTOS_RESTRITOS)
        or compacta == "email"
        or any(fragmento in compacta for fragmento in _FRAGMENTOS_DE_CHAVE_SENSIVEIS)
        or (
            incluir_pii_compacta
            and any(fragmento in compacta for fragmento in _FRAGMENTOS_PII_DE_CHAVE)
        )
        or normalizada in _CHAVES_EXATAS_SENSIVEIS
        or normalizada in _CHAVES_RESTRITAS_EXATAS
    )


def _chave_url_restrita(chave: str) -> bool:
    normalizada = _normalizar_chave(chave)
    palavras = _palavras_da_chave(chave)
    return (
        _chave_restrita(chave)
        or normalizada in _CHAVES_URL_SENSIVEIS_EXATAS
        or bool(palavras & _SEGMENTOS_URL_RESTRITOS)
    )


def _segmento_dinamico_url(segmento: str) -> bool:
    """Classifica como dinâmico todo segmento fora da allowlist pública de rotas."""
    normalizado = unquote(segmento).casefold()
    return (
        bool(normalizado)
        and normalizado not in _SEGMENTOS_URL_PUBLICOS
        and not re.fullmatch(r"v[0-9]+", normalizado)
    )


def _sanitizar_url_embutida(encontro: re.Match[str]) -> str:
    """Redige URL dentro de texto sem consumir a pontuação que a segue."""
    url_com_pontuacao = encontro.group(0)
    if len(url_com_pontuacao) > _TAMANHO_MAXIMO_TEXTO:
        return "<redigido>"
    url = url_com_pontuacao.rstrip(_PONTUACAO_FINAL_URL)
    pontuacao = url_com_pontuacao[len(url) :]
    profundidade = _PROFUNDIDADE_URL_EMBUTIDA.get()
    if profundidade >= 8:
        return "<redigido>" + pontuacao
    token = _PROFUNDIDADE_URL_EMBUTIDA.set(profundidade + 1)
    try:
        return sanitizar_url(url) + pontuacao
    finally:
        _PROFUNDIDADE_URL_EMBUTIDA.reset(token)


def sanitizar_url(url: str) -> str:
    """Preserva dados públicos; redige PII e segredos em query e segmentos de caminho."""
    if len(url) >= _TAMANHO_MAXIMO_TEXTO or _PROFUNDIDADE_URL_EMBUTIDA.get() > 8:
        return "<redigido>"
    try:
        partes = urlsplit(url)
        hostname = partes.hostname or ""
        porta = partes.port
    except ValueError:
        raise ValueError("URL inválida para cassete") from None
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    if porta is not None:
        hostname = f"{hostname}:{porta}"
    query = [
        (
            _sanitizar_nome_chave(chave),
            "<redigido>" if _chave_url_restrita(chave) else sanitizar(valor),
        )
        for chave, valor in parse_qsl(partes.query, keep_blank_values=True)
    ]
    if partes.path.count("/") > _MAXIMO_SEGMENTOS_URL:
        return "<redigido>"
    segmentos = partes.path.split("/")
    caminho_seguro: list[str] = []
    redigir_proximo = False
    for segmento in segmentos:
        decodificado = unquote(segmento)
        parametro = _PARAMETRO_SENSIVEL_EM_CAMINHO.fullmatch(decodificado)
        tem_pii = (
            _EMAIL.search(decodificado)
            or _TELEFONE.search(decodificado)
            or _tem_telefone_br(decodificado)
            or contem_cartao(decodificado)
        )
        e_opaco = bool(_SEGMENTO_OPACO.fullmatch(decodificado))
        chave_sensivel = _chave_url_restrita(decodificado)
        if redigir_proximo or tem_pii or e_opaco or _TOKENS_SECRET.search(decodificado):
            caminho_seguro.append(_MARCADOR_URL)
            redigir_proximo = False
        elif parametro is not None and _chave_url_restrita(parametro.group("chave")):
            chave = quote(parametro.group("chave"), safe="")
            separador = quote(parametro.group("separador"), safe="")
            caminho_seguro.append(f"{chave}{separador}{_MARCADOR_URL}")
        elif not _segmento_dinamico_url(decodificado):
            caminho_seguro.append(segmento)
            redigir_proximo = chave_sensivel
        else:
            caminho_seguro.append(_MARCADOR_URL)
    caminho = "/".join(caminho_seguro)
    return urlunsplit((partes.scheme, hostname, caminho, urlencode(query), ""))


def _cpf_valido(candidato: str) -> bool:
    digitos = re.sub(r"\D", "", candidato)
    if len(digitos) != 11 or len(set(digitos)) == 1:
        return False
    soma_1 = sum(
        int(digito) * peso for digito, peso in zip(digitos[:9], range(10, 1, -1), strict=True)
    )
    digito_1 = (soma_1 * 10 % 11) % 10
    soma_2 = sum(
        int(digito) * peso for digito, peso in zip(digitos[:10], range(11, 1, -1), strict=True)
    )
    digito_2 = (soma_2 * 10 % 11) % 10
    return digitos[-2:] == f"{digito_1}{digito_2}"


def _cnpj_valido(candidato: str) -> bool:
    digitos = re.sub(r"\D", "", candidato)
    if len(digitos) != 14 or len(set(digitos)) == 1:
        return False
    pesos_1 = (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
    soma_1 = sum(int(digito) * peso for digito, peso in zip(digitos[:12], pesos_1, strict=True))
    digito_1 = 0 if soma_1 % 11 < 2 else 11 - soma_1 % 11
    pesos_2 = (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
    soma_2 = sum(
        int(digito) * peso
        for digito, peso in zip(digitos[:12] + str(digito_1), pesos_2, strict=True)
    )
    digito_2 = 0 if soma_2 % 11 < 2 else 11 - soma_2 % 11
    return digitos[-2:] == f"{digito_1}{digito_2}"


def _telefone_br_compacto_valido(candidato: str) -> bool:
    digitos = re.sub(r"\D", "", candidato)
    if len(digitos) in {12, 13} and digitos.startswith("55"):
        digitos = digitos[2:]
    if len(digitos) not in {10, 11} or digitos[:2] not in _DDDS_BR:
        return False
    numero = digitos[2:]
    return (len(numero) == 8 and numero[0] in "2345") or (len(numero) == 9 and numero[0] == "9")


def _redigir_telefone_br(encontro: re.Match[str]) -> str:
    """Redige telefone nacional compacto somente com DDD alocado e prefixo plausível."""
    prefixo = encontro.string[max(0, encontro.start() - 24) : encontro.start()]
    if re.search(r"(?i)(?:epoch|timestamp)\s*[=:]\s*$", prefixo):
        return encontro.group(0)
    return "<redigido>" if _telefone_br_compacto_valido(encontro.group(0)) else encontro.group(0)


def _tem_telefone_br(texto: str) -> bool:
    return any(
        _telefone_br_compacto_valido(encontro.group(0))
        for encontro in _TELEFONE_BR_COMPACTO.finditer(texto)
    )


def _redigir_documentos(texto: str) -> str:
    """Redige CPF/CNPJ formatados ou compactos; texto de cassete não valida documento."""
    texto = _CPF_FORMATO.sub(
        lambda encontro: (
            "<redigido>"
            if "." in encontro.group(0) or _cpf_valido(encontro.group(0))
            else encontro.group(0)
        ),
        texto,
    )
    return _CNPJ_FORMATO.sub(
        lambda encontro: (
            "<redigido>"
            if "/" in encontro.group(0) or _cnpj_valido(encontro.group(0))
            else encontro.group(0)
        ),
        texto,
    )


class _AlocadorSentinelas:
    """Aloca marcadores em uma família com namespace verificado uma vez por texto."""

    _ALFABETO = "bcdfghijklmnopqr"

    def __init__(self, texto: str, *protegidos: dict[str, str]) -> None:
        while True:
            entropia = secrets.token_hex(16)
            namespace = "".join(self._ALFABETO[int(digito, 16)] for digito in entropia)
            if namespace in texto:
                continue
            if any(
                namespace in existente or existente in namespace
                for colecao in protegidos
                for existente in colecao
            ):
                continue
            if any(
                namespace in valor
                for colecao in protegidos
                for valor in colecao.values()
            ):
                continue
            self._namespace = namespace
            self._proximo = 0
            return

    def novo(self, prefixo: str) -> str:
        """Retorna marcador único; o namespace não aparece no texto nem nos mapas."""
        numero = self._proximo
        self._proximo += 1
        digitos: list[str] = []
        while True:
            numero, resto = divmod(numero, len(self._ALFABETO))
            digitos.append(self._ALFABETO[resto])
            if numero == 0:
                break
        sufixo = "".join(reversed(digitos))
        return f"{prefixo}{self._namespace}{sufixo}ZZ"


class _NoTrieSentinela:
    def __init__(self) -> None:
        self.filhos: dict[str, _NoTrieSentinela] = {}
        self.valor: str | None = None


def _restaurar_marcadores(texto: str, protegidos: dict[str, str]) -> str:
    """Restaura marcadores em uma passada, sem uma busca completa por chave."""
    if not protegidos:
        return texto
    raiz = _NoTrieSentinela()
    for marcador, valor in protegidos.items():
        no = raiz
        for caractere in marcador:
            proximo = no.filhos.get(caractere)
            if proximo is None:
                proximo = _NoTrieSentinela()
                no.filhos[caractere] = proximo
            no = proximo
        no.valor = valor

    partes: list[str] = []
    cursor = 0
    while cursor < len(texto):
        no = raiz
        indice = cursor
        valor_encontrado: str | None = None
        fim_encontrado = cursor
        while indice < len(texto):
            proximo = no.filhos.get(texto[indice])
            if proximo is None:
                break
            no = proximo
            indice += 1
            if no.valor is not None:
                valor_encontrado = no.valor
                fim_encontrado = indice
        if valor_encontrado is None:
            partes.append(texto[cursor])
            cursor += 1
        else:
            partes.append(valor_encontrado)
            cursor = fim_encontrado
    return "".join(partes)


def _digest_credencial_em_string_json_aberta(texto: str) -> bool:
    """Falha fechado para Digest credencial em JSON malformado, numa varredura linear."""
    if texto.lstrip()[:1] not in {'"', "{", "["}:
        return False
    if _CABECALHO_AUTORIZACAO.search(texto) is None:
        return False
    if re.search(r"(?i)\bdigest\b", texto) is None:
        return False

    for atributo in _ATRIBUTO_DIGEST_NOME.finditer(texto):
        cursor = atributo.end()
        while cursor < len(texto) and texto[cursor].isspace():
            cursor += 1
        if cursor >= len(texto) or texto[cursor] != "=":
            continue
        cursor += 1
        while cursor < len(texto) and texto[cursor].isspace():
            cursor += 1
        if cursor >= len(texto):
            continue

        valor = texto[cursor]
        if valor in {"'", '"'}:
            # Aspas vazias são só uma menção ao campo; qualquer conteúdo é credencial.
            if cursor + 1 < len(texto) and texto[cursor + 1] != valor:
                return True
            continue
        if valor not in {",", ";"}:
            if not texto.startswith("is the field name", cursor):
                return True
            fim_frase = cursor + len("is the field name")
            if fim_frase == len(texto) or not (
                texto[fim_frase].isalnum() or texto[fim_frase] == "_"
            ):
                continue
            return True
    return False


def _proteger_ipv6(
    texto: str,
    protegidos: dict[str, str],
    alocador: _AlocadorSentinelas | None = None,
) -> str:
    """Troca IPv6 por marcadores durante as demais regras para preservar o contexto adjacente."""
    if ":" not in texto:
        return texto
    if alocador is None:
        alocador = _AlocadorSentinelas(texto, protegidos)

    def trocar(encontro: re.Match[str]) -> str:
        bruto = encontro.group(0)
        inicio = 1 if bruto.startswith("[") else 0
        candidato = bruto[inicio:].rstrip(".").removesuffix("]")
        try:
            ipaddress.IPv6Address(candidato)
        except ValueError:
            return bruto
        antes = texto[encontro.start() - 1] if encontro.start() else " "
        depois = texto[encontro.end()] if encontro.end() < len(texto) else " "
        if antes.isalnum() or antes == "_" or depois.isalnum() or depois == "_":
            return bruto
        marcador = alocador.novo("ZZIPVSEGURO")
        enquadrado = (
            encontro.start() > 0
            and texto[encontro.start() - 1] == "["
            and encontro.end() < len(texto)
            and texto[encontro.end()] == "]"
        )
        protegidos[marcador] = "<redigido>"
        if enquadrado:
            return marcador
        return bruto[:inicio] + marcador + bruto[inicio + len(candidato) :]

    return _TRECHO_IPv6.sub(trocar, texto)


def _canonico(valor: Any) -> str:
    return json.dumps(valor, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True, slots=True)
class RespostaGravada:
    """Uma resposta gravada em sandbox, com request suficiente para casar no replay."""

    metodo: str
    url: str
    corpo_requisicao: Any
    status: int
    cabecalhos: dict[str, str]
    corpo_resposta: Any
    contexto: str = "default"


class CasseteHTTP:
    """Cassete JSON para registrar sandbox e reproduzir respostas sem rede."""

    VERSAO = 2

    def __init__(self, respostas: list[RespostaGravada] | None = None) -> None:
        self._chave_hmac_sessao = secrets.token_bytes(32)
        self._respostas: list[RespostaGravada] = []
        self._tamanho_json = _tamanho_json_compacto({"versao": self.VERSAO, "respostas": []})
        for resposta in respostas or []:
            _validar_json(asdict(resposta))
            segura = _sanitizar_resposta(resposta)
            tamanho_item = _tamanho_json_compacto(asdict(segura))
            proximo = self._tamanho_json + tamanho_item + bool(self._respostas)
            if proximo > _TAMANHO_MAXIMO_CASSETE_COMPACTO:
                raise ValueError("cassete excede o tamanho permitido")
            self._respostas.append(segura)
            self._tamanho_json = proximo
        # Impressões só para requisições registradas nesta instância; nunca vão ao arquivo.
        self._impressao_requisicoes: list[str | None] = [None] * len(self._respostas)
        self._consumidas: set[int] = set()

    def _imprimir_requisicao(
        self, *, contexto: str, metodo: str, url: str, corpo_requisicao: Any
    ) -> str:
        payload = json.dumps(
            [contexto, metodo.upper(), url, corpo_requisicao],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hmac.new(self._chave_hmac_sessao, payload, hashlib.sha256).hexdigest()

    @classmethod
    def abrir(cls, caminho: Path) -> CasseteHTTP:
        """Abre apenas fixtures limpas; conteúdo legado que exige redação falha fechado."""
        if caminho.stat().st_size > _TAMANHO_MAXIMO_CASSETE_ARQUIVO:
            raise ValueError("cassete excede o tamanho permitido")
        documento = json.loads(caminho.read_text(encoding="utf-8"))
        if documento.get("versao") not in {1, cls.VERSAO}:
            raise ValueError("versão de cassete não suportada")
        respostas: list[RespostaGravada] = []
        for item in documento["respostas"]:
            original = RespostaGravada(**item)
            sanitizada = _sanitizar_resposta(original)
            if sanitizada != original:
                raise ValueError("cassete contém dados que exigem sanitização")
            respostas.append(sanitizada)
        return cls(respostas)

    def registrar(
        self,
        *,
        contexto: str,
        metodo: str,
        url: str,
        corpo_requisicao: Any,
        status: int,
        cabecalhos: dict[str, str],
        corpo_resposta: Any,
    ) -> None:
        """Acrescenta uma resposta capturada do sandbox após sanitizar todo o conteúdo."""
        _validar_contexto(contexto)
        original = RespostaGravada(
            metodo=metodo,
            url=url,
            corpo_requisicao=corpo_requisicao,
            status=status,
            cabecalhos=cabecalhos,
            corpo_resposta=corpo_resposta,
            contexto=contexto,
        )
        _validar_json(asdict(original))
        impressao_requisicao = self._imprimir_requisicao(
            contexto=contexto,
            metodo=metodo,
            url=url,
            corpo_requisicao=corpo_requisicao,
        )
        segura = _sanitizar_resposta(original)
        tamanho_item = _tamanho_json_compacto(asdict(segura))
        proximo = self._tamanho_json + tamanho_item + bool(self._respostas)
        if proximo > _TAMANHO_MAXIMO_CASSETE_COMPACTO:
            raise ValueError("cassete excede o tamanho permitido")
        self._respostas.append(segura)
        self._tamanho_json = proximo
        self._impressao_requisicoes.append(impressao_requisicao)

    def salvar(self, caminho: Path) -> None:
        """Sanitiza novamente e grava o cassete em JSON UTF-8."""
        caminho.parent.mkdir(parents=True, exist_ok=True)
        respostas_seguras = [_sanitizar_resposta(item) for item in self._respostas]
        documento = {
            "versao": self.VERSAO,
            "respostas": [asdict(item) for item in respostas_seguras],
        }
        texto = json.dumps(documento, ensure_ascii=False, indent=2) + "\n"
        if len(texto.encode("utf-8")) > _TAMANHO_MAXIMO_CASSETE_ARQUIVO:
            raise ValueError("cassete excede o tamanho permitido")
        caminho.write_text(texto, encoding="utf-8")

    def reproduzir(
        self, *, contexto: str, metodo: str, url: str, corpo_requisicao: Any = None
    ) -> RespostaGravada:
        """Retorna a próxima resposta correspondente ou falha sem tentar acessar a rede."""
        _validar_contexto(contexto)
        alvo = (
            contexto,
            metodo.upper(),
            sanitizar_url(url),
            _canonico(sanitizar(corpo_requisicao)),
        )
        impressao_alvo = self._imprimir_requisicao(
            contexto=contexto,
            metodo=metodo,
            url=url,
            corpo_requisicao=corpo_requisicao,
        )
        for indice, resposta in enumerate(self._respostas):
            assinatura = (
                resposta.contexto,
                resposta.metodo,
                resposta.url,
                _canonico(resposta.corpo_requisicao),
            )
            impressao_gravada = self._impressao_requisicoes[indice]
            corresponde = (
                hmac.compare_digest(impressao_gravada, impressao_alvo)
                if impressao_gravada is not None
                else assinatura == alvo
            )
            if indice not in self._consumidas and corresponde:
                self._consumidas.add(indice)
                return resposta
        raise LookupError(f"nenhuma resposta gravada disponível para {metodo.upper()}")

    def verificar_consumidas(self) -> None:
        """Falha se o teste deixou respostas gravadas sem uso."""
        restantes = len(self._respostas) - len(self._consumidas)
        if restantes:
            raise AssertionError(f"{restantes} resposta(s) gravada(s) não foram consumidas")


def _validar_contexto(contexto: str) -> None:
    """Exige rótulo público estável, sem PII nem termos que indiquem credenciais."""
    if not isinstance(contexto, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}", contexto
    ):
        raise ValueError("contexto deve ser um rótulo público simples de até 64 caracteres")
    if (
        _chave_restrita(contexto, incluir_pii_compacta=False)
        or _EMAIL.search(contexto)
        or _TELEFONE.search(contexto)
        or _tem_telefone_br(contexto)
        or _SEGMENTO_OPACO.fullmatch(contexto)
    ):
        raise ValueError("contexto não pode conter PII nem termos de credencial")


def _sanitizar_resposta(resposta: RespostaGravada) -> RespostaGravada:
    """Sanitiza também respostas construídas diretamente ou lidas de cassete legado."""
    _validar_contexto(resposta.contexto)
    cabecalhos: dict[str, str] = {}
    for nome, valor in resposta.cabecalhos.items():
        nome_seguro = _sanitizar_nome_chave(nome)
        if nome_seguro in cabecalhos:
            raise ValueError("nomes de cabeçalho colidem após sanitização")
        cabecalhos[nome_seguro] = (
            "<redigido>"
            if _chave_restrita(nome)
            else _sanitizar_texto(str(valor), texto_livre=True)
        )
    return replace(
        resposta,
        metodo=resposta.metodo.upper(),
        url=sanitizar_url(resposta.url),
        corpo_requisicao=sanitizar(resposta.corpo_requisicao),
        cabecalhos=cabecalhos,
        corpo_resposta=sanitizar(resposta.corpo_resposta),
    )


