"""Item `sem_rota` cuja rota passou a existir e que a interpretação recusa (issue #88, B1).

Antes, o reprocesso dava `Recusada("interpretacao")` e o item ficava na pseudo-conta com o prazo
curto da célula: no vencimento, o descarte apagava a única cópia e a mensagem do cliente se perdia.
Agora a cópia vai para a quarentena **da conta** (ADR-100, (1)(a)), pelo mesmo serviço da borda
(`QuarentenaDaConta`), com a chave e os limites da conta; o recibo `EmQuarentena(motivo=
"interpretacao")` leva o id do item da célula, que só então pode ser apagado. Se a cópia na conta
não persiste, a resposta é a recusa do motivo e o item da célula fica.

Dados fictícios: `conta-aaaaaaaaaaaaaaaag`, `conta-bbbbbbbbbbbbbbbbr`, ids sintéticos e marcadores
montados em tempo de execução.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any, cast

import pytest
from sqlalchemy import Engine, text

from contracts.rotas import OrigemAutenticada
from core.entrada import api
from core.entrada.tests.apoio_ingress import (
    CANAL_A,
    NS_A,
    A,
    B,
    contar,
    limites_da_conta,
    linhas,
    montar,
    receber,
    requisicao,
)

INBOX_SEM_ROTA = "inbox-0009"
ORIGEM = OrigemAutenticada(namespace=NS_A, conexao=INBOX_SEM_ROTA)
MARCADOR = "MARCADOR-" + "VENENO-CELULA"


def _veneno(numero: int) -> bytes:
    """Corpo que o interpretador do teste não lê (não é JSON), com o marcador."""
    return f"{MARCADOR}-{numero:04d}".encode()


def _na_celula(engine: Engine, ingress: Any) -> list[Any]:
    from core.base.api import transacao

    entrada = ingress.entrada
    with transacao(engine, entrada.conta_da_quarentena, somente_leitura=True) as tx:
        return list(entrada.listar_quarentena(tx, ORIGEM))


def _na_conta(engine: Engine, ingress: Any, conta: str) -> list[Any]:
    from core.base.api import transacao

    with transacao(engine, conta, somente_leitura=True) as tx:
        return list(ingress.entrada.listar_quarentena_da_conta(tx, ORIGEM))


def _duraveis(engine: Engine, conta: str) -> list[Any]:
    from core.base.api import transacao
    from core.efeitos.api import listar_alertas_pendentes

    with transacao(engine, conta, somente_leitura=True) as tx:
        return listar_alertas_pendentes(tx, modulo=api.MODULO_DO_ALERTA)


def _quarentenar_e_ligar_rota(engine: Engine, ingress: Any, id_evento: str, numero: int) -> Any:
    """Guarda a mensagem sem rota na célula, liga a rota e devolve o item da célula."""
    req = requisicao(id_evento, _veneno(numero), conexao=INBOX_SEM_ROTA)
    assert receber(engine, ingress, req).resultado == api.EmQuarentena()
    ingress.diretorio.vincular(ORIGEM, CANAL_A)
    [item] = _na_celula(engine, ingress)
    assert item.motivo == "sem_rota"
    return item


def _gravar(engine: Engine, ingress: Any, passo: Any) -> Any:
    from core.base.api import transacao

    with transacao(engine, passo.conta) as tx:
        return ingress.entrada.gravar(tx, passo)


def _apagar(engine: Engine, ingress: Any, item: Any, resultado: object) -> bool:
    from core.base.api import transacao

    entrada = ingress.entrada
    with transacao(engine, entrada.conta_da_quarentena) as tx:
        return bool(entrada.apagar_da_quarentena(tx, item, resultado=resultado))


@pytest.mark.banco
def test_reprocesso_venenoso_da_celula_vira_item_da_conta_e_so_depois_sai_da_celula(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    ingress = montar(chaves)
    item = _quarentenar_e_ligar_rota(banco_ingress, ingress, "evento-celula-0001", 1)
    entrada = ingress.entrada
    passo = entrada.preparar_reprocesso(item)
    assert passo is not None and passo.conta == A

    # Antes de a cópia existir na conta, nada libera apagar o item da célula.
    for invalido in (
        api.EmQuarentena(motivo="interpretacao"),  # recibo da borda, sem id
        api.EmQuarentena(motivo="interpretacao", quarentena_id=uuid.uuid4()),
        api.EmQuarentena(motivo="sem_rota", quarentena_id=item.id),
        api.Recusada("interpretacao"),
    ):
        with pytest.raises(api.ReprocessoNaoConfirmado):
            _apagar(banco_ingress, ingress, item, invalido)

    ingress.entrada.drenar_alertas()
    primeiro = _gravar(banco_ingress, ingress, passo)
    assert primeiro == api.EmQuarentena(motivo="interpretacao")
    assert primeiro.quarentena_id == item.id
    assert api.codigo_http(primeiro) == 200
    # A cópia da conta existe (chave e retenção da conta) e a da célula ainda está lá.
    [copia] = _na_conta(banco_ingress, ingress, A)
    assert copia.id != item.id and copia.conta == A and copia.id_evento == "evento-celula-0001"
    assert copia.recebido_em == item.recebido_em
    assert copia.expira_em == item.recebido_em + timedelta(days=30)
    assert [i.id for i in _na_celula(banco_ingress, ingress)] == [item.id]
    assert contar(engine_admin, "entrada_evento") == 0
    assert contar(engine_admin, "entrada_envelope") == 0
    [alerta] = _duraveis(banco_ingress, A)
    assert (alerta.motivo, alerta.referencia) == ("interpretacao", copia.id)
    assert ("interpretacao", ORIGEM) in {(a.motivo, a.origem) for a in entrada.drenar_alertas()}

    # Repetir o reprocesso (queda antes de apagar) não duplica: `Duplicada` com o id do item.
    segundo = _gravar(banco_ingress, ingress, passo)
    assert type(segundo) is api.Duplicada and segundo.quarentena_id == item.id
    assert [c.id for c in _na_conta(banco_ingress, ingress, A)] == [copia.id]
    assert len(_duraveis(banco_ingress, A)) == 1

    # Só agora a cópia da célula sai; a da conta fica.
    assert _apagar(banco_ingress, ingress, item, primeiro) is True
    assert _apagar(banco_ingress, ingress, item, segundo) is False
    assert _na_celula(banco_ingress, ingress) == []
    assert contar(engine_admin, "entrada_quarentena") == 1

    # Passado o prazo curto da célula, o descarte dela não alcança a cópia da conta.
    ingress.relogio.avancar(timedelta(days=2))
    from core.base.api import transacao

    with transacao(banco_ingress, entrada.conta_da_quarentena) as tx:
        assert entrada.descartar_vencidas(tx) == []
    assert [c.id for c in _na_conta(banco_ingress, ingress, A)] == [copia.id]

    # Outra conta não vê a cópia (RLS), nem pela mesma origem.
    assert _na_conta(banco_ingress, ingress, B) == []
    with transacao(banco_ingress, B, somente_leitura=True) as tx:
        assert tx.execute(text("SELECT count(*) FROM core.entrada_quarentena")).scalar_one() == 0
    for texto in [*linhas(engine_admin, "entrada_"), *linhas(engine_admin, "efeitos_alerta")]:
        assert MARCADOR not in texto and "evento-celula" not in texto


@pytest.mark.banco
@pytest.mark.parametrize(
    ("fonte", "motivo"),
    [
        (None, "quarentena_indisponivel"),
        (limites_da_conta(backlog_por_conta=1), "backlog_conta"),
    ],
)
def test_reprocesso_venenoso_sem_copia_na_conta_deixa_o_item_da_celula(
    banco_ingress: Engine,
    engine_admin: Engine,
    chaves: dict[str, Any],
    fonte: Any,
    motivo: str,
) -> None:
    limites = fonte
    ingress = montar(chaves, quarentena_da_conta=None if limites is None else (lambda _c: limites))
    if limites is not None:
        # Enche o backlog da conta com outra mensagem venenosa, pela borda.
        cheia = receber(banco_ingress, ingress, requisicao("evento-celula-0099", _veneno(99)))
        assert cheia.resultado == api.EmQuarentena(motivo="interpretacao")
    antes = contar(engine_admin, "entrada_quarentena")
    duraveis_antes = len(_duraveis(banco_ingress, A))
    item = _quarentenar_e_ligar_rota(banco_ingress, ingress, "evento-celula-0002", 2)
    passo = ingress.entrada.preparar_reprocesso(item)
    assert passo is not None
    resultado = _gravar(banco_ingress, ingress, passo)
    assert resultado == api.Recusada(cast(Any, motivo))
    assert api.codigo_http(resultado) != 200
    with pytest.raises(api.ReprocessoNaoConfirmado):
        _apagar(banco_ingress, ingress, item, resultado)
    # O item da célula fica; nada novo na conta, nem alerta durável.
    assert [i.id for i in _na_celula(banco_ingress, ingress)] == [item.id]
    assert contar(engine_admin, "entrada_quarentena") == antes + 1
    assert len(_duraveis(banco_ingress, A)) == duraveis_antes


@pytest.mark.banco
def test_retencao_da_conta_menor_que_a_idade_do_item_descarta_com_alerta(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    """A retenção da conta conta a partir do recebimento: a cópia pode nascer vencida. Ela ainda
    libera o item da célula, mas só some pelo descarte, com registro e alerta durável."""
    from core.base.api import transacao

    limites = limites_da_conta(retencao=timedelta(hours=1))
    ingress = montar(chaves, quarentena_da_conta=lambda _conta: limites)
    item = _quarentenar_e_ligar_rota(banco_ingress, ingress, "evento-celula-0090", 90)
    ingress.relogio.avancar(timedelta(hours=2))
    entrada = ingress.entrada
    passo = entrada.preparar_reprocesso(item)
    assert passo is not None
    resultado = _gravar(banco_ingress, ingress, passo)
    assert resultado == api.EmQuarentena(motivo="interpretacao")
    assert resultado.quarentena_id == item.id
    assert _apagar(banco_ingress, ingress, item, resultado) is True
    assert _na_celula(banco_ingress, ingress) == []
    assert _na_conta(banco_ingress, ingress, A) == []  # vencida: fora da listagem
    assert contar(engine_admin, "entrada_quarentena") == 1
    with transacao(banco_ingress, A) as tx:
        [registro] = entrada.descartar_vencidas_da_conta(tx)
    assert registro.id_evento == "evento-celula-0090"
    assert contar(engine_admin, "entrada_quarentena") == 0
    assert sorted(a.motivo for a in _duraveis(banco_ingress, A)) == ["descarte", "interpretacao"]
