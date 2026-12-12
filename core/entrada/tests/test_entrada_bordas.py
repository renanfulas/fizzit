"""Bordas da admissão pré-conta sem banco: limites exatos, texto hostil, tempo e alertas."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest

from contracts.fakes.rotas import DiretorioFalso, origem_ficticia
from core.entrada.api import (
    ConteudoDivergente,
    Entrada,
    LimitesDaEntrada,
    Preparado,
    Recusada,
    RequisicaoDeEntrada,
    conta_da_quarentena,
)
from core.entrada.dominio.cotas import MAXIMO_DE_CHAVES, Alertas, Cotas
from core.entrada.dominio.envelope import desempacotar, empacotar
from core.entrada.tests.apoio import (
    CELULA,
    INICIO,
    AutenticadorFalso,
    ChavesSobDemanda,
    CifraFalsa,
    Entregas,
    Relogio,
    SoResolver,
    cena,
    limites,
    requisicao,
)

ENORME = 200_000


def test_corpo_exatamente_no_limite_passa_e_um_byte_acima_e_recusado_sem_autenticar() -> None:
    atual = cena(tamanho_maximo=100)
    assert isinstance(atual.entrada.preparar(requisicao("e-1", corpo=b"x" * 100)), Preparado)
    chamadas = atual.autenticador.chamadas
    recusada = atual.entrada.preparar(requisicao("e-2", corpo=b"x" * 101))
    assert recusada == Recusada("tamanho") and recusada.ack is False
    assert atual.autenticador.chamadas == chamadas


@pytest.mark.parametrize("campo", ["corpo", "namespace", "conexao", "id_evento"])
def test_200_mil_caracteres_recusados_rapido_antes_de_autenticar(campo: str) -> None:
    atual = cena(tamanho_maximo=4096)
    hostil = "a" * ENORME
    valores = {"id_evento": "e-1", "conexao": "inbox-0001", "namespace": "chatwoot:x"}
    corpo = b"y" * 10
    if campo == "corpo":
        corpo = hostil.encode()
    else:
        valores[campo] = hostil
    pedido = RequisicaoDeEntrada(
        namespace=valores["namespace"],
        conexao=valores["conexao"],
        id_evento=valores["id_evento"],
        corpo=corpo,
        credencial=b"c",
    )
    inicio = time.perf_counter()
    for _ in range(50):
        assert atual.entrada.preparar(pedido) == Recusada("tamanho")
    assert time.perf_counter() - inicio < 1.0
    assert atual.autenticador.chamadas == 0
    assert hostil not in repr(pedido) and len(repr(pedido)) < 100


def test_campo_alegado_no_limite_com_texto_hostil_e_invalido_e_rapido() -> None:
    atual = cena()
    # 256 caracteres com um invisível no fim: o máximo que chega à regex, sem retrocesso.
    hostil = "!" * 255 + "​"
    inicio = time.perf_counter()
    for _ in range(2000):
        saida = atual.entrada.preparar(requisicao("e-1", conexao=hostil))
        assert saida == Recusada("invalida")
    assert time.perf_counter() - inicio < 2.0
    assert atual.autenticador.chamadas == 0
    for id_evento in ("", "com espaco interno", "acento-é", "quebra\nde-linha"):
        assert atual.entrada.preparar(requisicao(id_evento)) == Recusada("invalida")


def test_origem_desconhecida_e_namespace_desconhecido_nao_autenticam() -> None:
    atual = cena()
    for pedido in (
        requisicao("e-1", namespace="chatwoot:instalacao-9999"),
        requisicao("e-2", credencial=b""),
    ):
        assert atual.entrada.preparar(pedido) == Recusada("nao_autenticada")
    assert atual.diretorio.consultas == 0
    alertas = atual.entrada.drenar_alertas()
    assert [(a.motivo, a.origem, a.quantidade) for a in alertas] == [("nao_autenticada", None, 2)]


def test_taxa_exata_por_origem_e_celula_e_janela_seguinte() -> None:
    cotas = Cotas(por_origem=2, por_celula=3, janela=timedelta(minutes=1))
    x, y = origem_ficticia("inbox-0001"), origem_ficticia("inbox-0002")
    assert cotas.consumir(x, INICIO)[0] is None
    assert cotas.consumir(x, INICIO)[0] is None
    assert cotas.consumir(x, INICIO)[0] == "taxa_origem"
    assert cotas.consumir(y, INICIO)[0] is None
    assert cotas.consumir(y, INICIO)[0] == "taxa_celula"
    # Último instante da janela ainda conta; o primeiro da seguinte renova.
    fim = INICIO + timedelta(minutes=1) - timedelta(microseconds=1)
    assert cotas.consumir(y, fim)[0] == "taxa_celula"
    assert cotas.consumir(y, INICIO + timedelta(minutes=1))[0] is None


def test_devolver_cota_so_na_mesma_janela() -> None:
    cotas = Cotas(por_origem=1, por_celula=1, janela=timedelta(minutes=1))
    x = origem_ficticia("inbox-0001")
    _, janela = cotas.consumir(x, INICIO)
    cotas.devolver(x, janela)
    assert cotas.consumir(x, INICIO)[0] is None
    cotas.devolver(x, janela - 1)  # janela antiga: não devolve
    assert cotas.consumir(x, INICIO)[0] == "taxa_origem"


def test_alertas_tem_memoria_limitada_por_chaves() -> None:
    alertas = Alertas(CELULA)
    for i in range(MAXIMO_DE_CHAVES + 500):
        alertas.anotar("taxa_origem", origem_ficticia(f"inbox-{i:06d}"))
    drenados = alertas.drenar()
    assert len(drenados) == MAXIMO_DE_CHAVES + 1
    sem_origem = [a for a in drenados if a.origem is None]
    assert len(sem_origem) == 1 and sem_origem[0].quantidade == 500
    assert sum(a.quantidade for a in drenados) == MAXIMO_DE_CHAVES + 500
    assert alertas.drenar() == []


def test_alerta_de_motivo_de_celula_nunca_leva_origem() -> None:
    alertas = Alertas(CELULA)
    alertas.anotar("taxa_celula", origem_ficticia("inbox-0001"))
    alertas.anotar("backlog_celula", origem_ficticia("inbox-0002"))
    assert all(a.origem is None for a in alertas.drenar())


def test_entrada_recusa_cadastro_mesmo_embrulhado_por_atributo() -> None:
    class ComCadastro:
        def resolver(self, origem: object) -> object:
            return None

        vincular = resolver

    portas = {
        "celula": CELULA,
        "autenticador": AutenticadorFalso(),
        "cifra": CifraFalsa(),
        "chaves": ChavesSobDemanda(),
        "limites": limites(),
        "relogio": Relogio(),
        "entregar": Entregas(),
    }
    with pytest.raises(TypeError):
        Entrada(diretorio=ComCadastro(), **portas)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        Entrada(diretorio=object(), **portas)  # type: ignore[arg-type]


def test_limites_precisam_ser_finitos_e_positivos() -> None:
    for ajuste in (
        {"tamanho_maximo": 0},
        {"taxa_por_origem": -1},
        {"backlog_por_celula": True},
        {"janela": timedelta(0)},
        {"retencao": timedelta(seconds=-1)},
        {"frescor": 10},
    ):
        with pytest.raises(ValueError):
            limites(**ajuste)
    assert isinstance(limites(), LimitesDaEntrada)


def test_celula_fora_do_formato_da_conta_reservada() -> None:
    assert conta_da_quarentena("celula-0001") == "quarentena-celula-0001"
    for celula in ("", "Celula", "celula_1", "c" * 54):
        with pytest.raises(ValueError):
            conta_da_quarentena(celula)


def test_relogio_sem_fuso_e_recusado() -> None:
    atual = cena()
    atual.relogio.agora = datetime(2027, 1, 4, 12, 0)  # noqa: DTZ001 - é o caso testado
    with pytest.raises(ValueError):
        atual.entrada.preparar(requisicao("e-1"))
    atual.relogio.agora = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)
    assert isinstance(atual.entrada.preparar(requisicao("e-2")), Preparado)


def test_cifrado_de_outra_linha_nao_e_reprocessado() -> None:
    a, b = origem_ficticia("inbox-0001"), origem_ficticia("inbox-0002")
    pacote = empacotar(a, "evento-0001", b"corpo")
    assert desempacotar(pacote, a, "evento-0001") == b"corpo"
    for origem, id_evento in ((b, "evento-0001"), (a, "evento-0002"), (a, "evento-000")):
        with pytest.raises(ConteudoDivergente):
            desempacotar(pacote, origem, id_evento)


def test_repr_de_preparado_e_requisicao_sem_corpo_nem_credencial() -> None:
    atual = cena()
    marcador = b"MARCADOR-" + b"REPR-0001"
    pedido = requisicao("e-1", corpo=marcador)
    passo = atual.entrada.preparar(pedido)
    for objeto in (pedido, passo, atual.entrada):
        assert marcador.decode() not in repr(objeto) and "segredo" not in repr(objeto)


def test_rota_para_conta_reservada_vai_para_a_quarentena() -> None:
    origem = origem_ficticia("inbox-0001")

    class DiretorioHostil:
        def resolver(self, consultada: object) -> object:
            from contracts.canal import CanalRef
            from contracts.rotas import RotaResolvida

            conta = "quarentena-celula-0001"
            return RotaResolvida(
                origem=origem,
                tenant_id=conta,
                canal=CanalRef(tenant_id=conta, id="canal-0001"),
                celula=CELULA,
                vinculo="vinculo-0001",
                geracao=1,
            )

    atual = cena()
    entrada = Entrada(
        celula=CELULA,
        diretorio=DiretorioHostil(),  # type: ignore[arg-type]
        autenticador=AutenticadorFalso(),
        cifra=CifraFalsa(),
        chaves=ChavesSobDemanda(),
        limites=limites(),
        relogio=atual.relogio,
        entregar=atual.entregas,
    )
    passo = entrada.preparar(requisicao("e-1"))
    assert isinstance(passo, Preparado)
    assert passo.rota is None and passo.conta == entrada.conta_da_quarentena


def test_so_resolver_do_apoio_e_a_visao_que_o_bootstrap_entrega() -> None:
    visao = SoResolver(DiretorioFalso())
    assert not hasattr(visao, "vin" + "cular")
