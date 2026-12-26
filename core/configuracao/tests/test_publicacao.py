"""Aceite da C1.6: nada vale sem publicação, a versão identifica o que fixa e pode voltar."""

from __future__ import annotations

import threading
import uuid
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from contracts.catalogo import EscopoDesconhecido, EscopoDoCatalogo
from contracts.conta import ContaDivergente
from contracts.fakes.catalogo import AUTOR_FICTICIO, escopo_ficticio
from contracts.fakes.informacoes import HORARIO_FICTICIO
from contracts.fakes.pack import PackFalso
from core.base.api import criar_engine, transacao
from core.configuracao import api
from core.configuracao.api import TipoDeVerificacao
from core.configuracao.tests.apoio import (
    TABELAS,
    A,
    B,
    aprovada,
    configuracao_ficticia,
    novo_escopo,
    publicar,
    registrar,
    verificar,
    vigente,
)

pytestmark = pytest.mark.banco

EVALS, SIMULACAO = TipoDeVerificacao.EVALS, TipoDeVerificacao.SIMULACAO


# --- Comportamento só vale publicado -------------------------------------------------------------


def test_candidata_nao_vale_ate_ser_aprovada_e_publicada(engine_app: Engine) -> None:
    escopo = novo_escopo(engine_app)
    candidata = registrar(engine_app, escopo)
    assert vigente(engine_app, escopo) is None
    for tipo, pendentes in ((EVALS, (EVALS, SIMULACAO)), (SIMULACAO, (SIMULACAO,))):
        with pytest.raises(api.CandidataSemAprovacao) as erro:
            publicar(engine_app, escopo, candidata, None)
        assert erro.value.pendentes == pendentes
        verificar(engine_app, escopo, candidata, tipo)
    assert vigente(engine_app, escopo) is None
    publicada = publicar(engine_app, escopo, candidata, None)
    assert vigente(engine_app, escopo) == publicada
    assert (publicada.versao, publicada.candidata) == (1, candidata)


def test_reprovada_bloqueia_a_candidata_para_sempre(engine_app: Engine) -> None:
    escopo = novo_escopo(engine_app)
    candidata = registrar(engine_app, escopo)
    verificar(engine_app, escopo, candidata, SIMULACAO)
    for _ in range(2):  # repetir o mesmo veredito não muda nada
        verificar(engine_app, escopo, candidata, EVALS, aprovada=False)
    with pytest.raises(api.VerificacaoJaRegistrada):
        verificar(engine_app, escopo, candidata, EVALS, aprovada=True)
    with pytest.raises(api.CandidataSemAprovacao):
        publicar(engine_app, escopo, candidata, None)


def test_banco_recusa_publicacao_sem_aprovacao(engine_app: Engine) -> None:
    """Segunda barreira: SQL direto, sem passar pela api."""
    escopo = novo_escopo(engine_app)
    candidata = registrar(engine_app, escopo)
    verificar(engine_app, escopo, candidata, EVALS)
    verificar(engine_app, escopo, candidata, SIMULACAO, aprovada=False)
    with pytest.raises(DBAPIError, match="não se publica"), transacao(engine_app, A) as tx:
        tx.execute(
            text(
                "INSERT INTO core.configuracao_publicacao "
                "(tenant_id, marca_id, loja_id, versao, candidata_id, autor_tipo, autor_id) "
                "VALUES (:t, :m, :l, 1, :c, 'pessoa', 'operador-0001')"
            ),
            {"t": A, "m": escopo.marca.id, "l": escopo.loja.id, "c": candidata},
        )


def test_falha_de_quem_chamou_desfaz_a_publicacao(engine_app: Engine) -> None:
    escopo = novo_escopo(engine_app)
    candidata = aprovada(engine_app, escopo)
    with pytest.raises(RuntimeError), transacao(engine_app, A) as tx:
        api.publicar(tx, escopo, candidata, esperada=None, autor=AUTOR_FICTICIO)
        raise RuntimeError("falha depois de publicar")
    assert vigente(engine_app, escopo) is None


def test_pack_trocado_no_deploy_nao_vale_sem_publicacao(engine_app: Engine) -> None:
    escopo = novo_escopo(engine_app)
    publicada = publicar(engine_app, escopo, aprovada(engine_app, escopo), None)
    manifesto = PackFalso().manifesto
    api.conferir_pack(publicada, manifesto)
    for mudanca in ({"versao": "1.0.1"}, {"instrucoes": "Outra persona."}):
        with pytest.raises(api.PackDivergente):
            api.conferir_pack(publicada, manifesto.model_copy(update=mudanca))


