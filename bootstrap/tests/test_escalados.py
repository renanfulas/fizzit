"""O gerente reenvia ou descarta o envio que escalou, e só ele (issue #137, B3; ADR-131).

Contra Postgres real e o Chatwoot simulado, do ponto de entrada até a mensagem na conversa.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import timedelta

import pytest

from bootstrap import escalados
from bootstrap.escalados import EnvioEscalado
from bootstrap.tests.apoio import CONTA_A, CONTA_B, Cenario, Fabrica
from core.autorizacao import api as autorizacao
from core.autorizacao.api import Escopo, Papel
from core.base.api import transacao
from core.efeitos.api import EfeitosTravados, EscaladaMudou, travar_efeitos
from core.envio.api import assumir
from core.organizacao import api as organizacao

pytestmark = pytest.mark.banco

DECISOES = [escalados.reenviar, escalados.descartar]
Decidir = Callable[..., None]


class Equipe:
    """Uma conta com as lojas pedidas e o titular; os outros crachás saem dele."""

    def __init__(self, c: Cenario, conta: str = CONTA_A, lojas: int = 1) -> None:
        self.engine, self.conta, self.titular = c.engine, conta, uuid.uuid4()
        with transacao(c.engine, conta) as tx:
            empresa = organizacao.criar_empresa(tx, "Empresa Teste")
            self.lojas = [
                organizacao.criar_loja(tx, empresa, f"Loja {n}", "America/Sao_Paulo")
                for n in range(1, lojas + 1)
            ]
            autorizacao.criar_titular_da_conta(tx, self.titular)

    def com_cracha(self, papel: Papel, escopo: Escopo | None = None) -> uuid.UUID:
        pessoa = uuid.uuid4()
        with transacao(self.engine, self.conta) as tx:
            autorizacao.conceder_cracha(
                tx, self.titular, pessoa, papel, escopo or Escopo.loja(self.lojas[0])
            )
        return pessoa


def _escalar(c: Cenario) -> None:
    """O provedor não respondeu, e o sistema desistiu de saber se a resposta saiu."""
    c.a.cliente_escreve()
    c.a.tempo_esgotado = "antes"
    c.volta(CONTA_A)
    c.a.tempo_esgotado = None
    for _ in range(10):
        c.relogio.avancar(timedelta(minutes=2))
        c.volta(CONTA_A)
    assert c.operacoes(CONTA_A) == ["escalada"] and c.a.enviadas == []


def _listar(c: Cenario, pessoa: uuid.UUID) -> list[EnvioEscalado]:
    return escalados.listar(c.engine, CONTA_A, pessoa=pessoa)


def _auditoria(c: Cenario, conta: str = CONTA_A) -> list[tuple[object, ...]]:
    linhas = c.consulta(
        "SELECT pessoa_id, acao, objeto_id, permitido FROM core.autorizacao_auditoria "
        "WHERE tenant_id = :t AND acao IN ('reenviar_envio', 'descartar_envio') ORDER BY em",
        t=conta,
    )
    return [tuple(linha) for linha in linhas]


def test_gerente_reenvia_a_mensagem_sai_uma_vez_e_fica_registrado(cenario: Fabrica) -> None:
    c = cenario()
    gerente = Equipe(c).com_cracha(Papel.GERENTE)
    _escalar(c)
    (envio,) = _listar(c, gerente)
    assert envio.pode_ter_saido
    assert envio.conversa is not None and envio.conversa.conversa == "1"

    escalados.reenviar(c.engine, CONTA_A, envio, pessoa=gerente)
    for _ in range(3):
        c.volta(CONTA_A)

    assert len(c.a.enviadas) == 1
    assert c.operacoes(CONTA_A) == ["aceita"]
    assert _auditoria(c) == [(gerente, "reenviar_envio", envio.operacao_id, True)]
    assert _listar(c, gerente) == []


def test_gerente_descarta_e_a_mensagem_nunca_sai(cenario: Fabrica) -> None:
    c = cenario()
    gerente = Equipe(c).com_cracha(Papel.GERENTE)
    _escalar(c)
    (envio,) = _listar(c, gerente)

    escalados.descartar(c.engine, CONTA_A, envio, pessoa=gerente)
    for _ in range(3):
        c.volta(CONTA_A)

    assert c.a.enviadas == []
    assert c.operacoes(CONTA_A) == ["bloqueada"]
    assert _auditoria(c) == [(gerente, "descartar_envio", envio.operacao_id, True)]


@pytest.mark.parametrize("decidir", DECISOES)
def test_quem_nao_e_gerente_nao_ve_nem_decide_e_a_recusa_fica_registrada(
    cenario: Fabrica, decidir: Decidir
) -> None:
    c = cenario()
    equipe = Equipe(c)
    gerente = equipe.com_cracha(Papel.GERENTE)
    de_outra_conta = Equipe(c, CONTA_B).com_cracha(Papel.GERENTE)
    _escalar(c)
    (envio,) = _listar(c, gerente)
    recusados = [
        equipe.titular,
        equipe.com_cracha(Papel.ATENDENTE),
        equipe.com_cracha(Papel.BOT),
        de_outra_conta,
        uuid.uuid4(),
    ]
    for pessoa in recusados:
        with pytest.raises(PermissionError):
            _listar(c, pessoa)
        with pytest.raises(PermissionError):
            decidir(c.engine, CONTA_A, envio, pessoa=pessoa)

    c.volta(CONTA_A)
    assert c.operacoes(CONTA_A) == ["escalada"] and c.a.enviadas == []
    registradas = _auditoria(c)
    assert [(linha[0], linha[3]) for linha in registradas] == [(p, False) for p in recusados]


def test_cracha_revogado_nao_decide_o_que_tinha_visto(cenario: Fabrica) -> None:
    c = cenario()
    equipe = Equipe(c)
    gerente = uuid.uuid4()
    with transacao(c.engine, CONTA_A) as tx:
        cracha = autorizacao.conceder_cracha(
            tx, equipe.titular, gerente, Papel.GERENTE, Escopo.conta()
        )
    _escalar(c)
    (envio,) = _listar(c, gerente)
    with transacao(c.engine, CONTA_A) as tx:
        assert autorizacao.revogar_cracha(tx, equipe.titular, cracha)
    for decidir in DECISOES:
        with pytest.raises(PermissionError):
            decidir(c.engine, CONTA_A, envio, pessoa=gerente)
    assert c.operacoes(CONTA_A) == ["escalada"]
    assert [linha[3] for linha in _auditoria(c)] == [False, False]


def test_gerente_de_outra_conta_nao_alcanca_o_envio_desta(cenario: Fabrica) -> None:
    c = cenario()
    gerente = Equipe(c).com_cracha(Papel.GERENTE)
    vizinho = Equipe(c, CONTA_B).com_cracha(Papel.GERENTE)
    _escalar(c)
    (envio,) = _listar(c, gerente)
    assert escalados.listar(c.engine, CONTA_B, pessoa=vizinho) == []
    for decidir in DECISOES:
        with pytest.raises(EscaladaMudou):
            decidir(c.engine, CONTA_B, envio, pessoa=vizinho)
    assert c.operacoes(CONTA_A) == ["escalada"]


def test_com_varias_lojas_so_decide_o_gerente_da_conta_inteira(cenario: Fabrica) -> None:
    c = cenario()
    equipe = Equipe(c, lojas=2)
    da_loja = equipe.com_cracha(Papel.GERENTE)
    da_conta = equipe.com_cracha(Papel.GERENTE, Escopo.conta())
    _escalar(c)
    (envio,) = _listar(c, da_conta)
    with pytest.raises(PermissionError):
        _listar(c, da_loja)
    with pytest.raises(PermissionError):
        escalados.reenviar(c.engine, CONTA_A, envio, pessoa=da_loja)
    escalados.reenviar(c.engine, CONTA_A, envio, pessoa=da_conta)
    c.volta(CONTA_A)
    assert len(c.a.enviadas) == 1


@pytest.mark.parametrize("decidir", DECISOES)
def test_decisao_repetida_nao_refaz_nada_nem_conta_como_decisao(
    cenario: Fabrica, decidir: Decidir
) -> None:
    c = cenario()
    gerente = Equipe(c).com_cracha(Papel.GERENTE)
    _escalar(c)
    (envio,) = _listar(c, gerente)
    escalados.reenviar(c.engine, CONTA_A, envio, pessoa=gerente)
    c.volta(CONTA_A)
    with pytest.raises(EscaladaMudou):
        decidir(c.engine, CONTA_A, envio, pessoa=gerente)
    c.volta(CONTA_A)
    assert len(c.a.enviadas) == 1
    assert [linha[1] for linha in _auditoria(c)] == ["reenviar_envio"]


def test_conta_travada_recusa_o_reenvio_sem_registrar_decisao(cenario: Fabrica) -> None:
    c = cenario()
    gerente = Equipe(c).com_cracha(Papel.GERENTE)
    _escalar(c)
    (envio,) = _listar(c, gerente)
    with transacao(c.engine, CONTA_A) as tx:
        travar_efeitos(tx, "incidente")
    with pytest.raises(EfeitosTravados):
        escalados.reenviar(c.engine, CONTA_A, envio, pessoa=gerente)
    assert c.operacoes(CONTA_A) == ["escalada"] and _auditoria(c) == []


def test_reenviada_com_uma_pessoa_na_conversa_nao_sai(cenario: Fabrica) -> None:
    c = cenario()
    gerente = Equipe(c).com_cracha(Papel.GERENTE)
    _escalar(c)
    (envio,) = _listar(c, gerente)
    (conversa,) = c.consulta(
        "SELECT id FROM core.conversas_conversa WHERE tenant_id = :t", t=CONTA_A
    )
    with transacao(c.engine, CONTA_A) as tx:
        assumir(tx, uuid.UUID(str(conversa[0])))
    escalados.reenviar(c.engine, CONTA_A, envio, pessoa=gerente)
    c.volta(CONTA_A)
    assert c.a.enviadas == []
    assert c.operacoes(CONTA_A) == ["bloqueada"]


def test_reenviada_com_a_conversa_ja_respondida_nao_gera_outra_resposta(cenario: Fabrica) -> None:
    c = cenario()
    gerente = Equipe(c).com_cracha(Papel.GERENTE)
    _escalar(c)
    (envio,) = _listar(c, gerente)
    c.a.cliente_escreve(texto="Ainda estou esperando")
    c.relogio.avancar(timedelta(minutes=2))
    c.volta(CONTA_A)
    c.volta(CONTA_A)
    assert len(c.a.enviadas) == 1 and c.operacoes(CONTA_A) == ["escalada", "aceita"]

    escalados.reenviar(c.engine, CONTA_A, envio, pessoa=gerente)
    for _ in range(4):
        c.relogio.avancar(timedelta(minutes=1))
        c.volta(CONTA_A)
    assert len(c.a.enviadas) == 1
    assert c.operacoes(CONTA_A) == ["falhou", "aceita"]
    assert ("efeitos", "recusado") in c.motivos()  # a equipe sabe que a reenviada não saiu


def test_reenviada_depois_de_o_cliente_escrever_da_lugar_a_uma_resposta_nova(
    cenario: Fabrica,
) -> None:
    c = cenario()
    gerente = Equipe(c).com_cracha(Papel.GERENTE)
    _escalar(c)
    (envio,) = _listar(c, gerente)
    escalados.reenviar(c.engine, CONTA_A, envio, pessoa=gerente)
    c.a.cliente_escreve(texto="Ainda estou esperando")
    c.atendimento.despachar(CONTA_A)
    assert c.a.enviadas == [] and c.operacoes(CONTA_A) == ["falhou"]

    c.relogio.avancar(timedelta(minutes=2))
    c.volta(CONTA_A)
    c.volta(CONTA_A)
    assert len(c.a.enviadas) == 1
    assert c.operacoes(CONTA_A) == ["falhou", "aceita"]
