"""Fake do contrato de rotas v1 e casos de contrato compartilhados."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

import pytest

from contracts.canal import CanalRef
from contracts.examples import rotas as exemplos
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.rotas import (
    CELULA_PADRAO,
    DiretorioFalso,
    casos_de_contrato,
    origem_ficticia,
)
from contracts.rotas import (
    CadastroDeVinculos,
    ContaDesconhecida,
    DiretorioDeRotas,
    OrigemAutenticada,
    OrigemNaoAutenticada,
    ReatribuicaoDesabilitada,
    RotaResolvida,
)

CANAL_A = CanalRef(tenant_id="empresa-aaaa", id="canal-0001")
CANAL_B = CanalRef(tenant_id="empresa-bbbb", id="canal-0001")


def verificar(factory: Callable[[], Any], casos: Iterable[CasoDeContrato]) -> None:
    """Mesmo laço de ``verificar_contrato`` do kit X0.3, que ``contracts`` não pode importar."""
    for caso in casos:
        resultado = caso.executar(factory())
        try:
            caso.verificar(resultado)
        except AssertionError as erro:
            raise AssertionError(f"contrato falhou em {caso.nome}: {erro}") from erro


def test_fake_cumpre_as_duas_portas() -> None:
    diretorio = DiretorioFalso()
    assert isinstance(diretorio, DiretorioDeRotas)
    assert isinstance(diretorio, CadastroDeVinculos)


def test_fake_passa_nos_casos_de_contrato() -> None:
    verificar(DiretorioFalso, casos_de_contrato())


def test_casos_cobrem_as_regras_do_contrato() -> None:
    nomes = {caso.nome for caso in casos_de_contrato()}
    assert {
        "resolve a conta da origem vinculada",
        "origem sem vínculo é conta desconhecida",
        "reatribuição de vínculo desabilitada",
        "nunca devolve dado de outra conta",
        "recusa origem não autenticada",
        "resolução é determinística",
    } <= nomes


# ---------------------------------------------------------------------------------------------
# Implementações erradas são reprovadas pelos casos
# ---------------------------------------------------------------------------------------------


@dataclass
class _ReatribuiEmSilencio(DiretorioFalso):
    def vincular(self, origem: OrigemAutenticada, canal: CanalRef) -> RotaResolvida:
        self._rotas.pop(origem, None)
        return super().vincular(origem, canal)


@dataclass
class _ContaPadrao(DiretorioFalso):
    def resolver(self, origem: OrigemAutenticada) -> RotaResolvida | ContaDesconhecida:
        resultado = super().resolver(origem)
        if isinstance(resultado, ContaDesconhecida) and self._rotas:
            return next(iter(self._rotas.values()))
        return resultado


@dataclass
class _SoPelaConexao(DiretorioFalso):
    def resolver(self, origem: OrigemAutenticada) -> RotaResolvida | ContaDesconhecida:
        for conhecida, rota in self._rotas.items():
            if conhecida.conexao == origem.conexao:
                return rota
        return ContaDesconhecida(origem=origem)


@dataclass
class _AceitaDicionario(DiretorioFalso):
    def resolver(self, origem: OrigemAutenticada) -> RotaResolvida | ContaDesconhecida:
        if isinstance(origem, dict):
            origem = OrigemAutenticada.model_validate(origem)
        return super().resolver(origem)


@pytest.mark.parametrize(
    ("errada", "caso"),
    [
        (_ReatribuiEmSilencio, "reatribuição de vínculo desabilitada"),
        (_ContaPadrao, "origem sem vínculo é conta desconhecida"),
        (_SoPelaConexao, "namespace separa origens de mesmo id"),
        (_AceitaDicionario, "recusa origem não autenticada"),
    ],
    ids=lambda v: v if isinstance(v, str) else v.__name__,
)
def test_casos_reprovam_implementacao_errada(errada: type[DiretorioFalso], caso: str) -> None:
    with pytest.raises(AssertionError, match=caso):
        verificar(errada, casos_de_contrato())


# ---------------------------------------------------------------------------------------------
# Comportamento próprio do fake
# ---------------------------------------------------------------------------------------------


def test_vinculos_iniciais_e_uma_celula() -> None:
    diretorio = DiretorioFalso(
        vinculos=[
            (origem_ficticia("inbox-0001"), CANAL_A),
            (origem_ficticia("inbox-0002"), CANAL_B),
        ]
    )
    a = diretorio.resolver(origem_ficticia("inbox-0001"))
    b = diretorio.resolver(origem_ficticia("inbox-0002"))
    assert isinstance(a, RotaResolvida) and isinstance(b, RotaResolvida)
    assert (a.tenant_id, b.tenant_id) == ("empresa-aaaa", "empresa-bbbb")
    assert a.celula == b.celula == CELULA_PADRAO
    assert diretorio.consultas == 2


def test_vinculos_iniciais_conflitantes_sao_recusados() -> None:
    origem = origem_ficticia()
    with pytest.raises(ReatribuicaoDesabilitada):
        DiretorioFalso(vinculos=[(origem, CANAL_A), (origem, CANAL_B)])


def test_ids_de_vinculo_sao_deterministicos() -> None:
    primeiro = DiretorioFalso().vincular(origem_ficticia(), CANAL_A)
    segundo = DiretorioFalso().vincular(origem_ficticia(), CANAL_A)
    assert primeiro.vinculo == segundo.vinculo
    outra_celula = DiretorioFalso(celula="celula-0002").vincular(origem_ficticia(), CANAL_A)
    assert outra_celula.vinculo != primeiro.vinculo


def test_conta_desconhecida_do_exemplo() -> None:
    diretorio = DiretorioFalso(
        vinculos=[(OrigemAutenticada.model_validate(exemplos.ORIGEM), CANAL_A)]
    )
    saida = diretorio.resolver(OrigemAutenticada.model_validate(exemplos.ORIGEM_SEM_VINCULO))
    assert saida == ContaDesconhecida.model_validate(exemplos.CONTA_DESCONHECIDA)


def test_erros_nao_carregam_origem_nem_conta() -> None:
    origem = origem_ficticia("inbox-secreta-0001")
    diretorio = DiretorioFalso(vinculos=[(origem, CANAL_A)])
    with pytest.raises(ReatribuicaoDesabilitada) as reatribuicao:
        diretorio.vincular(origem, CANAL_B)
    crua: Any = origem.model_dump()
    with pytest.raises(OrigemNaoAutenticada) as sem_autenticacao:
        diretorio.resolver(crua)
    for erro in (reatribuicao.value, sem_autenticacao.value):
        texto = str(erro) + repr(erro.args)
        for proibido in ("inbox-secreta-0001", "empresa-aaaa", "empresa-bbbb", "instalacao"):
            assert proibido not in texto


def test_origem_nao_autenticada_nao_conta_consulta() -> None:
    diretorio = DiretorioFalso()
    crua: Any = {"namespace": "chatwoot:instalacao-0001", "conexao": "inbox-0001"}
    with pytest.raises(OrigemNaoAutenticada):
        diretorio.resolver(crua)
    assert diretorio.consultas == 0
