"""A recusa do canal na outbox (C0.21; ADR-108, ADR-110): cada código com o próprio nome, e a
porta `RefazResposta` só para a resposta que caiu porque a conversa mudou."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from contracts.canal import (
    CODIGO_CONVERSA_DE_OUTRO_CONTATO,
    CODIGO_CONVERSA_INEXISTENTE,
    CODIGO_CONVERSA_MUDOU,
)
from core.base.api import transacao
from core.efeitos.api import (
    Desfecho,
    EstadoDaOperacao,
    TipoDeDesfecho,
    agregados_em_aberto,
)
from core.efeitos.dominio.modelos import codigo_seguro
from core.efeitos.tests.apoio import A, B, admitir, cena, concluir, motivos, registrar, situacao

RESPOSTA: dict[str, Any] = {
    "classe": "conversacional",
    "tipo_agregado": "conversa",
    "versao_controle": 1,
}


def _recusa(codigo: str) -> Desfecho:
    return Desfecho(tipo=TipoDeDesfecho.RECUSADO, codigo=codigo, definitivo=True)


class _Refaz:
    """Anota o que recebeu e devolve o combinado."""

    def __init__(self, resultado: Any = True) -> None:
        self.resultado = resultado
        self.origens: list[str] = []

    def refazer(self, tx: Any, origem: str) -> Any:
        self.origens.append(origem)
        if isinstance(self.resultado, Exception):
            tx.execute(text("SELECT 1/0"))  # aborta o bloco no banco, como um erro real
        return self.resultado


@pytest.mark.parametrize(
    ("codigo", "esperado"),
    [
        (CODIGO_CONVERSA_INEXISTENTE, "conversa_inexistente"),
        (CODIGO_CONVERSA_DE_OUTRO_CONTATO, "conversa_de_outro_contato"),
        (CODIGO_CONVERSA_MUDOU, "conversa_mudou"),
        ("Com Espaço", "recusado"),
        ("codigo-131047", "recusado"),
        (None, "recusado"),
    ],
)
def test_codigo_do_canal_chega_com_o_proprio_nome(codigo: object, esperado: str) -> None:
    assert codigo_seguro(codigo, "recusado") == esperado


@pytest.mark.banco
@pytest.mark.parametrize(
    ("codigo", "motivo", "alerta"),
    [
        (CODIGO_CONVERSA_INEXISTENTE, "conversa_inexistente", "recusado"),
        (
            CODIGO_CONVERSA_DE_OUTRO_CONTATO,
            "conversa_de_outro_contato",
            "conversa_de_outro_contato",
        ),
        (CODIGO_CONVERSA_MUDOU, "conversa_mudou", "recusado"),
    ],
)
def test_recusas_do_canal_chegam_distintas_a_operacao(
    banco: Engine, chaves: dict[str, Any], codigo: str, motivo: str, alerta: str
) -> None:
    c = cena(chaves)  # sem quem refaça
    operacao = registrar(banco, chaves[A], A, destinatario=uuid4(), **RESPOSTA).operacao_id
    [tentativa] = admitir(c.despachante, banco, A)
    concluir(c.despachante, banco, A, tentativa, _recusa(codigo))
    final = situacao(banco, A, operacao)
    assert (final.estado, final.motivo) == (EstadoDaOperacao.FALHOU, motivo)
    assert motivos(c.alertas, operacao) == [alerta]


@pytest.mark.banco
@pytest.mark.parametrize(
    ("resultado", "alertas"),
    [(True, []), (False, ["recusado"]), (1, ["recusado"]), (RuntimeError(), ["recusado"])],
)
def test_so_quem_cuidou_da_resposta_dispensa_o_alerta(
    banco: Engine, chaves: dict[str, Any], resultado: Any, alertas: list[str]
) -> None:
    c, refaz = cena(chaves), _Refaz(resultado)
    c.despachante._refaz = refaz
    registro = registrar(
        banco, chaves[A], A, origem="conversas:turno:0001", destinatario=uuid4(), **RESPOSTA
    )
    [tentativa] = admitir(c.despachante, banco, A)
    concluir(c.despachante, banco, A, tentativa, _recusa(CODIGO_CONVERSA_MUDOU))
    concluir(c.despachante, banco, A, tentativa, _recusa(CODIGO_CONVERSA_MUDOU))  # repetida
    assert refaz.origens == ["conversas:turno:0001"]
    final = situacao(banco, A, registro.operacao_id)
    assert (final.estado, final.motivo) == (EstadoDaOperacao.FALHOU, "conversa_mudou")
    assert motivos(c.alertas, registro.operacao_id) == alertas


@pytest.mark.banco
@pytest.mark.parametrize(
    ("campos", "desfecho"),
    [
        ({}, _recusa(CODIGO_CONVERSA_MUDOU)),  # aviso transacional
        (RESPOSTA, _recusa(CODIGO_CONVERSA_INEXISTENTE)),
        (RESPOSTA, Desfecho(tipo=TipoDeDesfecho.DESCONHECIDO)),
        (
            RESPOSTA,
            Desfecho(tipo=TipoDeDesfecho.RECUSADO, codigo=CODIGO_CONVERSA_MUDOU, definitivo=False),
        ),
    ],
)
def test_nada_mais_e_refeito(
    banco: Engine, chaves: dict[str, Any], campos: dict[str, Any], desfecho: Desfecho
) -> None:
    c, refaz = cena(chaves), _Refaz()
    c.despachante._refaz = refaz
    registrar(banco, chaves[A], A, destinatario=uuid4(), **campos)
    [tentativa] = admitir(c.despachante, banco, A)
    concluir(c.despachante, banco, A, tentativa, desfecho)
    assert refaz.origens == []


@pytest.mark.banco
def test_agregados_em_aberto_ate_a_operacao_terminar(banco: Engine, chaves: dict[str, Any]) -> None:
    c = cena(chaves)
    conversa, destino = uuid4(), uuid4()

    def abertos(conta: str = A, agregado: UUID | None = None) -> list[UUID]:
        with transacao(banco, conta, somente_leitura=True) as tx:
            return agregados_em_aberto(
                tx, tipo="conversa", precondicao="confere_a_conversa", agregado_id=agregado
            )

    confere = {"confere_a_conversa": True}
    registrar(banco, chaves[A], A, destinatario=uuid4(), **RESPOSTA)  # não declara a precondição
    registrar(banco, chaves[A], A, destinatario=uuid4(), precondicoes=confere)  # outro agregado
    assert abertos() == []
    for _ in range(2):
        registrar(
            banco,
            chaves[A],
            A,
            agregado=conversa,
            destinatario=destino,
            precondicoes=confere,
            **RESPOSTA,
        )
    assert abertos() == abertos(agregado=conversa) == [conversa]
    assert abertos(agregado=uuid4()) == abertos(conta=B) == []

    finais = (
        Desfecho(tipo=TipoDeDesfecho.ACEITO, id_externo="externo-0001"),
        _recusa(CODIGO_CONVERSA_MUDOU),
    )
    for final in finais:
        tentativas = admitir(c.despachante, banco, A)
        assert abertos() == [conversa]  # em voo ainda é aberta
        for tentativa in tentativas:
            concluir(c.despachante, banco, A, tentativa, final)
    assert abertos() == []
