"""Aceite da C1.5: publicação atômica, versão anterior intacta e contas isoladas."""

from __future__ import annotations

import threading
import uuid
from typing import Any

import pytest
from pydantic import BaseModel
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from contracts.catalogo import (
    CargaDeCatalogo,
    CargaRecusada,
    CatalogoPublicado,
    Disponibilidade,
    EscopoDesconhecido,
    EscopoDoCatalogo,
    FiltroDeCatalogo,
    ItemDeCatalogo,
    ItensConsultados,
    SemCatalogo,
    VersaoInexistente,
    VersaoObsoleta,
)
from contracts.conta import ContaDivergente
from contracts.dinheiro import Money
from contracts.fakes.catalogo import (
    AUTOR_FICTICIO,
    FonteFalsa,
    carga_ficticia,
    escopo_ficticio,
    item_ficticio,
    linha_da_fonte,
)
from contracts.privacidade import MARCADOR_CARTAO, contem_cartao
from core.base.api import transacao
from core.catalogo import api
from core.catalogo.tests.apoio import (
    TABELAS,
    A,
    B,
    CatalogoNoBanco,
    linhas,
    loja_da_marca,
    novos_escopos,
    outro_engine,
)
from core.organizacao import api as organizacao

pytestmark = pytest.mark.banco


def _ler(engine: Engine, escopo: EscopoDoCatalogo, *ids: str) -> ItensConsultados:
    lido = CatalogoNoBanco(engine).consulta.obter(escopo, ids or ("P", "G"))
    assert isinstance(lido, ItensConsultados)
    return lido


def _nova(escopo: EscopoDoCatalogo) -> CargaDeCatalogo:
    return carga_ficticia(escopo, item_ficticio("P", "Torta pequena", 1350, esgotado=True))


# --- Preço e disponibilidade da mesma carga entram na mesma transação ----------------------------


