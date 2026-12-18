"""Segredo, token, URL e IP em texto livre (ADR-106), antes das regras de dado pessoal.

Regra pura, sem banco, rede, relógio nem chave. Quatro passadas, cada uma linear no tamanho do
texto (repetição sempre limitada ou possessiva, sem retrocesso), sobre o texto já normalizado:

1. URL: tira a credencial da autoridade (`usuario:senha@`), a query e o fragmento; endereço e
   caminho ficam. Só reconhece `esquema://...` e `www....`; `mailto:` não é URL.
2. Segredo: chave privada PEM, token de fornecedor conhecido (a lista do scanner do repositório),
   JWT, `Bearer <token>` e valor de par `chave=valor` ou `chave: valor` cuja chave é senha, segredo,
   token, chave de API ou credencial; no par, só o valor vira `[segredo]` e a chave fica.
3. IP v6: trecho de dígitos hexadecimais, `:` e `.` com ao menos dois `:`, aceito por `ipaddress`.
4. IP v4: quatro octetos de 0 a 255 (zero à esquerda aceito).

Limites de propósito, para não mascarar mais que o necessário:
- IP v4 e v6 só valem entre fronteiras de palavra: `v1.2.3.4`, `2001:db8::1zzz` e `std::fmt`
  ficam. Versão de software com quatro números (`versão 1.2.3.4`) vira `[ip]` (falso positivo
  conhecido); com três, não.
- Token opaco sem prefixo conhecido, fora de par `chave=valor`, não é achado: a regra não adivinha
  por entropia. Senha dita em frase ("minha senha é X") também não.
- A chave do par só vale com `:` ou `=` logo depois e, depois da palavra, só sufixo iniciado por
  `_` ou `-` (`token_type`, `access_token`): `tokens:` e `tokenizer=` ficam.
- Valor entre aspas vai até a aspa igual (ou o fim da linha); sem aspas, até espaço, `&`, `;`, `,`,
  aspa ou `<`/`>`.

Cada passada devolve só quantos achados houve, nunca o valor.
"""

from __future__ import annotations

import ipaddress
import re
from typing import NamedTuple

MARCA_SEGREDO = "[segredo]"
MARCA_IP = "[ip]"
MARCA_URL = "[url]"  # nome do tipo na contagem; a URL não ganha marca no texto

_PONTUACAO_FINAL = ".,;:!?)]}\\"


class Estruturado(NamedTuple):
    texto: str
    segredos: int
    ips: int
    urls: int


# --- URL -----------------------------------------------------------------------------------------

# `://` depois de letra ou dígito (o esquema fica fora do achado) ou `www.` fora de palavra, e o
# resto até espaço, aspa, crase ou `<`/`>`.
_URL = re.compile(r"(?:(?<=[A-Za-z0-9])://|(?<![A-Za-z0-9.\-@])(?ai:www\.))[^\s<>\"'`]++")


_PARES = {")": "(", "]": "["}


def _fim_do_nucleo(resto: str) -> int:
    """Posição onde acaba a URL, sem a pontuação da frase que vem depois dela.

    `)` e `]` finais só saem se não fecham um `(` ou `[` da própria URL (`[2001:db8::1]`, ou o
    `]` de uma marca como `[telefone]` que uma rodada anterior deixou na query).
    """
    abertos = {"(": resto.count("("), "[": resto.count("[")}
    fechados = {")": resto.count(")"), "]": resto.count("]")}
    fim = len(resto)
    while fim and resto[fim - 1] in _PONTUACAO_FINAL:
        caractere = resto[fim - 1]
        if caractere in _PARES:
            if abertos[_PARES[caractere]] >= fechados[caractere]:
                break
            fechados[caractere] -= 1
        fim -= 1
    return fim


def _limpar_urls(texto: str) -> tuple[str, int]:
    if "://" not in texto and "www." not in texto.lower():
        return texto, 0
    alteradas = 0

    def limpar(achado: re.Match[str]) -> str:
        nonlocal alteradas
        bruto = achado.group(0)
        prefixo = "://" if bruto.startswith("://") else bruto[:4]
        resto = bruto[len(prefixo) :]
        nucleo = resto[: _fim_do_nucleo(resto)]
        final = resto[len(nucleo) :]
        novo = nucleo
        if prefixo == "://":
            fim_autoridade = len(novo)
            for separador in "/?#":
                posicao = novo.find(separador)
                if posicao != -1:
                    fim_autoridade = min(fim_autoridade, posicao)
            arroba = novo.rfind("@", 0, fim_autoridade)
            if arroba != -1:
                novo = novo[arroba + 1 :]
        for separador in "?#":
            posicao = novo.find(separador)
            if posicao != -1:
                novo = novo[:posicao]
        if novo == nucleo:
            return bruto
        alteradas += 1
        return prefixo + novo + final

    return _URL.sub(limpar, texto), alteradas


# --- Segredo e token -----------------------------------------------------------------------------

