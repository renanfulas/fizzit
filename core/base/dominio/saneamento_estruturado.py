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
import string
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
# Espaço em volta de `Digest`: espaço, tab, VT, FF, NBSP e o mesmo escrito como texto (`\t`, `\n`,
# `\r` de repr e JSON; `\x0b`, `\u00a0` etc.; uma ou mais barras); dobras com recuo repetidas
# (obs-fold) e `\r` solto como quebra; uma quebra final sem recuo ainda vale (falha fechada), duas
# seguidas sem recuo encerram o cabeçalho. Tudo com repetição possessiva: custo linear.
_QUEBRA_DIGEST = r"(?:\r\n|\r|\n)"
_ESCRITO_DIGEST = r"\\++(?:[tnrfv]|(?i:x(?:09|0[a-d]|20|a0)|u00(?:09|0[a-d]|20|a0)))"
_ESCRITO = re.compile(_ESCRITO_DIGEST)
_ESPACO_DIGEST = rf"(?:[ \t\x0b\x0c\xa0]|{_ESCRITO_DIGEST})"
_ESPACO_OU_DOBRA = rf"(?:{_ESPACO_DIGEST}|{_QUEBRA_DIGEST}[ \t])"
_DOBRAS_DIGEST = rf"(?:{_QUEBRA_DIGEST}{_ESPACO_DIGEST}++)*+(?:{_QUEBRA_DIGEST}{_ESPACO_DIGEST}*+)?"
# Valor já mascarado, com ou sem esquema e aspas (escapadas ou não): a segunda passada não o refaz.
_JA_MASCARADO = (
    rf"(?!{_ESPACO_OU_DOBRA}*+(?:{_ESQUEMAS}(?:{_ESPACO_DIGEST}|{_QUEBRA_DIGEST})++)?"
    r"\\*+[\"']?\[segredo\](?![\w\-]))"
)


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
# um token: a regex só acha o começo (`Authorization: Digest `) e `_fim_do_digest` anda pela lista
# com um scanner linear (`_ScannerDigest`), porque regex não delimita lista malformada com
# segurança. O scanner falha fechado: item que não se delimita com certeza leva o resto do valor do
# cabeçalho junto (mascara a mais, nunca a menos). Gramática (RFC 7230 e 7616):
# - nome é `token` inteiro (tchar), sem teto de tamanho; espaço e tab em volta do `=`;
# - valor entre aspas (`"` ou `'`, com as barras de JSON escapado) usa quoted-pair: `\X` consome
#   dois caracteres, então `\\"` fecha o valor e `\"` não; depois do valor só vale espaço, vírgula,
#   fim do texto ou o delimitador de fora; qualquer outra coisa (`;`, `?`, letra) é falha;
# - valor sem aspas vai até espaço, vírgula ou o delimitador de fora, inclusive vazio;
# - itens se separam por vírgulas (repetidas ou iniciais), com dobra de linha (quebra seguida de
#   espaço ou tab); espaço sem vírgula só continua a lista se vier `tchar+`, OWS e `=`; senão,
#   quebra sem dobra e o delimitador de fora encerram a lista;
# - delimitador de fora: a aspa (com suas barras) que vem antes do nome do cabeçalho em repr, JSON
#   e curl (`'Authorization: Digest ...'`); ele encerra a lista e o resto do valor da falha, mas só
#   se vier fim do texto, espaço, tab ou `, } ] ) :` logo depois; aspa solta (`"Authorization:
#   Digest username="x"...`) não prova delimitador, e então o valor segue o parse normal; logo
#   depois do `=` a aspa sempre abre o valor, e valor com aspa que não fecha bem leva o resto do
#   valor do cabeçalho, ignorando o delimitador de fora;
# - primeiro item sem `=` é a credencial solta (`Digest <token>`): só o token sai.
_TCHAR = frozenset(string.ascii_letters + string.digits + "!#$%&'*+-.^_`|~")
_ESPACOS = " \t"
_QUEBRAS = "\r\n"
_CONTINUACAO = " \t,"  # dobra de linha; a vírgula no começo da linha seguinte também continua
_NOME_DE_CABECALHO = frozenset(string.ascii_letters + string.digits + "_-")
_LIMITE_PREFIXO_DO_CABECALHO = 32
_DEPOIS_DO_DELIMITADOR = frozenset(" \t}]):;<>|&\r\n")
_DEPOIS_DE_FECHO = frozenset(" \t,)]}:;\r\n")
_COMECO_DE_CHAVE = frozenset("\"'")


