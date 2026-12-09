"""O repositório é open source: nenhum arquivo versionado pode carregar dado de cliente ou pessoa.

Barra padrões genéricos (e-mail, telefone, CPF, CNPJ, tokens, links privados, caminhos de máquina)
e, se existir, a lista local `.termos-proibidos.local.txt` (fora do git) com nomes reais que cada
pessoa não quer ver no repo, um termo por linha.
"""

from __future__ import annotations

import re
import subprocess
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

PADROES: dict[str, re.Pattern[str]] = {
    "e-mail": re.compile(r"[\w.+-]+@([\w-]+\.)+[a-z]{2,}", re.IGNORECASE),
    "telefone BR": re.compile(r"(\+?55\s?)?\(?\b\d{2}\)?\s?9\d{4}[-\s]?\d{4}\b"),
    "CPF": re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b"),
    "CNPJ": re.compile(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b"),
    "token de API": re.compile(
        r"\b(sk-[A-Za-z0-9_-]{20,}|sk-ant-[A-Za-z0-9_-]{10,}|gh[pousr]_[A-Za-z0-9]{20,}"
        r"|AKIA[0-9A-Z]{16}|xox[abpr]-[A-Za-z0-9-]{10,})"
    ),
    "link privado de artefato": re.compile(r"claude\.ai/(code/)?artifact/", re.IGNORECASE),
    "caminho de máquina": re.compile(r"\b[A-Za-z]:[\\/]\w|/home/\w+/|/Users/\w+/"),
    "chave privada": re.compile(
        r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----"
    ),
}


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
            for nome, padrao in PADROES.items():
                for achado in padrao.finditer(linha):
                    if (
                        nome == "e-mail"
                        and achado.group(0).lower().rsplit("@", 1)[1] in DOMINIOS_DE_EXEMPLO
                    ):
                        continue
                    resultado.append(f"{relativo}:{numero}: {nome}")
            for termo in termos:
                if termo.search(linha):
                    resultado.append(f"{relativo}:{numero}: termo da lista local")
    return resultado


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