def test_preco_e_disponibilidade_so_valem_quando_quem_chamou_confirma(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    inicial = carga_ficticia(escopo)
    CatalogoNoBanco(engine_app).publicacao.publicar(inicial, esperada=None, autor=AUTOR_FICTICIO)
    leitor = outro_engine(engine_app)
    try:
        with transacao(engine_app, A) as tx:
            recibo = api.publicar(tx, _nova(escopo), esperada=1, autor=AUTOR_FICTICIO)
            assert isinstance(recibo, CatalogoPublicado) and recibo.versao == 2
            antes = _ler(leitor, escopo)
        depois = _ler(leitor, escopo)
    finally:
        leitor.dispose()
    assert antes.versao == 1 and antes.itens == inicial.itens
    assert depois.versao == 2
    assert [(i.preco.centavos, i.disponibilidade) for i in depois.itens] == [
        (1350, Disponibilidade.ESGOTADO)
    ]


def test_falha_de_quem_chamou_desfaz_a_publicacao_inteira(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    with pytest.raises(RuntimeError), transacao(engine_app, A) as tx:
        api.publicar(tx, carga_ficticia(escopo), esperada=None, autor=AUTOR_FICTICIO)
        raise RuntimeError("falha depois de publicar")
    assert linhas(engine_app, A, escopo.loja.id) == dict.fromkeys(TABELAS, 0)
    lido = CatalogoNoBanco(engine_app).consulta.obter(escopo, ["P"])
    assert isinstance(lido, SemCatalogo)


# --- Linha inválida conserva a versão anterior inteira -------------------------------------------


def test_carga_com_linha_invalida_nao_chega_a_publicacao(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    impl = CatalogoNoBanco(engine_app)
    inicial = carga_ficticia(escopo)
    impl.publicacao.publicar(inicial, esperada=None, autor=AUTOR_FICTICIO)
    boa = linha_da_fonte(item_ficticio("P", "Torta pequena", 9999))
    ruim = {**linha_da_fonte(item_ficticio("G", "Torta grande", 2450)), "centavos": "a combinar"}
    lida = FonteFalsa(escopo, [boa, ruim]).ler()
    assert isinstance(lida, CargaRecusada)
    assert _ler(engine_app, escopo).itens == inicial.itens


def _sem_validar[M: BaseModel](modelo: type[M], **campos: Any) -> M:
    """Monta o modelo pulando a validação do contrato, o que o core não pode presumir impossível."""
    construir: Any = BaseModel.model_construct
    montado: M = construir.__func__(modelo, **campos)
    return montado


@pytest.mark.parametrize(
    "estrago",
    [
        {"centavos": 0},
        {"centavos": -1},
        {"nome": ""},
        {"grupo": "Torta", "variacao": None},
        {"id": "P"},
    ],
    ids=["preco-zero", "preco-negativo", "sem-nome", "grupo-sem-variacao", "id-repetido"],
)
def test_o_banco_recusa_a_carga_toda_se_uma_linha_furou_a_validacao(
    engine_app: Engine, estrago: dict[str, Any]
) -> None:
    escopo = novos_escopos(engine_app).norte
    impl = CatalogoNoBanco(engine_app)
    inicial = carga_ficticia(escopo)
    impl.publicacao.publicar(inicial, esperada=None, autor=AUTOR_FICTICIO)
    boa = item_ficticio("P", "Torta pequena", 9999)
    campos = dict(item_ficticio("X", "Outro", 500))
    centavos = estrago.get("centavos", 500)
    campos["preco"] = Money(centavos=centavos, moeda=boa.preco.moeda)
    campos |= {k: v for k, v in estrago.items() if k != "centavos"}
    ruim = _sem_validar(ItemDeCatalogo, **campos)
    furada = _sem_validar(CargaDeCatalogo, escopo=escopo, moeda=boa.preco.moeda, itens=(boa, ruim))
    with pytest.raises((DBAPIError, ValueError)):
        impl.publicacao.publicar(furada, esperada=1, autor=AUTOR_FICTICIO)
    lido = _ler(engine_app, escopo)
    assert lido.versao == 1 and lido.itens == inicial.itens
    assert linhas(engine_app, A, escopo.loja.id) == {
        "catalogo_vigente": 1,
        "catalogo_publicacao": 1,
        "catalogo_item": 2,
    }


# --- Duas contas com o mesmo id ficam isoladas ---------------------------------------------------


def _mesma_loja_nas_duas_contas(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> tuple[EscopoDoCatalogo, EscopoDoCatalogo]:
    ids = [uuid.uuid4() for _ in range(3)]
    escopos = []
    for conta in (A, B):
        # O cadastro gera os ids; aqui os das duas contas saem iguais.
        monkeypatch.setattr("core.organizacao.infra.repositorio.novo_id", iter(ids).__next__)
        with transacao(engine, conta) as tx:
            marca = organizacao.criar_marca(tx, "Marca")
            loja = loja_da_marca(tx, marca)
        escopos.append(escopo_ficticio(conta, str(loja), str(marca)))
    monkeypatch.undo()
    da_a, da_b = escopos
    assert (da_a.loja.id, da_a.marca.id) == (da_b.loja.id, da_b.marca.id)
    return da_a, da_b


def test_marca_loja_e_item_de_mesmo_id_em_duas_contas(
    engine_app: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    da_a, da_b = _mesma_loja_nas_duas_contas(engine_app, monkeypatch)
    impl = CatalogoNoBanco(engine_app)
    impl.publicacao.publicar(
        carga_ficticia(da_a, item_ficticio("P", "Torta", 1000)), esperada=None, autor=AUTOR_FICTICIO
    )
    assert isinstance(impl.consulta.obter(da_b, ["P"]), SemCatalogo)
    impl.publicacao.publicar(
        carga_ficticia(da_b, item_ficticio("P", "Sopa", 2000)), esperada=None, autor=AUTOR_FICTICIO
    )
    impl.publicacao.publicar(
        carga_ficticia(da_b, item_ficticio("P", "Caldo", 3000)), esperada=1, autor=AUTOR_FICTICIO
    )
    assert [(i.nome, i.preco.centavos) for i in _ler(engine_app, da_a, "P").itens] == [
        ("Torta", 1000)
    ]
    assert _ler(engine_app, da_a, "P").versao == 1
    assert [i.nome for i in _ler(engine_app, da_b, "P").itens] == ["Caldo"]
    # A volta também não alcança a versão da outra conta.
    voltou = impl.publicacao.voltar(da_a, para=2, esperada=1, autor=AUTOR_FICTICIO)
    assert voltou == VersaoInexistente(escopo=da_a, versao=2)


@pytest.mark.parametrize("tabela", TABELAS)
def test_rls_esconde_e_protege_as_linhas_de_outra_conta(engine_app: Engine, tabela: str) -> None:
    escopo = novos_escopos(engine_app).norte
    CatalogoNoBanco(engine_app).publicacao.publicar(
        carga_ficticia(escopo), esperada=None, autor=AUTOR_FICTICIO
    )
    alvo = {"l": escopo.loja.id}
    with transacao(engine_app, B) as tx:
        onde = "WHERE loja_id = CAST(:l AS uuid)"
        visto = tx.execute(text(f"SELECT count(*) FROM core.{tabela} {onde}"), alvo).scalar_one()
        mudou = tx.execute(text(f"UPDATE core.{tabela} SET versao = 9 {onde}"), alvo).rowcount
        apagou = tx.execute(text(f"DELETE FROM core.{tabela} {onde}"), alvo).rowcount
    assert (visto, mudou, apagou) == (0, 0, 0)
    assert linhas(engine_app, A, escopo.loja.id)[tabela] > 0


def test_escopo_de_outra_conta_na_transacao_e_recusado(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).outra_conta
    chamadas: list[Any] = [
        lambda tx: api.publicar(tx, carga_ficticia(escopo), esperada=None, autor=AUTOR_FICTICIO),
        lambda tx: api.voltar(tx, escopo, para=1, esperada=None, autor=AUTOR_FICTICIO),
        lambda tx: api.obter(tx, escopo, ["P"]),
        lambda tx: api.buscar(tx, escopo, FiltroDeCatalogo()),
    ]
    for chamar in chamadas:
        with pytest.raises(ContaDivergente), transacao(engine_app, A) as tx:
            chamar(tx)


# --- Escopo, versão e concorrência ---------------------------------------------------------------


def test_loja_e_marca_existentes_mas_nao_ligadas(engine_app: Engine) -> None:
    um, outro = novos_escopos(engine_app), novos_escopos(engine_app)
    trocado = EscopoDoCatalogo(marca=outro.norte.marca, loja=um.norte.loja)
    with pytest.raises(EscopoDesconhecido):
        CatalogoNoBanco(engine_app).publicacao.publicar(
            carga_ficticia(trocado), esperada=None, autor=AUTOR_FICTICIO
        )


@pytest.mark.parametrize("forma", ["loja-norte", "MAIUSCULA", "sem-hifen"])
def test_id_fora_da_forma_canonica_e_desconhecido(engine_app: Engine, forma: str) -> None:
    certo = novos_escopos(engine_app).norte
    loja = {"MAIUSCULA": certo.loja.id.upper(), "sem-hifen": certo.loja.id.replace("-", "")}
    escopo = escopo_ficticio(A, loja.get(forma, forma), certo.marca.id)
    impl = CatalogoNoBanco(engine_app)
    impl.publicacao.publicar(carga_ficticia(certo), esperada=None, autor=AUTOR_FICTICIO)
    with pytest.raises(EscopoDesconhecido):
        impl.publicacao.publicar(carga_ficticia(escopo), esperada=1, autor=AUTOR_FICTICIO)
    assert isinstance(impl.consulta.obter(escopo, ["P"]), SemCatalogo)


@pytest.mark.parametrize("ja_publicado", [False, True], ids=["primeira", "seguinte"])
def test_duas_publicacoes_com_a_mesma_esperada_uma_vale(
    engine_app: Engine, ja_publicado: bool
) -> None:
    escopo = novos_escopos(engine_app).norte
    esperada = None
    if ja_publicado:
        CatalogoNoBanco(engine_app).publicacao.publicar(
            carga_ficticia(escopo), esperada=None, autor=AUTOR_FICTICIO
        )
        esperada = 1
    rival = outro_engine(engine_app)
    respostas: list[object] = []

    def concorrer() -> None:
        impl = CatalogoNoBanco(rival)
        respostas.append(
            impl.publicacao.publicar(_nova(escopo), esperada=esperada, autor=AUTOR_FICTICIO)
        )

    fio = threading.Thread(target=concorrer)
    try:
        with transacao(engine_app, A) as tx:
            primeira = api.publicar(
                tx, carga_ficticia(escopo), esperada=esperada, autor=AUTOR_FICTICIO
            )
            fio.start()
            fio.join(timeout=0.5)
            assert respostas == [], "a segunda publicação não esperou a primeira"
        fio.join(timeout=10)
    finally:
        rival.dispose()
    vigente = 2 if ja_publicado else 1
    assert isinstance(primeira, CatalogoPublicado) and primeira.versao == vigente
    assert respostas == [VersaoObsoleta(escopo=escopo, atual=vigente)]
    assert _ler(engine_app, escopo).itens == carga_ficticia(escopo).itens


def test_volta_inexistente_nao_avanca_a_versao(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    impl = CatalogoNoBanco(engine_app)
    sem = impl.publicacao.voltar(escopo, para=1, esperada=None, autor=AUTOR_FICTICIO)
    assert sem == VersaoInexistente(escopo=escopo, versao=1)
    impl.publicacao.publicar(carga_ficticia(escopo), esperada=None, autor=AUTOR_FICTICIO)
    impl.publicacao.voltar(escopo, para=7, esperada=1, autor=AUTOR_FICTICIO)
    assert _ler(engine_app, escopo).versao == 1


def test_volta_para_a_propria_vigente_cria_versao_igual(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    impl = CatalogoNoBanco(engine_app)
    impl.publicacao.publicar(carga_ficticia(escopo), esperada=None, autor=AUTOR_FICTICIO)
    recibo = impl.publicacao.voltar(escopo, para=1, esperada=1, autor=AUTOR_FICTICIO)
    assert isinstance(recibo, CatalogoPublicado)
    assert (recibo.versao, recibo.restaura, recibo.itens) == (2, 1, 2)
    assert _ler(engine_app, escopo).itens == carga_ficticia(escopo).itens


# --- Trilha de auditoria -------------------------------------------------------------------------


def test_trilha_guarda_autor_hora_e_volta_de_cada_versao(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    impl = CatalogoNoBanco(engine_app)
    recibos = [
        impl.publicacao.publicar(carga_ficticia(escopo), esperada=None, autor=AUTOR_FICTICIO),
        impl.publicacao.publicar(_nova(escopo), esperada=1, autor=AUTOR_FICTICIO),
        impl.publicacao.voltar(escopo, para=1, esperada=2, autor=AUTOR_FICTICIO),
    ]
    with transacao(engine_app, A, somente_leitura=True) as tx:
        trilha = tx.execute(
            text(
                "SELECT versao, itens, autor_tipo, autor_id, publicado_em, restaura "
                "FROM core.catalogo_publicacao WHERE loja_id = CAST(:l AS uuid) ORDER BY versao"
            ),
            {"l": escopo.loja.id},
        ).all()
    esperado = []
    for recibo in recibos:
        assert isinstance(recibo, CatalogoPublicado)
        assert str(recibo.publicado_em.tzinfo) == "UTC"
        esperado.append(
            (
                recibo.versao,
                recibo.itens,
                "pessoa",
                AUTOR_FICTICIO.id,
                recibo.publicado_em,
                recibo.restaura,
            )
        )
    assert [tuple(linha) for linha in trilha] == esperado
    assert [linha.restaura for linha in trilha] == [None, None, 1]


@pytest.mark.parametrize(
    "mudanca",
    [
        "UPDATE core.catalogo_publicacao SET autor_id = 'outro'",
        "UPDATE core.catalogo_item SET centavos = 1",
        "DELETE FROM core.catalogo_publicacao",
    ],
)
def test_versao_publicada_nao_se_altera(engine_app: Engine, mudanca: str) -> None:
    escopo = novos_escopos(engine_app).norte
    CatalogoNoBanco(engine_app).publicacao.publicar(
        carga_ficticia(escopo), esperada=None, autor=AUTOR_FICTICIO
    )
    with pytest.raises(DBAPIError), transacao(engine_app, A) as tx:
        tx.execute(text(f"{mudanca} WHERE loja_id = CAST(:l AS uuid)"), {"l": escopo.loja.id})
    assert _ler(engine_app, escopo).itens == carga_ficticia(escopo).itens


# --- Número de cartão ----------------------------------------------------------------------------

CARTAO = "4111111111111111"  # número de teste publicado


def test_cartao_em_qualquer_texto_do_item_e_redigido_antes_de_gravar(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    impl = CatalogoNoBanco(engine_app)
    em_grupos = " ".join(CARTAO[i : i + 4] for i in range(0, 16, 4))
    com_cartao = item_ficticio(
        "P",
        f"Torta {CARTAO}",
        grupo=f"Grupo {em_grupos}",
        variacao=CARTAO,
        categoria=f"{CARTAO} doces",
        descricao=f"Pague no {em_grupos} hoje",
    )
    # Sozinho nenhum campo tem cartão; juntos, na chave de busca, formariam um.
    partido = item_ficticio("Q", f"Suco {CARTAO[:8]}", categoria=CARTAO[8:])
    recibo = impl.publicacao.publicar(
        carga_ficticia(escopo, com_cartao, partido), esperada=None, autor=AUTOR_FICTICIO
    )
    assert isinstance(recibo, CatalogoPublicado) and recibo.itens == 2
    lido, inteiro = _ler(engine_app, escopo, "P", "Q").itens
    assert (lido.nome, lido.grupo, lido.variacao, lido.categoria, lido.descricao) == (
        f"Torta {MARCADOR_CARTAO}",
        f"Grupo {MARCADOR_CARTAO}",
        MARCADOR_CARTAO,
        f"{MARCADOR_CARTAO} doces",
        f"Pague no {MARCADOR_CARTAO} hoje",
    )
    assert lido.preco == com_cartao.preco and inteiro == partido
    impl.publicacao.voltar(escopo, para=1, esperada=1, autor=AUTOR_FICTICIO)
    with transacao(engine_app, A, somente_leitura=True) as tx:
        gravadas = tx.execute(
            text(
                "SELECT nome, grupo, variacao, categoria, descricao, busca_chave, grupo_chave, "
                "categoria_chave FROM core.catalogo_item WHERE loja_id = CAST(:l AS uuid)"
            ),
            {"l": escopo.loja.id},
        ).all()
    assert len(gravadas) == 4
    assert not [v for linha in gravadas for v in linha if v is not None and contem_cartao(v)]


def test_redacao_que_estoura_o_limite_corta_o_texto(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    nome = "x" * 103 + " " + CARTAO
    assert len(nome) == 120
    CatalogoNoBanco(engine_app).publicacao.publicar(
        carga_ficticia(escopo, item_ficticio("P", nome)), esperada=None, autor=AUTOR_FICTICIO
    )
    (lido,) = _ler(engine_app, escopo, "P").itens
    assert lido.nome == f"{'x' * 103} {MARCADOR_CARTAO}"[:120]
