"""WAMID real nunca vira `id_externo` da outbox (issue #67, ADR-98).

O recibo do transporte carrega o id dele (o do Chatwoot, ADR-96), nunca o WAMID, que embute o
telefone. Envio e reconciliação recusam a forma real (`wamid.` mais 24 ou mais caracteres base64,
sem diferenciar maiúsculas) antes de gravar ou devolver; o valor não aparece no banco, no
`Desfecho`, na `SituacaoDaOperacao`, no alerta nem em exceção. Id sintético curto e id do Chatwoot
seguem valendo.

Dados fictícios: `conta-aaaaaaaaaaaaaaaag`; o WAMID de forma real é montado em tempo de execução
(nunca literal no repositório) e não tem telefone embutido.
"""

from __future__ import annotations

import time
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text

from core.efeitos.tests.apoio import (
    A,
    ProvedorFalso,
    admitir,
    cena,
    ciclo,
    concluir,
    linhas_de_efeitos,
    motivos,
    registrar,
    situacao,
)

PREFIXO = "wa" + "mid."


def _wamid_real(corpo: str = "A" * 24) -> str:
    """Forma de WAMID real (24 ou mais caracteres depois de `wamid.`), montada em execução."""
    return PREFIXO + corpo


def _formas_reais() -> list[str]:
    return [
        _wamid_real(),
        _wamid_real("HBgL" + "Q" * 36 + "=="),
        PREFIXO.upper() + "A" * 30,
        _wamid_real("ab-_" * 8),  # base64url
        "chatwoot:" + _wamid_real(),  # embutido em outro texto
        "msg_" + _wamid_real("Zz09" * 10),
    ]


@pytest.mark.parametrize("valor", _formas_reais(), ids=lambda _: "forma-real")
def test_id_externo_recusa_wamid_real(valor: str) -> None:
    from core.efeitos.dominio.modelos import id_externo_valido

    assert id_externo_valido(valor) is None


@pytest.mark.parametrize(
    "valor",
    [
        PREFIXO + "A" * 23,  # sintético: menos de 24 caracteres depois de `wamid.`
        PREFIXO + "ficticio-0001",
        "12345",  # id numérico de mensagem do Chatwoot
        "externo-0001",
        "mensagem-0042",
    ],
    ids=["sintetico-23", "sintetico-curto", "chatwoot", "externo", "mensagem"],
)
def test_id_externo_aceita_id_sintetico_e_do_chatwoot(valor: str) -> None:
    from core.efeitos.dominio.modelos import id_externo_valido

    assert id_externo_valido(valor) == valor


def test_desfecho_e_reconciliado_nao_guardam_wamid() -> None:
    from core.efeitos.api import Desfecho, Reconciliacao, Reconciliado, TipoDeDesfecho

    real = _wamid_real()
    desfecho = Desfecho(tipo=TipoDeDesfecho.ACEITO, id_externo=real)
    lido = Reconciliado(situacao=Reconciliacao.EFETIVADO, id_externo=real)
    assert desfecho.id_externo is None
    assert lido.id_externo is None
    for objeto in (desfecho, lido):
        assert real not in repr(objeto) and real not in str(vars(objeto))
    assert Desfecho(tipo=TipoDeDesfecho.ACEITO, id_externo="12345").id_externo == "12345"


def test_regex_do_wamid_e_linear_em_200_mil_caracteres() -> None:
    from core.efeitos.dominio.modelos import WAMID_REAL, id_externo_valido

    casos = [
        PREFIXO * 33_334,
        PREFIXO + "A" * 200_000,
        ("a" * 23 + ".") * 8_334,
        "w" * 200_000,
    ]
    for caso in casos:
        inicio = time.perf_counter()
        WAMID_REAL.search(caso)
        assert id_externo_valido(caso) is None  # longo demais: recusado antes da regex
        assert time.perf_counter() - inicio < 1.0


class _DevolveWamid(ProvedorFalso):
    """Transporte fora do contrato: devolve o WAMID no envio; a leitura responde pelo roteiro."""

    def __init__(self, real: str, leitura: str = "efetivado") -> None:
        super().__init__()
        self.real = real
        self.leitura = leitura

    def executar(self, efeito: Any) -> str:
        super().executar(efeito)
        return self.real

    def reconciliar(self, efeito: Any) -> Any:
        from core.efeitos.api import Reconciliacao, Reconciliado

        super().reconciliar(efeito)
        if self.leitura == "nao_efetivado":
            return Reconciliado(situacao=Reconciliacao.NAO_EFETIVADO)
        return Reconciliado(situacao=Reconciliacao.EFETIVADO, id_externo=self.real)


def _sem_o_valor(real: str, textos: list[str]) -> None:
    for texto in textos:
        assert real not in texto
        assert real[len(PREFIXO) :] not in texto