_PALAVRAS = (
    r"senha|password|passwd|pwd|secret|segredo|token|api[_\-]?key|access[_\-]?key|private[_\-]?key"
    r"|authorization|credencial|credential"
)
_CHAVE_PRIVADA = (
    r"(?P<chave_privada>-----BEGIN (?:[A-Z]{2,12} ){0,2}PRIVATE KEY-----"
    r"[\sA-Za-z0-9+/=]*+(?:-----END (?:[A-Z]{2,12} ){0,2}PRIVATE KEY-----)?)"
)
_FORNECEDOR = (
    r"(?P<fornecedor>"
    r"(?<![A-Za-z0-9])sk-ant-[A-Za-z0-9_\-]{10,}+"
    r"|(?<![A-Za-z0-9])sk-[A-Za-z0-9_\-]{20,}+"
    r"|gh[pousr]_[A-Za-z0-9]{20,}+"
    r"|A[KS]IA[0-9A-Z]{16}"
    r"|xox[abpr]-[A-Za-z0-9\-]{10,}+"
    r"|(?<![A-Za-z0-9])EAA[A-Za-z0-9]{20,}+"
    r"|APP_USR-[A-Za-z0-9\-]{10,}+"
    r"|(?<![A-Za-z0-9_\-])AIza[A-Za-z0-9_\-]{35}"
    r"|(?<![A-Za-z0-9_])[spr]k_(?:live|test)_[A-Za-z0-9]{10,}+"
    r"|eyJ[A-Za-z0-9_\-]{5,}+\.[A-Za-z0-9_\-]{5,}+\.[A-Za-z0-9_\-]{5,}+"
    r")"
)
_PORTADOR = r"(?<![A-Za-z0-9])(?ai:bearer)[ \t]++(?P<portador>[A-Za-z0-9\-._~+/]{16,}+=*+)"
_CHAVE_E_VALOR = (
    rf"(?ai:{_PALAVRAS})(?:[_\-][\w\-]{{0,16}}+)?\\?[\"']?[ \t]{{0,3}}+[:=][ \t]{{0,3}}+"
    r"(?:(?ai:bearer|basic|digest)[ \t]++)?"
    r"(?!(?:(?ai:bearer|basic|digest)[ \t]++)?\\?[\"']?\[segredo\](?![\w\-]))"
    r"(?:\\?(?P<aspa>[\"'])(?P<valor_aspas>(?:(?!\\?(?P=aspa))[^\r\n])*+)"
    r"|(?P<valor>[^\s&;,\"'<>]++))"
)
_SEGREDO = re.compile("|".join([_CHAVE_PRIVADA, _FORNECEDOR, _PORTADOR, _CHAVE_E_VALOR]))
_GRUPOS_DO_VALOR = ("chave_privada", "fornecedor", "portador", "valor_aspas", "valor")


def _mascarar_segredos(texto: str) -> tuple[str, int]:
    achados = 0

    def trocar(achado: re.Match[str]) -> str:
        nonlocal achados
        for grupo in _GRUPOS_DO_VALOR:
            inicio = achado.start(grupo)
            if inicio != -1:
                fim = achado.end(grupo)
                break
        else:  # pragma: no cover - toda alternativa tem um dos grupos
            return achado.group(0)
        if inicio == fim:
            return achado.group(0)
        achados += 1
        base = achado.start()
        bruto = achado.group(0)
        return bruto[: inicio - base] + MARCA_SEGREDO + bruto[fim - base :]

    return _SEGREDO.sub(trocar, texto), achados


# --- IP ------------------------------------------------------------------------------------------

_TRECHO_IPV6 = re.compile(r"[0-9A-Fa-f:.]{3,}+")
_HEXADECIMAL = frozenset("0123456789abcdefABCDEF")
_TAMANHO_MAXIMO_IPV6 = 45
_OCTETO = r"(?:25[0-5]|2[0-4]\d|[01]?\d?\d)"
_IPV4 = re.compile(rf"(?<!\w)(?<!\d\.)(?:{_OCTETO}\.){{3}}{_OCTETO}(?!\w)(?!\.\d)")


def _palavra(caractere: str) -> bool:
    return caractere.isalnum() or caractere == "_"


def _mascarar_ipv6(texto: str) -> tuple[str, int]:
    if texto.count(":") < 2:
        return texto, 0
    achados = 0

    def trocar(achado: re.Match[str]) -> str:
        nonlocal achados
        trecho = achado.group(0)
        if trecho.count(":") < 2:
            return trecho
        inicio, fim = 0, len(trecho)
        while fim > inicio and trecho[fim - 1] == ".":
            fim -= 1
        if trecho.startswith(":") and not trecho.startswith("::"):
            inicio += 1
        if fim > inicio and trecho[fim - 1] == ":" and not trecho[inicio:fim].endswith("::"):
            fim -= 1
        nucleo = trecho[inicio:fim]
        if not 3 <= len(nucleo) <= _TAMANHO_MAXIMO_IPV6 or _HEXADECIMAL.isdisjoint(nucleo):
            return trecho
        antes = trecho[inicio - 1] if inicio else _vizinho(achado.string, achado.start() - 1)
        depois = trecho[fim] if fim < len(trecho) else _vizinho(achado.string, achado.end())
        if _palavra(antes) or _palavra(depois):
            return trecho
        try:
            ipaddress.IPv6Address(nucleo)
        except ValueError:
            return trecho
        achados += 1
        return trecho[:inicio] + MARCA_IP + trecho[fim:]

    return _TRECHO_IPV6.sub(trocar, texto), achados


def _vizinho(texto: str, posicao: int) -> str:
    return texto[posicao] if 0 <= posicao < len(texto) else " "


def _mascarar_ipv4(texto: str) -> tuple[str, int]:
    if "." not in texto:
        return texto, 0
    return _IPV4.subn(MARCA_IP, texto)


def mascarar_estruturado(texto: str) -> Estruturado:
    """Tira credencial, query e fragmento de URL e troca segredo e IP por marcas."""
    texto, urls = _limpar_urls(texto)
    texto, segredos = _mascarar_segredos(texto)
    texto, ipv6 = _mascarar_ipv6(texto)
    texto, ipv4 = _mascarar_ipv4(texto)
    return Estruturado(texto, segredos, ipv6 + ipv4, urls)
