"""Id externo com forma de telefone nunca vira `id_externo` da outbox (ADR-100, item 2).

A coluna `core.efeitos_operacao.id_externo` tem classe `interna`: guarda só o id opaco do
transporte. A recusa da forma de telefone (`^\\+?\\d{10,15}$`) segue o caminho do id fora do
contrato do #67: o efeito que saiu fica `aceita` sem id, com o alerta
`id_externo_fora_do_contrato`, nunca resultado desconhecido nem reenvio. O falso positivo
conhecido (id numérico do transporte com 10 dígitos ou mais) cai no mesmo caminho e perde só a
correlação de status.

Dados fictícios: `conta-aaaaaaaaaaaaaaaag`; os números com forma de telefone são montados em tempo
de execução e não pertencem a ninguém.
"""

from __future__ import annotations

import time
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine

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


def _forma_de_telefone(digitos: int = 13, mais: bool = True) -> str:
    """Forma de telefone fictícia (`+` e só dígitos), montada em execução."""
    return ("+" if mais else "") + "5" * 2 + "0" * (digitos - 2)


def _formas_de_telefone() -> list[str]:
    return [
        _forma_de_telefone(13),
        _forma_de_telefone(13, mais=False),
        _forma_de_telefone(10, mais=False),  # falso positivo: id numérico de 10 dígitos
        _forma_de_telefone(15),
        " " + _forma_de_telefone(12) + "\n",  # espaço nas pontas não escapa da recusa
        "١" * 11,  # dígito Unicode (arábico-índico) também conta como dígito
    ]


@pytest.mark.parametrize("valor", _formas_de_telefone(), ids=lambda _: "forma-de-telefone")
def test_id_externo_recusa_forma_de_telefone(valor: str) -> None:
    from core.efeitos.dominio.modelos import id_externo_fora_do_contrato, id_externo_valido

    assert id_externo_valido(valor) is None
    assert id_externo_fora_do_contrato(valor) is True


@pytest.mark.parametrize(
    "valor",
    [
        "123456789",  # id numérico do Chatwoot até 999.999.999
        "1" * 16,  # passa de 15 dígitos: não é a forma da decisão
        "+12345",
        "externo-0001",
        "55-11-0000-0000",  # telefone com separador: risco que sobra, documentado
    ],
    ids=["chatwoot-9", "dezesseis", "curto", "externo", "com-separador"],
)
def test_id_externo_aceita_id_fora_da_forma_de_telefone(valor: str) -> None:
    from core.efeitos.dominio.modelos import id_externo_fora_do_contrato, id_externo_valido

    assert id_externo_valido(valor) == valor
    assert id_externo_fora_do_contrato(valor) is False


def test_desfecho_e_reconciliado_nao_guardam_forma_de_telefone() -> None:
    from core.efeitos.api import Desfecho, Reconciliacao, Reconciliado, TipoDeDesfecho

    numero = _forma_de_telefone()
    desfecho = Desfecho(tipo=TipoDeDesfecho.ACEITO, id_externo=numero)
    lido = Reconciliado(situacao=Reconciliacao.EFETIVADO, id_externo=numero)
    assert desfecho.id_externo is None and desfecho.id_fora_do_contrato is True
    assert lido.id_externo is None and lido.id_fora_do_contrato is True
    for objeto in (desfecho, lido):
        assert numero not in repr(objeto) and numero not in str(vars(objeto))


def test_regex_do_telefone_e_linear_em_200_mil_caracteres() -> None:
    from core.efeitos.dominio.modelos import FORMA_DE_TELEFONE, id_externo_fora_do_contrato

    casos = [" " * 200_000, "+" * 200_000, "1" * 200_000, " " * 100_000 + "1" * 100_000 + "x"]
    for caso in casos:
        inicio = time.perf_counter()
        FORMA_DE_TELEFONE.fullmatch(caso)
        assert id_externo_fora_do_contrato(caso) is False
        assert time.perf_counter() - inicio < 1.0


