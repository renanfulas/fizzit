"""O schema da medição pelo preparo da instalação (C1.9)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import ProgrammingError

from bootstrap.atendimento.preparo import preparar_medicao
from contracts.conta import TenantContext
from contracts.medicao import (
    ConversaAtribuida,
    GrupoDaConversa,
    ResultadoDoRegistro,
    VersoesDoCopiloto,
)
from learning.medicao.registro import RegistroDeFatosPostgres

pytestmark = pytest.mark.banco

CONTA = "conta-aaaaaaaaaaaaaaaag"


@pytest.fixture
def medicao(engine_app: Engine, engine_admin: Engine, papel_app: str) -> Iterator[Engine]:
    with engine_admin.connect() as con:
        con.execute(text("DROP SCHEMA IF EXISTS learning CASCADE"))
        con.execute(text('CREATE SCHEMA learning AUTHORIZATION "fizzit_owner"'))
        con.execute(text('SET ROLE "fizzit_owner"'))
        preparar_medicao(con, papel_app=papel_app)
        preparar_medicao(con, papel_app=papel_app)  # repetir não muda nada
        con.execute(text("RESET ROLE"))
    yield engine_app
    with engine_admin.connect() as con:
        con.execute(text("DROP SCHEMA learning CASCADE"))


def test_o_fato_entra_e_a_aplicacao_nao_apaga(medicao: Engine) -> None:
    fato = ConversaAtribuida(
        tenant_id=CONTA,
        origem=str(uuid.uuid4()),
        conversa=str(uuid.uuid4()),
        grupo=GrupoDaConversa.SEM_SUGESTAO,
        versoes=VersoesDoCopiloto(
            configuracao="v1",
            modelo="modelo-ficticio-20260101",
            prompt="p1",
            pack="restaurante",
            versao_do_pack="0.1.0",
        ),
        ocorrido_em=datetime.now(UTC),
    )
    registro = RegistroDeFatosPostgres(medicao)
    contexto = TenantContext(tenant_id=CONTA, fuso_horario="America/Sao_Paulo")
    assert registro.registrar(contexto, fato) is ResultadoDoRegistro.REGISTRADO
    for comando in ("DELETE FROM learning.medicao_fatos", "DELETE FROM learning.base_migracoes"):
        with pytest.raises(ProgrammingError, match="permission denied"), medicao.begin() as con:
            # Sem a conta, o planejador para antes na política; o que se testa é o privilégio.
            con.execute(text("SELECT set_config('app.tenant_id', :c, true)"), {"c": CONTA})
            con.execute(text(comando))
