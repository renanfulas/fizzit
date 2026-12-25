"""O resultado do reprocesso fica amarrado ao item da quarentena (issue #78, M1 do #77).

`gravar` devolve, no reprocesso, `Admitida` ou `Duplicada` com o id do item (`quarentena_id`, fora
da comparação e do `repr`); `apagar_da_quarentena` só apaga o item desse id. Resultado montado à
mão, recibo da borda ou recibo do reprocesso de outro item levantam `ReprocessoNaoConfirmado` e a
cópia fica, porque ela seria a única.

Dados fictícios: contas `conta-aaaaaaaaaaaaaaaag`, origens e eventos sintéticos.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text

from contracts.canal import CanalRef
from contracts.fakes.rotas import origem_ficticia
from core.base.api import transacao
from core.entrada.api import (
    Admitida,
    Duplicada,
    EmQuarentena,
    Recusada,
    ReprocessoNaoConfirmado,
    ResultadoDaEntrada,
)
from core.entrada.tests.apoio import Cena, cena, requisicao

A = "conta-aaaaaaaaaaaaaaaag"
CANAL_A = CanalRef(tenant_id=A, id="canal-0001")
TABELAS = ("entrada_evento", "entrada_quarentena", "entrada_quarentena_descarte")


@pytest.fixture
def banco(engine_app: Engine, engine_admin: Engine) -> Iterator[Engine]:
    lista = ", ".join(f"core.{t}" for t in TABELAS)
    with engine_admin.connect() as con:
        con.execute(text(f"TRUNCATE {lista}"))
    yield engine_app


def _receber(atual: Cena, engine: Engine, pedido: Any) -> ResultadoDaEntrada:
    passo = atual.entrada.preparar(pedido)
    if isinstance(passo, Recusada):
        return passo
    with transacao(engine, passo.conta) as tx:
        return atual.entrada.gravar(tx, passo)


def _na_quarentena(admin: Engine) -> int:
    with admin.connect() as con:
        return int(con.execute(text("SELECT count(*) FROM core.entrada_quarentena")).scalar_one())


def _reprocessar(atual: Cena, engine: Engine, quantos: int) -> list[tuple[Any, Any]]:
    """Dois itens em quarentena, a conta passa a existir e cada um volta pela admissão normal."""
    origem = origem_ficticia("inbox-0001")
    for numero in range(quantos):
        assert isinstance(_receber(atual, engine, requisicao(f"e-amarrado-{numero}")), EmQuarentena)
    atual.diretorio.vincular(origem, CANAL_A)
    entrada = atual.entrada
    with transacao(engine, entrada.conta_da_quarentena) as tx:
        itens = entrada.listar_quarentena(tx, origem)
    assert len(itens) == quantos
    pares = []
    for item in itens:
        passo = entrada.preparar_reprocesso(item)
        assert passo is not None
        with transacao(engine, passo.conta) as tx:
            pares.append((item, entrada.gravar(tx, passo)))
    return pares


def _apagar(atual: Cena, engine: Engine, item: Any, resultado: object) -> bool:
    entrada = atual.entrada
    with transacao(engine, entrada.conta_da_quarentena) as tx:
        return entrada.apagar_da_quarentena(tx, item, resultado=resultado)


@pytest.mark.banco
def test_admitida_forjada_nao_apaga_a_copia(banco: Engine, engine_admin: Engine) -> None:
    atual = cena()
    [(item, resultado)] = _reprocessar(atual, banco, 1)
    assert isinstance(resultado, Admitida)
    forjados: list[object] = [
        Admitida(),
        Duplicada(),
        Admitida(quarentena_id=uuid4()),
        Duplicada(quarentena_id=uuid4()),
        Admitida(quarentena_id=str(item.id)),  # type: ignore[arg-type]
    ]
    for forjado in forjados:
        with pytest.raises(ReprocessoNaoConfirmado) as erro:
            _apagar(atual, banco, item, forjado)
        assert str(item.id) not in str(erro.value)
    assert _na_quarentena(engine_admin) == 1
    assert _apagar(atual, banco, item, resultado) is True
    assert _na_quarentena(engine_admin) == 0


@pytest.mark.banco
def test_resultado_de_outro_item_nao_apaga_a_copia(banco: Engine, engine_admin: Engine) -> None:
    atual = cena()
    (item_1, resultado_1), (item_2, resultado_2) = _reprocessar(atual, banco, 2)
    assert isinstance(resultado_1, Admitida) and isinstance(resultado_2, Admitida)
    # Laço de lote com defeito: o resultado de um item usado para apagar o outro.
    for item, alheio in ((item_1, resultado_2), (item_2, resultado_1)):
        with pytest.raises(ReprocessoNaoConfirmado):
            _apagar(atual, banco, item, alheio)
    assert _na_quarentena(engine_admin) == 2
    assert _apagar(atual, banco, item_1, resultado_1) is True
    assert _apagar(atual, banco, item_2, resultado_2) is True
    assert _na_quarentena(engine_admin) == 0


@pytest.mark.banco
def test_duplicada_do_reprocesso_leva_o_id_do_item(banco: Engine, engine_admin: Engine) -> None:
    atual = cena()
    [(item, primeiro)] = _reprocessar(atual, banco, 1)
    passo = atual.entrada.preparar_reprocesso(item)
    assert passo is not None
    with transacao(banco, passo.conta) as tx:
        segundo = atual.entrada.gravar(tx, passo)
    assert isinstance(segundo, Duplicada)
    assert segundo.quarentena_id == item.id
    assert _apagar(atual, banco, item, segundo) is True
    assert _apagar(atual, banco, item, primeiro) is False  # já saiu
    assert _na_quarentena(engine_admin) == 0


@pytest.mark.banco
def test_recibo_da_borda_nao_apaga_item_da_quarentena(banco: Engine, engine_admin: Engine) -> None:
    atual = cena()
    [(item, _)] = _reprocessar(atual, banco, 1)
    da_borda = _receber(atual, banco, requisicao("e-borda-0001"))
    assert isinstance(da_borda, Admitida) and da_borda.quarentena_id is None
    with pytest.raises(ReprocessoNaoConfirmado):
        _apagar(atual, banco, item, da_borda)
    assert _na_quarentena(engine_admin) == 1


def test_recibo_compara_e_mostra_igual_sem_o_id_do_item() -> None:
    marcado = Admitida(quarentena_id=uuid4())
    assert marcado == Admitida() and Duplicada(quarentena_id=uuid4()) == Duplicada()
    assert str(marcado.quarentena_id) not in repr(marcado)
    assert repr(marcado) == repr(Admitida())


@pytest.mark.banco
def test_colisao_no_reprocesso_nao_libera_apagar_a_copia(
    banco: Engine, engine_admin: Engine
) -> None:
    """B2 da revisão: o mesmo id de evento já admitido na conta com outro conteúdo é colisão; o
    recibo sai sem `quarentena_id` e a cópia divergente fica na quarentena, com alerta."""
    atual = cena()
    origem = origem_ficticia("inbox-0001")
    quarentenado = requisicao("e-colisao-0001", corpo=b'{"content": "primeiro"}')
    assert isinstance(_receber(atual, banco, quarentenado), EmQuarentena)
    atual.diretorio.vincular(origem, CANAL_A)
    outro = requisicao("e-colisao-0001", corpo=b'{"content": "segundo"}')
    assert isinstance(_receber(atual, banco, outro), Admitida)
    atual.entrada.drenar_alertas()
    entrada = atual.entrada
    with transacao(banco, entrada.conta_da_quarentena) as tx:
        (item,) = entrada.listar_quarentena(tx, origem)
    passo = entrada.preparar_reprocesso(item)
    assert passo is not None
    with transacao(banco, passo.conta) as tx:
        resultado = entrada.gravar(tx, passo)
    assert isinstance(resultado, Duplicada) and resultado.quarentena_id is None
    assert [a.motivo for a in entrada.drenar_alertas()] == ["colisao"]
    with pytest.raises(ReprocessoNaoConfirmado):
        _apagar(atual, banco, item, resultado)
    assert _na_quarentena(engine_admin) == 1
