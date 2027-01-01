"""Contrato de disponibilidade v1: modelos, exemplos, fake e os casos contra implementações
erradas (C2.13; ADR-128, ADR-143, ADR-144)."""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from typing import Any

import pytest
from pydantic import ValidationError

from contracts.conta import TenantContext
from contracts.disponibilidade import (
    AjusteAMao,
    AlteracaoAplicada,
    AlteracaoNegada,
    ComandoDeDisponibilidade,
    ComandosDeDisponibilidade,
    ConsultaDeDisponibilidade,
    MotivoDaRecusaDaAlteracao,
    PausasDaLoja,
    PedidoDeAlteracao,
    ReciboDaAlteracao,
    RevisaoDaAlteracao,
    RevisaoProposta,
    SituacaoAqui,
    ViaDaConfirmacao,
)
from contracts.examples import disponibilidade as exemplos
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.disponibilidade import (
    DisponibilidadeFalsa,
    casos_de_contrato,
    disponibilidade_falsa,
)

CASOS = casos_de_contrato()


def _reprova(nome: str, impl: object) -> None:
    caso: CasoDeContrato = next(c for c in CASOS if c.nome == nome)
    with pytest.raises(AssertionError):
        caso.verificar(caso.executar(impl))


@pytest.mark.parametrize("caso", CASOS, ids=lambda c: c.nome)
def test_o_fake_passa_nos_casos(caso: CasoDeContrato) -> None:
    caso.verificar(caso.executar(disponibilidade_falsa()))


def test_exemplos_validos() -> None:
    RevisaoDaAlteracao.model_validate(exemplos.REVISAO)
    ComandoDeDisponibilidade.model_validate(exemplos.COMANDO)
    PausasDaLoja.model_validate(exemplos.PAUSAS)
    PedidoDeAlteracao.model_validate(exemplos.PEDIDO)
    aplicada = AlteracaoAplicada.model_validate(exemplos.APLICADA)
    assert [a.app.id for a in aplicada.ajustes_a_mao] == ["app-um", "app-dois"]


def test_o_fake_atende_as_portas_e_elas_sao_separadas() -> None:
    falso = disponibilidade_falsa()
    assert isinstance(falso.comandos, ComandosDeDisponibilidade)
    assert isinstance(falso.consulta, ConsultaDeDisponibilidade)
    assert not hasattr(falso.consulta, "confirmar")
    assert not hasattr(falso.consulta, "propor")


def test_comando_repete_o_que_a_revisao_mostrou() -> None:
    revisao = RevisaoDaAlteracao.model_validate(exemplos.REVISAO)
    comando = ComandoDeDisponibilidade.da_revisao(revisao, ViaDaConfirmacao.BOTAO)
    assert comando.acao is revisao.acao
    assert comando.itens == tuple(i.item for i in revisao.itens)
    assert comando.versao_esperada == revisao.versao_esperada
    assert comando.valida_ate == revisao.valida_ate


