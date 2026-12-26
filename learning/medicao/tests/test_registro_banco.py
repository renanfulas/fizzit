"""Registro de fatos de medição no Postgres (X1.4; contrato medição v1, ADR-37, ADR-42)."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import ConfigDict, TypeAdapter, ValidationError
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from contracts.conta import TenantContext
from contracts.examples import medicao as exemplos
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.medicao import CONTA, OUTRA_CONTA, casos_de_contrato
from contracts.medicao import (
    FatoDeMedicao,
    GrupoDivergente,
    OrigemReutilizada,
    RegistroDeFatos,
    ResultadoDoRegistro,
)
from learning.medicao.registro import RegistroDeFatosPostgres

pytestmark = pytest.mark.banco

_FATO: TypeAdapter[FatoDeMedicao] = TypeAdapter(
    FatoDeMedicao, config=ConfigDict(hide_input_in_errors=True)
)
INICIO = datetime(2027, 1, 1, tzinfo=UTC)
FIM = datetime(2027, 2, 1, tzinfo=UTC)
TABELAS = ("medicao_conversas", "medicao_fatos")


def _fato(dados: dict[str, Any], **mudancas: Any) -> FatoDeMedicao:
    return _FATO.validate_python({**dados, **mudancas})


def _contar(engine: Engine, conta: str, tabela: str) -> int:
    with engine.begin() as con:
        con.execute(text("SELECT set_config('app.tenant_id', :c, true)"), {"c": conta})
        total = con.execute(text(f"SELECT count(*) FROM learning.{tabela}")).scalar_one()
    return int(total)


class _ComContagem(RegistroDeFatosPostgres):
    """O registro real mais a contagem que o ensaio do contrato lê."""

    def __init__(self, engine: Engine) -> None:
        super().__init__(engine)
        self.engine = engine

    def total(self, contexto: TenantContext) -> int:
        return _contar(self.engine, contexto.tenant_id, "medicao_fatos")


@pytest.fixture
def registro(engine_medicao: Engine) -> _ComContagem:
    return _ComContagem(engine_medicao)


@pytest.mark.parametrize("caso", casos_de_contrato(), ids=lambda c: c.nome)
def test_cumpre_o_contrato(caso: CasoDeContrato, registro: _ComContagem) -> None:
    caso.verificar(caso.executar(registro))


def test_e_um_registro_de_fatos(registro: _ComContagem) -> None:
    assert isinstance(registro, RegistroDeFatos)


@pytest.mark.parametrize("dados", exemplos.FATOS, ids=lambda d: d["tipo"])
def test_cada_tipo_volta_igual_e_a_repeticao_nao_conta(
    dados: dict[str, Any], registro: _ComContagem
) -> None:
    fato = _fato(dados)
    assert registro.registrar(CONTA, fato) is ResultadoDoRegistro.REGISTRADO
    assert registro.registrar(CONTA, fato) is ResultadoDoRegistro.REPETIDO
    assert registro.fatos(CONTA, desde=INICIO, ate=FIM) == [fato]


def test_mesmo_instante_em_outro_fuso_e_o_mesmo_fato(registro: _ComContagem) -> None:
    fato = _fato(exemplos.ATRIBUIDA)
    registro.registrar(CONTA, fato)
    deslocado = fato.ocorrido_em.astimezone(timezone(timedelta(hours=-3)))
    mesmo = fato.model_copy(update={"ocorrido_em": deslocado})
    assert registro.registrar(CONTA, mesmo) is ResultadoDoRegistro.REPETIDO


@pytest.mark.parametrize(
    "mudanca",
    [
        {"ocorrido_em": "2027-01-15T12:00:00.000001Z"},
        {"versoes": {**exemplos.ATRIBUIDA["versoes"], "prompt": "prompt-0003"}},
    ],
    ids=["instante", "versao"],
)
def test_mesma_origem_com_outro_conteudo_e_recusada(
    mudanca: dict[str, Any], registro: _ComContagem
) -> None:
    registro.registrar(CONTA, _fato(exemplos.ATRIBUIDA))
    with pytest.raises(OrigemReutilizada):
        registro.registrar(CONTA, _fato(exemplos.ATRIBUIDA, **mudanca))


def test_grupo_fica_apos_reiniciar(registro: _ComContagem) -> None:
    registro.registrar(CONTA, _fato(exemplos.ATRIBUIDA))
    novo = RegistroDeFatosPostgres(registro.engine)
    with pytest.raises(GrupoDivergente):
        novo.registrar(CONTA, _fato(exemplos.ELEGIVEL_SEM_EXIBIR))


def test_fato_recusado_nao_fixa_grupo(registro: _ComContagem) -> None:
    outra_conversa = "0c000000-0000-4000-8000-00000000000b"
    registro.registrar(CONTA, _fato(exemplos.ATRIBUIDA))
    with pytest.raises(OrigemReutilizada):
        registro.registrar(CONTA, _fato(exemplos.ATRIBUIDA, conversa=outra_conversa))
    assert _contar(registro.engine, CONTA.tenant_id, "medicao_conversas") == 1
    sem = _fato(exemplos.ELEGIVEL_SEM_EXIBIR, conversa=outra_conversa)
    assert registro.registrar(CONTA, sem) is ResultadoDoRegistro.REGISTRADO


def test_concorrencia_com_conteudos_diferentes_grava_um(registro: _ComContagem) -> None:
    fatos = [
        _fato(exemplos.ATRIBUIDA, conversa=f"0c000000-0000-4000-8000-{n:012}") for n in range(8)
    ]

    def tentar(fato: FatoDeMedicao) -> object:
        try:
            return registro.registrar(CONTA, fato)
        except OrigemReutilizada:
            return OrigemReutilizada

    with ThreadPoolExecutor(8) as executor:
        saidas = list(executor.map(tentar, fatos))
    assert saidas.count(ResultadoDoRegistro.REGISTRADO) == 1
    assert saidas.count(OrigemReutilizada) == 7
    for tabela in TABELAS:
        assert _contar(registro.engine, CONTA.tenant_id, tabela) == 1


def test_primeiros_fatos_de_uma_conversa_ao_mesmo_tempo(registro: _ComContagem) -> None:
    """A corrida na chave do grupo não vira erro. Repete muito: a falha é rara."""
    largada = threading.Barrier(8, timeout=30)

    def registrar(fato: FatoDeMedicao) -> ResultadoDoRegistro:
        largada.wait()
        return registro.registrar(CONTA, fato)

    with ThreadPoolExecutor(8) as executor:
        for rodada in range(200):
            numero = f"{rodada:012}"
            fato = _fato(
                exemplos.ATRIBUIDA,
                conversa=f"0d000000-0000-4000-8000-{numero}",
                origem=f"0e000000-0000-4000-8000-{numero}",
            )
            saidas = list(executor.map(registrar, [fato] * 8))
            assert saidas.count(ResultadoDoRegistro.REGISTRADO) == 1


def test_conta_so_ve_os_proprios_fatos(registro: _ComContagem) -> None:
    registro.registrar(CONTA, _fato(exemplos.ATRIBUIDA))
    assert registro.fatos(OUTRA_CONTA, desde=INICIO, ate=FIM) == []
    for tabela in TABELAS:
        assert _contar(registro.engine, OUTRA_CONTA.tenant_id, tabela) == 0


def test_banco_recusa_escrever_em_outra_conta(registro: _ComContagem) -> None:
    with pytest.raises(DBAPIError, match="row-level security"), registro.engine.begin() as con:
        con.execute(text("SELECT set_config('app.tenant_id', 'conta-bbbbbbbbbbbbbbbbr', true)"))
        con.execute(
            text(
                "INSERT INTO learning.medicao_conversas (tenant_id, conversa, grupo) VALUES "
                "('conta-aaaaaaaaaaaaaaaag', '0c000000-0000-4000-8000-00000000000a',"
                " 'com_sugestao')"
            )
        )


@pytest.mark.parametrize("coluna", ["configuracao", "modelo", "prompt", "versao_do_pack"])
@pytest.mark.parametrize("valor", ["v0000000000", "wamid.ficticio-0001", "WAMID.ficticio-0001"])
def test_banco_recusa_a_versao_que_o_contrato_recusa(
    coluna: str, valor: str, registro: _ComContagem
) -> None:
    with pytest.raises(ValidationError):
        _fato(exemplos.ATRIBUIDA, versoes={**exemplos.ATRIBUIDA["versoes"], coluna: valor})
    registro.registrar(CONTA, _fato(exemplos.ATRIBUIDA))
    lidas = (
        "tenant_id, tipo, esquema, conversa, grupo, configuracao, modelo, prompt, pack, "
        "versao_do_pack, ocorrido_em"
    )

    def copiar(gravadas: str) -> None:
        with registro.engine.begin() as con:
            con.execute(
                text("SELECT set_config('app.tenant_id', :c, true)"), {"c": CONTA.tenant_id}
            )
            con.execute(
                text(
                    f"INSERT INTO learning.medicao_fatos (origem, {lidas}) "
                    f"SELECT gen_random_uuid(), {gravadas} FROM learning.medicao_fatos LIMIT 1"
                ),
                {"v": valor} if ":v" in gravadas else {},
            )

    copiar(lidas)
    with pytest.raises(DBAPIError, match="versao_sem_contato"):
        copiar(lidas.replace(f" {coluna},", " :v,", 1))
    assert registro.total(CONTA) == 2


@pytest.mark.parametrize("tabela", TABELAS)
def test_consulta_sem_conta_falha(tabela: str, registro: _ComContagem) -> None:
    registro.registrar(CONTA, _fato(exemplos.ATRIBUIDA))
    with pytest.raises(DBAPIError), registro.engine.begin() as con:
        con.execute(text(f"SELECT count(*) FROM learning.{tabela}"))


def test_leitura_traz_a_conversa_inteira_de_quem_teve_fato_no_periodo(
    registro: _ComContagem,
) -> None:
    antes = _fato(exemplos.ATRIBUIDA, ocorrido_em="2026-12-31T23:00:00Z")
    dentro = _fato(exemplos.ENCERRADA)
    fora = _fato(
        exemplos.ATRIBUIDA,
        origem="0f000000-0000-4000-8000-000000000099",
        conversa="0c000000-0000-4000-8000-000000000099",
        ocorrido_em="2027-03-01T00:00:00Z",
    )
    for fato in (dentro, antes, fora):
        registro.registrar(CONTA, fato)
    assert registro.fatos(CONTA, desde=INICIO, ate=FIM) == [antes, dentro]


def test_periodo_sem_fuso_e_recusado(registro: _ComContagem) -> None:
    with pytest.raises(ValueError, match="fuso"):
        registro.fatos(CONTA, desde=datetime(2027, 1, 1), ate=FIM)


def test_tabelas_do_learning_tem_rls_forcada_chave_por_conta_e_classe(
    engine_medicao: Engine,
) -> None:
    politica = "(tenant_id = learning.conta_atual())"
    with engine_medicao.connect() as con:
        tabelas = con.execute(
            text(
                "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, c.oid "
                "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'learning' AND c.relkind IN ('r', 'p') ORDER BY 1"
            )
        ).all()
        assert [t[0] for t in tabelas] == list(TABELAS)
        for nome, ligada, forcada, oid in tabelas:
            assert ligada and forcada, f"learning.{nome} sem ENABLE/FORCE ROW LEVEL SECURITY"
            politicas = con.execute(
                text(
                    "SELECT cmd, permissive, qual, with_check FROM pg_policies "
                    "WHERE schemaname = 'learning' AND tablename = :t"
                ),
                {"t": nome},
            ).all()
            assert [tuple(p) for p in politicas] == [("ALL", "PERMISSIVE", politica, politica)]
            primeiras = con.execute(
                text(
                    "SELECT (SELECT a.attname FROM pg_attribute a WHERE a.attrelid = i.indrelid "
                    "AND a.attnum = i.indkey[0]) FROM pg_index i WHERE i.indrelid = :o"
                ),
                {"o": oid},
            ).scalars()
            assert set(primeiras) == {"tenant_id"}
            colunas = con.execute(
                text(
                    "SELECT a.attname, col_description(a.attrelid, a.attnum) FROM pg_attribute a "
                    "WHERE a.attrelid = :o AND a.attnum > 0 AND NOT a.attisdropped"
                ),
                {"o": oid},
            ).all()
            for coluna, comentario in colunas:
                assert comentario in ("classe:publica", "classe:interna"), f"{nome}.{coluna}"


@pytest.mark.parametrize("tabela", TABELAS)
def test_tabelas_exigem_o_formato_do_id_de_conta(tabela: str, engine_medicao_admin: Engine) -> None:
    with engine_medicao_admin.connect() as con:
        regra = con.execute(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = to_regclass(:t) AND conname = :n"
            ),
            {"t": f"learning.{tabela}", "n": f"{tabela}_formato_do_id"},
        ).scalar_one()
    assert "conta-[0-9a-hjkmnp-tv-z]{17}" in regra


def test_banco_recusa_id_no_formato_antigo(engine_medicao_admin: Engine) -> None:
    insere = text(
        "INSERT INTO learning.medicao_conversas (tenant_id, conversa, grupo) VALUES "
        "('empresa-aaaa', '0c000000-0000-4000-8000-00000000000a', 'com_sugestao')"
    )
    recusa = pytest.raises(DBAPIError, match="medicao_conversas_formato_do_id")
    with engine_medicao_admin.connect() as con, recusa:
        con.execute(insere)
