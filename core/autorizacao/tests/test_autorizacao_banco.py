"""Aceite da C0.11 contra Postgres real: escopo, isolamento, bot, auditoria e derivados (ADR-83)."""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from contracts.classificacao import ClasseDeDado
from core.autorizacao import api
from core.autorizacao.api import Acao, Campo, Escopo, Nivel, Papel, RelacaoDaAgencia
from core.base.api import classes_das_colunas, criar_engine, transacao
from core.organizacao import api as org

pytestmark = pytest.mark.banco

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
D = "conta-dddddddddddddddd8"  # conta do teste de revogação repetida
C = "conta-cccccccccccccccc0"  # conta só deste teste: o último titular não se mistura com os outros


@dataclass
class Mundo:
    empresa1: uuid.UUID
    empresa2: uuid.UUID
    marca: uuid.UUID
    loja1: uuid.UUID  # empresa1, com a marca
    loja2: uuid.UUID  # empresa1, sem a marca
    loja3: uuid.UUID  # empresa2
    titular: uuid.UUID


def _mundo(engine: Engine, conta: str = A) -> Mundo:
    with transacao(engine, conta) as tx:
        e1, e2 = org.criar_empresa(tx, "Empresa Um"), org.criar_empresa(tx, "Empresa Dois")
        marca = org.criar_marca(tx, "Marca Teste")
        l1 = org.criar_loja(tx, e1, "Loja 1", "America/Sao_Paulo")
        l2 = org.criar_loja(tx, e1, "Loja 2", "America/Sao_Paulo")
        l3 = org.criar_loja(tx, e2, "Loja 3", "America/Sao_Paulo")
        org.ligar_marca_a_loja(tx, l1, marca)
        titular = uuid.uuid4()
        api.criar_titular_da_conta(tx, titular)
    return Mundo(e1, e2, marca, l1, l2, l3, titular)


def _com_cracha(engine: Engine, m: Mundo, papel: Papel, escopo: Escopo) -> uuid.UUID:
    pessoa = uuid.uuid4()
    with transacao(engine, A) as tx:
        api.conceder_cracha(tx, m.titular, pessoa, papel, escopo)
    return pessoa