@pytest.mark.banco
def test_wamid_do_provedor_nao_chega_ao_banco_ao_recibo_nem_a_situacao(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.efeitos.api import EstadoDaOperacao, TipoDeDesfecho

    real = _wamid_real("HBgL" + "Q" * 36)
    c = cena(chaves, provedor=_DevolveWamid(real))
    feita = registrar(banco, chaves[A], A, destinatario=uuid4())

    # Envio: o efeito saiu; o id devolvido é WAMID, descartado; o recibo sai sem ele.
    [tentativa] = admitir(c.despachante, banco, A)
    desfecho = c.despachante.executar(tentativa)
    assert desfecho.tipo is TipoDeDesfecho.ACEITO
    assert desfecho.id_externo is None and desfecho.id_fora_do_contrato is True
    concluir(c.despachante, banco, A, tentativa, desfecho)
    final = situacao(banco, A, feita.operacao_id)
    assert final.estado == EstadoDaOperacao.ACEITA
    assert final.id_externo is None
    assert motivos(c.alertas, feita.operacao_id) == ["id_externo_fora_do_contrato"]
    _sem_o_valor(
        real,
        [
            *linhas_de_efeitos(engine_admin),
            repr(desfecho),
            repr(final),
            str(vars(final)),
            repr(c.alertas),
            str([vars(alerta) for alerta in c.alertas]),
        ],
    )


@pytest.mark.banco
def test_wamid_no_envio_nao_reenvia_mesmo_com_leitura_nao_efetivado(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    """M1 da revisão: tratar o WAMID como desconhecido abriria reenvio se a leitura dissesse
    `NAO_EFETIVADO` depois da carência; o efeito já saiu e não pode sair de novo (critério 4)."""
    from core.efeitos.api import EstadoDaOperacao

    real = _wamid_real("HBgL" + "R" * 36)
    c = cena(chaves, provedor=_DevolveWamid(real, leitura="nao_efetivado"))
    feita = registrar(banco, chaves[A], A, destinatario=uuid4())
    for _ in range(8):  # bem além da carência e da espera
        ciclo(c.despachante, banco, A)
        c.relogio.avancar(timedelta(seconds=30))
    assert c.provedor.tipos(feita.operacao_id) == ["executar"]
    assert c.provedor.executadas() == [feita.operacao_id]
    final = situacao(banco, A, feita.operacao_id)
    assert final.estado == EstadoDaOperacao.ACEITA and final.id_externo is None
    assert motivos(c.alertas, feita.operacao_id) == ["id_externo_fora_do_contrato"]
    _sem_o_valor(real, [*linhas_de_efeitos(engine_admin), repr(c.alertas)])


@pytest.mark.banco
def test_wamid_na_reconciliacao_fica_aceita_sem_id_e_alerta(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.efeitos.api import EstadoDaOperacao

    real = _wamid_real("HBgL" + "S" * 36)
    provedor = _DevolveWamid(real)
    c = cena(chaves, provedor=provedor)
    feita = registrar(banco, chaves[A], A, destinatario=uuid4())
    provedor.roteiro[feita.operacao_id] = ["timeout_enviado"]
    ciclo(c.despachante, banco, A)
    assert situacao(banco, A, feita.operacao_id).estado == EstadoDaOperacao.DESCONHECIDA
    c.relogio.avancar(timedelta(seconds=10))
    ciclo(c.despachante, banco, A)
    final = situacao(banco, A, feita.operacao_id)
    assert c.provedor.tipos(feita.operacao_id) == ["executar", "reconciliar"]
    assert final.estado == EstadoDaOperacao.ACEITA and final.id_externo is None
    assert motivos(c.alertas, feita.operacao_id) == [
        "resultado_desconhecido",
        "id_externo_fora_do_contrato",
    ]
    _sem_o_valor(real, [*linhas_de_efeitos(engine_admin), repr(c.alertas)])


@pytest.mark.banco
def test_linha_antiga_com_wamid_nao_e_devolvida_na_situacao(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.efeitos.api import EstadoDaOperacao

    c = cena(chaves)
    feita = registrar(banco, chaves[A], A, destinatario=uuid4())
    ciclo(c.despachante, banco, A)
    assert situacao(banco, A, feita.operacao_id).estado == EstadoDaOperacao.ACEITA
    # Uma linha gravada antes da recusa (simulada pelo administrador, acima da RLS).
    with engine_admin.begin() as con:
        con.execute(
            text("UPDATE core.efeitos_operacao SET id_externo = :x WHERE id = :i"),
            {"x": _wamid_real(), "i": feita.operacao_id},
        )
    lida = situacao(banco, A, feita.operacao_id)
    assert lida.id_externo is None
    assert _wamid_real() not in repr(lida)
