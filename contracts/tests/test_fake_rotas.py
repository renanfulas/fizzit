"""Fake do contrato de rotas v1 e casos de contrato compartilhados."""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

import pytest
from pydantic import BaseModel

from contracts.canal import CanalRef
from contracts.conta import MarcaRef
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
    CanalInvalido,
    ContaDesconhecida,
    DiretorioDeRotas,
    OrigemAutenticada,
    OrigemNaoAutenticada,
    ReatribuicaoDesabilitada,
    RotaResolvida,
)

CANAL_A = CanalRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="canal-0001")
CANAL_B = CanalRef(tenant_id="conta-bbbbbbbbbbbbbbbbr", id="canal-0001")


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
        "comparação exata da origem",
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


def _sem_caixa(origem: OrigemAutenticada) -> OrigemAutenticada:
    if type(origem) is not OrigemAutenticada:
        return origem
    return OrigemAutenticada(namespace=origem.namespace.lower(), conexao=origem.conexao.lower())


@dataclass
class _IgnoraMaiusculas(DiretorioFalso):
    """Guarda e procura a chave sem caixa, como uma collation que ignora maiúsculas."""

    def resolver(self, origem: OrigemAutenticada) -> RotaResolvida | ContaDesconhecida:
        return super().resolver(_sem_caixa(origem))

    def vincular(self, origem: OrigemAutenticada, canal: CanalRef) -> RotaResolvida:
        return super().vincular(_sem_caixa(origem), canal)


@pytest.mark.parametrize(
    ("errada", "caso"),
    [
        (_IgnoraMaiusculas, "comparação exata da origem"),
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
    assert (a.tenant_id, b.tenant_id) == ("conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr")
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


def test_origem_em_maiusculas_do_exemplo_e_outra_origem() -> None:
    diretorio = DiretorioFalso(
        vinculos=[(OrigemAutenticada.model_validate(exemplos.ORIGEM), CANAL_A)]
    )
    consultada = OrigemAutenticada.model_validate(exemplos.ORIGEM_EM_MAIUSCULAS)
    assert diretorio.resolver(consultada) == ContaDesconhecida(origem=consultada)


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
        for proibido in (
            "inbox-secreta-0001",
            "conta-aaaaaaaaaaaaaaaag",
            "conta-bbbbbbbbbbbbbbbbr",
            "instalacao",
        ):
            assert proibido not in texto


def test_ignorar_maiusculas_tambem_viola_a_origem_devolvida() -> None:
    """O caso da revisão: vinculado ``aW5i``, resolver ``AW5I`` devolvia a origem ``aw5i``."""
    diretorio = _IgnoraMaiusculas()
    diretorio.vincular(origem_ficticia("aW5i"), CANAL_A)
    consultada = origem_ficticia("AW5I")
    saida = diretorio.resolver(consultada)
    assert saida.origem != consultada
    exato = DiretorioFalso(vinculos=[(origem_ficticia("aW5i"), CANAL_A)])
    assert exato.resolver(consultada) == ContaDesconhecida(origem=consultada)


RODADAS_DE_CONCORRENCIA = 300


def _disputar(diretorio: DiretorioFalso, origem: OrigemAutenticada) -> list[Any]:
    """Duas threads largam juntas e vinculam a mesma origem a canais de contas diferentes."""
    largada = threading.Barrier(2)
    saidas: list[Any] = [None, None]

    def tentar(indice: int, canal: CanalRef) -> None:
        largada.wait()
        try:
            saidas[indice] = diretorio.vincular(origem, canal)
        except ReatribuicaoDesabilitada as erro:
            saidas[indice] = erro

    threads = [
        threading.Thread(target=tentar, args=(0, CANAL_A)),
        threading.Thread(target=tentar, args=(1, CANAL_B)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return saidas


def test_vincular_concorrente_na_mesma_origem_tem_um_so_sucesso() -> None:
    """Duas threads, mesma origem, canais diferentes: um sucesso e uma recusa, toda rodada."""
    intervalo = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        for rodada in range(RODADAS_DE_CONCORRENCIA):
            diretorio = DiretorioFalso()
            origem = origem_ficticia(f"inbox-{rodada:04d}")
            saidas = _disputar(diretorio, origem)
            rotas = [s for s in saidas if isinstance(s, RotaResolvida)]
            recusas = [s for s in saidas if isinstance(s, ReatribuicaoDesabilitada)]
            assert (len(rotas), len(recusas)) == (1, 1), f"rodada {rodada}: {saidas!r}"
            assert diretorio.resolver(origem) == rotas[0]
    finally:
        sys.setswitchinterval(intervalo)


def test_subclasse_de_origem_e_recusada() -> None:
    """Subclasse passaria no isinstance e criaria um segundo vínculo para a mesma origem."""
    with pytest.raises(TypeError):

        class _OrigemDisfarcada(OrigemAutenticada):  # pyright: ignore[reportUnusedClass]
            pass


def _forjar(modelo: type[BaseModel], **valores: Any) -> Any:
    """Constrói sem validar, pelo caminho que fica fora da garantia de ``ModeloImutavel``."""
    return BaseModel.model_construct.__func__(modelo, **valores)  # type: ignore[attr-defined]


def test_fake_revalida_origem_forjada() -> None:
    diretorio = DiretorioFalso()
    forjada = _forjar(OrigemAutenticada, namespace="chatwoot instalacao", conexao="inbox 0001")
    with pytest.raises(OrigemNaoAutenticada):
        diretorio.vincular(forjada, CANAL_A)
    with pytest.raises(OrigemNaoAutenticada):
        diretorio.resolver(forjada)
    assert diretorio.consultas == 0


@pytest.mark.parametrize(
    "canal",
    [
        MarcaRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="marca-0001"),
        {"tipo": "canal", "tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "canal-0001"},
        "canal-0001",
        _forjar(CanalRef, tipo="canal", tenant_id="EMPRESA AAAA", id="canal-0001"),
    ],
    ids=["marca", "dicionario", "texto", "forjado"],
)
def test_fake_recusa_canal_invalido(canal: Any) -> None:
    diretorio = DiretorioFalso()
    with pytest.raises(CanalInvalido):
        diretorio.vincular(origem_ficticia(), canal)
    assert isinstance(diretorio.resolver(origem_ficticia()), ContaDesconhecida)


def test_origem_nao_autenticada_nao_conta_consulta() -> None:
    diretorio = DiretorioFalso()
    crua: Any = {"namespace": "chatwoot:instalacao-0001", "conexao": "inbox-0001"}
    with pytest.raises(OrigemNaoAutenticada):
        diretorio.resolver(crua)
    assert diretorio.consultas == 0
