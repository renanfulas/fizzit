"""O repositório é open source: nenhum arquivo versionado pode carregar dado de cliente ou pessoa.

Barra padrões genéricos (e-mail, telefone, CPF, CNPJ, tokens, links privados, caminhos de máquina)
e, se existir, a lista local `.termos-proibidos.local.txt` (fora do git) com nomes reais que cada
pessoa não quer ver no repo, um termo por linha.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import subprocess
import time
import unicodedata
from pathlib import Path

import pytest

from contracts.privacidade import achar_cartoes, passa_luhn

RAIZ = Path(__file__).resolve().parents[1]
LISTA_LOCAL = RAIZ / ".termos-proibidos.local.txt"

# Números de teste que os provedores de pagamento publicam em documentação; nenhum cartão real.
# Só estes podem aparecer no repositório, colados ou agrupados (ADR-95).
CARTOES_DE_TESTE_PUBLICADOS = frozenset(
    {
        "4111111111111111",
        "4242424242424242",
        "5555555555554444",
        "378282246310005",
        "6011111111111117",
        "5031433215406351",
        "4509953566233704",
    }
)

# Domínios reservados para exemplo (RFC 2606) podem aparecer em e-mails de exemplo.
DOMINIOS_DE_EXEMPLO = ("example.com", "example.org", "example.net", "exemplo.com")

# Telefones fictícios que podem aparecer em fixtures e testes (só os dígitos contam), cada um com a
# base documentada (#74):
# - NANP 555-0100 a 555-0199, a única faixa da central 555 reservada para ficção pelo plano de
#   numeração norte-americano; o resto da 555 é atribuível e continua acusado;
# - 7946 0xxx de Londres, faixa reservada para dramas pela Ofcom;
# - lista exata de valores usados nos fixtures, sem faixa: o BR 5511999990000 é a convenção do
#   projeto (`contracts/examples/interpretacao.py`), o NANP 415 555-2671 é o exemplo publicado na
#   documentação de provedores e usado pelos testes do cassete (`connectors/_testing/`), e os de
#   Portugal, Alemanha e França são sequências de exemplo dos mesmos testes.
TELEFONES_DE_FIXTURE = frozenset(
    {"5511999990000", "14155552671", "351912345678", "4930123456", "33612345678"}
)
TELEFONE_FICTICIO = re.compile(
    r"1\d{3}55501\d{2}|4420794600\d{2}|" + "|".join(sorted(TELEFONES_DE_FIXTURE))
)
NOMES_DE_TELEFONE = ("wa_id/telefone BR compacto", "telefone internacional")

PADROES: dict[str, re.Pattern[str]] = {
    # O lookbehind evita começar a busca no meio de uma palavra longa (seria quadrático).
    "e-mail": re.compile(r"(?<![\w.+-])[\w.+-]+@([\w-]+\.)+[a-z]{2,}", re.IGNORECASE),
    "telefone BR": re.compile(r"(\+?55\s?)?\(?\b\d{2}\)?\s?9\d{4}[-\s]?\d{4}\b"),
    "CPF": re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b"),
    "CNPJ": re.compile(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b"),
    "token de API": re.compile(
        r"\b(sk-[A-Za-z0-9_-]{20,}|sk-ant-[A-Za-z0-9_-]{10,}|gh[pousr]_[A-Za-z0-9]{20,}"
        r"|AKIA[0-9A-Z]{16}|xox[abpr]-[A-Za-z0-9-]{10,})"
    ),
    # Formatos que um cassete HTTP costuma carregar (M7). Todos lineares: sem grupo aninhado
    # ilimitado, para uma linha de 200 mil caracteres não travar o scanner.
    "wa_id/telefone BR compacto": re.compile(r"(?<![\w+])\+?55[1-9]\d9\d{8}(?!\w)"),
    "telefone internacional": re.compile(
        r"(?<![\w+])\+(?:(?!55[1-9]\d9\d{8}(?!\w))[1-9]\d{9,14}(?!\d)"
        r"|[1-9]\d{0,2}[ .-]\(?\d{1,5}\)?(?:[ .-]\d{2,6}){2,4}(?!\d))"
    ),
    "token da Meta (EAA)": re.compile(r"(?<![A-Za-z0-9])EAA[A-Za-z0-9]{20,}"),
    "token do Mercado Pago (APP_USR)": re.compile(r"(?<![A-Za-z0-9_])APP_USR-[A-Za-z0-9-]{10,}"),
    "chave Google (AIza)": re.compile(r"(?<![A-Za-z0-9_-])AIza[A-Za-z0-9_-]{35}"),
    "JWT": re.compile(
        r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}"
    ),
    "chave live de pagamento": re.compile(r"(?<![A-Za-z0-9_])[sp]k_live_[A-Za-z0-9]{10,}"),
    "WAMID real": re.compile(r"(?<![A-Za-z0-9])wamid\.[A-Za-z0-9+/=_-]{24,}", re.IGNORECASE),
    "link privado de artefato": re.compile(r"claude\.ai/(code/)?artifact/", re.IGNORECASE),
    "caminho de máquina": re.compile(r"\b[A-Za-z]:[\\/]\w|/home/\w+/|/Users/\w+/"),
    "chave privada": re.compile(
        r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----"
    ),
}


_WAMID = re.compile(r"(?<![A-Za-z0-9_])wamid\.([A-Za-z0-9+/_=-]{8,})")
_DIGITOS_DE_TELEFONE = re.compile(r"(?<!\d)\d{10,15}(?!\d)")
_ESCAPE_JSON = re.compile(r"\\u([0-9a-fA-F]{4})|\\/")


def desescapar_json(linha: str) -> str:
    """Desfaz os escapes `\\uXXXX` e `\\/` que o `json.loads` reconstruiria (#74).

    Sem isso, um WAMID ou telefone escrito com escapes num JSON válido passa pelo texto bruto sem
    casar com os padrões. Só os escapes que mudam caractere são desfeitos; o resto fica igual.
    """
    return _ESCAPE_JSON.sub(lambda m: chr(int(m.group(1), 16)) if m.group(1) else "/", linha)


def wamids_com_telefone(linha: str) -> int:
    """Conta WAMIDs cujo corpo em Base64 decodificado guarda de 10 a 15 dígitos (o telefone)."""
    total = 0
    for achado in _WAMID.finditer(linha):
        corpo = achado.group(1).rstrip("=").replace("-", "+").replace("_", "/")
        if len(corpo) % 4 == 1:
            corpo = corpo[:-1]
        try:
            decodificado = base64.b64decode(corpo + "=" * (-len(corpo) % 4))
        except (binascii.Error, ValueError):
            continue
        if _DIGITOS_DE_TELEFONE.search(decodificado.decode("latin-1")):
            total += 1
    return total


def cartoes_no_texto(texto: str) -> list[tuple[int, str]]:
    """(linha, dígitos) de cada número com forma de cartão no arquivo, menos os de teste publicados.

    Lê o arquivo inteiro, não linha a linha, para pegar o cartão partido em quebra de linha. Um
    achado só é dispensado quando os dígitos dele são exatamente um número de teste publicado.
    """
    resultado = []
    for achado in achar_cartoes(texto):
        trecho = texto[achado.inicio : achado.fim]
        # Dígito de outro sistema decimal (largura total) conta como o ASCII equivalente.
        digitos = "".join(str(unicodedata.decimal(c)) for c in trecho if c.isdecimal())
        if digitos not in CARTOES_DE_TESTE_PUBLICADOS:
            resultado.append((texto.count("\n", 0, achado.inicio) + 1, digitos))
    return resultado


def inventario_git(raiz: Path, *, incluir_novos: bool = False) -> set[str]:
    """Inclui o índice mesmo sem commit e nunca dispensa um arquivo forçado no Git."""
    comando = ["git", "ls-files", "--cached", "--full-name", "-z"]
    if incluir_novos:
        comando.extend(["--others", "--exclude-standard"])
    resultado = subprocess.run(comando, cwd=raiz, check=True, capture_output=True)
    return {nome.decode("utf-8") for nome in resultado.stdout.split(b"\0") if nome}


def arquivo_local_proibido(nome: str) -> bool:
    return nome == LISTA_LOCAL.name or nome.startswith(".env") and nome != ".env.example"


def arquivos_de_texto(raiz: Path = RAIZ) -> list[Path]:
    arquivos: list[Path] = []
    # Novos arquivos não ignorados também são examinados antes do primeiro commit.
    for relativo in sorted(inventario_git(raiz, incluir_novos=True)):
        caminho = raiz / relativo
        if not caminho.is_file():
            continue
        if arquivo_local_proibido(caminho.name):
            continue
        # Texto UTF-8 é examinado mesmo sem extensão conhecida, inclusive metadados do Git.
        # Binários legítimos exigem revisão própria de fixtures/artefatos.
        try:
            texto = caminho.read_text(encoding="utf-8-sig")
        except UnicodeError:
            continue
        if "\0" not in texto:
            arquivos.append(caminho)
    return arquivos


def termos_locais(raiz: Path = RAIZ) -> list[str]:
    lista = raiz / LISTA_LOCAL.name
    if not lista.exists():
        return []
    linhas = lista.read_text(encoding="utf-8").splitlines()
    return [t.strip() for t in linhas if t.strip() and not t.startswith("#")]


def achados(raiz: Path = RAIZ) -> list[str]:
    termos = [re.compile(re.escape(t), re.IGNORECASE) for t in termos_locais(raiz)]
    resultado = [
        f"{relativo}: arquivo local proibido no Git"
        for relativo in sorted(inventario_git(raiz))
        if arquivo_local_proibido(Path(relativo).name)
    ]
    for arquivo in arquivos_de_texto(raiz):
        relativo = arquivo.relative_to(raiz).as_posix()
        texto = arquivo.read_text(encoding="utf-8", errors="ignore")
        resultado.extend(
            f"{relativo}:{numero}: cartão (Luhn)" for numero, _ in cartoes_no_texto(texto)
        )
        for numero, linha in enumerate(texto.splitlines(), start=1):
            # A linha com escape JSON é lida também desescapada; vale a contagem maior por padrão,
            # para o mesmo achado não sair duas vezes.
            variantes = dict.fromkeys((linha, desescapar_json(linha)))
            contagem: dict[str, int] = {}
            for variante in variantes:
                for nome, quantos in achados_da_linha(variante).items():
                    contagem[nome] = max(contagem.get(nome, 0), quantos)
            for nome, quantos in contagem.items():
                resultado.extend([f"{relativo}:{numero}: {nome}"] * quantos)
            for termo in termos:
                if any(termo.search(variante) for variante in variantes):
                    resultado.append(f"{relativo}:{numero}: termo da lista local")
    return resultado


def achados_da_linha(linha: str) -> dict[str, int]:
    """Quantos achados cada padrão tem na linha, na ordem dos padrões."""
    contagem: dict[str, int] = {}
    for nome, padrao in PADROES.items():
        for achado in padrao.finditer(linha):
            if (
                nome == "e-mail"
                and achado.group(0).lower().rsplit("@", 1)[1] in DOMINIOS_DE_EXEMPLO
            ):
                continue
            if nome in NOMES_DE_TELEFONE and TELEFONE_FICTICIO.fullmatch(
                re.sub(r"\D", "", achado.group(0))
            ):
                continue
            contagem[nome] = contagem.get(nome, 0) + 1
    wamids = wamids_com_telefone(linha)
    if wamids:
        contagem["WAMID com telefone"] = wamids
    return contagem


def test_repositorio_sem_dados_sensiveis() -> None:
    encontrados = achados()
    assert encontrados == [], "dado sensível no repositório:\n" + "\n".join(encontrados)


def preparar_repo(raiz: Path) -> None:
    subprocess.run(["git", "init", "--quiet", str(raiz)], check=True, capture_output=True)
    (raiz / ".gitignore").write_text(".env*\n!.env.example\n", encoding="utf-8")


@pytest.mark.parametrize("nome", [".env", ".env.production", "deploy/.env.staging"])
def test_arquivo_env_forcado_no_git_e_barrado(tmp_path: Path, nome: str) -> None:
    preparar_repo(tmp_path)
    arquivo = tmp_path / nome
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text("CHAVE=valor-ficticio\n", encoding="utf-8")
    subprocess.run(["git", "add", "--force", "--", nome], cwd=tmp_path, check=True)
    assert achados(tmp_path) == [f"{nome}: arquivo local proibido no Git"]


def test_env_local_ignorado_nao_e_examinado(tmp_path: Path) -> None:
    preparar_repo(tmp_path)
    (tmp_path / ".env.local").write_text("CHAVE=valor-ficticio\n", encoding="utf-8")
    assert achados(tmp_path) == []


def test_template_env_continua_examinado(tmp_path: Path) -> None:
    preparar_repo(tmp_path)
    (tmp_path / ".env.example").write_text("EMAIL=cliente" + "@invalid.test\n", encoding="utf-8")
    assert achados(tmp_path) == [".env.example:1: e-mail"]


@pytest.mark.parametrize(
    ("dominio", "permitido"), [("example.com", True), ("prefixexample.com", False)]
)
def test_dominio_de_exemplo_precisa_ser_exato(
    tmp_path: Path, dominio: str, permitido: bool
) -> None:
    preparar_repo(tmp_path)
    (tmp_path / "exemplo.py").write_text("EMAIL=cliente" + "@" + dominio, encoding="utf-8")
    assert achados(tmp_path) == ([] if permitido else ["exemplo.py:1: e-mail"])


def test_fonte_nova_e_examinada_antes_do_primeiro_commit(tmp_path: Path) -> None:
    preparar_repo(tmp_path)
    (tmp_path / "exemplo.py").write_text("EMAIL=cliente" + "@invalid.test\n", encoding="utf-8")
    assert achados(tmp_path) == ["exemplo.py:1: e-mail"]


@pytest.mark.parametrize("nome", [".gitignore", "LICENSE", "config.formato_novo"])
def test_texto_sem_extensao_conhecida_continua_examinado(tmp_path: Path, nome: str) -> None:
    preparar_repo(tmp_path)
    (tmp_path / nome).write_text("cliente" + "@invalid.test\n", encoding="utf-8")
    assert achados(tmp_path) == [f"{nome}:1: e-mail"]


@pytest.mark.parametrize("tipo", ["", "RSA ", "EC ", "OPENSSH ", "ENCRYPTED "])
def test_chave_privada_em_texto_comum_e_barrada(tmp_path: Path, tipo: str) -> None:
    preparar_repo(tmp_path)
    cabecalho = "-----BEGIN " + tipo + "PRIVATE KEY-----"
    (tmp_path / "exemplo.txt").write_text(cabecalho + "\n", encoding="utf-8")
    assert achados(tmp_path) == ["exemplo.txt:1: chave privada"]


def test_arquivo_do_proprio_scanner_nao_tem_isencao() -> None:
    assert Path(__file__).resolve() in arquivos_de_texto()


def numero_valido(base: str) -> str:
    """Número com Luhn válido montado em tempo de teste, para não deixar cartão literal no repo."""
    return next(base + d for d in "0123456789" if passa_luhn(base + d))


PAN_FICTICIO = numero_valido("453201511283361")


def agrupar(numero: str, separador: str = " ") -> str:
    return separador.join(numero[i : i + 4] for i in range(0, len(numero), 4))


def test_numero_com_forma_de_cartao_e_luhn_valido_e_barrado(tmp_path: Path) -> None:
    preparar_repo(tmp_path)
    (tmp_path / "exemplo.py").write_text(f"PAN = {PAN_FICTICIO}\n", encoding="utf-8")
    assert achados(tmp_path) == ["exemplo.py:1: cartão (Luhn)"]


@pytest.mark.parametrize(
    "separador",
    [" ", "-", "  ", " ", "\t", ".", "/", " - ", "​", "⁠"],
    ids=["espaço", "hífen", "dois espaços", "NBSP", "tab", "ponto", "barra", "traço", "ZWSP", "WJ"],
)
def test_cartao_agrupado_com_separador_variado_e_barrado(tmp_path: Path, separador: str) -> None:
    preparar_repo(tmp_path)
    texto = f"cartao {agrupar(PAN_FICTICIO, separador)}\n"
    (tmp_path / "exemplo.txt").write_text(texto, encoding="utf-8")
    assert achados(tmp_path) == ["exemplo.txt:1: cartão (Luhn)"]


def test_cartao_partido_em_quebra_de_linha_e_barrado(tmp_path: Path) -> None:
    preparar_repo(tmp_path)
    partido = PAN_FICTICIO[:8] + "\n" + PAN_FICTICIO[8:]
    (tmp_path / "exemplo.txt").write_text(f"titulo\ncartao {partido}\n", encoding="utf-8")
    assert achados(tmp_path) == ["exemplo.txt:2: cartão (Luhn)"]


def test_cartao_com_numero_vizinho_sobreposto_e_barrado(tmp_path: Path) -> None:
    preparar_repo(tmp_path)
    texto = f"20000 {agrupar(PAN_FICTICIO)}\n"
    (tmp_path / "exemplo.txt").write_text(texto, encoding="utf-8")
    assert achados(tmp_path) == ["exemplo.txt:1: cartão (Luhn)"]


@pytest.mark.parametrize("pan", sorted(CARTOES_DE_TESTE_PUBLICADOS))
def test_numero_de_teste_publicado_pelo_provedor_e_permitido(tmp_path: Path, pan: str) -> None:
    preparar_repo(tmp_path)
    texto = f"cartao de teste {pan}\nagrupado {agrupar(pan)}\nhifen {agrupar(pan, '-')}\n"
    (tmp_path / "exemplo.txt").write_text(texto, encoding="utf-8")
    assert achados(tmp_path) == []


def test_numero_de_teste_publicado_com_vizinho_nao_ganha_isencao(tmp_path: Path) -> None:
    """A exceção vale para os dígitos exatos; vizinho que forme outro candidato é acusado.

    Com a tabela IIN (ADR-95), o vizinho precisa formar cartão de bandeira: 55xx mais os 12
    primeiros dígitos do PAN dão um Mastercard de 16.
    """
    preparar_repo(tmp_path)
    pan = "4" + "1" * 15
    vizinho = next(str(n) for n in range(5500, 5600) if passa_luhn(str(n) + pan[:12]))
    texto = f"{vizinho} {agrupar(pan)}\n"
    (tmp_path / "exemplo.txt").write_text(texto, encoding="utf-8")
    assert achados(tmp_path) == ["exemplo.txt:1: cartão (Luhn)"]


def test_numero_longo_sem_luhn_nao_e_acusado(tmp_path: Path) -> None:
    preparar_repo(tmp_path)
    invalido = PAN_FICTICIO[:-1] + str((int(PAN_FICTICIO[-1]) + 1) % 10)
    (tmp_path / "exemplo.txt").write_text(f"id {invalido}\n", encoding="utf-8")
    assert achados(tmp_path) == []


# --- Formatos de cassete HTTP (M7) -------------------------------------------------------------
# O scanner lê todo arquivo de texto do Git (inclusive .json/.yaml de cassete sob connectors/),
# sem depender de `abrir()`. Amostras abaixo são montadas em tempo de execução, por concatenação:
# nenhum literal sensível neste arquivo, senão o próprio scanner o reprovaria.

DDD, NONO, MIOLO = "11", "9", "87654321"
WA_ID = "55" + DDD + NONO + MIOLO


def wamid(corpo: bytes) -> str:
    return "wamid." + base64.b64encode(corpo).decode("ascii").rstrip("=")


AMOSTRAS_POSITIVAS: list[tuple[str, str]] = [
    ("wa_id/telefone BR compacto", f'"wa_id": "{WA_ID}"'),
    ("wa_id/telefone BR compacto", f'"from": "+{WA_ID}"'),
    ("telefone internacional", "contato +" + "351 961 234 599"),
    ("telefone internacional", "contato +" + "1-212-867-5309"),
    ("telefone internacional", "contato +" + WA_ID[:12]),
    ("token da Meta (EAA)", '"access_token": "' + "EAA" + "B" * 40 + '"'),
    ("token do Mercado Pago (APP_USR)", "APP_" + "USR-" + "1234567890-ab12cd34"),
    ("chave Google (AIza)", "key=AI" + "za" + "Sy" + "A" * 33),
    ("JWT", "eyJ" + "hbGciOi" + "." + "eyJ" + "zdWIiOi" + "." + "assinatura1"),
    ("chave live de pagamento", "s" + "k_live_" + "a1B2c3D4e5F6"),
    ("chave live de pagamento", "p" + "k_live_" + "a1B2c3D4e5F6"),
    (
        "WAMID com telefone",
        '"id": "' + wamid(b"\x18\x0d" + WA_ID.encode() + b"\x15\x02\x00") + '"',
    ),
]


@pytest.mark.parametrize(("nome", "texto"), AMOSTRAS_POSITIVAS)
def test_formato_de_cassete_e_barrado(tmp_path: Path, nome: str, texto: str) -> None:
    preparar_repo(tmp_path)
    (tmp_path / "exemplo.txt").write_text(texto + "\n", encoding="utf-8")
    encontrados = achados(tmp_path)
    if nome == "WAMID com telefone":
        assert set(encontrados) == {
            "exemplo.txt:1: WAMID real",
            "exemplo.txt:1: WAMID com telefone",
        }
    else:
        assert encontrados == [f"exemplo.txt:1: {nome}"]


UUID = "123e4567-e89b-12d3-a456-426614174000"
HASH = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
AMOSTRAS_NEGATIVAS = [
    f'"id": "{UUID}"',
    f"sha256: {HASH}",
    "ts: " + str(1_700_000_000_000),
    "EAA curto",
    "contato cliente" + "@example.com",
    "versao +1 e +2 do contrato",
    "eyJ.curto.x",
    "APP_USR sem hifen e sk_live sem corpo",
    '"id": "wamid.ficticio-0001"',
    '"id": "wamid.SINTETICO-0002"',
    "wamid.curto",
    "55" + DDD + "8" + MIOLO,
    "9" + WA_ID,
]


@pytest.mark.parametrize("texto", AMOSTRAS_NEGATIVAS)
def test_dado_inofensivo_de_cassete_nao_e_acusado(tmp_path: Path, texto: str) -> None:
    preparar_repo(tmp_path)
    (tmp_path / "exemplo.txt").write_text(texto + "\n", encoding="utf-8")
    assert achados(tmp_path) == []


@pytest.mark.parametrize("extensao", ["json", "yaml", "yml", "cassette"])
def test_cassete_commitado_e_examinado_sem_abrir(tmp_path: Path, extensao: str) -> None:
    preparar_repo(tmp_path)
    pasta = tmp_path / "connectors" / "exemplo" / "tests" / "cassettes"
    pasta.mkdir(parents=True)
    (pasta / f"envio.{extensao}").write_text(f'{{"wa_id": "{WA_ID}"}}\n', encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    assert achados(tmp_path) == [
        f"connectors/exemplo/tests/cassettes/envio.{extensao}:1: wa_id/telefone BR compacto"
    ]


def test_linha_de_200_mil_caracteres_nao_trava_o_scanner(tmp_path: Path) -> None:
    preparar_repo(tmp_path)
    n = 200_000
    linhas = [
        "5" * n,
        "+1 " * (n // 3),
        "EAA" + "A" * n,
        "eyJ" + "a" * n,
        "eyJaaaaaa." * (n // 10),
        "AIza" + "a" * n,
        "wamid." + "A" * n,
        "wamid." * (n // 6),
        "APP_USR-" * (n // 8),
        "s" + "k_live_" + "a" * n,
        "+" + "1 " * (n // 2),
    ]
    (tmp_path / "grande.txt").write_text("\n".join(linhas), encoding="utf-8")
    inicio = time.monotonic()
    achados(tmp_path)
    assert time.monotonic() - inicio < 20


def test_wamid_com_formato_real_e_barrado(tmp_path: Path) -> None:
    preparar_repo(tmp_path)
    real = "wamid." + "HBgL" + "A" * 36
    (tmp_path / "exemplo.txt").write_text(f"id {real}\n", encoding="utf-8")
    assert achados(tmp_path) == ["exemplo.txt:1: WAMID real"]


@pytest.mark.parametrize("sintetico", ["wamid.ficticio-0001", "wamid.SINTETICO-0001"])
def test_wamid_sintetico_e_permitido(tmp_path: Path, sintetico: str) -> None:
    preparar_repo(tmp_path)
    (tmp_path / "exemplo.txt").write_text(f"id {sintetico}\n", encoding="utf-8")
    assert achados(tmp_path) == []


@pytest.mark.parametrize("prefixo", ["WAMID.", "wamid."], ids=["maiusculas", "minusculas"])
@pytest.mark.parametrize(
    "corpo", ["HBgL" + "A" * 36, "HBgL" + "-_" * 18], ids=["base64", "base64url"]
)
def test_wamid_real_barrado_em_maiusculas_e_base64url(
    tmp_path: Path, prefixo: str, corpo: str
) -> None:
    preparar_repo(tmp_path)
    (tmp_path / "exemplo.txt").write_text(f"id {prefixo}{corpo}\n", encoding="utf-8")
    assert achados(tmp_path) == ["exemplo.txt:1: WAMID real"]


def test_wamid_colado_a_underscore_e_barrado(tmp_path: Path) -> None:
    preparar_repo(tmp_path)
    (tmp_path / "exemplo.txt").write_text("msg_wamid." + "HBgL" + "A" * 36 + "\n", encoding="utf-8")
    assert achados(tmp_path) == ["exemplo.txt:1: WAMID real"]


# --- Issue #74: exceção de telefone fictício e WAMID com escape JSON -----------------------------


@pytest.mark.parametrize(
    "telefone",
    [
        "+1-" + "212-555-" + "1212",  # central 555 fora da faixa de ficção 0100..0199
        "+1" + "212555" + "1212",
        "+1 (415) 555-" + "2672",  # vizinho do exemplo de fixture não herda a exceção
        "+55" + "21" + "99999" + "0000",  # 99999-0000 só vale no DDD da convenção
    ],
)
def test_telefone_fora_da_base_ficticia_e_acusado(tmp_path: Path, telefone: str) -> None:
    preparar_repo(tmp_path)
    (tmp_path / "exemplo.txt").write_text(f"contato {telefone}\n", encoding="utf-8")
    assert len(achados(tmp_path)) == 1


@pytest.mark.parametrize(
    "telefone",
    [
        "+1 212 555 " + "0100",
        "+1-212-555-" + "0199",
        "+1 (415) 555-" + "2671",
        "+55" + "11" + "99999" + "0000",
        "+44 20 7946 " + "0012",
    ],
)
def test_telefone_da_base_ficticia_e_permitido(tmp_path: Path, telefone: str) -> None:
    preparar_repo(tmp_path)
    (tmp_path / "exemplo.txt").write_text(f"contato {telefone}\n", encoding="utf-8")
    assert achados(tmp_path) == []


def _escapar(texto: str, indices: range | None = None) -> str:
    """Escreve os caracteres escolhidos como `\\uXXXX`, como um serializador JSON pode fazer."""
    alvo = set(indices if indices is not None else range(len(texto)))
    return "".join(f"\\u{ord(c):04x}" if i in alvo else c for i, c in enumerate(texto))


WAMID_COM_TELEFONE = wamid(b"\x18\x0d" + WA_ID.encode() + b"\x15\x02\x00")


@pytest.mark.parametrize(
    "escapado",
    [
        _escapar(WAMID_COM_TELEFONE),
        _escapar(WAMID_COM_TELEFONE, range(0, 1)),
        _escapar(WAMID_COM_TELEFONE, range(8, 20)),
    ],
    ids=["tudo", "so-o-prefixo", "miolo-do-corpo"],
)
def test_wamid_com_escape_json_e_barrado(tmp_path: Path, escapado: str) -> None:
    linha = '{"id": "' + escapado + '"}'
    assert json.loads(linha)["id"] == WAMID_COM_TELEFONE  # JSON válido, mesmo WAMID
    preparar_repo(tmp_path)
    (tmp_path / "cassete.json").write_text(linha + "\n", encoding="utf-8")
    assert sorted(achados(tmp_path)) == [
        "cassete.json:1: WAMID com telefone",
        "cassete.json:1: WAMID real",
    ]


def test_wamid_com_barra_escapada_e_barrado(tmp_path: Path) -> None:
    # Bytes escolhidos para o Base64 ter "/", que o JSON pode escrever como "\\/".
    com_barra = wamid(b"\xff" + WA_ID.encode() + b"\xff\xff" + b"\x00" * 6)
    assert "/" in com_barra
    linha = '{"id": "' + com_barra.replace("/", "\\/") + '"}'
    assert json.loads(linha)["id"] == com_barra
    preparar_repo(tmp_path)
    (tmp_path / "cassete.json").write_text(linha + "\n", encoding="utf-8")
    assert sorted(achados(tmp_path)) == [
        "cassete.json:1: WAMID com telefone",
        "cassete.json:1: WAMID real",
    ]


def test_telefone_com_escape_json_e_barrado(tmp_path: Path) -> None:
    linha = '{"from": "' + _escapar("+" + WA_ID, range(0, 4)) + '"}'
    assert json.loads(linha)["from"] == "+" + WA_ID
    preparar_repo(tmp_path)
    (tmp_path / "cassete.json").write_text(linha + "\n", encoding="utf-8")
    assert achados(tmp_path) == ["cassete.json:1: wa_id/telefone BR compacto"]


def test_escape_json_nao_duplica_achado_da_linha_bruta(tmp_path: Path) -> None:
    preparar_repo(tmp_path)
    linha = '{"id": "' + WAMID_COM_TELEFONE + '", "nota": "\\u00e9"}'
    (tmp_path / "cassete.json").write_text(linha + "\n", encoding="utf-8")
    assert sorted(achados(tmp_path)) == [
        "cassete.json:1: WAMID com telefone",
        "cassete.json:1: WAMID real",
    ]


@pytest.mark.parametrize("sintetico", ["wamid.ficticio-0001", "wamid.SINTETICO-0001"])
def test_wamid_sintetico_escapado_segue_permitido(tmp_path: Path, sintetico: str) -> None:
    preparar_repo(tmp_path)
    (tmp_path / "cassete.json").write_text(
        '{"id": "' + _escapar(sintetico) + '"}\n', encoding="utf-8"
    )
    assert achados(tmp_path) == []