class _DevolveTelefone(ProvedorFalso):
    """Transporte fora do contrato: devolve id com forma de telefone; a leitura segue o roteiro."""

    def __init__(self, numero: str, leitura: str = "efetivado") -> None:
        super().__init__()
        self.numero = numero
        self.leitura = leitura

    def executar(self, efeito: Any) -> str:
        super().executar(efeito)
        return self.numero

    def reconciliar(self, efeito: Any) -> Any:
        from core.efeitos.api import Reconciliacao, Reconciliado

        super().reconciliar(efeito)
        if self.leitura == "nao_efetivado":
            return Reconciliado(situacao=Reconciliacao.NAO_EFETIVADO)
        return Reconciliado(situacao=Reconciliacao.EFETIVADO, id_externo=self.numero)


@pytest.mark.banco
def test_envio_com_id_de_forma_de_telefone_fica_aceita_sem_id_e_alerta(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.efeitos.api import EstadoDaOperacao, TipoDeDesfecho

    numero = _forma_de_telefone()
    c = cena(chaves, provedor=_DevolveTelefone(numero))
    feita = registrar(banco, chaves[A], A, destinatario=uuid4())
    [tentativa] = admitir(c.despachante, banco, A)
    desfecho = c.despachante.executar(tentativa)
    assert desfecho.tipo is TipoDeDesfecho.ACEITO
    assert desfecho.id_externo is None and desfecho.id_fora_do_contrato is True
    concluir(c.despachante, banco, A, tentativa, desfecho)
    final = situacao(banco, A, feita.operacao_id)
    assert final.estado == EstadoDaOperacao.ACEITA and final.id_externo is None
    assert motivos(c.alertas, feita.operacao_id) == ["id_externo_fora_do_contrato"]
    for texto in [*linhas_de_efeitos(engine_admin), repr(desfecho), repr(final), repr(c.alertas)]:
        assert numero not in texto and numero[1:] not in texto


@pytest.mark.banco
def test_id_de_forma_de_telefone_no_envio_nao_reenvia_mesmo_com_leitura_nao_efetivado(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    """O envio deu certo e devolveu id com forma de telefone: tratar como desconhecido abriria
    reenvio se a leitura dissesse `NAO_EFETIVADO` depois da carência (critério 4)."""
    from core.efeitos.api import EstadoDaOperacao

    numero = _forma_de_telefone(11, mais=False)  # também o falso positivo do id numérico longo
    c = cena(chaves, provedor=_DevolveTelefone(numero, leitura="nao_efetivado"))
    feita = registrar(banco, chaves[A], A, destinatario=uuid4())
    for _ in range(8):  # bem além da carência e da espera
        ciclo(c.despachante, banco, A)
        c.relogio.avancar(timedelta(seconds=30))
    assert c.provedor.tipos(feita.operacao_id) == ["executar"]
    assert c.provedor.executadas() == [feita.operacao_id]
    final = situacao(banco, A, feita.operacao_id)
    assert final.estado == EstadoDaOperacao.ACEITA and final.id_externo is None
    assert motivos(c.alertas, feita.operacao_id) == ["id_externo_fora_do_contrato"]
    for texto in [*linhas_de_efeitos(engine_admin), repr(c.alertas)]:
        assert numero not in texto


@pytest.mark.banco
def test_id_de_forma_de_telefone_na_reconciliacao_fica_aceita_sem_id_e_alerta(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.efeitos.api import EstadoDaOperacao

    numero = _forma_de_telefone(12)
    provedor = _DevolveTelefone(numero)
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
    for texto in [*linhas_de_efeitos(engine_admin), repr(c.alertas)]:
        assert numero not in texto


@pytest.mark.banco
def test_coluna_id_externo_tem_classe_interna(engine_admin: Engine) -> None:
    """ADR-100, item 2(a): a coluna guarda só o id opaco do transporte, recusado o resto."""
    from sqlalchemy import text

    with engine_admin.connect() as con:
        comentario = con.execute(
            text(
                "SELECT col_description('core.efeitos_operacao'::regclass, attnum) "
                "FROM pg_attribute WHERE attrelid = 'core.efeitos_operacao'::regclass "
                "AND attname = 'id_externo'"
            )
        ).scalar_one()
    assert comentario == "classe:interna"