# --- A versão identifica o que fixa, e pode voltar -----------------------------------------------


def test_versao_identifica_modelo_prompt_pack_e_politica(engine_app: Engine) -> None:
    escopo, outra_loja = novo_escopo(engine_app), novo_escopo(engine_app)
    um = publicar(engine_app, escopo, aprovada(engine_app, escopo), None)
    dois = publicar(engine_app, escopo, aprovada(engine_app, escopo, instrucoes="Outra regra."), 1)
    da_outra = publicar(engine_app, outra_loja, aprovada(engine_app, outra_loja), None)
    assert um.versoes.modelo == "modelo-ficticio-2026-01-01"
    assert (um.versoes.pack, um.versoes.versao_do_pack) == ("pack_falso", "1.0.0")
    assert um.versoes.politica == dois.versoes.politica
    assert um.versoes.prompt != dois.versoes.prompt
    assert um.conteudo == configuracao_ficticia()
    assert (um.autor, um.restaura) == (AUTOR_FICTICIO, None)
    # Mesmo conteúdo e mesmo número em outra loja: outro identificador.
    assert da_outra.versao == um.versao
    assert len({um.identificador, dois.identificador, da_outra.identificador}) == 3


def test_volta_republica_o_conteudo_antigo_como_versao_nova(engine_app: Engine) -> None:
    escopo = novo_escopo(engine_app)
    um = publicar(engine_app, escopo, aprovada(engine_app, escopo), None)
    dois = publicar(
        engine_app,
        escopo,
        aprovada(engine_app, escopo, modelo="modelo-ficticio-2026-02-01", informacoes=()),
        1,
    )
    with transacao(engine_app, A) as tx:
        voltou = api.voltar(tx, escopo, para=1, esperada=2, autor=AUTOR_FICTICIO)
    assert (voltou.versao, voltou.restaura) == (3, 1)
    assert (voltou.versoes, voltou.conteudo) == (um.versoes, um.conteudo)
    assert vigente(engine_app, escopo) == voltou
    # As anteriores seguem na trilha.
    with transacao(engine_app, A, somente_leitura=True) as tx:
        assert [api.obter(tx, escopo, v) for v in (1, 2)] == [um, dois]
        assert api.obter(tx, escopo, 9) is None


def test_volta_recusa_versao_inexistente_e_esperada_obsoleta(engine_app: Engine) -> None:
    escopo = novo_escopo(engine_app)
    publicar(engine_app, escopo, aprovada(engine_app, escopo), None)
    with pytest.raises(api.VersaoInexistente), transacao(engine_app, A) as tx:
        api.voltar(tx, escopo, para=2, esperada=1, autor=AUTOR_FICTICIO)
    with pytest.raises(api.VersaoObsoleta) as erro, transacao(engine_app, A) as tx:
        api.voltar(tx, escopo, para=1, esperada=None, autor=AUTOR_FICTICIO)
    assert erro.value.atual == 1


@pytest.mark.parametrize("ja_publicada", [False, True], ids=["primeira", "seguinte"])
def test_duas_publicacoes_com_a_mesma_esperada_uma_vale(
    engine_app: Engine, ja_publicada: bool
) -> None:
    escopo = novo_escopo(engine_app)
    candidata = aprovada(engine_app, escopo)
    esperada = publicar(engine_app, escopo, candidata, None).versao if ja_publicada else None
    resultado: list[object] = []
    url = engine_app.url.render_as_string(hide_password=False)
    outro = criar_engine(url, pool_size=1, max_overflow=0, pool_timeout=3)

    def disputar() -> None:
        try:
            resultado.append(publicar(outro, escopo, candidata, esperada))
        except api.VersaoObsoleta as erro:
            resultado.append(erro.atual)

    disputa = threading.Thread(target=disputar)
    try:
        with transacao(engine_app, A) as tx:
            nova = api.publicar(tx, escopo, candidata, esperada=esperada, autor=AUTOR_FICTICIO)
            disputa.start()
            disputa.join(0.5)
            assert disputa.is_alive()  # espera na linha do ponteiro
        disputa.join(10)
    finally:
        outro.dispose()
    assert resultado == [nova.versao]


@pytest.mark.parametrize("tabela", TABELAS[1:])
def test_o_que_foi_registrado_nao_se_altera(engine_app: Engine, tabela: str) -> None:
    escopo = novo_escopo(engine_app)
    publicar(engine_app, escopo, aprovada(engine_app, escopo), None)
    with pytest.raises(DBAPIError, match="não se altera"), transacao(engine_app, A) as tx:
        tx.execute(text(f"UPDATE core.{tabela} SET autor_id = 'outro'"))


