"""Resumo do corpo com chave da conta, não hash público (issue #46, item 10).

O `resumo` (alerta `colisao`) mora em coluna `pessoal` de `core.entrada_evento` e de
`core.entrada_quarentena`. SHA-256 sem chave deixava confirmar por tentativa um corpo curto; agora
é HMAC com chave derivada da chave da conta do escopo da linha (a da conta da rota; na quarentena
sem conta, a da pseudo-conta). A migração falha fechada se houver linha antiga.

Dados fictícios: `conta-aaaaaaaaaaaaaaaag`, `conta-bbbbbbbbbbbbbbbbr`, ids sintéticos.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import IntegrityError

from core.entrada import api
from core.entrada.tests.apoio import ChavesSobDemanda
from core.entrada.tests.apoio_ingress import (
    A,
    B,
    chaves_ficticias,
    corpo,
    montar,
    receber,
    requisicao,
    wamid_sintetico,
)

MIGRACAO = (
    Path(__file__).resolve().parents[3]
    / "migrations"
    / "core"
    / "202612121000_claude_entrada_resumo_com_chave.sql"
)


def test_mesmo_corpo_com_chaves_diferentes_da_resumos_diferentes_e_nao_e_sha256() -> None:
    from core.entrada.infra.resumo import resumo_do_corpo

    chaves = chaves_ficticias((A, B))
    outras = chaves_ficticias((A,))  # mesma conta, outra mestra: outra chave
    conteudo = b"sim"
    resumo_a = resumo_do_corpo(chaves[A], conteudo)
    assert len(resumo_a) == 32
    assert resumo_a == resumo_do_corpo(chaves[A], conteudo)
    assert resumo_a != resumo_do_corpo(chaves[B], conteudo)
    assert resumo_a != resumo_do_corpo(outras[A], conteudo)
    assert resumo_a != resumo_do_corpo(chaves[A], b"nao")
    for publico in (
        hashlib.sha256(conteudo).digest(),
        hashlib.sha256(b"").digest(),
        hashlib.sha3_256(conteudo).digest(),
    ):
        assert resumo_a != publico
    # O resumo não é o índice cego do mesmo valor (rótulo próprio, separado do índice).
    from core.entrada.infra.id_evento import indice

    assert resumo_a.hex() != indice(chaves[A], conteudo.decode(), 1).split(":", 1)[1]


def test_dominio_nao_calcula_hash_sem_chave_do_corpo() -> None:
    from core.entrada.dominio import envelope

    assert not hasattr(envelope, "resumo_do_corpo")
    assert "hashlib" not in Path(envelope.__file__).read_text(encoding="utf-8")


@pytest.mark.banco
def test_resumo_gravado_e_hmac_da_conta_e_da_pseudo_conta(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.entrada.infra.resumo import resumo_do_corpo

    fonte = ChavesSobDemanda(chaves)
    ingress = montar(fonte)
    admitido = corpo(id_mensagem=wamid_sintetico("resumo-0001"))
    assert isinstance(
        receber(banco_ingress, ingress, requisicao("evento-resumo-0001", admitido)).resultado,
        api.Admitida,
    )
    sem_rota = corpo(id_mensagem=wamid_sintetico("resumo-0002"))
    req = requisicao("evento-resumo-0002", sem_rota, conexao="inbox-0009")
    assert receber(banco_ingress, ingress, req).resultado == api.EmQuarentena()
    with engine_admin.connect() as con:
        [evento] = con.execute(text("SELECT tenant_id, resumo FROM core.entrada_evento")).all()
        [item] = con.execute(text("SELECT tenant_id, resumo FROM core.entrada_quarentena")).all()
    assert evento.tenant_id == A
    assert bytes(evento.resumo) == resumo_do_corpo(chaves[A], admitido)
    assert bytes(evento.resumo) != hashlib.sha256(admitido).digest()
    pseudo = ingress.entrada.conta_da_quarentena
    assert item.tenant_id == pseudo
    assert bytes(item.resumo) == resumo_do_corpo(fonte(pseudo), sem_rota)
    assert bytes(item.resumo) != hashlib.sha256(sem_rota).digest()
    assert bytes(item.resumo) != resumo_do_corpo(chaves[A], sem_rota)
    # A repetição idêntica segue `Duplicada` sem colisão; outro corpo segue sendo colisão.
    ingress.entrada.drenar_alertas()
    repetida = receber(banco_ingress, ingress, requisicao("evento-resumo-0001", admitido))
    assert repetida.resultado == api.Duplicada()
    assert ingress.entrada.drenar_alertas() == []
    outro = corpo(id_mensagem=wamid_sintetico("resumo-0003"))
    assert (
        receber(banco_ingress, ingress, requisicao("evento-resumo-0001", outro)).resultado
        == api.Duplicada()
    )
    assert [a.motivo for a in ingress.entrada.drenar_alertas()] == ["colisao"]


def _engine_com_transacao(engine_admin: Engine) -> Engine:
    return create_engine(engine_admin.url.render_as_string(hide_password=False))


def _inserir_evento_antigo(con: Any) -> None:
    con.execute(
        text(
            "INSERT INTO core.entrada_evento (tenant_id, id, namespace, conexao, "
            "id_evento_cifrado, id_evento_indice, resumo, recebido_em) VALUES "
            "(:t, CAST(:i AS uuid), 'chatwoot:instalacao-aaaa', 'inbox-0001', :e, :x, :h, now())"
        ),
        {
            "t": A,
            "i": os.urandom(16).hex(),
            "e": b"\x01",
            "x": "v1:" + os.urandom(32).hex(),
            "h": hashlib.sha256(b"sim").digest(),
        },
    )


def _inserir_item_antigo(con: Any) -> None:
    con.execute(
        text(
            "INSERT INTO core.entrada_quarentena (tenant_id, id, namespace, conexao, "
            "id_evento_cifrado, id_evento_indice, conteudo_cifrado, resumo, recebido_em, "
            "expira_em) VALUES (:t, CAST(:i AS uuid), 'chatwoot:instalacao-aaaa', 'inbox-0009', "
            ":e, :x, :c, :h, now(), now() + interval '1 day')"
        ),
        {
            "t": api.conta_da_quarentena("celula-0001"),
            "i": os.urandom(16).hex(),
            "e": b"\x01",
            "x": "v1:" + os.urandom(32).hex(),
            "c": b"\x01",
            "h": hashlib.sha256(b"sim").digest(),
        },
    )


@pytest.mark.banco
@pytest.mark.parametrize("inserir", [_inserir_evento_antigo, _inserir_item_antigo])
def test_migracao_falha_fechada_com_linha_de_resumo_antigo(
    banco_ingress: Engine, engine_admin: Engine, inserir: Any
) -> None:
    sql = MIGRACAO.read_text(encoding="utf-8")
    engine = _engine_com_transacao(engine_admin)
    try:
        # Tabelas vazias: o corpo da migração roda (e é desfeito no fim do bloco).
        with engine.connect() as con, con.begin() as tx:
            con.exec_driver_sql('SET LOCAL ROLE "fizzit_owner"')
            con.exec_driver_sql(sql)
            tx.rollback()
        # Com uma linha antiga (o administrador passa por cima da RLS), a migração não aplica.
        with engine.connect() as con, con.begin() as tx:
            inserir(con)
            con.exec_driver_sql('SET LOCAL ROLE "fizzit_owner"')
            with pytest.raises(IntegrityError):
                con.exec_driver_sql(sql)
            tx.rollback()
    finally:
        engine.dispose()
    with engine_admin.connect() as con:
        assert con.execute(text("SELECT count(*) FROM core.entrada_evento")).scalar_one() == 0
        assert con.execute(text("SELECT count(*) FROM core.entrada_quarentena")).scalar_one() == 0
