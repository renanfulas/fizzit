"""Aceite da ADR-132: publica só quando a origem muda, sem desfazer a volta, e guarda 30 versões."""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, text

from contracts.catalogo import (
    CargaDeCatalogo,
    CatalogoPublicado,
    EscopoDesconhecido,
    EscopoDoCatalogo,
    FiltroDeCatalogo,
    PaginaDeCatalogo,
    VersaoInexistente,
    VersaoObsoleta,
)
from contracts.fakes.catalogo import (
    AUTOR_FICTICIO,
    carga_ficticia,
    escopo_ficticio,
    item_ficticio,
)
from core.base.api import transacao
from core.catalogo import api
from core.catalogo.dominio.listagem import resumo_da_carga
from core.catalogo.tests.apoio import novos_escopos

Resultado = CatalogoPublicado | api.SemMudanca | VersaoObsoleta


def _carga(escopo: EscopoDoCatalogo, preco: int = 1000) -> CargaDeCatalogo:
    return carga_ficticia(
        escopo,
        item_ficticio("i1", "Item um", preco),
        item_ficticio("i2", "Item dois", 2000),
    )


def _sincronizar(engine: Engine, carga: CargaDeCatalogo, *, forcar: bool = False) -> Resultado:
    with transacao(engine, carga.escopo.tenant_id) as tx:
        esperada = api.versao_vigente(tx, carga.escopo)
        return api.publicar_se_mudou(
            tx, carga, esperada=esperada, autor=AUTOR_FICTICIO, forcar=forcar
        )


def _voltar(engine: Engine, escopo: EscopoDoCatalogo, para: int, esperada: int) -> object:
    with transacao(engine, escopo.tenant_id) as tx:
        return api.voltar(tx, escopo, para=para, esperada=esperada, autor=AUTOR_FICTICIO)


def _precos(engine: Engine, escopo: EscopoDoCatalogo) -> tuple[int, list[int]]:
    with transacao(engine, escopo.tenant_id, somente_leitura=True) as tx:
        pagina = api.buscar(tx, escopo, FiltroDeCatalogo())
    assert isinstance(pagina, PaginaDeCatalogo)
    return pagina.versao, sorted(item.preco.centavos for item in pagina.itens)


