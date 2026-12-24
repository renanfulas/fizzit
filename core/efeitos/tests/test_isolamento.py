"""Aceite da C0.4d: duas contas não veem as operações uma da outra (ADR-18, ADR-42, ADR-49).

Contrato completo no topo de `test_outbox.py`. O que este teste fixa:

- Origem, sequência e deduplicação são por conta: a mesma origem e o mesmo destinatário em
  `conta-aaaaaaaaaaaaaaaag` e `conta-bbbbbbbbbbbbbbbbr` geram duas operações, cada uma com sequência
  1.
- Na transação de uma conta, `situacao`, `listar_pendencias`, `total_de_uso`, `admitir` e o SQL
  cru do papel da aplicação só alcançam linhas dela; atualizar linha da outra conta não afeta nada.
- Chave da conta de outra conta é recusada (`ChaveDeOutraConta`) sem gravar nada.
- Toda tabela `core.efeitos_*` tem `tenant_id NOT NULL` no início da chave primária, RLS ligada e
  forçada, só a política padrão de conta e classe de dado em cada coluna (ADR-37, ADR-94).
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text

from core.efeitos.tests.apoio import (
    A,
    B,
    admitir,
    carga,
    cena,
    ciclos,
    concluir,
    contar,
    gravar_estado,
    pedido,
    registrar,
    situacao,
    tabelas_de_efeitos,
)

pytestmark = pytest.mark.banco

ESPERADAS = {"efeitos_operacao", "efeitos_uso", "efeitos_trava"}


def test_duas_contas_nao_veem_operacoes_uma_da_outra(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import (
        EXPRESSAO_DA_POLITICA,
        ChaveDeOutraConta,
        colunas_sem_classe,
        transacao,
    )
    from core.efeitos import api
    from core.efeitos.api import EstadoDaOperacao, registrar_operacao

    c = cena(chaves)
    origem = "kernel:confirmacao:compartilhada-0001"
    destino = uuid4()
    da_a = registrar(
        banco,
        chaves[A],
        A,
        origem=origem,
        destinatario=destino,
        marcador="MARCADOR-AAAA",
        uso=(("mensagens", 1),),
    )
    da_b = registrar(
        banco,
        chaves[B],
        B,
        origem=origem,
        destinatario=destino,
        marcador="MARCADOR-BBBB",
        uso=(("mensagens", 1),),
    )
    assert da_a.nova and da_b.nova and da_a.operacao_id != da_b.operacao_id
    assert situacao(banco, A, da_a.operacao_id).sequencia == 1
    assert situacao(banco, B, da_b.operacao_id).sequencia == 1

    # Leitura pela api e pelo SQL cru do papel da aplicação: só a própria conta.
    for conta, minha, alheia in ((A, da_a, da_b), (B, da_b, da_a)):
        with transacao(banco, conta) as tx:
            assert api.situacao(tx, alheia.operacao_id) is None
            assert api.situacao(tx, minha.operacao_id) is not None
            assert api.total_de_uso(tx, "mensagens") == 1
            vistas = {
                str(r[0]) for r in tx.execute(text("SELECT tenant_id FROM core.efeitos_operacao"))
            }
            assert vistas == {conta}
            alterada = tx.execute(
                text("UPDATE core.efeitos_operacao SET origem = origem WHERE id = :i"),
                {"i": alheia.operacao_id},
            )
            assert alterada.rowcount == 0

    # Chave de B numa transação de A: recusada, nada gravado.
    agregado = uuid4()
    with pytest.raises(ChaveDeOutraConta), transacao(banco, A) as tx:
        gravar_estado(tx, agregado, 1)
        registrar_operacao(
            tx, chaves[B], pedido(origem="kernel:confirmacao:cruzada-0001", agregado=agregado)
        )
    assert (
        contar(
            engine_admin,
            "SELECT count(*) FROM core.efeitos_operacao WHERE origem = :o",
            o="kernel:confirmacao:cruzada-0001",
        )
        == 0
    )

    # A admissão numa conta só entrega operações dela, com a carga dela.
    tentativas_b = admitir(c.despachante, banco, B)
    assert [(t.conta, t.operacao_id) for t in tentativas_b] == [(B, da_b.operacao_id)]
    for tentativa in tentativas_b:
        concluir(c.despachante, banco, B, tentativa, c.despachante.executar(tentativa))
    assert [(ch.conta, ch.operacao_id, ch.carga) for ch in c.provedor.chamadas] == [
        (B, da_b.operacao_id, carga("MARCADOR-BBBB"))
    ]
    assert situacao(banco, A, da_a.operacao_id).estado == EstadoDaOperacao.PENDENTE
    ciclos(c.despachante, banco, c.relogio, A, voltas=2)
    assert [(ch.conta, ch.carga) for ch in c.provedor.chamadas if ch.conta == A] == [
        (A, carga("MARCADOR-AAAA"))
    ]

    # Catálogo: toda tabela de efeitos é de conta, com RLS forçada e classe de dado.
    tabelas = tabelas_de_efeitos(engine_admin)
    assert set(tabelas) >= ESPERADAS, tabelas
    with engine_admin.connect() as con:
        for tabela in tabelas:
            ligada, forcada = con.execute(
                text(
                    "SELECT c.relrowsecurity, c.relforcerowsecurity FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'core' AND c.relname = :t"
                ),
                {"t": tabela},
            ).one()
            assert ligada and forcada, f"core.{tabela} sem RLS forçada"
            politicas = con.execute(
                text(
                    "SELECT qual, with_check FROM pg_policies "
                    "WHERE schemaname = 'core' AND tablename = :t"
                ),
                {"t": tabela},
            ).all()
            assert politicas == [(EXPRESSAO_DA_POLITICA, EXPRESSAO_DA_POLITICA)], tabela
            nula = con.execute(
                text(
                    "SELECT is_nullable FROM information_schema.columns "
                    "WHERE table_schema = 'core' AND table_name = :t AND column_name = 'tenant_id'"
                ),
                {"t": tabela},
            ).scalar_one_or_none()
            assert nula == "NO", f"core.{tabela} sem tenant_id NOT NULL"
            primeira = con.execute(
                text(
                    "SELECT a.attname FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = i.indkey[0] "
                    "WHERE n.nspname = 'core' AND c.relname = :t AND i.indisprimary"
                ),
                {"t": tabela},
            ).scalar_one_or_none()
            assert primeira == "tenant_id", f"core.{tabela}: chave primária sem tenant_id primeiro"
        sem_classe = [
            coluna for coluna in colunas_sem_classe(con) if coluna.startswith("core.efeitos_")
        ]
    assert sem_classe == []
