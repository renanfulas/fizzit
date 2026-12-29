"""Lista de pausa: ingrediente em vários itens e marcação feita pela pessoa."""

import json
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

import pytest
from pydantic import ValidationError

from .fala import Item
from .loja import Ensaio, Pedido
from .pausa import (
    Aplicativo,
    Marcacao,
    interpretar_ingrediente,
    ler_aplicativos,
    termo_de_busca,
)
from .servidor import criar_servidor

ITENS = (
    Item(id="MKM", nome="Milkshake de morango", centavos=1800),
    Item(id="ADM", nome="Adicional de morango", centavos=400),
    Item(id="MKP", nome="Milkshake de paçoca", centavos=1800),
    Item(id="P", nome="Torta pequena", centavos=1250),
    Item(id="G", nome="Torta grande", centavos=2200),
)


def loja() -> Ensaio:
    ensaio = Ensaio()
    ensaio.itens = ITENS
    return ensaio


def mudar(ensaio: Ensaio, texto: str) -> None:
    novos = interpretar_ingrediente(texto, ensaio.itens)
    assert novos
    r = ensaio.executar(Pedido(acao="revisar"), interpretados=novos)
    ensaio.executar(Pedido(acao="aprovar", id=str(r["revisar"])))


@pytest.mark.parametrize(
    ("fala", "ids"),
    [
        ("Acabou o morango", {"MKM", "ADM"}),
        ("O morango acabou.", {"MKM", "ADM"}),
        ("acabou o morango e a paçoca", {"MKM", "ADM", "MKP"}),
    ],
)
def test_ingrediente_atinge_todos_os_itens(fala: str, ids: set[str]) -> None:
    novos = interpretar_ingrediente(fala, ITENS)
    assert novos and {i.id for i in novos} == ids
    assert not any(i.disponivel for i in novos)


@pytest.mark.parametrize(
    "fala",
    [
        "Acabou a torta",
        "Acabou o milkshake",
        "Acabou o morango amanhã",
        "Não acabou o morango",
        "Acabou o morango e a uva",
        "Se acabou o morango",
        "Voltou o morango",
    ],
)
def test_duvida_segue_para_o_fluxo_que_pergunta(fala: str) -> None:
    assert interpretar_ingrediente(fala, ITENS) is None


def test_produto_com_o_nome_do_ingrediente_entra_junto() -> None:
    itens = (*ITENS, Item(id="M", nome="Morango", centavos=300))
    novos = interpretar_ingrediente("Acabou o morango", itens)
    assert novos and {i.id for i in novos} == {"MKM", "ADM", "M"}


def test_busca_usa_a_palavra_comum() -> None:
    assert termo_de_busca(ITENS[:2]) == "morango"
    assert termo_de_busca(ITENS[2:3]) == "Milkshake de paçoca"


def test_lista_so_nasce_depois_da_confirmacao_e_a_volta_a_substitui() -> None:
    ensaio = loja()
    novos = interpretar_ingrediente("Acabou o morango", ensaio.itens)
    r = ensaio.executar(Pedido(acao="revisar"), interpretados=novos)
    assert ensaio.pausas.estado() == {"listas": [], "faltam": 0}
    ensaio.executar(Pedido(acao="aprovar", id=str(r["revisar"])))
    ensaio.executar(Pedido(acao="aprovar", id=str(r["revisar"])))
    assert ensaio.pausas.estado()["faltam"] == 3
    assert [li.acao for li in ensaio.pausas.listas] == ["pausar"]
    mudar(ensaio, "Voltou o morango")
    assert [li.acao for li in ensaio.pausas.listas] == ["reativar"]


def test_marcar_repetir_desfazer_e_recusar_lista_antiga() -> None:
    ensaio = loja()
    mudar(ensaio, "Acabou o morango")
    lista = ensaio.pausas.listas[0].id
    for feito, faltam in [(True, 2), (True, 2), (False, 3)]:
        ensaio.pausas.marcar(Marcacao(lista=lista, app="ifood", feito=feito))
        assert ensaio.pausas.estado()["faltam"] == faltam
    for ident, app in [("a" * 32, "ifood"), (lista, "outro")]:
        with pytest.raises(ValueError):
            ensaio.pausas.marcar(Marcacao(lista=ident, app=app, feito=True))


@pytest.mark.parametrize(
    "link", ["javascript:alert(1)", "http://example.com", "https://a:b@example.com", "https://"]
)
def test_link_inseguro_e_recusado(link: str) -> None:
    with pytest.raises(ValidationError):
        Aplicativo(id="app", nome="App", link=link)


def test_arquivo_de_aplicativos(tmp_path: Path) -> None:
    arquivo = tmp_path / "apps.json"
    app = {"id": "ifood", "nome": "iFood", "link": "https://example.com/cardapio"}
    arquivo.write_text(json.dumps([app]), encoding="utf-8")
    assert ler_aplicativos(arquivo)[0].link == app["link"]
    arquivo.write_text(json.dumps([app, app]), encoding="utf-8")
    with pytest.raises(ValueError):
        ler_aplicativos(arquivo)


@pytest.mark.parametrize(
    ("papel", "leitura", "escrita"), [("gerente", 200, 200), ("equipe", 404, 403)]
)
def test_rota_respeita_o_papel(papel: str, leitura: int, escrita: int) -> None:
    ensaio = loja()
    mudar(ensaio, "Acabou o morango")
    ensaio.papel = "gerente" if papel == "gerente" else "equipe"
    corpo = json.dumps({"lista": ensaio.pausas.listas[0].id, "app": "keeta", "feito": True})
    with criar_servidor(ensaio) as servidor:
        thread = Thread(target=servidor.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        http = HTTPConnection("127.0.0.1", servidor.server_port, timeout=4)
        try:
            http.request("GET", "/pausas")
            resposta = http.getresponse()
            resposta.read()
            assert resposta.status == leitura
            origem = f"http://127.0.0.1:{servidor.server_port}"
            http.request(
                "POST", "/pausas", corpo, {"Content-Type": "application/json", "Origin": origem}
            )
            resposta = http.getresponse()
            dados = json.loads(resposta.read())
            assert resposta.status == escrita
            assert papel != "gerente" or dados["faltam"] == 2
        finally:
            http.close()
            servidor.shutdown()
            thread.join()