@pytest.mark.banco
def test_so_publica_quando_a_origem_muda(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    primeira = _sincronizar(engine_app, _carga(escopo))
    assert isinstance(primeira, CatalogoPublicado) and primeira.versao == 1
    assert _sincronizar(engine_app, _carga(escopo)) == api.SemMudanca(versao=1)
    segunda = _sincronizar(engine_app, _carga(escopo, preco=1100))
    assert isinstance(segunda, CatalogoPublicado) and segunda.versao == 2
    assert _precos(engine_app, escopo) == (2, [1100, 2000])


@pytest.mark.banco
def test_a_ordem_das_linhas_nao_e_mudanca(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    carga = _carga(escopo)
    _sincronizar(engine_app, carga)
    invertida = carga_ficticia(escopo, *reversed(carga.itens))
    assert _sincronizar(engine_app, invertida) == api.SemMudanca(versao=1)


@pytest.mark.banco
def test_a_volta_vale_ate_a_origem_mudar(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    _sincronizar(engine_app, _carga(escopo, preco=1000))
    _sincronizar(engine_app, _carga(escopo, preco=9900))  # preço errado na planilha
    assert isinstance(_voltar(engine_app, escopo, para=1, esperada=2), CatalogoPublicado)

    assert _sincronizar(engine_app, _carga(escopo, preco=9900)) == api.SemMudanca(versao=3)
    assert _precos(engine_app, escopo) == (3, [1000, 2000])

    corrigida = _sincronizar(engine_app, _carga(escopo, preco=1200))
    assert isinstance(corrigida, CatalogoPublicado)
    assert _precos(engine_app, escopo) == (4, [1200, 2000])


@pytest.mark.banco
def test_forcar_publica_mesmo_sem_mudanca(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    _sincronizar(engine_app, _carga(escopo, preco=1000))
    _sincronizar(engine_app, _carga(escopo, preco=1100))
    _voltar(engine_app, escopo, para=1, esperada=2)
    forcada = _sincronizar(engine_app, _carga(escopo, preco=1100), forcar=True)
    assert isinstance(forcada, CatalogoPublicado)
    assert _precos(engine_app, escopo) == (4, [1100, 2000])


@pytest.mark.banco
def test_publicacao_avulsa_nao_muda_o_que_a_origem_publicou(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    _sincronizar(engine_app, _carga(escopo, preco=1000))
    with transacao(engine_app, escopo.tenant_id) as tx:
        api.publicar(tx, _carga(escopo, preco=1500), esperada=1, autor=AUTOR_FICTICIO)
    assert _sincronizar(engine_app, _carga(escopo, preco=1000)) == api.SemMudanca(versao=2)


@pytest.mark.banco
def test_numero_de_cartao_no_nome_nao_vira_mudanca_a_cada_leitura(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    carga = carga_ficticia(escopo, item_ficticio("i1", "Item 4111 1111 1111 1111", 1000))
    _sincronizar(engine_app, carga)
    assert _sincronizar(engine_app, carga) == api.SemMudanca(versao=1)


@pytest.mark.banco
def test_cada_loja_compara_com_a_propria_origem(engine_app: Engine) -> None:
    escopos = novos_escopos(engine_app)
    for escopo in (escopos.norte, escopos.sul, escopos.outra_conta):
        publicada = _sincronizar(engine_app, _carga(escopo))
        assert isinstance(publicada, CatalogoPublicado) and publicada.versao == 1


@pytest.mark.banco
def test_leitura_feita_antes_de_outra_publicacao_nao_vale(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    _sincronizar(engine_app, _carga(escopo, preco=1000))
    _sincronizar(engine_app, _carga(escopo, preco=1200))  # publicou enquanto a outra ainda lia
    with transacao(engine_app, escopo.tenant_id) as tx:
        atrasada = api.publicar_se_mudou(
            tx, _carga(escopo, preco=1100), esperada=1, autor=AUTOR_FICTICIO
        )
    assert isinstance(atrasada, VersaoObsoleta) and atrasada.atual == 2
    assert _precos(engine_app, escopo) == (2, [1200, 2000])


def test_o_resumo_nao_muda_sozinho() -> None:
    """Resumo diferente no deploy seguinte republicaria tudo e desfaria as voltas. Se este valor
    mudar por um campo novo do item, o campo precisa ficar de fora quando vazio."""
    carga = carga_ficticia(escopo_ficticio(), item_ficticio("i1", "Item um", 1000))
    assert (
        resumo_da_carga(carga).hex()
        == "385bc29983f067388dcc812ba50256e3699018147db5eac8f11a21c5f0ed87eb"
    )


@pytest.mark.banco
def test_loja_desconhecida_nao_publica(engine_app: Engine) -> None:
    with pytest.raises(EscopoDesconhecido):
        _sincronizar(engine_app, _carga(novos_escopos(engine_app).desconhecido))


@pytest.mark.banco
def test_so_as_ultimas_versoes_guardam_itens(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    total = api.VERSOES_COM_ITENS + 3
    for numero in range(total):
        _sincronizar(engine_app, _carga(escopo, preco=1000 + numero))
    with transacao(engine_app, escopo.tenant_id, somente_leitura=True) as tx:
        com_itens, na_trilha = (
            tx.execute(
                text(f"SELECT count(DISTINCT versao) FROM core.{tabela} WHERE loja_id = :l"),
                {"l": escopo.loja.id},
            ).scalar_one()
            for tabela in ("catalogo_item", "catalogo_publicacao")
        )
    assert (com_itens, na_trilha) == (api.VERSOES_COM_ITENS, total)

    mais_antiga = total - api.VERSOES_COM_ITENS + 1
    apagada = _voltar(engine_app, escopo, para=mais_antiga - 1, esperada=total)
    assert isinstance(apagada, VersaoInexistente)
    assert _precos(engine_app, escopo)[0] == total

    # A mais antiga ainda guardada volta inteira, mesmo sendo a que a própria volta vai apagar.
    assert isinstance(
        _voltar(engine_app, escopo, para=mais_antiga, esperada=total), CatalogoPublicado
    )
    assert _precos(engine_app, escopo) == (total + 1, [1000 + mais_antiga - 1, 2000])
