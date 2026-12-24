"""Fakes do catálogo v1 contra os casos de contrato, e os casos contra implementações erradas."""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from contracts.catalogo import (
    LIMITE_DE_ERROS,
    CargaDeCatalogo,
    CargaRecusada,
    CatalogoPublicado,
    ConsultaDeCatalogo,
    EscopoDoCatalogo,
    FonteDeCatalogo,
    ItensConsultados,
    PublicacaoDeCatalogo,
    SemCatalogo,
    VersaoObsoleta,
)
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.catalogo import (
    AUTOR_FICTICIO,
    CatalogoFalso,
    FonteFalsa,
    carga_ficticia,
    casos_da_fonte,
    casos_de_contrato,
    cenario_da_fonte_falsa,
    escopo_ficticio,
    escopos_de_teste,
)

CASOS = casos_de_contrato()
CASOS_DA_FONTE = casos_da_fonte()


@pytest.mark.parametrize("pagina", [1, 7, 20])
@pytest.mark.parametrize("caso", CASOS, ids=lambda c: c.nome)
def test_fake_cumpre_o_contrato(caso: CasoDeContrato, pagina: int) -> None:
    falso = CatalogoFalso(escopos_de_teste().cadastrados, tamanho_da_pagina=pagina)
    caso.verificar(caso.executar(falso))


@pytest.mark.parametrize("caso", CASOS_DA_FONTE, ids=lambda c: c.nome)
def test_fonte_falsa_cumpre_o_contrato(caso: CasoDeContrato) -> None:
    caso.verificar(caso.executar(cenario_da_fonte_falsa()))


def test_portas() -> None:
    falso = CatalogoFalso([escopo_ficticio()])
    assert isinstance(falso.consulta, ConsultaDeCatalogo)
    assert isinstance(falso.publicacao, PublicacaoDeCatalogo)
    assert isinstance(cenario_da_fonte_falsa().valida, FonteDeCatalogo)


def test_publicacao_concorrente_tem_um_vencedor() -> None:
    escopo = escopo_ficticio()
    falso = CatalogoFalso([escopo])
    carga = carga_ficticia(escopo)
    with ThreadPoolExecutor(8) as executor:
        futuros = [
            executor.submit(falso.publicacao.publicar, carga, esperada=None, autor=AUTOR_FICTICIO)
            for _ in range(16)
        ]
        saidas = [futuro.result() for futuro in futuros]
    assert sum(isinstance(s, CatalogoPublicado) for s in saidas) == 1
    assert sum(isinstance(s, VersaoObsoleta) for s in saidas) == 15
    assert len(falso.publicacoes) == 1


def test_fonte_falsa_conta_todos_os_erros() -> None:
    linhas = [{"id": f"i{n}", "nome": "Item", "centavos": 0} for n in range(LIMITE_DE_ERROS + 5)]
    recusada = FonteFalsa(escopo_ficticio(), linhas).ler()
    assert isinstance(recusada, CargaRecusada)
    assert len(recusada.erros) == LIMITE_DE_ERROS
    assert recusada.total_de_erros == 2 * (LIMITE_DE_ERROS + 5)  # preço e disponibilidade


# Os casos precisam reprovar quem quebra o contrato.


class _ConsultaQueIgnoraALoja:
    """Consulta que procura o id em qualquer escopo."""

    def __init__(self, falso: CatalogoFalso, escopos: Sequence[EscopoDoCatalogo]) -> None:
        self._falso = falso
        self._escopos = escopos
        self.buscar = falso.consulta.buscar

    def obter(self, escopo: EscopoDoCatalogo, ids: Sequence[str]) -> ItensConsultados | SemCatalogo:
        certo = self._falso.consulta.obter(escopo, ids)
        for outro in self._escopos:
            resposta = self._falso.consulta.obter(outro, ids)
            if isinstance(certo, ItensConsultados) and isinstance(resposta, ItensConsultados):
                if len(resposta.itens) > len(certo.itens):
                    return resposta.model_copy(update={"escopo": escopo})
                achados = [i for i in resposta.itens if i.id in certo.nao_encontrados]
                if achados:
                    return certo.model_copy(
                        update={"itens": (*certo.itens, *achados), "nao_encontrados": ()}
                    )
        return certo


def test_casos_reprovam_vazamento_entre_lojas() -> None:
    class Errada:
        def __init__(self) -> None:
            escopos = escopos_de_teste().cadastrados
            falso = CatalogoFalso(escopos)
            self.consulta = _ConsultaQueIgnoraALoja(falso, escopos)
            self.publicacao = falso.publicacao

    caso = next(c for c in CASOS if c.nome == "loja e conta isoladas com o mesmo id")
    with pytest.raises(AssertionError):
        caso.verificar(caso.executar(Errada()))


def test_casos_reprovam_publicacao_sem_conferir_a_versao() -> None:
    class SemConferir:
        def __init__(self) -> None:
            falso = CatalogoFalso(escopos_de_teste().cadastrados)
            self.consulta = falso.consulta
            self.publicacao = self
            self.voltar = falso.publicacao.voltar
            self._publicar = falso.publicacao.publicar

        def publicar(
            self, carga: CargaDeCatalogo, *, esperada: int | None, autor: object
        ) -> object:
            saida = self._publicar(carga, esperada=esperada, autor=AUTOR_FICTICIO)
            if isinstance(saida, VersaoObsoleta):
                return self._publicar(carga, esperada=saida.atual, autor=AUTOR_FICTICIO)
            return saida

    caso = next(c for c in CASOS if c.nome == "versão obsoleta não publica")
    with pytest.raises(AssertionError):
        caso.verificar(caso.executar(SemConferir()))


def test_casos_reprovam_carga_parcial() -> None:
    cenario = cenario_da_fonte_falsa()
    completa = cenario.valida.ler()
    assert isinstance(completa, CargaDeCatalogo)
    parcial = completa.model_copy(update={"itens": completa.itens[:2]})

    class Parcial:
        def ler(self) -> CargaDeCatalogo | CargaRecusada:
            return parcial

    caso = next(c for c in CASOS_DA_FONTE if c.nome.startswith("preço ilegível"))
    with pytest.raises(AssertionError):
        caso.verificar(caso.executar(replace(cenario, ultimo_preco_ilegivel=Parcial())))
