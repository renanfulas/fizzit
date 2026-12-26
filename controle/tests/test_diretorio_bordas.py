"""Bordas do diretório de rotas: conta reservada, célula, comparação exata e SQL por mensagem."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import DBAPIError

from contracts.canal import CanalRef
from contracts.fakes.rotas import origem_ficticia
from contracts.rotas import CanalInvalido, ContaDesconhecida, ReatribuicaoDesabilitada

pytestmark = pytest.mark.banco

CANAL_A = CanalRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="canal-0001")
RESERVADO = CanalRef(tenant_id="quarentena-celula-0001", id="canal-0001")


def test_vincular_conta_reservada_da_quarentena_e_recusado(
    novo_diretorio: Callable[..., Any], engine_admin_controle: Engine
) -> None:
    from controle.api import ContaReservada

    diretorio = novo_diretorio()
    origem = origem_ficticia("inbox-0001")
    with pytest.raises(ContaReservada) as erro:
        diretorio.vincular(origem, RESERVADO)
    assert isinstance(erro.value, CanalInvalido)
    assert "quarentena-celula" not in str(erro.value)
    assert diretorio.resolver(origem) == ContaDesconhecida(origem=origem)
    # O banco também recusa, para quem gravar por outro caminho.
    with pytest.raises(DBAPIError), engine_admin_controle.connect() as con:
        con.execute(
            text("INSERT INTO controle.celula (id) VALUES ('celula-0001') ON CONFLICT DO NOTHING")
        )
        con.execute(
            text(
                "INSERT INTO controle.conta (tenant_id, celula) "
                "VALUES ('quarentena-celula-0001', 'celula-0001')"
            )
        )


def test_celula_fora_do_formato(engine_controle: Callable[[], Engine]) -> None:
    from controle.api import Diretorio

    for celula in ("", "celula 0001", "c" * 129, "célula"):
        with pytest.raises(ValueError):
            Diretorio(engine_controle(), celula=celula)


def test_conta_em_outra_celula_nao_troca_de_celula(novo_diretorio: Callable[..., Any]) -> None:
    from controle.api import CelulaDivergente

    novo_diretorio("celula-0001").vincular(origem_ficticia("inbox-0001"), CANAL_A)
    outra = novo_diretorio("celula-0002")
    with pytest.raises(ReatribuicaoDesabilitada) as erro:
        outra.vincular(origem_ficticia("inbox-0002"), CANAL_A)
    assert isinstance(erro.value, CelulaDivergente)
    assert outra.resolver(origem_ficticia("inbox-0002")) == ContaDesconhecida(
        origem=origem_ficticia("inbox-0002")
    )


def test_celula_so_carrega_os_proprios_vinculos(
    novo_diretorio: Callable[..., Any], engine_admin_controle: Engine
) -> None:
    novo_diretorio("celula-0001").vincular(origem_ficticia("inbox-0001"), CANAL_A)
    outra = novo_diretorio("celula-0002")
    origem = origem_ficticia("inbox-0001")
    assert outra.resolver(origem) == ContaDesconhecida(origem=origem)
    # Na outra célula, a mesma origem não pode ser vinculada: a unicidade é global.
    with pytest.raises(ReatribuicaoDesabilitada):
        outra.vincular(origem, CanalRef(tenant_id="conta-bbbbbbbbbbbbbbbbr", id="canal-0001"))
    # A recusa desfaz a transação inteira: a conta nova não ficou cadastrada.
    with engine_admin_controle.connect() as con:
        contas = con.execute(text("SELECT tenant_id FROM controle.conta ORDER BY 1")).all()
    assert [c[0] for c in contas] == ["conta-aaaaaaaaaaaaaaaag"]


def test_origem_que_difere_por_espaco_unicode_ou_pontuacao_e_outra(
    novo_diretorio: Callable[..., Any],
) -> None:
    diretorio = novo_diretorio()
    criada = diretorio.vincular(origem_ficticia("inbox-0001"), CANAL_A)
    for variante in ("inbox-0001.", "inbox_0001", "inbox-00001", "Inbox-0001"):
        outra = diretorio.vincular(
            origem_ficticia(variante),
            CanalRef(tenant_id="conta-bbbbbbbbbbbbbbbbr", id="canal-0001"),
        )
        assert outra.vinculo != criada.vinculo


def test_resolver_em_massa_nao_toca_o_banco(
    novo_diretorio: Callable[..., Any], engine_controle: Callable[[], Engine]
) -> None:
    from controle.api import Diretorio

    provisionamento = novo_diretorio()
    for i in range(200):
        provisionamento.vincular(origem_ficticia(f"inbox-{i:04d}"), CANAL_A)
    engine = engine_controle()
    comandos: list[str] = []
    celula = Diretorio(engine, celula="celula-0001")
    event.listen(engine, "before_cursor_execute", lambda *a: comandos.append(str(a[2])))
    for i in range(400):
        celula.resolver(origem_ficticia(f"inbox-{i:04d}"))
    assert comandos == []
    celula.recarregar()
    assert len(comandos) == 1, "a renovação em lote deve ser uma consulta só"


def test_commit_que_falha_nao_deixa_rota_na_copia_local(
    limpar_controle: Callable[[], None],
    engine_controle: Callable[[], Engine],
    engine_admin_controle: Engine,
) -> None:
    from controle.api import Diretorio

    engine = engine_controle()
    diretorio = Diretorio(engine, celula="celula-0001")
    origem = origem_ficticia("inbox-0001")

    def falhar(_conexao: object) -> None:
        raise RuntimeError("commit recusado no teste")

    event.listen(engine, "commit", falhar)
    try:
        with pytest.raises(RuntimeError):
            diretorio.vincular(origem, CANAL_A)
    finally:
        event.remove(engine, "commit", falhar)
    with engine_admin_controle.connect() as con:
        assert con.execute(text("SELECT count(*) FROM controle.vinculo")).scalar_one() == 0
    # A cópia local não aprendeu a rota que o banco não confirmou.
    assert diretorio.resolver(origem) == ContaDesconhecida(origem=origem)
    # Depois de um commit bom, resolve.
    rota = diretorio.vincular(origem, CANAL_A)
    assert diretorio.resolver(origem) == rota


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE controle.vinculo SET geracao = 2",
        "DELETE FROM controle.vinculo",
        "TRUNCATE controle.vinculo",
    ],
    ids=["altera", "apaga", "trunca"],
)
def test_papel_da_aplicacao_nao_altera_nem_apaga_vinculo(
    engine_controle: Callable[[], Engine], sql: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"), engine_controle().begin() as con:
        con.execute(text(sql))
