"""Aceite da pausa pela equipe no core (C2.14; ADR-128, ADR-143, ADR-144).

Os casos do contrato rodam contra Postgres; abaixo deles, o que só o banco prova.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import Connection, Engine, text

from contracts.catalogo import (
    Disponibilidade,
    FiltroDeCatalogo,
    ItensConsultados,
    PaginaDeCatalogo,
)
from contracts.disponibilidade import (
    AcaoDeDisponibilidade,
    AlteracaoAplicada,
    AlteracaoNegada,
    ChaveDePropostaReutilizada,
    ComandoDeDisponibilidade,
    MotivoDaRecusaDaAlteracao,
    PedidoDeAlteracao,
    RevisaoDaAlteracao,
    RevisaoProposta,
    ViaDaConfirmacao,
)
from contracts.fakes.catalogo import carga_ficticia
from contracts.fakes.disponibilidade import casos_de_contrato
from core.autorizacao import api as autorizacao
from core.base.api import transacao
from core.catalogo import api as catalogo
from core.catalogo.tests.apoio import outro_engine
from core.catalogo.tests.apoio_pausa import AUTOR, Envio, PausaNoBanco

pytestmark = pytest.mark.banco

_M = MotivoDaRecusaDaAlteracao
NOMES = [caso.nome for caso in casos_de_contrato()]
TABELAS = (
    "catalogo_pausa_escopo",
    "catalogo_pausa",
    "catalogo_pausa_lista",
    "catalogo_pausa_recibo",
)


@pytest.fixture
def ensaio(engine_app: Engine) -> PausaNoBanco:
    return PausaNoBanco(engine_app)


@pytest.fixture
def paralelo(engine_app: Engine) -> Iterator[Engine]:
    """Segunda conexão: `engine_app` tem uma só e serializaria a disputa sozinha."""
    engine = outro_engine(engine_app)
    yield engine
    engine.dispose()


@pytest.mark.parametrize("nome", NOMES)
def test_o_core_passa_nos_casos_do_contrato(engine_app: Engine, nome: str) -> None:
    impl = PausaNoBanco(engine_app)
    caso = next(c for c in casos_de_contrato(impl.cenario) if c.nome == nome)
    caso.verificar(caso.executar(impl))


def _pedido(
    e: PausaNoBanco,
    *itens: str,
    acao: AcaoDeDisponibilidade = AcaoDeDisponibilidade.PAUSAR,
    chave: str = "mensagem-0001",
    pessoa: str | None = None,
) -> PedidoDeAlteracao:
    return PedidoDeAlteracao(
        chave=chave,
        acao=acao,
        escopo=e.cenario.escopo,
        pessoa=pessoa or e.cenario.gerente,
        itens=itens or ("M",),
    )


def _lista(
    e: PausaNoBanco,
    *itens: str,
    acao: AcaoDeDisponibilidade = AcaoDeDisponibilidade.PAUSAR,
    chave: str = "mensagem-0001",
) -> RevisaoDaAlteracao:
    resposta = e.comandos.propor(_pedido(e, *itens, acao=acao, chave=chave))
    assert isinstance(resposta, RevisaoProposta), resposta
    return resposta.revisao


def _botao(lista: RevisaoDaAlteracao) -> ComandoDeDisponibilidade:
    return ComandoDeDisponibilidade.da_revisao(lista, ViaDaConfirmacao.BOTAO)


def _sim(e: PausaNoBanco, lista: RevisaoDaAlteracao) -> object:
    dita_em = e.agora + timedelta(minutes=1)
    return e.comandos.confirmar(
        ComandoDeDisponibilidade.da_revisao(lista, ViaDaConfirmacao.SIM, dita_em)
    )


def _motivo(resposta: object) -> MotivoDaRecusaDaAlteracao | None:
    return resposta.motivo if isinstance(resposta, AlteracaoNegada) else None


def _esperar_bloqueio(engine_admin: Engine, em_curso: Future[object]) -> None:
    for _ in range(500):
        with engine_admin.connect() as con:
            if con.execute(
                text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock'")
            ).scalar_one():
                return
        assert not em_curso.done(), "a segunda transação não esperou a primeira"
        time.sleep(0.01)
    raise AssertionError("ninguém esperou a trava")


def test_duas_confirmacoes_disputam_a_trava_e_aplicam_uma_vez(
    ensaio: PausaNoBanco, paralelo: Engine, engine_admin: Engine
) -> None:
    lista = _lista(ensaio)
    comando = _botao(lista)
    conta = comando.escopo.tenant_id

    def segunda() -> object:
        with transacao(paralelo, conta) as tx:
            return catalogo.confirmar_alteracao(tx, comando, agora=ensaio.agora)

    with ThreadPoolExecutor(max_workers=1) as fila:
        with transacao(ensaio.engine, conta) as tx:
            primeira = catalogo.confirmar_alteracao(tx, comando, agora=ensaio.agora)
            em_curso = fila.submit(segunda)
            _esperar_bloqueio(engine_admin, em_curso)
        depois = em_curso.result(timeout=10)

    assert isinstance(primeira, AlteracaoAplicada) and not primeira.repetido
    assert isinstance(depois, AlteracaoAplicada) and depois.repetido
    assert depois.recibo == primeira.recibo
    assert ensaio.consulta.pausas(comando.escopo).versao == 1


def test_a_venda_com_o_catalogo_travado_segura_a_confirmacao(
    ensaio: PausaNoBanco, paralelo: Engine, engine_admin: Engine
) -> None:
    comando = _botao(_lista(ensaio))
    conta = comando.escopo.tenant_id

    def pausar() -> object:
        with transacao(paralelo, conta) as tx:
            return catalogo.confirmar_alteracao(tx, comando, agora=ensaio.agora)

    with ThreadPoolExecutor(max_workers=1) as fila:
        with transacao(ensaio.engine, conta) as tx:
            antes = catalogo.obter(tx, comando.escopo, ["M"], travar=True)
            em_curso = fila.submit(pausar)
            _esperar_bloqueio(engine_admin, em_curso)
        assert isinstance(em_curso.result(timeout=10), AlteracaoAplicada)

    assert isinstance(antes, ItensConsultados)
    assert antes.itens[0].disponibilidade is Disponibilidade.DISPONIVEL
    assert ensaio.no_catalogo(comando.escopo, "M") is Disponibilidade.ESGOTADO


def test_a_busca_e_a_volta_de_versao_mantem_a_pausa(ensaio: PausaNoBanco) -> None:
    escopo = ensaio.cenario.escopo
    assert isinstance(ensaio.comandos.confirmar(_botao(_lista(ensaio))), AlteracaoAplicada)
    conta = escopo.tenant_id

    def situacoes() -> dict[str, Disponibilidade]:
        with transacao(ensaio.engine, conta, somente_leitura=True) as tx:
            pagina = catalogo.buscar(tx, escopo, FiltroDeCatalogo())
        assert isinstance(pagina, PaginaDeCatalogo)
        return {i.id: i.disponibilidade for i in pagina.itens}

    esperado = {"M": Disponibilidade.ESGOTADO, "P": Disponibilidade.DISPONIVEL}
    assert situacoes() == esperado
    with transacao(ensaio.engine, conta) as tx:
        catalogo.voltar(tx, escopo, para=1, esperada=1, autor=AUTOR)
    assert situacoes() == esperado
    with transacao(ensaio.engine, conta) as tx:
        catalogo.publicar_se_mudou(
            tx, carga_ficticia(escopo, *ensaio.cenario.itens), esperada=2, autor=AUTOR
        )
    assert situacoes() == esperado
    # A pausa não é gravada nos itens: voltar a versão depois de voltar o item o devolve à venda.
    volta = _lista(ensaio, acao=AcaoDeDisponibilidade.VOLTAR, chave="mensagem-0002")
    assert isinstance(ensaio.comandos.confirmar(_botao(volta)), AlteracaoAplicada)
    assert situacoes() == {"M": Disponibilidade.DISPONIVEL, "P": Disponibilidade.DISPONIVEL}


@pytest.mark.parametrize("envio", [Envio.ENFILEIRADO, Envio.RECUSADO, Envio.DESCONHECIDO])
def test_envio_sem_efeito_nao_conta_para_o_sim(ensaio: PausaNoBanco, envio: Envio) -> None:
    lista = _lista(ensaio)
    assert ensaio.enviar(lista, envio)[1] is False
    assert _motivo(_sim(ensaio, lista)) is _M.LISTA_NAO_MOSTRADA
    assert ensaio.consulta.pausas(lista.escopo).itens == ()


def test_entrega_que_falha_depois_desfaz_o_sim(ensaio: PausaNoBanco) -> None:
    lista = _lista(ensaio)
    operacao, vista = ensaio.enviar(lista)
    assert vista
    ensaio.falhar_na_entrega(operacao, lista.escopo.tenant_id)
    assert _motivo(_sim(ensaio, lista)) is _M.LISTA_NAO_MOSTRADA
    # Um reenvio efetivado volta a valer, e o botão nunca dependeu do envio.
    assert ensaio.enviar(lista)[1]
    assert isinstance(_sim(ensaio, lista), AlteracaoAplicada)


def test_registrar_o_envio_de_lista_que_nao_existe_e_recusado(ensaio: PausaNoBanco) -> None:
    lista = _lista(ensaio)
    operacao, _ = ensaio.enviar(lista)
    with transacao(ensaio.engine, lista.escopo.tenant_id) as tx:
        assert not catalogo.registrar_envio_da_lista(
            tx, lista.escopo, lista.revisao + 1, operacao, agora=ensaio.agora
        )


def test_o_envio_de_outra_lista_nao_conta(ensaio: PausaNoBanco) -> None:
    lista = _lista(ensaio)
    outra_loja = _pedido(ensaio, chave="mensagem-0002").model_copy(
        update={"escopo": ensaio.cenario.outra_loja}
    )
    resposta = ensaio.comandos.propor(outra_loja)
    assert isinstance(resposta, RevisaoProposta)
    # Mesmo número, outro escopo: a operação leva a outra lista.
    assert resposta.revisao.revisao == lista.revisao
    assert ensaio.enviar(lista, como=resposta.revisao)[1] is False
    assert _motivo(_sim(ensaio, lista)) is _M.LISTA_NAO_MOSTRADA


def test_cracha_de_marca_vale_na_loja_inteira(ensaio: PausaNoBanco) -> None:
    """Fixa a regra geral dos crachás (ADR-21). Restringir à marca é decisão em aberto."""
    pessoa = ensaio.gerente_de_marca(ensaio.cenario.outra_marca.marca.id)
    pedido = _pedido(ensaio).model_copy(update={"pessoa": pessoa})
    assert isinstance(ensaio.comandos.propor(pedido), RevisaoProposta)


def test_chave_repetida_com_outro_pedido_e_erro(ensaio: PausaNoBanco) -> None:
    _lista(ensaio)
    with pytest.raises(ChaveDePropostaReutilizada):
        ensaio.comandos.propor(_pedido(ensaio, "P"))
    outra_loja = _pedido(ensaio).model_copy(update={"escopo": ensaio.cenario.outra_loja})
    with pytest.raises(ChaveDePropostaReutilizada):
        ensaio.comandos.propor(outra_loja)


def test_pessoa_ou_loja_que_nao_e_do_cadastro_nao_passa(ensaio: PausaNoBanco) -> None:
    desconhecida = _pedido(ensaio, pessoa="pessoa-0001")
    assert _motivo(ensaio.comandos.propor(desconhecida)) is _M.NAO_AUTORIZADO
    maiuscula = _pedido(ensaio, pessoa=ensaio.cenario.gerente.upper())
    assert _motivo(ensaio.comandos.propor(maiuscula)) is _M.NAO_AUTORIZADO


def test_confirmacao_e_recusa_passam_pela_decisao_auditada(
    ensaio: PausaNoBanco, monkeypatch: pytest.MonkeyPatch
) -> None:
    lista = _lista(ensaio)
    vistos: list[tuple[str, autorizacao.Acao, bool]] = []
    acessar = autorizacao.acessar

    def espiao(
        tx: Connection, pessoa: UUID, acao: autorizacao.Acao, alvo: autorizacao.Escopo
    ) -> autorizacao.Decisao:
        decisao = acessar(tx, pessoa, acao, alvo)
        vistos.append((str(pessoa), acao, decisao.permitido))
        return decisao

    monkeypatch.setattr(autorizacao, "acessar", espiao)
    alheio = _botao(lista).model_copy(update={"pessoa": ensaio.cenario.atendente})
    assert _motivo(ensaio.comandos.confirmar(alheio)) is _M.NAO_AUTORIZADO
    assert isinstance(ensaio.comandos.confirmar(_botao(lista)), AlteracaoAplicada)
    acao = autorizacao.Acao.ALTERAR_DISPONIBILIDADE
    assert vistos == [
        (ensaio.cenario.atendente, acao, False),
        (ensaio.cenario.gerente, acao, True),
    ]


def test_outra_conta_nao_ve_nenhuma_linha(ensaio: PausaNoBanco) -> None:
    assert isinstance(ensaio.comandos.confirmar(_botao(_lista(ensaio))), AlteracaoAplicada)
    loja = UUID(ensaio.cenario.escopo.loja.id)
    for conta, esperado in (
        (ensaio.cenario.escopo.tenant_id, 1),
        (ensaio.cenario.outra_conta.tenant_id, 0),
    ):
        with transacao(ensaio.engine, conta, somente_leitura=True) as tx:
            for tabela in TABELAS:
                quantas = tx.execute(
                    text(f"SELECT count(*) FROM core.{tabela} WHERE loja_id = :l"), {"l": loja}
                ).scalar_one()
                assert quantas == esperado, (conta, tabela)


def test_recibo_e_lista_nao_se_alteram(ensaio: PausaNoBanco) -> None:
    assert isinstance(ensaio.comandos.confirmar(_botao(_lista(ensaio))), AlteracaoAplicada)
    conta = ensaio.cenario.escopo.tenant_id
    for comando in (
        "UPDATE core.catalogo_pausa_recibo SET via = 'sim'",
        "UPDATE core.catalogo_pausa_lista SET acao = 'voltar'",
    ):
        with pytest.raises(Exception, match="não se altera"), transacao(ensaio.engine, conta) as tx:
            tx.execute(text(comando))
