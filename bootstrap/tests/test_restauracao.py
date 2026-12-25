"""Ensaio parcial da restauração (C0.8): o ritual do `bootstrap/` sobre o banco que voltou no tempo.

**Não é o ensaio real.** O PITR, o RPO e o RTO dependem da instância gerenciada da ADR-101, que
ainda não foi provisionada; aqui o estado pós-restore é simulado pelo banco (fotografia e volta das
tabelas, `core/efeitos/tests/apoio_restauracao.py`), sem prometer PITR. O provedor falso e o diário
em memória não voltam no tempo, como o provedor real e o armazenamento de objetos do diário.

Fixa o aceite que não depende da instância (ADR-53, ADR-60; critério 4 do `AGENTS.md`):

- restaurar a um ponto anterior ao envio não repete o efeito, e o que a leitura diz que nunca saiu
  escala sem reenvio automático;
- restaurar a um ponto anterior a uma exclusão a reaplica **antes** de liberar a conta; sem o recibo
  do diário, com o diário fora do ar ou com tipo sem aplicador, a conta segue suspensa;
- o diário de exclusões sobrevive ao restore (mora fora do banco) e nada nele é dado em claro;
- a restauração de uma conta não suspende a vizinha.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Connection, Engine, text

from bootstrap import restauracao
from bootstrap.atendimento.marcas import MarcasEmMemoria
from core.base.api import conta_da_transacao, transacao
from core.efeitos import api
from core.efeitos.api import EntradaDeExclusao, EstadoDaOperacao, RestauracaoConcluida
from core.efeitos.tests.apoio import (
    EM_VOO,
    ESPERA,
    PRAZO,
    A,
    B,
    cena,
    ciclo,
    ciclos,
    motivos,
    registrar,
    situacao,
    tabelas_de_efeitos,
)
from core.efeitos.tests.apoio_restauracao import (
    DiarioEmMemoria,
    fotografar,
    limites,
    restaurar,
)

pytestmark = pytest.mark.banco


class _Contas:
    """O diretório restaurado, para os testes: as contas da célula."""

    def __init__(self, *contas: str) -> None:
        self._contas = list(contas)

    def contas(self) -> list[str]:
        return self._contas


CONTATOS = "teste_restauracao.contato"


@pytest.fixture(scope="session")
def andaime_de_contatos(engine_admin: Engine, papel_app: str) -> Iterator[str]:
    """Tabela de andaime que faz o papel do dado de um módulo que sabe se excluir: o contato."""
    with engine_admin.connect() as con:
        con.execute(text("DROP SCHEMA IF EXISTS teste_restauracao CASCADE"))
        con.execute(text("CREATE SCHEMA teste_restauracao"))
        con.execute(
            text(
                "CREATE TABLE teste_restauracao.contato (tenant_id text NOT NULL, "
                "referencia text NOT NULL, PRIMARY KEY (tenant_id, referencia))"
            )
        )
        con.execute(text(f'GRANT USAGE ON SCHEMA teste_restauracao TO "{papel_app}"'))
        con.execute(text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON {CONTATOS} TO "{papel_app}"'))
    yield CONTATOS
    with engine_admin.connect() as con:
        con.execute(text("DROP SCHEMA IF EXISTS teste_restauracao CASCADE"))


@pytest.fixture
def banco(engine_admin: Engine, andaime: str, andaime_de_contatos: str, novo_engine: Any) -> Engine:
    tabelas = [f'core."{t}"' for t in tabelas_de_efeitos(engine_admin)]
    with engine_admin.connect() as con:
        con.execute(
            text(f"TRUNCATE {', '.join([*tabelas, f'{andaime}.estado', CONTATOS])} CASCADE")
        )
    engine: Engine = novo_engine()
    return engine


class AplicadorDeContatos:
    """O módulo dono do contato: acha a linha pela referência e apaga; repetir não faz nada."""

    def __init__(self) -> None:
        self.aplicadas: list[str | None] = []

    def aplicar(self, tx: Connection, entrada: EntradaDeExclusao) -> None:
        assert tx.in_transaction(), "o aplicador roda na transação curta da conta"
        self.aplicadas.append(entrada.referencia)
        tx.execute(
            text("DELETE FROM teste_restauracao.contato WHERE tenant_id = :c AND referencia = :r"),
            {"c": conta_da_transacao(tx), "r": entrada.referencia},
        )


def _inserir_contato(banco: Engine, conta: str, referencia: str) -> None:
    with transacao(banco, conta) as tx:
        tx.execute(
            text("INSERT INTO teste_restauracao.contato (tenant_id, referencia) VALUES (:c, :r)"),
            {"c": conta, "r": referencia},
        )


def _excluir_contato(banco: Engine, conta: str, referencia: str) -> None:
    with transacao(banco, conta) as tx:
        tx.execute(
            text("DELETE FROM teste_restauracao.contato WHERE tenant_id = :c AND referencia = :r"),
            {"c": conta, "r": referencia},
        )


def _contatos(engine_admin: Engine, conta: str) -> set[str]:
    with engine_admin.connect() as con:
        linhas = con.execute(
            text("SELECT referencia FROM teste_restauracao.contato WHERE tenant_id = :c"),
            {"c": conta},
        ).all()
    return {str(linha.referencia) for linha in linhas}


def _travada(banco: Engine, conta: str) -> bool:
    with transacao(banco, conta, somente_leitura=True) as tx:
        return bool(api.efeitos_travados(tx))


def test_restaurar_antes_de_uma_exclusao_a_reaplica_antes_de_liberar(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    diario = DiarioEmMemoria()
    apagado = api.pseudonimizar(chaves[A], "contato", "contato-0001")
    mantido = api.pseudonimizar(chaves[A], "contato", "contato-0002")
    _inserir_contato(banco, A, apagado)
    _inserir_contato(banco, A, mantido)
    fotografar(engine_admin, (CONTATOS,))  # o ponto da restauração: o contato ainda existe

    # Depois do ponto: a conta exclui o contato e a exclusão vai ao diário externo.
    _excluir_contato(banco, A, apagado)
    api.registrar_exclusao(
        diario,
        chaves[A],
        tipo="contato",
        identificador="contato-0001",
        geracao=None,
        em=c.relogio(),
    )
    assert _contatos(engine_admin, A) == {mantido}

    restaurar(engine_admin, (CONTATOS,))  # o banco volta a antes da exclusão
    assert _contatos(engine_admin, A) == {apagado, mantido}, "o restore trouxe o dado de volta"
    assert diario.cabeca(A) == 1, "o diário não é do banco restaurável: a exclusão não se perdeu"

    restauracao.iniciar(banco, _Contas(A), relogio=c.relogio, limites=limites())
    # Sem o recibo da reaplicação a conta não é liberada, e o dado apagado segue no banco.
    with pytest.raises(api.ExclusoesNaoReaplicadas):
        restauracao.liberar(banco, A, recibo=None, marcas=MarcasEmMemoria())  # type: ignore[arg-type]
    assert _travada(banco, A) is True
    assert _contatos(engine_admin, A) == {apagado, mantido}

    aplicador = AplicadorDeContatos()
    recibo = restauracao.reaplicar_exclusoes(
        banco, A, chave=chaves[A], diario=diario, aplicadores={"contato": aplicador}
    )
    assert aplicador.aplicadas == [apagado]
    assert _contatos(engine_admin, A) == {mantido}, "a exclusão foi reaplicada antes de liberar"
    assert (recibo.conta, recibo.ate, recibo.total) == (A, 1, 1)

    # Entre a reaplicação e a liberação, o banco antigo ainda tenta publicar outra exclusão: o
    # diário a recusa, em vez de guardá-la sem que ninguém a reaplique (#137).
    with pytest.raises(api.GeracaoEncerrada):
        api.registrar_exclusao(
            diario,
            chaves[A],
            tipo="contato",
            identificador="contato-0002",
            geracao=None,
            em=c.relogio(),
        )

    concluida = restauracao.liberar(banco, A, recibo=recibo, marcas=MarcasEmMemoria())
    assert concluida == RestauracaoConcluida(conta=A, escaladas=0, exclusoes_reaplicadas=1)
    assert _travada(banco, A) is False
    # O diário não tem dado em claro: nem o identificador nem o e-mail de um cliente.
    guardado = b"".join(diario.tudo_o_que_ficou_guardado())
    assert b"contato-0001" not in guardado
    assert apagado.encode() not in guardado


def test_a_conta_nao_e_liberada_com_tipo_sem_aplicador_nem_com_diario_fora_do_ar(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    diario = DiarioEmMemoria()
    api.registrar_exclusao(
        diario,
        chaves[A],
        tipo="contato",
        identificador="contato-0001",
        geracao=None,
        em=c.relogio(),
    )
    api.registrar_exclusao(
        diario, chaves[A], tipo="midia", identificador="midia-0001", geracao=None, em=c.relogio()
    )
    restauracao.iniciar(banco, _Contas(A), relogio=c.relogio, limites=limites())
    contatos = AplicadorDeContatos()

    # Ninguém sabe reaplicar `midia`: a entrada não é pulada, a conta fica suspensa.
    with pytest.raises(api.TipoSemAplicador):
        restauracao.reaplicar_exclusoes(
            banco, A, chave=chaves[A], diario=diario, aplicadores={"contato": contatos}
        )
    assert _travada(banco, A) is True

    # Diário fora do ar: sem leitura, sem recibo.
    diario.indisponivel = True
    with pytest.raises(api.DiarioIndisponivel):
        restauracao.reaplicar_exclusoes(
            banco, A, chave=chaves[A], diario=diario, aplicadores={"contato": contatos}
        )
    diario.indisponivel = False
    assert _travada(banco, A) is True

    # Chave de outra conta não reaplica o diário desta.
    with pytest.raises(ValueError, match="outra conta"):
        restauracao.reaplicar_exclusoes(
            banco, A, chave=chaves[B], diario=diario, aplicadores={"contato": contatos}
        )

    # Com todos os tipos cobertos, reaplica e libera (não há item da outbox a reconciliar).
    recibo = restauracao.reaplicar_exclusoes(
        banco,
        A,
        chave=chaves[A],
        diario=diario,
        aplicadores={"contato": contatos, "midia": AplicadorDeContatos()},
    )
    assert recibo.total == 2
    assert restauracao.liberar(banco, A, recibo=recibo, marcas=MarcasEmMemoria()).conta == A
    assert _travada(banco, A) is False


def test_ensaio_com_envio_exclusao_e_conta_vizinha(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    antigo = cena(chaves)
    diario = DiarioEmMemoria()
    enviado = registrar(banco, chaves[A], A, destinatario=uuid4())
    perdido = registrar(banco, chaves[A], A, destinatario=uuid4())
    antigo.provedor.roteiro[perdido.operacao_id] = ["timeout_nao_enviado"]  # nada saiu
    apagado = api.pseudonimizar(chaves[A], "contato", "contato-0001")
    mantido = api.pseudonimizar(chaves[A], "contato", "contato-0002")
    _inserir_contato(banco, A, apagado)
    _inserir_contato(banco, A, mantido)
    fotografar(engine_admin, (CONTATOS,))

    # Depois do ponto, o processo antigo envia, uma resposta se perde e o contato é excluído.
    ciclo(antigo.despachante, banco, A)
    assert sorted(antigo.provedor.executadas()) == sorted(
        [enviado.operacao_id, perdido.operacao_id]
    )
    _excluir_contato(banco, A, apagado)
    api.registrar_exclusao(
        diario,
        chaves[A],
        tipo="contato",
        identificador="contato-0001",
        geracao=None,
        em=antigo.relogio(),
    )

    restaurar(engine_admin, (CONTATOS,))  # o banco volta ao ponto: os dois itens voltam `pendente`
    vizinho = registrar(banco, chaves[B], B, destinatario=uuid4())
    novo = cena(chaves, provedor=antigo.provedor, relogio=antigo.relogio, alertas=antigo.alertas)

    assert restauracao.iniciar(banco, _Contas(A), relogio=antigo.relogio, limites=limites()) == {
        A: 2
    }
    assert restauracao.iniciar(banco, _Contas(A), relogio=antigo.relogio, limites=limites()) == {
        A: 2
    }  # repetir é seguro
    ciclos(novo.despachante, banco, antigo.relogio, A, B, voltas=2)

    # O vizinho não foi suspenso e seguiu enviando; o item da restaurada foi fechado pela leitura.
    assert situacao(banco, B, vizinho.operacao_id).estado == EstadoDaOperacao.ACEITA
    assert situacao(banco, A, enviado.operacao_id).estado == EstadoDaOperacao.ACEITA
    assert situacao(banco, A, perdido.operacao_id).estado == EstadoDaOperacao.DESCONHECIDA
    assert restauracao.situacao(banco, A) == api.SituacaoDaRestauracao(True, 1, 0)
    assert restauracao.situacao(banco, B) == api.SituacaoDaRestauracao(False, 0, 0)

    # O que a leitura diz que nunca saiu escala depois da carência, para uma pessoa decidir.
    antigo.relogio.avancar(EM_VOO + ESPERA)
    ciclo(novo.despachante, banco, A)
    assert situacao(banco, A, perdido.operacao_id).estado == EstadoDaOperacao.ESCALADA
    assert motivos(antigo.alertas, perdido.operacao_id)[-1] == "restauracao_nao_efetivada"
    assert restauracao.situacao(banco, A) == api.SituacaoDaRestauracao(True, 0, 1)

    recibo = restauracao.reaplicar_exclusoes(
        banco, A, chave=chaves[A], diario=diario, aplicadores={"contato": AplicadorDeContatos()}
    )
    assert _contatos(engine_admin, A) == {mantido}
    concluida = restauracao.liberar(banco, A, recibo=recibo, marcas=MarcasEmMemoria())
    assert (concluida.escaladas, concluida.exclusoes_reaplicadas) == (1, 1)

    # Liberada a conta, o que nasce depois sai, uma vez; o escalado e o já enviado não se repetem.
    novo_pedido = registrar(banco, chaves[A], A, destinatario=uuid4())
    ciclos(novo.despachante, banco, antigo.relogio, A, B, voltas=3)
    executadas = antigo.provedor.executadas()
    assert executadas.count(enviado.operacao_id) == 1, "o efeito enviado se repetiu"
    assert executadas.count(perdido.operacao_id) == 1, "o item escalado foi reenviado sozinho"
    assert executadas.count(novo_pedido.operacao_id) == 1
    assert executadas.count(vizinho.operacao_id) == 1
    assert situacao(banco, A, novo_pedido.operacao_id).estado == EstadoDaOperacao.ACEITA
    assert situacao(banco, A, perdido.operacao_id).estado == EstadoDaOperacao.ESCALADA
    assert all(len(saidas) <= 1 for saidas in antigo.provedor.efeitos.values())


def test_liberar_exige_conta_em_restauracao_e_nada_a_reconciliar(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    diario = DiarioEmMemoria()
    item = registrar(banco, chaves[A], A, destinatario=uuid4())

    def reaplicar(conta: str) -> api.ExclusoesReaplicadas:
        return restauracao.reaplicar_exclusoes(
            banco, conta, chave=chaves[conta], diario=diario, aplicadores={}
        )

    # Sem restauração em curso, nem o recibo sai.
    with pytest.raises(api.RestauracaoNaoIniciada):
        reaplicar(A)

    restauracao.iniciar(banco, _Contas(A, B), relogio=c.relogio, limites=limites())
    recibo = reaplicar(A)
    with pytest.raises(api.ReconciliacaoPendente) as erro:
        restauracao.liberar(banco, A, recibo=recibo, marcas=MarcasEmMemoria())
    assert erro.value.pendentes == 1
    assert _travada(banco, A) is True

    # O recibo é da conta: o de outra conta não libera esta.
    with pytest.raises(api.ExclusoesNaoReaplicadas):
        restauracao.liberar(banco, A, recibo=reaplicar(B), marcas=MarcasEmMemoria())

    c.provedor.efeitos[f"fz-{item.operacao_id.hex}"].append("externo-0001")
    ciclo(c.despachante, banco, A)
    # Repetir o início é seguro, mas o recibo tirado antes dele não vale mais.
    restauracao.iniciar(banco, _Contas(A, B), relogio=c.relogio, limites=limites())
    with pytest.raises(api.ExclusoesNaoReaplicadas):
        restauracao.liberar(banco, A, recibo=recibo, marcas=MarcasEmMemoria())
    recibo = reaplicar(A)
    assert restauracao.liberar(banco, A, recibo=recibo, marcas=MarcasEmMemoria()).escaladas == 0


def test_iniciar_recusa_conta_com_incidente_e_repetir_depois_de_soltar_e_seguro(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    registrar(banco, chaves[A], A, destinatario=uuid4())
    registrar(banco, chaves[B], B, destinatario=uuid4())
    with transacao(banco, B) as tx:
        api.travar_efeitos(tx, "incidente")

    with pytest.raises(api.TravaDeOutroMotivo) as erro:
        restauracao.iniciar(banco, _Contas(A, B), relogio=c.relogio, limites=limites())

    # A conta que veio antes ficou suspensa; a do incidente não foi tocada nem herdada.
    assert (erro.value.conta, erro.value.motivo) == (B, "incidente")
    assert restauracao.situacao(banco, A).em_curso is True
    assert restauracao.situacao(banco, B) == api.SituacaoDaRestauracao(False, 0, 0)
    assert _travada(banco, B) is True

    # Uma pessoa solta a trava do incidente, de forma explícita; repetir é seguro.
    with transacao(banco, B) as tx:
        api.liberar_efeitos(tx)
    assert restauracao.iniciar(banco, _Contas(A, B), relogio=c.relogio, limites=limites()) == {
        A: 1,
        B: 1,
    }
    assert restauracao.situacao(banco, B).em_curso is True


def test_segundo_restore_para_dentro_do_primeiro_nao_repete_o_envio(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    """A resposta registrada durante a trava sai na liberação. O segundo restore volta a um ponto em
    que ela ainda estava `pendente` e a trava já existia (#137; ADR-60; critério 4)."""
    c = cena(chaves)
    diario, marcas = DiarioEmMemoria(), MarcasEmMemoria()

    def ritual(despachante: Any) -> None:
        restauracao.iniciar(banco, _Contas(A), relogio=c.relogio, limites=limites())
        ciclos(despachante, banco, c.relogio, A, voltas=2)
        fechar()

    def fechar() -> None:
        recibo = restauracao.reaplicar_exclusoes(
            banco, A, chave=chaves[A], diario=diario, aplicadores={}
        )
        restauracao.liberar(banco, A, recibo=recibo, marcas=marcas)

    restauracao.iniciar(banco, _Contas(A), relogio=c.relogio, limites=limites())
    resposta = registrar(banco, chaves[A], A, destinatario=uuid4())
    fotografar(engine_admin)
    fechar()
    ciclos(c.despachante, banco, c.relogio, A, voltas=2)
    assert c.provedor.executadas() == [resposta.operacao_id]

    c.relogio.avancar(PRAZO + ESPERA)  # os prazos da foto já venceram quando ela volta
    restaurar(engine_admin)
    novo = cena(chaves, provedor=c.provedor, relogio=c.relogio, alertas=c.alertas)
    ritual(novo.despachante)
    ciclos(novo.despachante, banco, c.relogio, A, voltas=2)

    assert c.provedor.executadas() == [resposta.operacao_id], "o envio se repetiu"
    assert situacao(banco, A, resposta.operacao_id).estado == EstadoDaOperacao.ACEITA


def test_item_ja_marcado_volta_do_segundo_restore_com_prazo_novo(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    """Com o prazo da foto, escalaria sem nenhuma leitura, e uma pessoa reenviaria o que saiu."""
    c = cena(chaves)
    item = registrar(banco, chaves[A], A, destinatario=uuid4())
    fotografar(engine_admin)
    ciclos(c.despachante, banco, c.relogio, A, voltas=2)
    restaurar(engine_admin)
    restauracao.iniciar(banco, _Contas(A), relogio=c.relogio, limites=limites())
    fotografar(engine_admin)
    c.relogio.avancar(PRAZO + ESPERA)
    restaurar(engine_admin)

    novo = cena(chaves, provedor=c.provedor, relogio=c.relogio, alertas=c.alertas)
    restauracao.iniciar(banco, _Contas(A), relogio=c.relogio, limites=limites())
    ciclos(novo.despachante, banco, c.relogio, A, voltas=2)

    assert situacao(banco, A, item.operacao_id).estado == EstadoDaOperacao.ACEITA
    assert c.provedor.executadas() == [item.operacao_id]


def test_liberar_leva_a_marca_do_banco_ate_a_de_fora(banco: Engine, chaves: dict[str, Any]) -> None:
    restauracao.iniciar(banco, _Contas(A), relogio=cena(chaves).relogio, limites=limites())
    recibo = restauracao.reaplicar_exclusoes(
        banco, A, chave=chaves[A], diario=DiarioEmMemoria(), aplicadores={}
    )
    marcas = MarcasEmMemoria()
    marcas.avancar(A, 9)

    restauracao.liberar(banco, A, recibo=recibo, marcas=marcas)

    with transacao(banco, A, somente_leitura=True) as tx:
        assert api.marca_do_banco(tx) == 9
    assert marcas.ler(A) == 9
