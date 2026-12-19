"""Segredo, token, URL e IP em texto livre (ADR-106), antes das regras de dado pessoal.

Regra pura, sem banco, rede, relógio nem chave. Quatro passadas, cada uma linear no tamanho do
texto (repetição sempre limitada ou possessiva, sem retrocesso), sobre o texto já normalizado:

1. URL: tira a credencial da autoridade (`usuario:senha@`), a query e o fragmento; endereço e
   caminho ficam. Só reconhece `esquema://...` e `www....`; `mailto:` não é URL.
2. Segredo: chave privada PEM, token de fornecedor conhecido (a lista do scanner do repositório),
   JWT, `Bearer <token>` e valor de par `chave=valor` ou `chave: valor` cuja chave é senha, segredo,
   token, chave de API ou credencial; no par, só o valor vira `[segredo]` e a chave fica.
3. IP v6: trecho de dígitos hexadecimais, `:` e `.` com ao menos dois `:`, aceito por `ipaddress`.
   Esta passada (`mascarar_ipv6`) roda depois das regras numéricas, não aqui: `...0000::` é IPv6
   válido e cortaria um telefone antes de elas o esconderem.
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
            # A senha pode ter `#` ou `?` crus (`app:Abc#123@host`): o `@` da credencial vem antes
            # da primeira `/`, e é só ela que fecha a autoridade.
            barra = novo.find("/")
            fim_autoridade = len(novo) if barra == -1 else barra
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
    r"|credencial|credential"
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
    r"|(?<![A-Za-z0-9_\-])eyJ[A-Za-z0-9_\-]{5,}+\.[A-Za-z0-9_\-]{5,}+\.[A-Za-z0-9_\-]{5,}+"
    r")"
)
_PORTADOR = r"(?<![A-Za-z0-9])(?ai:bearer)[ \t]++(?P<portador>[A-Za-z0-9\-._~+/]{16,}+=*+)"
_ESQUEMAS = r"(?ai:bearer|basic|digest)"
# Valor já mascarado, com ou sem esquema e aspas (escapadas ou não): a segunda passada não o refaz.
_JA_MASCARADO = rf"(?!(?:{_ESQUEMAS}[ \t\r\n]++)?\\*+[\"']?\[segredo\](?![\w\-]))"


# Valor entre aspas: abre com `\*"` (as barras são as de um JSON dentro de string, uma ou mais
# vezes escapado) e fecha na mesma aspa precedida das mesmas barras e de nenhuma a mais; aspa com
# barra a mais é parte do valor (`senha="ab\"cd"`). Os nomes dos grupos levam `sufixo` para a
# regra poder aparecer duas vezes na mesma expressão.
def _valor_entre_aspas(sufixo: str) -> str:
    barras, aspa, valor = f"barras{sufixo}", f"aspa{sufixo}", f"valor_aspas{sufixo}"
    return (
        rf"(?P<{barras}>\\*+)(?P<{aspa}>[\"'])"
        rf"(?P<{valor}>(?:(?!(?<!\\)(?P={barras})(?P={aspa}))[^\r\n])*+)"
    )


_SEPARADOR_DE_PAR = r"\\*+[\"']?[ \t]{0,3}+[:=][ \t]{0,3}+"
_VALOR_SEM_ASPAS = r"[^\s&;,\"'<>]++"
_CHAVE_E_VALOR = (
    rf"(?ai:{_PALAVRAS})(?:[_\-][\w\-]{{0,16}}+)?{_SEPARADOR_DE_PAR}"
    rf"(?:{_ESQUEMAS}[ \t]++)?{_JA_MASCARADO}"
    rf"(?:{_valor_entre_aspas('')}|(?P<valor>{_VALOR_SEM_ASPAS}))"
)
# `Digest` leva uma lista de parâmetros (`username`, `nonce`, `uri`, `response`, `opaque`...), não
# um token: o valor é a lista toda, parâmetro a parâmetro, até o primeiro trecho que não é
# `nome=valor`. Tolerante de propósito, porque o que sobra em claro é credencial:
# - nome com letra, dígito, `_`, `.`, `-` e `*` (`username*=UTF-8''...`, RFC 7616), até 64;
# - espaço e tab em qualquer número ao redor do `=` e da vírgula, vírgula repetida ou inicial
#   (lista vazia do RFC 7230) e quebra de linha antes e depois da vírgula (cabeçalho dobrado);
# - valor entre aspas (com barras de JSON escapado) ou sem aspas, inclusive vazio; sem aspas aceita
#   `'` (`UTF-8''_nome`, `abc'`) e `\`. O `'` só entra se vier seguido de caractere de token ou de
#   vírgulas (uma ou mais, como no separador) e um novo `nome=`; fora disso é a aspa de fora
#   (repr, curl, log) e fica, assim como a barra que fecha o valor;
# A vírgula só entra quando um novo parâmetro a segue; os quantificadores possessivos impedem que
# o laço volte atrás. Aspa sem fecho leva o resto da linha: mascara a mais, nunca a menos.
_NOME_DIGEST = r"[A-Za-z0-9_.*\-]{1,64}+"
_VALOR_DIGEST_SEM_ASPAS = (
    r"(?:[^\s,\"'\\]|'++(?=[^\s,;)\]}>\"'\\]|(?:[ \t\r\n]*+,)++[ \t\r\n]*+"
    rf"{_NOME_DIGEST}[ \t]*+=)|\\++(?![\\\"']))*+"
)
_SEPARADOR_DIGEST = rf"(?:[ \t\r\n]*+,[ \t\r\n]*+)++(?={_NOME_DIGEST}[ \t]*+=)"
_PARAMETRO_DIGEST = (
    rf"{_NOME_DIGEST}[ \t]*+=[ \t]*+"
    rf"(?:{_valor_entre_aspas('_d')}(?:(?P=barras_d)(?P=aspa_d))?+|{_VALOR_DIGEST_SEM_ASPAS})"
)
_LISTA_DIGEST = rf"(?:{_SEPARADOR_DIGEST})?+(?:{_PARAMETRO_DIGEST}(?:{_SEPARADOR_DIGEST})?+)++"
# `Authorization` leva esquema qualquer (`Token`, `Bot`, `ApiKey`): fora `Bearer`, `Basic` e
# `Digest`, o esquema e a credencial saem juntos, até o fim do valor do cabeçalho (duas palavras).
_AUTORIZACAO = (
    rf"(?ai:authorization)(?:[_\-][\w\-]{{0,16}}+)?{_SEPARADOR_DE_PAR}{_JA_MASCARADO}"
    rf"(?:{_valor_entre_aspas('_a')}"
    rf"|(?ai:digest)(?:[ \t]++|\r?\n[ \t]*+)(?P<valor_digest>{_LISTA_DIGEST})"
    rf"|{_ESQUEMAS}[ \t]++(?P<valor_esquema>{_VALOR_SEM_ASPAS})"
    rf"|(?P<valor_generico>{_VALOR_SEM_ASPAS}(?:[ \t]++{_VALOR_SEM_ASPAS})?))"
)
_SEGREDO = re.compile(
    "|".join([_CHAVE_PRIVADA, _FORNECEDOR, _PORTADOR, _AUTORIZACAO, _CHAVE_E_VALOR])
)
_GRUPOS_DO_VALOR = (
    "chave_privada", "fornecedor", "portador", "valor_aspas_a", "valor_digest", "valor_esquema",
    "valor_generico", "valor_aspas", "valor",
)  # fmt: skip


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
_DO_TRECHO_IPV6 = frozenset("0123456789abcdefABCDEF:.")
_HEXADECIMAL = frozenset("0123456789abcdefABCDEF")
_TAMANHO_MAXIMO_IPV6 = 45
_OCTETO = r"(?:25[0-5]|2[0-4]\d|[01]?\d?\d)"
_IPV4 = re.compile(rf"(?<!\w)(?<!\d\.)(?:{_OCTETO}\.){{3}}{_OCTETO}(?!\w)(?!\.\d)")


def _palavra(caractere: str) -> bool:
    return caractere.isalnum() or caractere == "_"


def _nucleo_ipv6(texto: str, inicio: int, fim: int) -> tuple[int, int] | None:
    """Limites do IP v6 dentro do trecho `[inicio, fim)` de hexadecimais, `:` e `.`, ou `None`.

    Tira o ponto final e o `:` solto das pontas, exige dois `:`, ao menos um hexadecimal, tamanho de
    IP, vizinhos que não sejam de palavra (`std::fmt` e `ip2001:db8::1` não são IP) e a aprovação do
    `ipaddress`. `mascarar_ipv6` e a cessão do IPv4 embutido usam esta mesma regra: o IPv4 só
    deixa de ser mascarado quando o IP v6 que o contém de fato será.
    """
    trecho = texto[inicio:fim]
    if trecho.count(":") < 2:
        return None
    ini, fi = 0, len(trecho)
    while fi > ini and trecho[fi - 1] == ".":
        fi -= 1
    if trecho.startswith(":") and not trecho.startswith("::"):
        ini += 1
    if fi > ini and trecho[fi - 1] == ":" and not trecho[ini:fi].endswith("::"):
        fi -= 1
    nucleo = trecho[ini:fi]
    if not 3 <= len(nucleo) <= _TAMANHO_MAXIMO_IPV6 or _HEXADECIMAL.isdisjoint(nucleo):
        return None
    antes = _vizinho(texto, inicio + ini - 1)
    depois = _vizinho(texto, inicio + fi)
    if _palavra(antes) or _palavra(depois):
        return None
    try:
        ipaddress.IPv6Address(nucleo)
    except ValueError:
        return None
    return inicio + ini, inicio + fi


def _mascarar_ipv6(texto: str) -> tuple[str, int]:
    if texto.count(":") < 2:
        return texto, 0
    achados = 0

    def trocar(achado: re.Match[str]) -> str:
        nonlocal achados
        limites = _nucleo_ipv6(achado.string, achado.start(), achado.end())
        if limites is None:
            return achado.group(0)
        achados += 1
        base = achado.start()
        bruto = achado.group(0)
        return bruto[: limites[0] - base] + MARCA_IP + bruto[limites[1] - base :]

    return _TRECHO_IPV6.sub(trocar, texto), achados


def _vizinho(texto: str, posicao: int) -> str:
    return texto[posicao] if 0 <= posicao < len(texto) else " "


def _parte_de_ipv6(texto: str, inicio: int, fim: int) -> bool:
    """O IP v4 em `[inicio, fim)` está dentro de um IP v6 que `mascarar_ipv6` vai mascarar."""
    if inicio == 0 or texto[inicio - 1] != ":":
        return False
    de = inicio
    while de > 0 and inicio - de <= _TAMANHO_MAXIMO_IPV6 and texto[de - 1] in _DO_TRECHO_IPV6:
        de -= 1
    ate = fim
    while ate < len(texto) and ate - fim <= _TAMANHO_MAXIMO_IPV6 and texto[ate] in _DO_TRECHO_IPV6:
        ate += 1
    limites = _nucleo_ipv6(texto, de, ate)
    return limites is not None and limites[0] <= inicio and fim <= limites[1]


def _mascarar_ipv4(texto: str) -> tuple[str, int]:
    if "." not in texto:
        return texto, 0
    achados = 0

    def trocar(achado: re.Match[str]) -> str:
        nonlocal achados
        if _parte_de_ipv6(achado.string, achado.start(), achado.end()):
            return achado.group(0)  # o IP v6 inteiro sai em `mascarar_ipv6`
        achados += 1
        return MARCA_IP

    return _IPV4.sub(trocar, texto), achados


def mascarar_estruturado(texto: str) -> Estruturado:
    """Tira credencial, query e fragmento de URL e troca segredo e IP v4 por marcas.

    O IP v6 fica de fora (`mascarar_ipv6`): ele roda depois das regras numéricas, para um trecho
    hexadecimal colado a um telefone (`...0000::`) não cortar o número antes de elas o esconderem.
    """
    texto, urls = _limpar_urls(texto)
    texto, segredos = _mascarar_segredos(texto)
    texto, ipv4 = _mascarar_ipv4(texto)
    return Estruturado(texto, segredos, ipv4, urls)


def mascarar_ipv6(texto: str) -> tuple[str, int]:
    """Troca IP v6 por `[ip]` e devolve quantos achou."""
    return _mascarar_ipv6(texto)
