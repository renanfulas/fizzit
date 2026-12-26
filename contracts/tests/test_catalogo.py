"""Modelos do contrato de catálogo v1."""

from __future__ import annotations

import inspect
from typing import Any

import pytest
from pydantic import ValidationError

from contracts.catalogo import (
    LIMITE_DE_ERROS,
    LIMITE_DE_ITENS,
    CargaDeCatalogo,
    CargaRecusada,
    CatalogoPublicado,
    ConsultaDeCatalogo,
    ErroDaCarga,
    FiltroDeCatalogo,
    ItemDeCatalogo,
    ItensConsultados,
    MotivoDaRecusa,
    PublicacaoDeCatalogo,
    VersaoObsoleta,
    chave_de_texto,
)
from contracts.examples import catalogo as exemplos
from contracts.fakes.catalogo import (
    AUTOR_FICTICIO,
    CatalogoFalso,
    carga_ficticia,
    escopo_ficticio,
    item_ficticio,
)


def test_exemplos_validos() -> None:
    carga = CargaDeCatalogo.model_validate(exemplos.CARGA)
    assert [item.preco.centavos for item in carga.itens] == [1350, 2450]
    assert carga.escopo.tenant_id == "conta-aaaaaaaaaaaaaaaag"
    assert CargaDeCatalogo.model_validate_json(carga.model_dump_json()) == carga
    assert CargaRecusada.model_validate(exemplos.RECUSA).erros[0].linha == 3
    assert VersaoObsoleta.model_validate(exemplos.OBSOLETA).atual == 2


@pytest.mark.parametrize("dados", exemplos.ITENS_INVALIDOS.values(), ids=exemplos.ITENS_INVALIDOS)
def test_item_invalido(dados: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ItemDeCatalogo.model_validate(dados)


@pytest.mark.parametrize("dados", exemplos.CARGAS_INVALIDAS.values(), ids=exemplos.CARGAS_INVALIDAS)
def test_carga_invalida(dados: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        CargaDeCatalogo.model_validate(dados)


def test_uma_linha_invalida_invalida_a_carga() -> None:
    ruim = exemplos.ITENS_INVALIDOS["preço zero"]
    for itens in ([exemplos.TORTA_PEQUENA, ruim], [ruim, exemplos.TORTA_PEQUENA]):
        with pytest.raises(ValidationError):
            CargaDeCatalogo.model_validate({**exemplos.CARGA, "itens": itens})


def test_limite_de_itens() -> None:
    itens = tuple(item_ficticio(f"i{n}", f"Item {n}") for n in range(LIMITE_DE_ITENS + 1))
    assert len(carga_ficticia(escopo_ficticio(), *itens[:-1]).itens) == LIMITE_DE_ITENS
    with pytest.raises(ValidationError):
        carga_ficticia(escopo_ficticio(), *itens)


def test_erro_nao_repete_o_conteudo_da_celula() -> None:
    with pytest.raises(ValidationError) as erro:
        ItemDeCatalogo.model_validate({**exemplos.TORTA_GRANDE, "nome": " Cliente Teste"})
    assert "Cliente Teste" not in str(erro.value)
    assert "Cliente Teste" not in repr(FiltroDeCatalogo(termo="Cliente Teste"))
    assert set(ErroDaCarga.model_fields) == {"linha", "campo", "motivo"}


def test_total_de_erros_cobre_a_lista() -> None:
    um = ErroDaCarga(linha=2, motivo=MotivoDaRecusa.INVALIDO)
    escopo = escopo_ficticio()
    assert CargaRecusada(escopo=escopo, erros=(um,), total_de_erros=300).total_de_erros == 300
    for erros, total in (((), 1), ((um, um), 1), ((um,) * (LIMITE_DE_ERROS + 1), 500)):
        with pytest.raises(ValidationError):
            CargaRecusada(escopo=escopo, erros=erros, total_de_erros=total)


def test_recibo_so_restaura_versao_anterior() -> None:
    recibo = CatalogoFalso([escopo_ficticio()]).publicacao.publicar(
        carga_ficticia(escopo_ficticio()), esperada=None, autor=AUTOR_FICTICIO
    )
    assert isinstance(recibo, CatalogoPublicado)
    with pytest.raises(ValidationError):
        recibo.model_copy(update={"restaura": recibo.versao})


def test_resposta_nao_repete_id() -> None:
    item = item_ficticio()
    with pytest.raises(ValidationError):
        ItensConsultados(
            escopo=escopo_ficticio(), versao=1, itens=(item,), nao_encontrados=(item.id,)
        )


def test_chave_de_texto_ignora_acento_e_maiuscula() -> None:
    assert chave_de_texto("Pão de AÇÚCAR") == chave_de_texto("pao de acucar")
    assert chave_de_texto("Torta G") != chave_de_texto("Torta P")


def _metodos(porta: type) -> set[str]:
    return {nome for nome, _ in inspect.getmembers(porta, callable) if not nome.startswith("_")}


def test_consulta_e_publicacao_sao_portas_separadas() -> None:
    assert _metodos(ConsultaDeCatalogo) == {"obter", "buscar"}
    assert _metodos(PublicacaoDeCatalogo) == {"publicar", "voltar"}
    falso = CatalogoFalso([escopo_ficticio()])
    assert not isinstance(falso.consulta, PublicacaoDeCatalogo)
    assert not isinstance(falso.publicacao, ConsultaDeCatalogo)


def test_toda_consulta_exige_o_escopo() -> None:
    for metodo in (ConsultaDeCatalogo.obter, ConsultaDeCatalogo.buscar):
        escopo = list(inspect.signature(metodo).parameters.values())[1]
        assert escopo.name == "escopo" and escopo.default is inspect.Parameter.empty


def test_filtro_nao_mostra_o_que_o_modelo_escreveu() -> None:
    filtro = FiltroDeCatalogo(termo="torta", grupo="falo sobre mim", categoria="meu endereco")
    assert not [t for t in ("torta", "falo sobre mim", "meu endereco") if t in repr(filtro)]