@pytest.mark.parametrize(
    "mudanca",
    [{"itens": []}, {"itens": ["T", "T"]}, {"revisao": 0}, {"versao_esperada": -1}],
)
def test_comando_incompleto_ou_repetido_e_invalido(mudanca: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ComandoDeDisponibilidade.model_validate({**exemplos.COMANDO, **mudanca})


def test_aplicada_nao_manda_fazer_no_app_o_que_nao_vale_aqui() -> None:
    aplicada = AlteracaoAplicada.model_validate(exemplos.APLICADA)
    agora = [
        {**item.model_dump(), "situacao": SituacaoAqui.DISPONIVEL} for item in aplicada.agora
    ]
    # Repetição de uma pausa já desfeita: o recibo é antigo, e não há o que pausar nos apps.
    with pytest.raises(ValidationError):
        AlteracaoAplicada.model_validate(
            {**aplicada.model_dump(), "agora": agora, "repetido": True}
        )
    AlteracaoAplicada.model_validate(
        {**aplicada.model_dump(), "agora": agora, "repetido": True, "ajustes_a_mao": []}
    )
    # Recém-aplicada, a pausa aparece como pausada.
    with pytest.raises(ValidationError):
        AlteracaoAplicada.model_validate(
            {**aplicada.model_dump(), "agora": agora, "ajustes_a_mao": []}
        )


def test_negativa_so_lista_itens_quando_o_motivo_e_o_item() -> None:
    AlteracaoNegada(motivo=MotivoDaRecusaDaAlteracao.ITEM_DESCONHECIDO, itens=("X",))
    with pytest.raises(ValidationError):
        AlteracaoNegada(motivo=MotivoDaRecusaDaAlteracao.NAO_AUTORIZADO, itens=("X",))


# --- Os casos reprovam implementações erradas ------------------------------------------------


class _Troca:
    """As portas do fake, com uma delas adulterada."""

    def __init__(self, falso: DisponibilidadeFalsa, **portas: object) -> None:
        self._falso = falso
        self.comandos = portas.get("comandos", falso.comandos)
        self.consulta = portas.get("consulta", falso.consulta)

    def __getattr__(self, nome: str) -> Any:
        return getattr(self._falso, nome)


class _ReaplicaNaRepeticao:
    """Executa de novo em vez de devolver o recibo."""

    def __init__(self, falso: DisponibilidadeFalsa) -> None:
        self._falso = falso

    def propor(self, pedido: PedidoDeAlteracao) -> RevisaoProposta | AlteracaoNegada:
        return self._falso.comandos.propor(pedido)

    def confirmar(
        self, comando: ComandoDeDisponibilidade
    ) -> AlteracaoAplicada | AlteracaoNegada:
        resposta = self._falso.comandos.confirmar(comando)
        if isinstance(resposta, AlteracaoAplicada) and resposta.repetido:
            self._falso.reaplicar(comando)
        return resposta


class _SemCracha(_ReaplicaNaRepeticao):
    def confirmar(
        self, comando: ComandoDeDisponibilidade
    ) -> AlteracaoAplicada | AlteracaoNegada:
        self._falso.devolver_cracha(comando.pessoa)
        return self._falso.comandos.confirmar(comando)


class _PendentesDeTodaConta:
    """A consulta esquece de filtrar a conta."""

    def __init__(self, falso: DisponibilidadeFalsa) -> None:
        self._falso = falso

    def pausas(self, escopo: Any) -> PausasDaLoja:
        return self._falso.consulta.pausas(escopo)

    def pendentes(self, conta: TenantContext, pessoa: str) -> Sequence[RevisaoDaAlteracao]:
        return self._falso.todas_as_pendentes(pessoa)

    def ultima_aplicada(self, conta: TenantContext, pessoa: str) -> ReciboDaAlteracao | None:
        return self._falso.consulta.ultima_aplicada(conta, pessoa)


class _SemListaDosApps(_ReaplicaNaRepeticao):
    def confirmar(
        self, comando: ComandoDeDisponibilidade
    ) -> AlteracaoAplicada | AlteracaoNegada:
        resposta = self._falso.comandos.confirmar(comando)
        if not isinstance(resposta, AlteracaoAplicada):
            return resposta
        sem: tuple[AjusteAMao, ...] = ()
        return resposta.model_copy(update={"ajustes_a_mao": sem})


@pytest.mark.parametrize(
    ("nome", "porta", "errada"),
    [
        ("repetir depois de voltar não pausa de novo", "comandos", _ReaplicaNaRepeticao),
        ("quem não é titular nem gerente é negado", "comandos", _SemCracha),
        ("outra conta e outra loja não se misturam", "consulta", _PendentesDeTodaConta),
        ("confirma e diz o que fazer à mão em cada app", "comandos", _SemListaDosApps),
    ],
)
def test_caso_reprova_implementacao_errada(nome: str, porta: str, errada: type) -> None:
    falso = disponibilidade_falsa()
    _reprova(nome, _Troca(falso, **{porta: errada(falso)}))


def test_o_fake_nao_compartilha_estado_entre_instancias() -> None:
    assert dataclasses.is_dataclass(disponibilidade_falsa())
    assert disponibilidade_falsa() is not disponibilidade_falsa()
