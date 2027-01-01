"""Aceite da C2.6: link assinado de uso único para o detalhe do pedido (ADR-74, ADR-92)."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import sleep
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, text

from core.autorizacao import api as autorizacao
from core.autorizacao.api import Escopo, Papel
from core.base.api import EXPRESSAO_DA_POLITICA, colunas_sem_classe, criar_engine, transacao
from core.envio.api import DestinoDoLink, LinksDaEquipe
from core.organizacao import api as organizacao

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
AGORA = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)
VALIDADE = AGORA + timedelta(minutes=10)
LINKS = LinksDaEquipe(b"segredo-ficticio-so-dos-testes-do-link!!")


@dataclass
class Mundo:
    destino: DestinoDoLink
    titular: uuid.UUID
    atendente: uuid.UUID
    colega: uuid.UUID
    de_outra_loja: uuid.UUID
    cracha_do_atendente: uuid.UUID


def _mundo(engine: Engine, conta: str = A) -> Mundo:
    with transacao(engine, conta) as tx:
        empresa = organizacao.criar_empresa(tx, "Empresa Teste")
        loja = organizacao.criar_loja(tx, empresa, "Loja 1", "America/Sao_Paulo")
        outra = organizacao.criar_loja(tx, empresa, "Loja 2", "America/Sao_Paulo")
        titular = uuid.uuid4()
        autorizacao.criar_titular_da_conta(tx, titular)
        atendente, colega, de_outra_loja = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        cracha = autorizacao.conceder_cracha(
            tx, titular, atendente, Papel.ATENDENTE, Escopo.loja(loja)
        )
        autorizacao.conceder_cracha(tx, titular, colega, Papel.ATENDENTE, Escopo.loja(loja))
        autorizacao.conceder_cracha(tx, titular, de_outra_loja, Papel.ATENDENTE, Escopo.loja(outra))
    destino = DestinoDoLink(loja_id=loja, pedido_id=f"pedido-{uuid.uuid4()}")
    return Mundo(destino, titular, atendente, colega, de_outra_loja, cracha)


def _emitir(engine: Engine, m: Mundo, conta: str = A) -> str:
    with transacao(engine, conta) as tx:
        emitido = LINKS.emitir(tx, m.destino, m.atendente, agora=AGORA, expira_em=VALIDADE)
    assert emitido is not None
    return emitido.token


def _abrir(
    engine: Engine,
    token: str,
    pessoa: uuid.UUID,
    *,
    conta: str = A,
    agora: datetime = AGORA,
    links: LinksDaEquipe = LINKS,
) -> DestinoDoLink | None:
    with transacao(engine, conta) as tx:
        return links.abrir(tx, token, pessoa, agora=agora)


@pytest.fixture
def auditados(monkeypatch: pytest.MonkeyPatch) -> list[tuple[uuid.UUID, bool]]:
    """Cada acesso que o link manda auditar: (pessoa, permitido). A gravação continua a real, e o
    teste dela é do módulo dono (`core/autorizacao/tests`)."""
    vistos: list[tuple[uuid.UUID, bool]] = []
    acessar, recusar = autorizacao.acessar, autorizacao.registrar_recusa

    def espiar_acesso(
        tx: Connection, pessoa: uuid.UUID, *args: Any, **kwargs: Any
    ) -> autorizacao.Decisao:
        decisao = acessar(tx, pessoa, *args, **kwargs)
        vistos.append((pessoa, decisao.permitido))
        return decisao

    def espiar_recusa(tx: Connection, pessoa: uuid.UUID, *args: Any, **kwargs: Any) -> None:
        recusar(tx, pessoa, *args, **kwargs)
        vistos.append((pessoa, False))

    monkeypatch.setattr(autorizacao, "acessar", espiar_acesso)
    monkeypatch.setattr(autorizacao, "registrar_recusa", espiar_recusa)
    return vistos


def test_segredo_curto_nao_assina() -> None:
    with pytest.raises(ValueError):
        LinksDaEquipe(b"curto")


@pytest.mark.parametrize(
    "token",
    ["", "v1..", "v1.abc.def", "x" * 5000, "v1." + "A" * 100 + "." + "B" * 43, "não é ascii"],
)
def test_texto_que_nao_e_link_nao_indica_conta(token: str) -> None:
    assert LINKS.conta_do_link(token) is None


@pytest.mark.banco
def test_o_destinatario_abre_uma_vez_e_o_acesso_e_auditado(
    engine_app: Engine, auditados: list[tuple[uuid.UUID, bool]]
) -> None:
    m = _mundo(engine_app)
    token = _emitir(engine_app, m)

    assert LINKS.conta_do_link(token) == A
    assert _abrir(engine_app, token, m.atendente) == m.destino
    assert _abrir(engine_app, token, m.atendente) is None
    assert auditados == [(m.atendente, True), (m.atendente, False)]


@pytest.mark.banco
def test_previa_nao_consome_o_link(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    token = _emitir(engine_app, m)

    # A prévia (GET) só confere a assinatura: não recebe transação, então não pode consumir.
    for _ in range(3):
        assert LINKS.conta_do_link(token) == A

    assert _abrir(engine_app, token, m.atendente) == m.destino


@pytest.mark.banco
def test_link_alterado_ou_de_outro_segredo_e_negado(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    token = _emitir(engine_app, m)
    versao, corpo, assinatura = token.split(".")
    trocado = "A" if corpo[10] != "A" else "B"
    alterado = f"{versao}.{corpo[:10]}{trocado}{corpo[11:]}.{assinatura}"
    outros = LinksDaEquipe(b"outro-segredo-ficticio-de-teste-do-link!")

    for ruim in (alterado, token[:-1], token + "A", f"v2.{corpo}.{assinatura}"):
        assert LINKS.conta_do_link(ruim) is None
        assert _abrir(engine_app, ruim, m.atendente) is None
    assert outros.conta_do_link(token) is None
    assert _abrir(engine_app, token, m.atendente, links=outros) is None

    assert _abrir(engine_app, token, m.atendente) == m.destino


@pytest.mark.banco
def test_link_vencido_e_negado_e_auditado(
    engine_app: Engine, auditados: list[tuple[uuid.UUID, bool]]
) -> None:
    m = _mundo(engine_app)
    token = _emitir(engine_app, m)

    assert _abrir(engine_app, token, m.atendente, agora=VALIDADE) is None
    assert auditados == [(m.atendente, False)]


@pytest.mark.banco
def test_outra_identidade_e_negada_e_nao_queima_o_link(
    engine_app: Engine, auditados: list[tuple[uuid.UUID, bool]]
) -> None:
    m = _mundo(engine_app)
    token = _emitir(engine_app, m)

    # O colega tem o mesmo crachá na mesma loja; o titular pode tudo. Nenhum é o destinatário.
    for pessoa in (m.colega, m.titular, m.de_outra_loja, uuid.uuid4()):
        assert _abrir(engine_app, token, pessoa) is None
        assert auditados[-1] == (pessoa, False)

    assert _abrir(engine_app, token, m.atendente) == m.destino


@pytest.mark.banco
def test_link_de_uma_conta_nao_abre_na_sessao_de_outra(
    engine_app: Engine, auditados: list[tuple[uuid.UUID, bool]]
) -> None:
    m = _mundo(engine_app)
    _mundo(engine_app, B)
    token = _emitir(engine_app, m)

    assert _abrir(engine_app, token, m.atendente, conta=B) is None
    assert auditados == []
    assert _abrir(engine_app, token, m.atendente) == m.destino


@pytest.mark.banco
def test_revogar_o_cracha_nega_o_acesso(
    engine_app: Engine, auditados: list[tuple[uuid.UUID, bool]]
) -> None:
    m = _mundo(engine_app)
    token = _emitir(engine_app, m)
    with transacao(engine_app, A) as tx:
        assert autorizacao.revogar_cracha(tx, m.titular, m.cracha_do_atendente)

    assert _abrir(engine_app, token, m.atendente) is None
    assert auditados == [(m.atendente, False)]


@pytest.mark.banco
def test_revogar_os_links_do_pedido_nega_o_acesso(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    token = _emitir(engine_app, m)
    outro = _mundo(engine_app)
    intacto = _emitir(engine_app, outro)

    with transacao(engine_app, A) as tx:
        assert LINKS.revogar(tx, m.destino.pedido_id, agora=AGORA) == 1
        assert LINKS.revogar(tx, m.destino.pedido_id, agora=AGORA) == 0

    assert _abrir(engine_app, token, m.atendente) is None
    assert _abrir(engine_app, intacto, outro.atendente) == outro.destino


def _esperar_bloqueio(engine_admin: Engine) -> None:
    """Volta quando alguma transação do banco de teste está parada esperando uma trava."""
    sql = text(
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    for _ in range(200):
        with engine_admin.connect() as conexao:
            if conexao.execute(sql).scalar_one():
                return
        sleep(0.05)
    raise AssertionError("a segunda transação não chegou à trava")


@pytest.mark.banco
@pytest.mark.parametrize("primeira", ["abrir", "revogar"])
def test_abertura_que_cruza_com_outra_ou_com_a_revogacao_espera_e_e_negada(
    engine_app: Engine,
    engine_admin: Engine,
    auditados: list[tuple[uuid.UUID, bool]],
    primeira: str,
) -> None:
    m = _mundo(engine_app)
    token = _emitir(engine_app, m)
    # `engine_app` tem uma conexão só: com ela as duas transações rodariam em série.
    url = engine_app.url.render_as_string(hide_password=False)
    segunda = criar_engine(url, pool_size=1, max_overflow=0, pool_timeout=10)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transacao(engine_app, A) as tx:
                if primeira == "abrir":
                    assert LINKS.abrir(tx, token, m.atendente, agora=AGORA) == m.destino
                else:
                    assert LINKS.revogar(tx, m.destino.pedido_id, agora=AGORA) == 1
                futuro = pool.submit(_abrir, segunda, token, m.atendente)
                _esperar_bloqueio(engine_admin)
            assert futuro.result(timeout=30) is None
    finally:
        segunda.dispose()
    assert auditados[-1] == (m.atendente, False)


@pytest.mark.banco
def test_so_emite_para_quem_tem_cracha_de_equipe_na_loja(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    bot = uuid.uuid4()
    with transacao(engine_app, A) as tx:
        autorizacao.conceder_cracha(tx, m.titular, bot, Papel.BOT, Escopo.loja(m.destino.loja_id))
        for pessoa in (bot, m.de_outra_loja, uuid.uuid4()):
            assert LINKS.emitir(tx, m.destino, pessoa, agora=AGORA, expira_em=VALIDADE) is None


@pytest.mark.banco
def test_validade_no_passado_ou_sem_fuso_e_erro(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    with transacao(engine_app, A) as tx:
        for expira_em in (AGORA, AGORA - timedelta(seconds=1), VALIDADE.replace(tzinfo=None)):
            with pytest.raises(ValueError):
                LINKS.emitir(tx, m.destino, m.atendente, agora=AGORA, expira_em=expira_em)


@pytest.mark.banco
def test_o_link_nao_fica_no_banco_nem_no_repr(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    with transacao(engine_app, A) as tx:
        emitido = LINKS.emitir(tx, m.destino, m.atendente, agora=AGORA, expira_em=VALIDADE)
        assert emitido is not None
        linha = tx.execute(
            text("SELECT * FROM core.envio_link WHERE id = :id"), {"id": emitido.id}
        ).one()

    assert emitido.token not in repr(emitido)
    gravado = " ".join(bytes(v).hex() if isinstance(v, memoryview) else str(v) for v in linha)
    assert emitido.token not in gravado
    assert emitido.token.split(".")[1] not in gravado


@pytest.mark.banco
def test_a_tabela_e_isolada_por_conta_e_classificada(engine_admin: Engine) -> None:
    with engine_admin.connect() as con:
        ligada, forcada = con.execute(
            text(
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE oid = 'core.envio_link'::regclass"
            )
        ).one()
        politicas = con.execute(
            text(
                "SELECT qual, with_check FROM pg_policies "
                "WHERE schemaname = 'core' AND tablename = 'envio_link'"
            )
        ).all()
        sem_classe = [c for c in colunas_sem_classe(con) if c.startswith("core.envio_link")]

    assert ligada and forcada
    assert politicas == [(EXPRESSAO_DA_POLITICA, EXPRESSAO_DA_POLITICA)]
    assert sem_classe == []