def test_sem_cracha_a_acao_e_recusada(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    with transacao(engine_app, A) as tx:
        for acao in Acao:
            assert not api.pode(tx, uuid.uuid4(), acao, Escopo.loja(m.loja1))
        assert api.escopos_visiveis(tx, uuid.uuid4(), Acao.LER_CATALOGO) == frozenset()


def test_cracha_de_loja_nao_ve_outra_loja_nem_outra_conta(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    outra = _mundo(engine_app, B)
    atendente = _com_cracha(engine_app, m, Papel.ATENDENTE, Escopo.loja(m.loja1))
    with transacao(engine_app, A) as tx:
        assert api.pode(tx, atendente, Acao.LER_CONVERSAS, Escopo.loja(m.loja1))
        assert not api.pode(tx, atendente, Acao.LER_CONVERSAS, Escopo.loja(m.loja2))
        assert not api.pode(tx, atendente, Acao.LER_CONVERSAS, Escopo.loja(m.loja3))
        assert not api.pode(tx, atendente, Acao.LER_CONVERSAS, Escopo.conta())
        assert api.escopos_visiveis(tx, atendente, Acao.LER_CONVERSAS) == {m.loja1}
    with transacao(engine_app, B) as tx:
        # Mesma pessoa, outra conta: o crachá da conta A não existe aqui (RLS).
        assert not api.pode(tx, atendente, Acao.LER_CONVERSAS, Escopo.loja(outra.loja1))
        assert api.escopos_visiveis(tx, atendente, Acao.LER_CONVERSAS) == frozenset()
        # Loja de outra conta nem existe para esta.
        assert not api.pode(tx, m.titular, Acao.LER_CONVERSAS, Escopo.loja(m.loja1))


def test_heranca_por_empresa_e_marca(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    da_empresa = _com_cracha(engine_app, m, Papel.GERENTE, Escopo.empresa(m.empresa1))
    da_marca = _com_cracha(engine_app, m, Papel.GERENTE, Escopo.marca(m.marca))
    with transacao(engine_app, A) as tx:
        assert api.escopos_visiveis(tx, da_empresa, Acao.LER_PEDIDOS) == {m.loja1, m.loja2}
        assert api.escopos_visiveis(tx, da_marca, Acao.LER_PEDIDOS) == {m.loja1}
        assert not api.pode(tx, da_empresa, Acao.LER_PEDIDOS, Escopo.loja(m.loja3))
        # Loja inexistente na conta é recusada, mesmo para crachá amplo.
        assert not api.pode(tx, m.titular, Acao.LER_PEDIDOS, Escopo.loja(uuid.uuid4()))
        assert api.pode(tx, m.titular, Acao.LER_PEDIDOS, Escopo.loja(m.loja3))


def test_nivel_pedido_acima_do_concedido_e_recusado(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    gerente = _com_cracha(engine_app, m, Papel.GERENTE, Escopo.empresa(m.empresa1))
    alvo = Escopo.loja(m.loja1)
    with transacao(engine_app, A) as tx:
        assert api.pode(tx, gerente, Acao.LER_FINANCEIRO, alvo, nivel=Nivel.AGREGADO)
        assert not api.pode(tx, gerente, Acao.LER_FINANCEIRO, alvo)
        assert not api.pode(tx, gerente, Acao.LER_FINANCEIRO, alvo, nivel=Nivel.NENHUM)


def test_revogar_tira_o_acesso_na_hora(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    pessoa = uuid.uuid4()
    with transacao(engine_app, A) as tx:
        cracha = api.conceder_cracha(tx, m.titular, pessoa, Papel.ATENDENTE, Escopo.loja(m.loja1))
        assert api.pode(tx, pessoa, Acao.LER_CONVERSAS, Escopo.loja(m.loja1))
        with pytest.raises(PermissionError):
            api.revogar_cracha(tx, pessoa, cracha)
        assert api.revogar_cracha(tx, m.titular, cracha)
        assert not api.pode(tx, pessoa, Acao.LER_CONVERSAS, Escopo.loja(m.loja1))
        assert not api.revogar_cracha(tx, m.titular, cracha)


def test_concessao_exige_titular_e_nao_delega_titular(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    gerente = _com_cracha(engine_app, m, Papel.GERENTE, Escopo.conta())
    with transacao(engine_app, A) as tx:
        with pytest.raises(PermissionError):
            api.conceder_cracha(tx, gerente, uuid.uuid4(), Papel.ATENDENTE, Escopo.loja(m.loja1))
        with pytest.raises(PermissionError):
            api.conceder_cracha(tx, m.titular, uuid.uuid4(), Papel.TITULAR, Escopo.conta())


def test_banco_recusa_papel_de_agencia_titular_de_loja_e_bot_fora_de_loja(
    engine_app: Engine,
) -> None:
    m = _mundo(engine_app)
    sql = text(
        "INSERT INTO core.autorizacao_cracha (tenant_id, id, pessoa_id, papel, escopo_tipo, "
        "loja_id) VALUES (:t, :i, :p, :papel, :tipo, :l)"
    )
    for papel, tipo, loja in [
        ("agencia", "loja", m.loja1),
        ("titular", "loja", m.loja1),
        ("bot", "conta", None),
        ("gerente", "loja", None),
    ]:
        with pytest.raises(IntegrityError), transacao(engine_app, A) as tx:
            tx.execute(
                sql,
                {
                    "t": A,
                    "i": uuid.uuid4(),
                    "p": uuid.uuid4(),
                    "papel": papel,
                    "tipo": tipo,
                    "l": loja,
                },
            )


def test_na_marca_so_o_cracha_de_outra_marca_deixa_de_cobrir(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    with transacao(engine_app, A) as tx:
        outra = org.criar_marca(tx, "Outra Marca")
        org.ligar_marca_a_loja(tx, m.loja1, outra)
    loja, acao = Escopo.loja(m.loja1), Acao.ALTERAR_DISPONIBILIDADE
    escopos = (Escopo.conta(), Escopo.empresa(m.empresa1), loja, Escopo.marca(m.marca))
    da_conta, da_empresa, da_loja, da_marca = (
        _com_cracha(engine_app, m, Papel.GERENTE, e) for e in escopos
    )
    # Dois crachás: gerente só da marca e atendente da loja inteira, que não pausa.
    misto = _com_cracha(engine_app, m, Papel.GERENTE, Escopo.marca(m.marca))
    agencia = uuid.uuid4()
    relacoes = [RelacaoDaAgencia(agencia, Papel.GERENTE, Escopo.marca(m.marca))]
    with transacao(engine_app, A) as tx:
        api.conceder_cracha(tx, m.titular, misto, Papel.ATENDENTE, loja)
        for pessoa in (m.titular, da_conta, da_empresa, da_loja):
            assert api.acessar(tx, pessoa, acao, loja, na_marca=outra).permitido
        for pessoa in (da_marca, misto):
            assert api.acessar(tx, pessoa, acao, loja, na_marca=m.marca).permitido
            assert not api.acessar(tx, pessoa, acao, loja, na_marca=outra).permitido
            # Sem `na_marca`, como nas outras ações, o crachá de marca vale na loja inteira.
            assert api.acessar(tx, pessoa, acao, loja).permitido
        for marca, esperado in ((m.marca, True), (outra, False)):
            decisao = api.acessar(tx, agencia, acao, loja, relacoes=relacoes, na_marca=marca)
            assert decisao.permitido is esperado
        with pytest.raises(ValueError, match="loja"):
            api.acessar(tx, m.titular, acao, Escopo.marca(m.marca), na_marca=m.marca)


def test_cracha_da_agencia_e_derivado_nunca_gravado(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    agencia = uuid.uuid4()
    relacoes = [RelacaoDaAgencia(agencia, Papel.GERENTE, Escopo.loja(m.loja1))]
    with transacao(engine_app, A) as tx:
        assert not api.pode(tx, agencia, Acao.LER_PEDIDOS, Escopo.loja(m.loja1))
        assert api.pode(tx, agencia, Acao.LER_PEDIDOS, Escopo.loja(m.loja1), relacoes=relacoes)
        assert api.escopos_visiveis(tx, agencia, Acao.LER_PEDIDOS, relacoes=relacoes) == {m.loja1}
        assert api.participa_do_canal_da_equipe(tx, agencia, m.loja1, relacoes=relacoes)
        assert not api.participa_do_canal_da_equipe(tx, agencia, m.loja2, relacoes=relacoes)
        revogada = [RelacaoDaAgencia(agencia, Papel.GERENTE, Escopo.loja(m.loja1), revogada=True)]
        assert not api.pode(tx, agencia, Acao.LER_PEDIDOS, Escopo.loja(m.loja1), relacoes=revogada)
        gravados = tx.execute(
            text("SELECT count(*) FROM core.autorizacao_cracha WHERE pessoa_id = :p"),
            {"p": agencia},
        ).scalar_one()
        colunas = (
            tx.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema='core' AND table_name='autorizacao_cracha'"
                )
            )
            .scalars()
            .all()
        )
    assert gravados == 0
    assert not [c for c in colunas if "agencia" in c or "canal" in c or "equipe" in c]


def test_participacao_no_canal_da_equipe_acompanha_o_cracha(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    atendente = _com_cracha(engine_app, m, Papel.ATENDENTE, Escopo.loja(m.loja1))
    bot = _com_cracha(engine_app, m, Papel.BOT, Escopo.loja(m.loja1))
    with transacao(engine_app, A) as tx:
        assert api.participa_do_canal_da_equipe(tx, atendente, m.loja1)
        assert not api.participa_do_canal_da_equipe(tx, atendente, m.loja2)
        assert not api.participa_do_canal_da_equipe(tx, bot, m.loja1)
    with transacao(engine_app, A) as tx:
        cracha = tx.execute(
            text("SELECT id FROM core.autorizacao_cracha WHERE pessoa_id = :p"), {"p": atendente}
        ).scalar_one()
        assert api.revogar_cracha(tx, m.titular, cracha)
        assert not api.participa_do_canal_da_equipe(tx, atendente, m.loja1)


def test_contexto_do_bot_so_leva_o_que_ele_pode_ver(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    bot = _com_cracha(engine_app, m, Papel.BOT, Escopo.loja(m.loja1))
    candidatos = {
        Acao.LER_CATALOGO: [Campo("item", ClasseDeDado.PUBLICA, "Pizza")],
        Acao.LER_PEDIDOS: [
            Campo("numero", ClasseDeDado.INTERNA, 12),
            Campo("telefone", ClasseDeDado.PESSOAL, "cru"),
            Campo("alergia", ClasseDeDado.SENSIVEL, "cru"),
        ],
        Acao.LER_FINANCEIRO: [Campo("saldo", ClasseDeDado.FINANCEIRA_FISCAL, 100)],
        Acao.LER_CONFIGURACAO: [Campo("segredo", ClasseDeDado.SENSIVEL, "cru")],
    }
    with transacao(engine_app, A, somente_leitura=True) as tx:
        contexto = api.contexto_do_bot(tx, bot, m.loja1, candidatos)
        outra_loja = api.contexto_do_bot(tx, bot, m.loja2, candidatos)
    assert contexto == {Acao.LER_CATALOGO: {"item": "Pizza"}, Acao.LER_PEDIDOS: {"numero": 12}}
    assert outra_loja == {}
    assert "cru" not in repr(contexto)


def test_auditoria_de_acesso_sensivel_sem_o_dado(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    atendente = _com_cracha(engine_app, m, Papel.ATENDENTE, Escopo.loja(m.loja1))
    objeto = uuid.uuid4()
    loja = Escopo.loja(m.loja1)
    with transacao(engine_app, A) as tx:
        assert api.acessar(tx, atendente, Acao.LER_CONVERSAS, loja, objeto_id=objeto).permitido
        assert not api.acessar(
            tx, atendente, Acao.LER_FINANCEIRO, loja, nivel=Nivel.AGREGADO
        ).permitido
        assert not api.acessar(tx, atendente, Acao.EXPORTAR, loja).permitido
        assert api.acessar(
            tx, atendente, Acao.LER_CATALOGO, loja
        ).permitido  # não sensível: sem registro
        linhas = tx.execute(
            text(
                "SELECT acao, objeto_id, permitido FROM core.autorizacao_auditoria "
                "WHERE pessoa_id = :p ORDER BY em, id"
            ),
            {"p": atendente},
        ).all()
    assert [(a, o, ok) for a, o, ok in linhas] == [
        ("ler_conversas", objeto, True),
        ("ler_financeiro", None, False),
        ("exportar", None, False),
    ]


def test_auditoria_nao_tem_coluna_de_dado_pessoal_e_nao_se_altera(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    with transacao(engine_app, A) as tx:
        api.acessar(tx, m.titular, Acao.EXPORTAR, Escopo.conta())
        classes = {
            c: k for (t, c), k in classes_das_colunas(tx).items() if t == "autorizacao_auditoria"
        }
    assert classes and ClasseDeDado.PESSOAL not in classes.values()
    assert ClasseDeDado.SENSIVEL not in classes.values()
    for comando in (
        "UPDATE core.autorizacao_auditoria SET permitido = false",
        "DELETE FROM core.autorizacao_auditoria",
    ):
        with pytest.raises(DBAPIError, match="auditoria de acesso"), transacao(engine_app, A) as tx:
            tx.execute(text(comando))


def test_auditoria_de_uma_conta_nao_aparece_na_outra(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    with transacao(engine_app, A) as tx:
        api.acessar(tx, m.titular, Acao.EXPORTAR, Escopo.conta())
    with transacao(engine_app, B) as tx:
        n = tx.execute(
            text("SELECT count(*) FROM core.autorizacao_auditoria WHERE pessoa_id = :p"),
            {"p": m.titular},
        ).scalar_one()
    assert n == 0


def test_contexto_do_bot_ignora_cracha_que_nao_e_de_bot(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    candidatos = {
        Acao.LER_PEDIDOS: [
            Campo("numero", ClasseDeDado.INTERNA, 12),
            Campo("telefone", ClasseDeDado.PESSOAL, "cru"),
        ]
    }
    so_gerente = _com_cracha(engine_app, m, Papel.GERENTE, Escopo.conta())
    bot_e_gerente = _com_cracha(engine_app, m, Papel.GERENTE, Escopo.empresa(m.empresa1))
    with transacao(engine_app, A) as tx:
        api.conceder_cracha(tx, m.titular, bot_e_gerente, Papel.BOT, Escopo.loja(m.loja1))
    with transacao(engine_app, A, somente_leitura=True) as tx:
        assert api.contexto_do_bot(tx, so_gerente, m.loja1, candidatos) == {}
        assert api.contexto_do_bot(tx, m.titular, m.loja1, candidatos) == {}
        assert api.contexto_do_bot(tx, bot_e_gerente, m.loja1, candidatos) == {
            Acao.LER_PEDIDOS: {"numero": 12}
        }


def test_decisao_nao_vira_booleano() -> None:
    with pytest.raises(TypeError):
        bool(api.Decisao(True))


def test_relacao_de_outra_pessoa_nao_vale_no_banco(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    outra, eu = uuid.uuid4(), uuid.uuid4()
    relacoes = [RelacaoDaAgencia(outra, Papel.GERENTE, Escopo.loja(m.loja1))]
    with transacao(engine_app, A) as tx:
        assert not api.pode(tx, eu, Acao.LER_PEDIDOS, Escopo.loja(m.loja1), relacoes=relacoes)


def test_conceder_e_revogar_gravam_auditoria_e_o_ultimo_titular_fica(engine_app: Engine) -> None:
    m = _mundo(engine_app, C)
    pessoa = uuid.uuid4()
    with transacao(engine_app, C) as tx:
        cracha = api.conceder_cracha(tx, m.titular, pessoa, Papel.ATENDENTE, Escopo.loja(m.loja1))
        assert api.revogar_cracha(tx, m.titular, cracha)
        titular = tx.execute(
            text(
                "SELECT id FROM core.autorizacao_cracha WHERE pessoa_id = :p AND papel = 'titular'"
            ),
            {"p": m.titular},
        ).scalar_one()
        with pytest.raises(api.UltimoTitular):
            api.revogar_cracha(tx, m.titular, titular)
        objetos = (
            tx.execute(
                text(
                    "SELECT objeto_id FROM core.autorizacao_auditoria "
                    "WHERE pessoa_id = :p AND acao = 'gerir_crachas'"
                ),
                {"p": m.titular},
            )
            .scalars()
            .all()
        )
        assert objetos == [cracha, cracha]
        assert not api.revogar_cracha(tx, m.titular, cracha)  # repetida: idempotente
        assert api.pode(tx, m.titular, Acao.GERIR_CRACHAS, Escopo.conta())


def test_revogacao_repetida_do_titular_e_idempotente(engine_app: Engine) -> None:
    m = _mundo(engine_app, D)
    outro = uuid.uuid4()
    with transacao(engine_app, D) as tx:
        api.criar_titular_da_conta(tx, outro)
        antigo = tx.execute(
            text("SELECT id FROM core.autorizacao_cracha WHERE pessoa_id = :p"), {"p": m.titular}
        ).scalar_one()
        assert api.revogar_cracha(tx, outro, antigo)
        assert not api.revogar_cracha(tx, outro, antigo)  # já revogado: False, sem UltimoTitular
        assert api.pode(tx, outro, Acao.GERIR_CRACHAS, Escopo.conta())


def test_alvo_de_empresa_ou_marca_que_nao_existe_e_recusado(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    with transacao(engine_app, A) as tx:
        for alvo in (Escopo.empresa(uuid.uuid4()), Escopo.marca(uuid.uuid4())):
            assert not api.pode(tx, m.titular, Acao.LER_PEDIDOS, alvo)
            with pytest.raises(PermissionError):
                api.conceder_cracha(tx, m.titular, uuid.uuid4(), Papel.GERENTE, alvo)
        assert api.pode(tx, m.titular, Acao.LER_PEDIDOS, Escopo.marca(m.marca))
        assert api.pode(tx, m.titular, Acao.LER_PEDIDOS, Escopo.empresa(m.empresa2))


def test_auditoria_recusa_acao_fora_da_matriz(engine_app: Engine) -> None:
    sql = text(
        "INSERT INTO core.autorizacao_auditoria "
        "(tenant_id, id, pessoa_id, acao, escopo_tipo, permitido) "
        "VALUES (:t, :i, :p, 'acao_inventada', 'conta', true)"
    )
    with pytest.raises(IntegrityError), transacao(engine_app, A) as tx:
        tx.execute(sql, {"t": A, "i": uuid.uuid4(), "p": uuid.uuid4()})


def test_revogacao_em_paralelo_espera_a_concessao_acabar(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    url = engine_app.url.render_as_string(hide_password=False)
    segunda = criar_engine(url, pool_size=1, max_overflow=0, pool_timeout=3)
    try:
        with transacao(engine_app, A) as tx:
            api.conceder_cracha(tx, m.titular, uuid.uuid4(), Papel.ATENDENTE, Escopo.loja(m.loja1))
            with pytest.raises(DBAPIError, match="lock timeout"), transacao(segunda, A) as outra:
                outra.execute(text("SET LOCAL lock_timeout = '300ms'"))
                api.revogar_cracha(outra, m.titular, uuid.uuid4())
    finally:
        segunda.dispose()


def test_contexto_sem_pessoais_recusa_valor_aninhado(engine_app: Engine) -> None:
    m = _mundo(engine_app)
    bot = _com_cracha(engine_app, m, Papel.BOT, Escopo.loja(m.loja1))
    aninhado = {"itens": 2, "telefone": "cru"}
    candidatos = {Acao.LER_PEDIDOS: [Campo("resumo", ClasseDeDado.INTERNA, aninhado)]}
    with (
        transacao(engine_app, A, somente_leitura=True) as tx,
        pytest.raises(TypeError, match="resumo"),
    ):
        api.contexto_do_bot(tx, bot, m.loja1, candidatos)


def _titulares_e_gerentes(
    engine: Engine, conta: str, quantos: int
) -> tuple[list[uuid.UUID], list[uuid.UUID], uuid.UUID]:
    """Conta só do teste, com `quantos` titulares e um crachá de gerente por titular."""
    m = _mundo(engine, conta)
    titulares = [m.titular] + [uuid.uuid4() for _ in range(quantos - 1)]
    with transacao(engine, conta) as tx:
        for pessoa in titulares[1:]:
            api.criar_titular_da_conta(tx, pessoa)
        gerentes = [
            api.conceder_cracha(tx, m.titular, uuid.uuid4(), Papel.GERENTE, Escopo.loja(m.loja1))
            for _ in titulares
        ]
    return titulares, gerentes, m.loja1


def _engine_ja_conectado(engine: Engine) -> Engine:
    url = engine.url.render_as_string(hide_password=False)
    novo = criar_engine(url, pool_size=1, max_overflow=0, pool_timeout=10)
    with novo.connect():
        pass
    return novo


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
        time.sleep(0.05)
    raise AssertionError("a segunda transação não chegou à trava")


def test_duas_trocas_de_papel_ao_mesmo_tempo_nao_travam_uma_a_outra(
    engine_app: Engine, engine_admin: Engine
) -> None:
    conta = "conta-eeeeeeeeeeeeeeeeg"
    titulares, gerentes, loja = _titulares_e_gerentes(engine_app, conta, 2)
    primeira_concedeu = threading.Event()

    def trocar(engine: Engine, ordem: int) -> None:
        if ordem == 1:
            assert primeira_concedeu.wait(timeout=10)
        with transacao(engine, conta) as tx:
            api.conceder_cracha(
                tx, titulares[ordem], uuid.uuid4(), Papel.ATENDENTE, Escopo.loja(loja)
            )
            if ordem == 0:
                primeira_concedeu.set()
                _esperar_bloqueio(engine_admin)  # a outra já esbarrou nesta, ainda aberta
            assert api.revogar_cracha(tx, titulares[ordem], gerentes[ordem])

    engines = [_engine_ja_conectado(engine_app) for _ in range(2)]
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(trocar, engines, (0, 1)))
    finally:
        for engine in engines:
            engine.dispose()


def test_titular_revogado_enquanto_esperava_nao_revoga_outro(
    engine_app: Engine, engine_admin: Engine
) -> None:
    conta = "conta-ffffffffffffffffr"
    (t1, t2, t3), _, _ = _titulares_e_gerentes(engine_app, conta, 3)
    with transacao(engine_app, conta) as tx:
        sql = text(
            "SELECT pessoa_id, id FROM core.autorizacao_cracha "
            "WHERE papel = 'titular' AND revogado_em IS NULL"
        )
        crachas = {uuid.UUID(str(p)): uuid.UUID(str(c)) for p, c in tx.execute(sql).all()}

    segunda = _engine_ja_conectado(engine_app)

    def revogar_como_t2() -> bool:
        with transacao(segunda, conta) as tx:
            return api.revogar_cracha(tx, t2, crachas[t3])

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transacao(engine_app, conta) as tx:
                assert api.revogar_cracha(tx, t1, crachas[t2])
                pedido = pool.submit(revogar_como_t2)
                _esperar_bloqueio(engine_admin)  # o pedido de T2 chegou antes da confirmação
            with pytest.raises(PermissionError):
                pedido.result(timeout=10)
    finally:
        segunda.dispose()
