"""O repositório é open source: nenhum arquivo versionado pode carregar dado de cliente ou pessoa.

Barra padrões genéricos (e-mail, telefone, CPF, CNPJ, tokens, links privados, caminhos de máquina)
e, se existir, a lista local `.termos-proibidos.local.txt` (fora do git) com nomes reais que cada
pessoa não quer ver no repo, um termo por linha.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
LISTA_LOCAL = RAIZ / ".termos-proibidos.local.txt"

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
