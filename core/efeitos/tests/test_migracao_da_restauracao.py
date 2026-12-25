"""A migração do marcador da restauração (#137) preenche as linhas que já existiam.

O dono das tabelas obedece à RLS forçada: um `UPDATE` na migração não alcançaria linha nenhuma e
passaria calado. O teste desfaz as colunas, insere linhas antigas e aplica o arquivo como o dono,
tudo numa transação que é desfeita no fim.
"""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, text

from core.conftest import DONO, MIGRATIONS
from core.efeitos.tests.apoio import A, B

pytestmark = pytest.mark.banco

ARQUIVO = MIGRATIONS / "202612250100_claude_efeitos_restauracao.sql"
ANTIGAS = {
    # origem: (motivo, estado, veio da restauração)
    "o-restauracao": ("restauracao", "desconhecida", True),
    "o-nao-efetivada": ("restauracao_nao_efetivada", "escalada", True),
    "o-pendente": (None, "pendente", False),
    "o-recusado": ("recusado", "falhou", False),
    "o-duvida": (None, "desconhecida", False),
}


def test_linhas_antigas_ganham_o_marcador_e_a_trava_ganha_o_id(
    banco: Engine, engine_admin: Engine
) -> None:
    con = engine_admin.execution_options(isolation_level="READ COMMITTED").connect()
    with con, con.begin() as desfeita:
        for tabela, coluna in (
            ("efeitos_operacao", "da_restauracao"),
            ("efeitos_trava", "restauracao_id"),
            ("efeitos_marca", "geracao_do_diario"),
        ):
            con.execute(text(f"ALTER TABLE core.{tabela} DROP COLUMN {coluna} CASCADE"))
        for conta in (A, B):
            for origem, (motivo, estado, _) in ANTIGAS.items():
                con.execute(
                    text(
                        "INSERT INTO core.efeitos_operacao (tenant_id, id, origem, acao, classe, "
                        "agregado_tipo, agregado_id, revisao, versao, precondicoes, "
                        "chave_idempotencia, carga_cifrada, estado, motivo, "
                        "prazo_de_reconciliacao) VALUES (:t, gen_random_uuid(), "
                        ":o, 'enviar', 'transacional', 'pedido', gen_random_uuid(), 0, 0, '{}', "
                        ":k, 'x', :e, :m, "
                        "CASE WHEN :e IN ('desconhecida', 'escalada') THEN now() END)"
                    ),
                    {"t": conta, "o": origem, "k": f"{conta}-{origem}", "e": estado, "m": motivo},
                )
        con.execute(
            text(
                "INSERT INTO core.efeitos_trava (tenant_id, motivo) "
                "VALUES (:a, 'restauracao'), (:b, 'incidente')"
            ),
            {"a": A, "b": B},
        )

        con.execute(text(f'SET LOCAL ROLE "{DONO}"'))
        con.exec_driver_sql(ARQUIVO.read_text(encoding="utf-8"))
        con.execute(text("RESET ROLE"))

        for conta in (A, B):
            marcadas = con.execute(
                text("SELECT origem, da_restauracao FROM core.efeitos_operacao WHERE tenant_id=:t"),
                {"t": conta},
            ).all()
            assert {str(o): bool(d) for o, d in marcadas} == {o: v[2] for o, v in ANTIGAS.items()}
        travas = con.execute(
            text("SELECT motivo, restauracao_id IS NOT NULL FROM core.efeitos_trava")
        ).all()
        assert {str(m): bool(tem) for m, tem in travas} == {"restauracao": True, "incidente": False}
        desfeita.rollback()
