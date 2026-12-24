"""Os casos de catálogo v1 passam nos fakes e reprovam implementações quebradas (X1.5)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import fields, replace
from typing import Any

import pytest

from connectors._testing import verificar_contrato
from contracts.catalogo import (
    AutorDaPublicacao,
    CampoDaCarga,
    CargaDeCatalogo,
    CargaRecusada,
    CatalogoPublicado,
    ConsultaDeCatalogo,
    ErroDaCarga,
    EscopoDoCatalogo,
    FiltroDeCatalogo,
    FonteDeCatalogo,
    FonteIndisponivel,
    ItensConsultados,
    MotivoDaRecusa,
    PaginaDeCatalogo,
    PublicacaoDeCatalogo,
    SemCatalogo,
    VersaoInexistente,
    VersaoObsoleta,
)
from contracts.dinheiro import Moeda
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.catalogo import (
    ITENS_DA_FONTE,
    CatalogoFalso,
    CenarioDaFonte,
    casos_da_fonte,
    casos_de_contrato,
    cenario_da_fonte_falsa,
    escopo_ficticio,
    escopos_de_teste,
)

ESCOPOS = escopos_de_teste()
Leitura = Callable[[FonteDeCatalogo], CargaDeCatalogo | CargaRecusada]


def _reprovados(factory: Callable[[], Any], casos: Iterable[CasoDeContrato]) -> set[str]:
    nomes = set()
    for caso in casos:
        try:
            verificar_contrato(factory, [caso])
        except AssertionError:
            nomes.add(caso.nome)
    return nomes


# ---------------------------------------------------------------------------------------------
# Fonte: o que o conector implementa
# ---------------------------------------------------------------------------------------------


class _Fonte:
    def __init__(self, fonte: FonteDeCatalogo, leitura: Leitura) -> None:
        self._fonte, self._leitura = fonte, leitura

    def ler(self) -> CargaDeCatalogo | CargaRecusada:
        return self._leitura(self._fonte)


def _cenario_com(leitura: Leitura) -> CenarioDaFonte:
    cenario = cenario_da_fonte_falsa()
    trocas: dict[str, Any] = {
        campo.name: _Fonte(getattr(cenario, campo.name), leitura)
        for campo in fields(cenario)
        if campo.name not in ("escopo", "linhas", "formato_incompativel")
    }
    return replace(cenario, **trocas)


def _carga_parcial(fonte: FonteDeCatalogo) -> CargaDeCatalogo | CargaRecusada:
    resposta = fonte.ler()
    if isinstance(resposta, CargaRecusada):
        return CargaDeCatalogo(escopo=resposta.escopo, moeda=Moeda.BRL, itens=ITENS_DA_FONTE[:2])
    return resposta


def _falha_vira_origem_vazia(fonte: FonteDeCatalogo) -> CargaDeCatalogo | CargaRecusada:
    try:
        return fonte.ler()
    except FonteIndisponivel:
        erro = ErroDaCarga(linha=None, campo=None, motivo=MotivoDaRecusa.VAZIA)
        return CargaRecusada(escopo=escopo_ficticio(), erros=(erro,), total_de_erros=1)


def _erro_guarda_a_resposta(fonte: FonteDeCatalogo) -> CargaDeCatalogo | CargaRecusada:
    try:
        return fonte.ler()
    except FonteIndisponivel as erro:
        raise FonteIndisponivel(erro.codigo, definitiva=erro.definitiva) from ValueError("corpo")


def _outra_conta(fonte: FonteDeCatalogo) -> CargaDeCatalogo | CargaRecusada:
    """Mesmo id de loja e de marca, noutra conta."""
    return fonte.ler().model_copy(update={"escopo": escopo_ficticio("conta-bbbbbbbbbbbbbbbbr")})


def _presume_a_moeda(fonte: FonteDeCatalogo) -> CargaDeCatalogo | CargaRecusada:
    resposta = fonte.ler()
    if isinstance(resposta, CargaRecusada) and resposta.erros[0].campo is CampoDaCarga.MOEDA:
        return CargaDeCatalogo(escopo=resposta.escopo, moeda=Moeda.BRL, itens=ITENS_DA_FONTE)
    return resposta


def test_casos_da_fonte_passam_no_fake() -> None:
    verificar_contrato(cenario_da_fonte_falsa, casos_da_fonte())


@pytest.mark.parametrize(
    ("leitura", "caso"),
    [
        (_carga_parcial, "preço ilegível na última linha recusa tudo"),
        (_falha_vira_origem_vazia, "origem indisponível não é catálogo vazio"),
        (_erro_guarda_a_resposta, "origem indisponível não é catálogo vazio"),
        (_outra_conta, "entrega a carga completa"),
        (_presume_a_moeda, "moeda inválida não é presumida"),
    ],
)
def test_casos_da_fonte_reprovam_fonte_quebrada(leitura: Leitura, caso: str) -> None:
    assert caso in _reprovados(lambda: _cenario_com(leitura), casos_da_fonte())


# ---------------------------------------------------------------------------------------------
# Consulta e publicação: o que o core implementa
# ---------------------------------------------------------------------------------------------


class _SobrescreveVersaoAntiga:
    """Publica por cima quando a versão esperada já passou."""

    def __init__(self, real: PublicacaoDeCatalogo) -> None:
        self._real = real

    def publicar(
        self, carga: CargaDeCatalogo, *, esperada: int | None, autor: AutorDaPublicacao
    ) -> CatalogoPublicado | VersaoObsoleta:
        resposta = self._real.publicar(carga, esperada=esperada, autor=autor)
        if isinstance(resposta, VersaoObsoleta) and resposta.atual is not None:
            return self._real.publicar(carga, esperada=resposta.atual, autor=autor)
        return resposta

    def voltar(
        self,
        escopo: EscopoDoCatalogo,
        *,
        para: int,
        esperada: int | None,
        autor: AutorDaPublicacao,
    ) -> CatalogoPublicado | VersaoObsoleta | VersaoInexistente:
        return self._real.voltar(escopo, para=para, esperada=esperada, autor=autor)


class _ConsultaSemConta:
    """Escolhe o catálogo pelo id da loja, sem olhar a conta."""

    def __init__(self, real: ConsultaDeCatalogo) -> None:
        self._real = real

    def obter(self, escopo: EscopoDoCatalogo, ids: Sequence[str]) -> ItensConsultados | SemCatalogo:
        if escopo.loja.id == ESCOPOS.norte.loja.id:
            escopo = ESCOPOS.norte
        return self._real.obter(escopo, ids)

    def buscar(
        self, escopo: EscopoDoCatalogo, filtro: FiltroDeCatalogo, cursor: str | None = None
    ) -> PaginaDeCatalogo | SemCatalogo | VersaoObsoleta:
        return self._real.buscar(escopo, filtro, cursor)


def _catalogo() -> CatalogoFalso:
    return CatalogoFalso(ESCOPOS.cadastrados)


def _com_versao_antiga() -> CatalogoFalso:
    catalogo = _catalogo()
    catalogo.publicacao = _SobrescreveVersaoAntiga(catalogo.publicacao)
    return catalogo


def _sem_conta() -> CatalogoFalso:
    catalogo = _catalogo()
    catalogo.consulta = _ConsultaSemConta(catalogo.consulta)
    return catalogo


def test_casos_do_catalogo_passam_no_fake() -> None:
    verificar_contrato(_catalogo, casos_de_contrato(ESCOPOS))


@pytest.mark.parametrize(
    ("factory", "caso"),
    [
        (_com_versao_antiga, "versão obsoleta não publica"),
        (_sem_conta, "loja e conta isoladas com o mesmo id"),
    ],
)
def test_casos_do_catalogo_reprovam_catalogo_quebrado(
    factory: Callable[[], CatalogoFalso], caso: str
) -> None:
    assert caso in _reprovados(factory, casos_de_contrato(ESCOPOS))
