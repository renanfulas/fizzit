"""Banco isolado por execução (`scripts/banco_teste.py`, ADR-83).

Os testes puros fixam o nome e as recusas; os testes `banco` provam que duas execuções
simultâneas ganham bancos distintos, que os papéis globais aguentam a corrida e que a varredura
só apaga banco órfão, nunca o de uma execução viva.
"""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import banco_teste  # noqa: E402

APP = "postgresql://fizzit_app:troque-aqui@localhost:55432/fizzit_test"
ADMIN = "postgresql://postgres:troque-aqui@localhost:55432/fizzit_test"


def test_nome_isolado_deriva_do_banco_configurado_e_termina_em_test() -> None:
    sufixo = banco_teste.sufixo_da_execucao("gw3", base="execucao1")
    assert sufixo == "execucao1_gw3"
    assert banco_teste.nome_isolado("fizzit_test", sufixo) == "fizzit_test_iso_execucao1_gw3_test"


def test_sufixo_sem_variavel_usa_pid_e_muda_a_cada_execucao(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(banco_teste.VARIAVEL_ISOLAMENTO, raising=False)
    primeiro = banco_teste.sufixo_da_execucao(None)
    segundo = banco_teste.sufixo_da_execucao(None)
    assert primeiro.startswith(f"p{os.getpid()}")
    assert primeiro != segundo


@pytest.mark.parametrize("base", ["com espaço", "a;drop", "x" * 30, "ÇÃ"])
def test_sufixo_fora_do_formato_e_recusado(base: str) -> None:
    with pytest.raises(banco_teste.ConfiguracaoInvalida):
        banco_teste.sufixo_da_execucao(None, base=base)


def test_nome_longo_demais_e_recusado() -> None:
    with pytest.raises(banco_teste.ConfiguracaoInvalida):
        banco_teste.nome_isolado("b" * 40, "s" * 20)


@pytest.mark.parametrize(
    ("app", "admin"),
    [
        (APP.replace("fizzit_test", "fizzit"), ADMIN),
        (APP, ADMIN.replace("fizzit_test", "producao")),
        (APP, ADMIN.replace("fizzit_test", "outro_test")),
        (APP, ADMIN.replace("55432", "55433")),
    ],
)
def test_urls_fora_de_teste_ou_divergentes_sao_recusadas(app: str, admin: str) -> None:
    with pytest.raises(banco_teste.ConfiguracaoInvalida):
        banco_teste.validar_urls(app, admin)


def test_url_isolada_troca_so_o_banco() -> None:
    url = banco_teste.trocar_banco(APP, "fizzit_test_iso_x_test")
    assert url == "postgresql://fizzit_app:troque-aqui@localhost:55432/fizzit_test_iso_x_test"


# --- Postgres real ---------------------------------------------------------------------------


@pytest.fixture
def urls_base(banco_isolado: banco_teste.BancoIsolado) -> tuple[str, str]:
    """URLs configuradas (o `banco_isolado` só garante variável presente e servidor de pé)."""
    return (
        os.environ[banco_teste.VARIAVEL_APP],
        os.environ[banco_teste.VARIAVEL_ADMIN],
    )


@pytest.fixture
def criados() -> Iterator[list[banco_teste.BancoIsolado]]:
    lista: list[banco_teste.BancoIsolado] = []
    yield lista
    for banco in lista:
        banco.remover()


def _existe(admin_url: str, nome: str) -> bool:
    with psycopg.connect(banco_teste.para_psycopg(admin_url), autocommit=True) as con:
        return (
            con.execute("SELECT 1 FROM pg_database WHERE datname = %s", (nome,)).fetchone()
            is not None
        )


def _sufixo(rotulo: str) -> str:
    return banco_teste.sufixo_da_execucao(None, base=f"t{os.getpid()}{rotulo}")


@pytest.mark.banco
def test_execucoes_simultaneas_ganham_bancos_distintos(
    urls_base: tuple[str, str], criados: list[banco_teste.BancoIsolado]
) -> None:
    app_url, admin_url = urls_base
    erros: list[BaseException] = []

    def criar(rotulo: str) -> None:
        try:
            criados.append(banco_teste.BancoIsolado.criar(app_url, admin_url, _sufixo(rotulo)))
        except BaseException as erro:  # a corrida tem de aparecer no teste
            erros.append(erro)

    linhas = [threading.Thread(target=criar, args=(f"c{i}",)) for i in range(4)]
    for linha in linhas:
        linha.start()
    for linha in linhas:
        linha.join()
    assert erros == []
    assert len({b.nome for b in criados}) == 4
    # Um schema criado num banco isolado não aparece no outro.
    with psycopg.connect(banco_teste.para_psycopg(criados[0].admin_url), autocommit=True) as con:
        con.execute("CREATE SCHEMA core")
    with psycopg.connect(banco_teste.para_psycopg(criados[1].admin_url), autocommit=True) as con:
        assert con.execute("SELECT 1 FROM pg_namespace WHERE nspname = 'core'").fetchone() is None
    # Os papéis globais continuam sem privilégio que pule a RLS.
    with psycopg.connect(banco_teste.para_psycopg(admin_url), autocommit=True) as con:
        linhas_papel = con.execute(
            "SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = ANY(%s)",
            (["fizzit_app", "fizzit_controle", *banco_teste.PAPEIS_SEM_LOGIN],),
        ).fetchall()
    assert len(linhas_papel) == 5
    assert all(not s and not b for _, s, b in linhas_papel)


@pytest.mark.banco
def test_varredura_apaga_so_o_orfao(
    urls_base: tuple[str, str], criados: list[banco_teste.BancoIsolado]
) -> None:
    app_url, admin_url = urls_base
    vivo = banco_teste.BancoIsolado.criar(app_url, admin_url, _sufixo("vivo"))
    criados.append(vivo)
    orfao = banco_teste.BancoIsolado.criar(app_url, admin_url, _sufixo("orfao"))
    criados.append(orfao)
    # Execução que morreu sem limpar: a guarda fecha e o banco fica.
    assert orfao._guarda is not None
    orfao._guarda.close()

    apagados, em_uso = banco_teste.varrer_orfaos(admin_url)

    # Outra execução simultânea pode varrer o órfão antes; o que importa é ele sumir.
    assert vivo.nome in em_uso
    assert vivo.nome not in apagados
    assert _existe(admin_url, vivo.nome)
    assert not _existe(admin_url, orfao.nome)
    # O banco configurado nunca entra na varredura.
    assert banco_teste.banco_da_url(admin_url) not in apagados + em_uso


@pytest.mark.banco
def test_remover_apaga_mesmo_com_conexao_esquecida(
    urls_base: tuple[str, str], criados: list[banco_teste.BancoIsolado]
) -> None:
    app_url, admin_url = urls_base
    banco = banco_teste.BancoIsolado.criar(app_url, admin_url, _sufixo("esquecida"))
    criados.append(banco)
    esquecida = psycopg.connect(banco_teste.para_psycopg(banco.app_url), autocommit=True)
    try:
        banco.remover()
    finally:
        esquecida.close()
    assert not _existe(admin_url, banco.nome)
    banco.remover()  # idempotente


@pytest.mark.banco
def test_mesmo_isolamento_em_uso_nao_derruba_a_outra_execucao(
    urls_base: tuple[str, str], criados: list[banco_teste.BancoIsolado]
) -> None:
    app_url, admin_url = urls_base
    sufixo = _sufixo("repetido")
    primeira = banco_teste.BancoIsolado.criar(app_url, admin_url, sufixo)
    criados.append(primeira)
    with pytest.raises(banco_teste.BancoEmUso):
        banco_teste.BancoIsolado.criar(app_url, admin_url, sufixo)
    assert primeira._guarda is not None
    assert primeira._guarda.execute("SELECT 1").fetchone() == (1,)