class _FimDaLinha:
    """Último valor de cabeçalho medido numa chamada: os scanners da mesma linha o reaproveitam.

    Sem isso, cada `Authorization: Digest` repetido na mesma linha relê a linha até o fim
    (custo quadrático)."""

    __slots__ = ("inicio", "fim", "ultimo_igual")

    def __init__(self) -> None:
        self.inicio = -1
        self.fim = -1
        self.ultimo_igual = -1


class _ScannerDigest:
    def __init__(
        self, texto: str, inicio_do_cabecalho: int, linha: _FimDaLinha | None = None
    ) -> None:
        self._linha = linha if linha is not None else _FimDaLinha()
        self.texto = texto
        self.tamanho = len(texto)
        self.barras_de_fora = 0
        self.aspa_de_fora = ""
        self.abertura_falhou = False
        self.inicio = inicio_do_cabecalho
        self._ultimo_igual: int | None = None
        i = inicio_do_cabecalho
        limite = max(0, i - _LIMITE_PREFIXO_DO_CABECALHO)
        while i > limite and texto[i - 1] in _NOME_DE_CABECALHO:
            i -= 1
        if i > 0 and texto[i - 1] in "\"'":
            self.aspa_de_fora = texto[i - 1]
            j = i - 1
            while j > 0 and texto[j - 1] == "\\":
                j -= 1
            self.barras_de_fora = i - 1 - j

    def _barras(self, p: int) -> int:
        fim = p
        while fim < self.tamanho and self.texto[fim] == "\\":
            fim += 1
        return fim - p

    def _fecha_por_fora(self, p: int) -> bool:
        """`p` é início de trecho de barras: ali começa o delimitador de fora."""
        if not self.aspa_de_fora or p >= self.tamanho:
            return False
        r = self._barras(p)
        if r != self.barras_de_fora or self.texto[p + r : p + r + 1] != self.aspa_de_fora:
            return False
        # Falha fechada: com `=` adiante no valor do cabeçalho, a aspa pode ser solta e o que vem
        # depois ainda é parâmetro; só vale como fecho se nenhum `nome=` sobra depois dela.
        if self._tem_igual_depois(p + r):
            return False
        # Aspa logo depois de `=` abre valor; nunca é o fecho de fora.
        antes = p - 1
        while antes >= self.inicio and self.texto[antes] in _ESPACOS:
            antes -= 1
        if antes >= self.inicio and self.texto[antes] == "=":
            return False
        # Falha fechada: aspa solta antes do nome não prova delimitador. Só vale como fecho se o
        # que vem depois é fim de estrutura inequívoco; senão era a abertura ou o fecho de valor.
        q = p + r + 1
        while q < self.tamanho and self.texto[q] in _ESPACOS:
            q += 1
        if q >= self.tamanho:
            return True
        if self.texto[q] != ",":
            return q > p + r + 1 or self.texto[q] in _DEPOIS_DO_DELIMITADOR
        # Vírgula: em repr e JSON a próxima chave começa por aspa, `{`, `[` ou barras e aspa, ou a
        # estrutura se fecha; item de lista (`nome=valor`) depois da vírgula mostra que a aspa era
        # de um valor da lista, não de fora.
        q += 1
        while q < self.tamanho and self.texto[q] in " \t\r\n":
            q += 1
        if q >= self.tamanho or self.texto[q] in _COMECO_DE_CHAVE:
            return True
        c = self.texto[q]
        if c == "\\":
            barras = self._barras(q)
            return self.texto[q + barras : q + barras + 1] in ('"', "'")
        seguinte = self.texto[q + 1 : q + 2]
        if c in ")}]":
            return seguinte == "" or seguinte in _DEPOIS_DE_FECHO
        if c in "{[":  # abre estrutura: o que vem é aspa, barra ou outro fecho
            return seguinte == "" or seguinte in "\"'\\}]"
        return False

    def _fim_de_linha(self, p: int) -> bool:
        return p >= self.tamanho or self.texto[p] in _QUEBRAS

    def _espaco_escapado(self, p: int) -> int:
        """Tamanho do espaço escrito como texto (`\\t`, `\\x0b`, `\\u00a0`...) em `p`."""
        if p >= self.tamanho or self.texto[p] != "\\":
            return 0
        achado = _ESCRITO.match(self.texto, p)
        return achado.end() - p if achado else 0

    def _pular_espacos(self, p: int) -> int:
        """Pula espaço, tab, o mesmo escapado como texto e dobra de linha."""
        texto = self.texto
        while p < self.tamanho:
            if texto[p] in _ESPACOS:
                p += 1
            elif texto[p] == "\\":
                escapado = self._espaco_escapado(p)
                if not escapado:
                    break
                p += escapado
            elif texto[p] in _QUEBRAS:
                q = p + 2 if texto.startswith("\r\n", p) else p + 1
                if q < self.tamanho and texto[q] in _CONTINUACAO:
                    p = q
                else:
                    break
            else:
                break
        return p

    def _tem_igual_depois(self, p: int) -> bool:
        """Sobra `=` no valor do cabeçalho depois de `p`? (quebra sem dobra encerra o valor)"""
        linha = self._linha
        if self._ultimo_igual is None and linha.inicio <= self.inicio <= linha.fim:
            # Mesma linha de um scanner anterior: o fim é o mesmo, e o último `=` dela vale se
            # estiver depois do início deste cabeçalho.
            self._ultimo_igual = linha.ultimo_igual if linha.ultimo_igual >= self.inicio else -1
        if self._ultimo_igual is None:
            texto = self.texto
            fim = self.inicio
            while fim < self.tamanho:
                if texto[fim] in _QUEBRAS:
                    q = fim + 2 if texto.startswith("\r\n", fim) else fim + 1
                    if q < self.tamanho and texto[q] in _CONTINUACAO:
                        fim = q
                        continue
                    break
                fim += 1
            self._ultimo_igual = texto.rfind("=", self.inicio, fim)
            linha.inicio, linha.fim, linha.ultimo_igual = self.inicio, fim, self._ultimo_igual
        return self._ultimo_igual > p

    def _fim_do_cabecalho(self, p: int, ignora_fora: bool = False) -> int:
        """Onde o valor do cabeçalho acaba: quebra sem dobra ou delimitador de fora."""
        texto = self.texto
        while p < self.tamanho:
            if texto[p] in _QUEBRAS:
                q = p + 2 if texto.startswith("\r\n", p) else p + 1
                if q < self.tamanho and texto[q] in _CONTINUACAO:
                    p = q
                    continue
                return p
            if not ignora_fora and self._fecha_por_fora(p):
                return p
            if texto[p] == "\\":
                r = self._barras(p)
                p += r + (1 if texto[p + r : p + r + 1] == self.aspa_de_fora and r else 0)
            else:
                p += 1
        return p

    def _valor_sem_aspas(self, p: int) -> int:
        texto = self.texto
        while p < self.tamanho:
            c = texto[p]
            if c in _ESPACOS or c in _QUEBRAS or c == "," or self._fecha_por_fora(p):
                break
            if c == "\\":
                r = self._barras(p)
                proximo = texto[p + r : p + r + 1]
                p += r + (1 if proximo and proximo in "\"'" else 0)
            else:
                p += 1
        return p

    def _valor_entre_aspas(self, p: int, barras: int, aspa: str) -> int | None:
        """Posição depois da aspa de fecho, ou `None` se o valor não fecha na linha."""
        texto = self.texto
        while p < self.tamanho:
            c = texto[p]
            if c in _QUEBRAS:
                return None
            if c == "\\":
                r = self._barras(p)
                p += r
                if texto[p : p + 1] != aspa:
                    continue
                # Cada barra do conteúdo vira `barras + 1` na escrita escapada; ímpar escapa a aspa.
                conteudo, resto = divmod(r - barras, barras + 1)
                p += 1
                if r >= barras and resto == 0 and conteudo % 2 == 0:
                    return p
            else:
                p += 1
                if c == aspa and barras == 0:
                    return p
        return None

    def _valor(self, p: int) -> int | None:
        """Fim do valor que começa em `p` (depois do `=`), ou `None` se for malformado.

        Logo depois do `=`, a aspa sempre abre o valor, nunca é o fecho de fora. Valor com aspa que
        não fecha de forma válida marca `self.abertura_falhou`: o chamador mascara até o fim do
        valor do cabeçalho, sem confiar no delimitador de fora.
        """
        texto = self.texto
        if p < self.tamanho:
            r = self._barras(p) if texto[p] == "\\" else 0
            aspa = texto[p + r : p + r + 1]
            if aspa and aspa in "\"'":
                fim = self._valor_entre_aspas(p + r + 1, r, aspa)
                ok = fim is not None and (
                    fim >= self.tamanho
                    or texto[fim] in _ESPACOS
                    or texto[fim] in _QUEBRAS
                    or texto[fim] == ","
                    or self._fecha_por_fora(fim)
                )
                if not ok:
                    self.abertura_falhou = True
                    return None
                return fim
            if self._fecha_por_fora(p):
                return p
        return self._valor_sem_aspas(p)

    def _comeca_item(self, p: int) -> bool:
        """Depois de espaço sem vírgula: `tchar+` e OWS e `=` continuam a lista."""
        texto = self.texto
        q = p
        while q < self.tamanho and texto[q] in _TCHAR:
            q += 1
        if q == p:
            return False
        while q < self.tamanho and texto[q] in _ESPACOS:
            q += 1
        return q < self.tamanho and texto[q] == "="

    def fim(self, inicio: int) -> int:
        """Fim da credencial `Digest` que começa em `inicio` (pode ser o próprio `inicio`)."""
        texto = self.texto
        p = self._pular_espacos(inicio)
        while p < self.tamanho and texto[p] == ",":
            p = self._pular_espacos(p + 1)
        fim_valido: int | None = None
        while True:
            if self._fim_de_linha(p) or self._fecha_por_fora(p):
                return inicio if fim_valido is None else fim_valido
            comeco = p
            while p < self.tamanho and texto[p] in _TCHAR:  # aspa no meio do nome não é fecho
                p += 1
            nome_fim = p
            if nome_fim == comeco:
                return self._fim_do_cabecalho(comeco)
            while p < self.tamanho and texto[p] in _ESPACOS:
                p += 1
            if p >= self.tamanho or texto[p] != "=":
                solto = fim_valido is None and (
                    nome_fim >= self.tamanho
                    or texto[nome_fim] in _ESPACOS
                    or texto[nome_fim] in _QUEBRAS
                    or self._fecha_por_fora(nome_fim)
                )
                return nome_fim if solto else self._fim_do_cabecalho(comeco)
            p += 1
            while p < self.tamanho and texto[p] in _ESPACOS:
                p += 1
            fim_do_valor = self._valor(p)
            if fim_do_valor is None:
                return self._fim_do_cabecalho(comeco, self.abertura_falhou)
            fim_valido = fim_do_valor
            p = self._pular_espacos(fim_do_valor)
            if (
                p < self.tamanho
                and texto[p] != ","
                and p > fim_do_valor
                and not self._fecha_por_fora(p)
                and self._comeca_item(p)
            ):
                continue  # parâmetros separados só por espaço seguem a lista
            if p >= self.tamanho or texto[p] != ",":
                return fim_valido
            while p < self.tamanho and texto[p] == ",":
                p = self._pular_espacos(p + 1)


