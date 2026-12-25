"""Bordas da quarentena com Postgres: backlog e prazo exatos, isolamento e concorrência."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from contracts.canal import CanalRef
from contracts.fakes.rotas import DiretorioFalso, origem_ficticia
from core.base.api import chave_do_indice, cifrar, criar_engine, decifrar, transacao
from core.entrada.api import (
    Admitida,
    ContaDaTransacaoDivergente,
    Duplicada,
    EmQuarentena,
    Recusada,
    ResultadoDaEntrada,
)
from core.entrada.tests.apoio import INICIO, Cena, ChavesSobDemanda, cena, requisicao

pytestmark = pytest.mark.banco

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
CANAL_A = CanalRef(tenant_id=A, id="canal-0001")
CANAL_B = CanalRef(tenant_id=B, id="canal-0001")
TABELAS = ("entrada_evento", "entrada_quarentena", "entrada_quarentena_descarte")


@pytest.fixture
def banco(engine_app: Engine, engine_admin: Engine) -> Iterator[Engine]:
    lista = ", ".join(f"core.{t}" for t in TABELAS)
    with engine_admin.connect() as con:
        con.execute(text(f"TRUNCATE {lista}"))
    yield engine_app


def _receber(atual: Cena, engine: Engine, pedido: Any) -> ResultadoDaEntrada:
    passo = atual.entrada.preparar(pedido)
    if isinstance(passo, Recusada):
        return passo
    with transacao(engine, passo.conta) as tx:
        return atual.entrada.gravar(tx, passo)


def _contar(admin: Engine, tabela: str) -> int:
    with admin.connect() as con:
        return int(con.execute(text(f"SELECT count(*) FROM core.{tabela}")).scalar_one())


def test_backlog_exato_por_origem_e_recusa_devolve_a_cota(
    banco: Engine, engine_admin: Engine
) -> None:
    atual = cena(backlog_por_origem=2, backlog_por_celula=3, taxa_por_origem=3)
    assert isinstance(_receber(atual, banco, requisicao("e-1")), EmQuarentena)
    assert isinstance(_receber(atual, banco, requisicao("e-2")), EmQuarentena)
    # Backlog da origem cheio (2 de 2): recusa sem ACK e sem gravar.
    assert _receber(atual, banco, requisicao("e-3")) == Recusada("backlog_origem")
    # A recusa devolveu a cota: a origem ainda tem 1 de 3 na janela, e o repetido é Duplicada.
    assert isinstance(_receber(atual, banco, requisicao("e-1")), Duplicada)
    assert _receber(atual, banco, requisicao("e-4")) == Recusada("taxa_origem")
    # Outra origem completa o backlog da célula (3 de 3) e a seguinte é recusada.
    assert isinstance(_receber(atual, banco, requisicao("f-1", conexao="inbox-0002")), EmQuarentena)
    assert _receber(atual, banco, requisicao("f-2", conexao="inbox-0002")) == Recusada(
        "backlog_celula"
    )
    assert _contar(engine_admin, "entrada_quarentena") == 3


def test_repetido_com_backlog_cheio_e_duplicada_e_nao_recusa(banco: Engine) -> None:
    atual = cena(backlog_por_origem=1, backlog_por_celula=1)
    assert isinstance(_receber(atual, banco, requisicao("e-1")), EmQuarentena)
    repetido = _receber(atual, banco, requisicao("e-1"))
    assert isinstance(repetido, Duplicada) and repetido.ack is True


def test_prazo_exato_descarta_no_instante_de_expira_em(banco: Engine, engine_admin: Engine) -> None:
    atual = cena(retencao=timedelta(hours=1))
    _receber(atual, banco, requisicao("e-1"))
    atual.relogio.avancar(hours=1, microseconds=-1)
    with transacao(banco, atual.entrada.conta_da_quarentena) as tx:
        assert atual.entrada.descartar_vencidas(tx) == []
    atual.relogio.avancar(microseconds=1)
    with transacao(banco, atual.entrada.conta_da_quarentena) as tx:
        registros = atual.entrada.descartar_vencidas(tx)
    assert [r.id_evento for r in registros] == ["e-1"]
    assert registros[0].descartado_em == INICIO + timedelta(hours=1)
    assert _contar(engine_admin, "entrada_quarentena") == 0
    assert _contar(engine_admin, "entrada_quarentena_descarte") == 1


def test_descarte_em_lotes(banco: Engine, engine_admin: Engine) -> None:
    atual = cena(retencao=timedelta(minutes=1))
    for i in range(5):
        _receber(atual, banco, requisicao(f"e-{i}"))
    atual.relogio.avancar(minutes=2)
    vistos = []
    for _ in range(3):
        with transacao(banco, atual.entrada.conta_da_quarentena) as tx:
            vistos.append(len(atual.entrada.descartar_vencidas(tx, lote=2)))
    assert vistos == [2, 2, 1]
    assert _contar(engine_admin, "entrada_quarentena_descarte") == 5


def test_reprocessar_duas_vezes_entrega_uma_so(banco: Engine) -> None:
    atual = cena()
    origem = origem_ficticia("inbox-0001")
    _receber(atual, banco, requisicao("e-1"))
    atual.diretorio.vincular(origem, CANAL_A)
    entrada = atual.entrada
    with transacao(banco, entrada.conta_da_quarentena) as tx:
        (item,) = entrada.listar_quarentena(tx, origem)
    resultados = []
    for _ in range(2):  # dois jobs pegaram o mesmo item antes de qualquer um apagar
        passo = entrada.preparar_reprocesso(item)
        assert passo is not None
        with transacao(banco, passo.conta) as tx:
            resultados.append(entrada.gravar(tx, passo))
    with transacao(banco, entrada.conta_da_quarentena) as tx:
        assert entrada.apagar_da_quarentena(tx, item, resultado=resultados[0]) is True
        assert entrada.apagar_da_quarentena(tx, item, resultado=resultados[1]) is False
    assert [type(r) for r in resultados] == [Admitida, Duplicada]
    assert len(atual.entregas.feitas) == 1


def test_quarentena_e_eventos_isolados_por_conta(banco: Engine) -> None:
    conhecida = origem_ficticia("inbox-0100")
    atual = cena(DiretorioFalso(vinculos=[(conhecida, CANAL_A)]))
    _receber(atual, banco, requisicao("e-1"))  # quarentena
    _receber(atual, banco, requisicao("e-2", conexao="inbox-0100"))  # admitida em A
    quarentena = atual.entrada.conta_da_quarentena
    for conta, esperado in ((A, (1, 0, 0)), (B, (0, 0, 0)), (quarentena, (0, 1, 0))):
        with transacao(banco, conta) as tx:
            vistos = tuple(
                int(tx.execute(text(f"SELECT count(*) FROM core.{t}")).scalar_one())
                for t in TABELAS
            )
        assert vistos == esperado, conta
    # A conta B não lista a quarentena nem com a api: a transação não é da pseudo-conta.
    with transacao(banco, B) as tx, pytest.raises(ContaDaTransacaoDivergente):
        atual.entrada.listar_quarentena(tx, origem_ficticia("inbox-0001"))


def test_gravar_em_transacao_de_outra_conta_e_recusado(banco: Engine, engine_admin: Engine) -> None:
    atual = cena(DiretorioFalso(vinculos=[(origem_ficticia("inbox-0100"), CANAL_A)]))
    para_a = atual.entrada.preparar(requisicao("e-1", conexao="inbox-0100"))
    para_quarentena = atual.entrada.preparar(requisicao("e-2"))
    assert not isinstance(para_a, Recusada) and not isinstance(para_quarentena, Recusada)
    for conta, passo in ((B, para_a), (A, para_quarentena), (B, para_quarentena)):
        with transacao(banco, conta) as tx, pytest.raises(ContaDaTransacaoDivergente):
            atual.entrada.gravar(tx, passo)
    assert all(_contar(engine_admin, t) == 0 for t in TABELAS)


@pytest.mark.parametrize(
    ("tabela", "conta"),
    [("entrada_quarentena", A), ("entrada_evento", "quarentena-celula-0001")],
)
def test_banco_recusa_prefixo_reservado_trocado(banco: Engine, tabela: str, conta: str) -> None:
    colunas = (
        "tenant_id, id, namespace, conexao, id_evento_cifrado, id_evento_indice, resumo, "
        "recebido_em"
    )
    valores = (
        ":t, gen_random_uuid(), 'ns', 'inbox-0001', '\\x01'::bytea, 'v1:' || repeat('0', 64), "
        "sha256('x'::bytea), now()"
    )
    if tabela == "entrada_quarentena":
        colunas += ", conteudo_cifrado, expira_em"
        valores += ", '\\x01'::bytea, now() + interval '1 hour'"
    inserir = text(f"INSERT INTO core.{tabela} ({colunas}) VALUES ({valores})")
    with pytest.raises(DBAPIError), transacao(banco, conta) as tx:
        tx.execute(inserir, {"t": conta})
    # Controle: a mesma linha com a conta do prefixo certo entra (a recusa é só pelo prefixo).
    certa = A if tabela == "entrada_evento" else "quarentena-celula-0001"
    with transacao(banco, certa) as tx:
        tx.execute(inserir, {"t": certa})


def _em_paralelo(engines: list[Engine], acoes: list[Any]) -> list[Any]:
    largada = threading.Barrier(len(acoes))
    saidas: list[Any] = [None] * len(acoes)

    def rodar(indice: int) -> None:
        largada.wait()
        try:
            saidas[indice] = acoes[indice](engines[indice])
        except Exception as erro:  # noqa: BLE001 - o tipo é o que se confere
            saidas[indice] = erro

    threads = [threading.Thread(target=rodar, args=(i,)) for i in range(len(acoes))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(t.is_alive() for t in threads), "gravar concorrente travou"
    return saidas


@pytest.fixture
def dois_engines(banco: Engine) -> Iterator[list[Engine]]:
    engines = [criar_engine(banco.url, pool_size=1, max_overflow=0) for _ in range(2)]
    yield engines
    for engine in engines:
        engine.dispose()


def test_gravar_concorrente_do_mesmo_evento_guarda_uma_vez(
    dois_engines: list[Engine], engine_admin: Engine
) -> None:
    conhecida = origem_ficticia("inbox-0100")
    atual = cena(DiretorioFalso(vinculos=[(conhecida, CANAL_A)]))
    for rodada in range(20):
        for conexao in ("inbox-0001", "inbox-0100"):
            passos = [atual.entrada.preparar(requisicao(f"r-{rodada}", conexao=conexao))] * 2

            def gravar(engine: Engine, passo: Any) -> Any:
                with transacao(engine, passo.conta) as tx:
                    return atual.entrada.gravar(tx, passo)

            saidas = _em_paralelo(dois_engines, [lambda e, p=p: gravar(e, p) for p in passos])
            tipos = sorted(type(s).__name__ for s in saidas)
            assert tipos in (["Duplicada", "EmQuarentena"], ["Admitida", "Duplicada"]), saidas
    assert _contar(engine_admin, "entrada_quarentena") == 20
    assert _contar(engine_admin, "entrada_evento") == 20
    assert len(atual.entregas.feitas) == 20


def test_gravar_concorrente_nao_passa_do_backlog(
    dois_engines: list[Engine], engine_admin: Engine
) -> None:
    for rodada in range(15):
        with engine_admin.connect() as con:
            con.execute(text("TRUNCATE core.entrada_quarentena"))
        atual = cena(backlog_por_origem=5, backlog_por_celula=1)
        passos = [
            atual.entrada.preparar(requisicao(f"r-{rodada}-{i}", conexao=f"inbox-000{i}"))
            for i in range(2)
        ]

        def gravar(engine: Engine, passo: Any, atual: Cena = atual) -> Any:
            with transacao(engine, passo.conta) as tx:
                return atual.entrada.gravar(tx, passo)

        saidas = _em_paralelo(dois_engines, [lambda e, p=p: gravar(e, p) for p in passos])
        assert sorted(type(s).__name__ for s in saidas) == ["EmQuarentena", "Recusada"], saidas
        assert _contar(engine_admin, "entrada_quarentena") == 1


class _CofreQueSoltaJuntos(ChavesSobDemanda):
    """As duas primeiras leituras de cada conta esperam uma pela outra depois de ler: as duas
    threads veem a conta sem chave antes de qualquer gravação, e as duas tentam gravar a chave no
    cofre (a corrida do CI, que lá dependia do escalonamento das threads)."""

    def __init__(self) -> None:
        super().__init__()
        self.largada = threading.Barrier(2)
        self.leituras: dict[str, int] = {}
        self.perdeu: list[str] = []
        self.devolvidas: list[Any] = []
        self._contagem = threading.Lock()

    def __call__(self, conta: str) -> Any:
        chave = super().__call__(conta)
        with self._contagem:
            self.devolvidas.append(chave)
        return chave

    def ler(self, conta: str) -> bytes | None:
        with self._contagem:
            self.leituras[conta] = self.leituras.get(conta, 0) + 1
            primeiras = self.leituras[conta] <= 2
        lida = super().ler(conta)
        if primeiras:
            # Espera depois de ler: nenhuma das duas grava antes de a outra ter lido.
            self.largada.wait(timeout=10)
        return lida

    def gravar_se_ausente(self, conta: str, embrulhada: bytes) -> bool:
        gravou = super().gravar_se_ausente(conta, embrulhada)
        if not gravou:
            self.perdeu.append(conta)
        return gravou


def test_primeira_chave_da_conta_criada_em_corrida_relida_por_quem_perde(
    dois_engines: list[Engine], engine_admin: Engine
) -> None:
    """Regressão do CI do PR #82: dois `gravar` concorrentes pedem a chave da pseudo-conta da
    quarentena pela primeira vez; quem perde a criação relê a vencedora em vez de levantar
    `ChaveJaExiste`, e as duas gravações usam a mesma chave (o índice cego deduplica entre elas)."""
    cofre = _CofreQueSoltaJuntos()
    atual = cena(chaves=cofre, backlog_por_origem=5, backlog_por_celula=1)
    passos = [
        atual.entrada.preparar(requisicao(f"corrida-{i}", conexao=f"inbox-000{i}"))
        for i in range(2)
    ]

    def gravar(engine: Engine, passo: Any) -> Any:
        with transacao(engine, passo.conta) as tx:
            return atual.entrada.gravar(tx, passo)

    saidas = _em_paralelo(dois_engines, [lambda e, p=p: gravar(e, p) for p in passos])
    assert sorted(type(s).__name__ for s in saidas) == ["EmQuarentena", "Recusada"], saidas
    # As duas foram para a pseudo-conta da quarentena, e a corrida aconteceu de fato: uma
    # criação perdeu no compare-and-set do cofre e mesmo assim gravou com a chave vencedora.
    quarentena = "quarentena-celula-0001"
    assert {getattr(p, "conta", None) for p in passos} == {quarentena}
    assert cofre.perdeu == [quarentena]
    # As duas gravações receberam a mesma chave: o que uma cifra a outra abre, e o índice cego de
    # um mesmo id coincide (a deduplicação entre processos depende disso, ADR-95).
    primeira, segunda = cofre.devolvidas
    assert primeira is segunda
    assert decifrar(segunda, cifrar(primeira, b"prova", associado=b"a"), associado=b"a") == b"prova"
    assert chave_do_indice(primeira) == chave_do_indice(segunda)
    assert _contar(engine_admin, "entrada_quarentena") == 1


def test_alerta_com_corpo_hostil_nao_carrega_payload(banco: Engine) -> None:
    atual = cena(tamanho_maximo=300_000)
    hostil = ("<script>" + "‮" + "MARCADOR-" + "HOSTIL-0001" + "\x00" * 10).encode() * 1000
    for i in range(3):
        _receber(atual, banco, requisicao(f"h-{i}", corpo=hostil))
    alertas = atual.entrada.drenar_alertas()
    assert [(a.motivo, a.quantidade) for a in alertas] == [("quarentena", 3)]
    assert all("HOSTIL" not in repr(a) and "h-" not in repr(a) for a in alertas)