@pytest.mark.parametrize("tabela", TABELAS)
def test_o_que_foi_registrado_nao_se_apaga(engine_app: Engine, tabela: str) -> None:
    """Apagar um veredito reprovado permitiria aprovar de novo a mesma candidata."""
    escopo = novo_escopo(engine_app)
    publicar(engine_app, escopo, aprovada(engine_app, escopo), None)
    with pytest.raises(DBAPIError, match="não se altera|só avança"), transacao(engine_app, A) as tx:
        tx.execute(text(f"DELETE FROM core.{tabela}"))


@pytest.mark.parametrize("versao", ["versao - 1", "versao", "versao + 2"])
def test_ponteiro_so_avanca_uma_versao(engine_app: Engine, versao: str) -> None:
    escopo = novo_escopo(engine_app)
    candidata = aprovada(engine_app, escopo)
    primeira = publicar(engine_app, escopo, candidata, None)
    publicar(engine_app, escopo, candidata, primeira.versao)
    with pytest.raises(DBAPIError, match="só avança"), transacao(engine_app, A) as tx:
        tx.execute(text(f"UPDATE core.configuracao_vigente SET versao = {versao}"))


def test_rls_recusa_gravar_em_nome_de_outra_conta(engine_app: Engine) -> None:
    escopo = novo_escopo(engine_app)
    with pytest.raises(DBAPIError, match="row-level security"), transacao(engine_app, B) as tx:
        tx.execute(
            text(
                "INSERT INTO core.configuracao_vigente (tenant_id, marca_id, loja_id, versao) "
                "VALUES (:t, :m, :l, 1)"
            ),
            {"t": A, "m": escopo.marca.id, "l": escopo.loja.id},
        )


# --- Conteúdo gravado que diverge ----------------------------------------------------------------