# Entre o nome do cabeçalho e o esquema: `:` ou `=` com espaço (também escrito como texto ou
# dobrado) antes e depois; sem `:` nem `=`, só se houver tab, quebra ou o escrito
# (`Authorization\tDigest`), nunca só espaço comum (prosa: "Authorization Digest é...").
_SEPARADOR_DA_AUTORIZACAO = (
    r"(?:\\*+[\"']|\\++(?![tnr]))?"
    rf"(?:{_ESPACO_OU_DOBRA}{{0,3}}+[:=][ \t]{{0,3}}+"
    rf"|(?=[ ]*+(?:\t|{_QUEBRA_DIGEST}|{_ESCRITO_DIGEST})(?:{_ESPACO_OU_DOBRA}*+)(?ai:digest)))"
)

# `Authorization` leva esquema qualquer (`Token`, `Bot`, `ApiKey`): fora `Bearer`, `Basic` e
# `Digest`, o esquema e a credencial saem juntos, até o fim do valor do cabeçalho (duas palavras).
_AUTORIZACAO = (
    rf"(?ai:authorization)(?:[_\-][\w\-]{{0,16}}+)?{_SEPARADOR_DA_AUTORIZACAO}{_JA_MASCARADO}"
    rf"(?:{_valor_entre_aspas('_a')}"
    rf"|{_ESPACO_OU_DOBRA}*+(?ai:digest)(?={_ESPACO_DIGEST}|[\r\n]){_ESPACO_DIGEST}*+{_DOBRAS_DIGEST}"
    r"(?P<inicio_digest>)(?=[^\s])"
    rf"|{_ESQUEMAS}[ \t]++(?P<valor_esquema>{_VALOR_SEM_ASPAS})"
    rf"|(?P<valor_generico>{_VALOR_SEM_ASPAS}(?:[ \t]++{_VALOR_SEM_ASPAS})?))"
)
_SEGREDO = re.compile(
    "|".join([_CHAVE_PRIVADA, _FORNECEDOR, _PORTADOR, _AUTORIZACAO, _CHAVE_E_VALOR])
)
_GRUPOS_DO_VALOR = (
    "chave_privada", "fornecedor", "portador", "valor_aspas_a", "valor_esquema",
    "valor_generico", "valor_aspas", "valor",
)  # fmt: skip


def _mascarar_segredos(texto: str) -> tuple[str, int]:
    achados = 0
    partes: list[str] = []
    posicao = 0
    copiado = 0
    linha = _FimDaLinha()
    while (achado := _SEGREDO.search(texto, posicao)) is not None:
        posicao = achado.end()
        if achado.start("inicio_digest") != -1:
            inicio = achado.end("inicio_digest")
            fim = _ScannerDigest(texto, achado.start(), linha).fim(inicio)
            posicao = max(posicao, fim)
        else:
            for grupo in _GRUPOS_DO_VALOR:
                inicio = achado.start(grupo)
                if inicio != -1:
                    fim = achado.end(grupo)
                    break
            else:  # pragma: no cover - toda alternativa tem um dos grupos
                continue
        if inicio == fim:
            continue
        achados += 1
        partes.append(texto[copiado:inicio])
        partes.append(MARCA_SEGREDO)
        copiado = fim
    if not achados:
        return texto, 0
    partes.append(texto[copiado:])
    return "".join(partes), achados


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