def test_versao_que_o_validador_nao_aceita_mais_e_erro_do_modulo(
    engine_app: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Um deploy pode trazer validador mais estrito que o da publicação."""
    escopo = novo_escopo(engine_app)
    publicar(engine_app, escopo, aprovada(engine_app, escopo), None)
    nova = aprovada(engine_app, escopo, modelo="modelo-ficticio-2026-02-01")
    recusada = aprovada(engine_app, escopo)
    validar = api.ConfiguracaoDoCopiloto.model_validate

    def mais_estrito(dados: Any) -> Any:
        return validar({**dados, "modelo": "apelido"} if "-01-01" in dados["modelo"] else dados)

    monkeypatch.setattr(api.ConfiguracaoDoCopiloto, "model_validate", mais_estrito)
    leituras: list[Any] = [
        lambda tx: api.obter(tx, escopo),
        lambda tx: api.listar_informacoes(tx, escopo),
        lambda tx: api.voltar(tx, escopo, para=1, esperada=1, autor=AUTOR_FICTICIO),
    ]
    for ler in leituras:
        with pytest.raises(api.ConfiguracaoRecusada) as erro, transacao(engine_app, A) as tx:
            ler(tx)
        assert isinstance(erro.value, api.ErroDeConfiguracao)
        assert erro.value.__cause__ is None and erro.value.__context__ is None
    # Quem captura o erro dentro da transação e confirma não publicou nada.
    with transacao(engine_app, A) as tx, pytest.raises(api.ConfiguracaoRecusada):
        api.publicar(tx, escopo, recusada, esperada=1, autor=AUTOR_FICTICIO)
    # A recusada não prende o escopo: publica-se outra por cima, na versão seguinte.
    assert publicar(engine_app, escopo, nova, 1).versao == 2


@pytest.mark.parametrize(
    ("coluna", "valor"),
    [
        ("modelo", "'outro-modelo-2026-01-01'"),
        ("pack", "'outro_pack'"),
        ("versao_do_pack", "'9.9.9'"),
        ("conteudo", "conteudo - 'modelo'"),
        ("conteudo", "conteudo #- '{pack,nome}'"),
    ],
)
def test_banco_recusa_identificador_diferente_do_conteudo(
    engine_app: Engine, coluna: str, valor: str
) -> None:
    """Por SQL direto, a versão se diria de um modelo e rodaria outro."""
    candidata = registrar(engine_app, novo_escopo(engine_app))
    colunas = (
        "id, tenant_id, marca_id, loja_id, modelo, prompt, pack, versao_do_pack, politica, "
        "conteudo, autor_tipo, autor_id"
    )

    def copiar(tx: Any, valores: str) -> None:
        tx.execute(
            text(
                f"INSERT INTO core.configuracao_candidata ({colunas}) SELECT {valores} "
                "FROM core.configuracao_candidata WHERE id = :i"
            ),
            {"i": candidata},
        )

    igual = colunas.replace("id,", "gen_random_uuid(),", 1)
    with transacao(engine_app, A) as tx:
        copiar(tx, igual)
    trocada = igual.replace(f" {coluna},", f" {valor},", 1)
    assert trocada != igual
    with (
        pytest.raises(DBAPIError, match="identificadores_do_conteudo"),
        transacao(engine_app, A) as tx,
    ):
        copiar(tx, trocada)


# --- Informações aprovadas -----------------------------------------------------------------------


def test_informacoes_saem_so_da_versao_vigente(engine_app: Engine) -> None:
    escopo = novo_escopo(engine_app)
    candidata = aprovada(engine_app, escopo)
    with transacao(engine_app, A, somente_leitura=True) as tx:
        antes = api.listar_informacoes(tx, escopo)
        assert api.listar_informacoes(tx, escopo_ficticio(A)).versao is None
    publicada = publicar(engine_app, escopo, candidata, None)
    with transacao(engine_app, A, somente_leitura=True) as tx:
        depois = api.listar_informacoes(tx, escopo)
    assert (antes.versao, antes.itens) == (None, ())
    assert (depois.versao, depois.itens) == (publicada.identificador, (HORARIO_FICTICIO,))


# --- Conta e escopo ------------------------------------------------------------------------------


@pytest.mark.parametrize("tabela", TABELAS)
def test_rls_esconde_e_protege_as_linhas_de_outra_conta(engine_app: Engine, tabela: str) -> None:
    escopo = novo_escopo(engine_app)
    publicar(engine_app, escopo, aprovada(engine_app, escopo), None)
    alvo = {"t": A}
    with transacao(engine_app, B) as tx:
        onde = f"core.{tabela} WHERE tenant_id = :t"
        assert tx.execute(text(f"SELECT count(*) FROM {onde}"), alvo).scalar_one() == 0
        assert tx.execute(text(f"DELETE FROM {onde}"), alvo).rowcount == 0
    with transacao(engine_app, A, somente_leitura=True) as tx:
        assert tx.execute(text(f"SELECT count(*) FROM core.{tabela}")).scalar_one() > 0


def test_escopo_de_outra_conta_na_transacao_e_recusado(engine_app: Engine) -> None:
    escopo, ident = novo_escopo(engine_app, B), uuid.uuid4()
    chamadas: list[Any] = [
        lambda tx: api.registrar_candidata(
            tx, escopo, configuracao_ficticia(), autor=AUTOR_FICTICIO
        ),
        lambda tx: api.registrar_verificacao(
            tx, escopo, ident, EVALS, aprovada=True, evidencia="e", autor=AUTOR_FICTICIO
        ),
        lambda tx: api.publicar(tx, escopo, ident, esperada=None, autor=AUTOR_FICTICIO),
        lambda tx: api.voltar(tx, escopo, para=1, esperada=None, autor=AUTOR_FICTICIO),
        lambda tx: api.obter(tx, escopo),
        lambda tx: api.listar_informacoes(tx, escopo),
    ]
    for chamar in chamadas:
        with pytest.raises(ContaDivergente), transacao(engine_app, A) as tx:
            chamar(tx)


def test_candidata_de_outra_loja_nao_se_aprova_nem_publica(engine_app: Engine) -> None:
    escopo, outra = novo_escopo(engine_app), novo_escopo(engine_app)
    candidata = aprovada(engine_app, outra)
    with pytest.raises(api.CandidataInexistente):
        publicar(engine_app, escopo, candidata, None)
    with pytest.raises(api.CandidataInexistente):
        verificar(engine_app, escopo, candidata, EVALS)


def test_marca_e_loja_nao_ligadas_e_evidencia_com_texto(engine_app: Engine) -> None:
    um, outro = novo_escopo(engine_app), novo_escopo(engine_app)
    with pytest.raises(EscopoDesconhecido):
        registrar(engine_app, EscopoDoCatalogo(marca=outro.marca, loja=um.loja))
    candidata = registrar(engine_app, um)
    with pytest.raises(ValueError, match="id opaco") as erro:
        verificar(engine_app, um, candidata, EVALS, evidencia="o cliente disse oi")
    assert "cliente" not in str(erro.value)
