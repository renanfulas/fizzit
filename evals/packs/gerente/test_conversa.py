"""Cenários da conversa fictícia. Nada de números, webhooks ou envios reais."""

import json
from http.client import HTTPConnection
from threading import Lock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from contracts.canal import Escolha, Texto

from .conversa import Conversa, Fala, Saida
from .fala import Item, interpretar
from .livre import Duvida, Indisponivel, interpretar_livre
from .loja import Ensaio, Pedido
from .test_livre import acao, falhar, modelo, servidor


def falar(texto: str) -> Fala:
    return Fala(evento=uuid4().hex, origem="audio", texto=texto)


def tocar(saida: Saida, indice: int = 0) -> Fala:
    assert isinstance(saida, Escolha)
    return Fala(evento=uuid4().hex, origem="botao", opcao=saida.opcoes[indice].id)


def simples() -> Conversa:
    return Conversa(Ensaio(), Lock(), interpretar)


def test_uma_fala_uma_revisao_e_uma_confirmacao() -> None:
    conversa = simples()
    msg = falar("O café coado custa 7 reais e acabou o suco de laranja")
    proposta = conversa.responder(msg)
    assert isinstance(proposta, Escolha)
    assert [o.rotulo for o in proposta.opcoes] == ["Confirmar", "Corrigir", "Descartar"]
    assert "R$ 5,00 → R$ 7,00" in proposta.corpo
    assert "Esgotado" in proposta.corpo and "Segunda, 21/12 às 08:00" in proposta.corpo
    assert msg.texto not in proposta.corpo
    assert conversa.responder(msg) == proposta == conversa.atual()
    assert len(conversa.loja.pendentes) == 1 and not conversa.loja.eventos
    toque = tocar(proposta)
    recibo = conversa.responder(toque)
    assert isinstance(recibo, Texto) and "Confirmado" in recibo.corpo
    assert conversa.responder(toque) == recibo
    assert conversa.atual() is None
    assert "ativo" in conversa.responder(tocar(proposta)).corpo
    assert conversa.loja.itens[3].centavos == 700
    assert conversa.loja.versao == 2 and len(conversa.loja.eventos) == 1


def test_critico_gera_lembrete_imediato_e_retorno_encerra() -> None:
    c = simples()
    menu = c.responder(falar("Acabou o café coado"))
    assert "Agora" in menu.corpo
    c.responder(tocar(menu))
    volta = c.responder(falar("Voltou o café coado"))
    assert "Volta à venda" in volta.corpo and "Encerrar" in volta.corpo
    assert c.loja.estado()["agenda"]
    c.responder(tocar(volta))
    assert not c.loja.estado()["agenda"]


@pytest.mark.parametrize("texto", ["sim", "confirmar", "ok", "Acabou o café coado"])
def test_texto_ou_voz_nao_decidem(texto: str) -> None:
    c = simples()
    prop = c.responder(falar("Acabou o suco de laranja"))
    retorno = c.responder(falar(texto))
    assert isinstance(retorno, Escolha) and isinstance(prop, Escolha)
    assert prop.opcoes == retorno.opcoes and "botões" in retorno.corpo
    c.responder(tocar(retorno, 2))
    assert c.loja.versao == 1 and not c.loja.pendentes and not c.loja.eventos


def test_correcao_invalida_botao_anterior_e_confirma_so_a_substituta() -> None:
    c = simples()
    anterior = c.responder(falar("Acabou o café coado"))
    assert "Descartei" in c.responder(tocar(anterior, 1)).corpo
    atual = c.responder(falar("Cadastrar bolo de limão por 16 reais"))
    assert "Bolo de limão" in atual.corpo and "R$ 16,00" in atual.corpo
    assert "antigo" in c.responder(tocar(anterior)).corpo
    assert c.atual() == atual
    c.responder(tocar(atual))
    assert c.loja.itens[-1].centavos == 1600 and not c.loja.eventos


def test_opcao_de_outra_sessao_e_perfil_revogado() -> None:
    a, b = simples(), simples()
    ma = a.responder(falar("Acabou a torta pequena"))
    mb = b.responder(falar("Acabou a torta grande"))
    assert isinstance(a.responder(tocar(mb)), Texto)
    a.loja.papel = "equipe"
    assert a.atual() is None
    with pytest.raises(ValueError):
        a.responder(tocar(ma))
    assert a.loja.versao == b.loja.versao == 1


def test_expiracao_ou_mudanca_da_loja_antes_do_toque() -> None:
    agora = 0
    c = Conversa(Ensaio(), Lock(), interpretar, lambda: agora)
    antiga = c.responder(falar("Acabou o café coado"))
    agora = 600
    assert c.atual() is None
    assert "validade" in c.responder(tocar(antiga)).corpo
    assert not c.loja.pendentes
    outra = c.responder(falar("Acabou o suco de laranja"))
    paralelo = c.loja.executar(Pedido(acao="revisar", texto="Acabou a torta grande"))
    c.loja.executar(Pedido(acao="aprovar", id=str(paralelo["revisar"])))
    assert "validade" in c.responder(tocar(outra)).corpo
    assert c.loja.versao == 2 and len(c.loja.eventos) == 1


def test_complementar_so_preco_e_confirmar_sem_chamar_modelo_de_novo() -> None:
    lidas = []

    def ler(texto: str, itens: tuple[Item, ...]) -> tuple[Item, ...]:
        lidas.append(texto)
        if len(lidas) == 1:
            raise Duvida("Quanto?", preco=True)
        return interpretar_livre(texto, itens, modelo(acao()))

    c = Conversa(Ensaio(), Lock(), ler)
    assert "Quanto" in c.responder(falar("Aumenta o preço do café")).corpo
    assert "só o preço" in c.responder(falar("Sim")).corpo
    menu = c.responder(falar("Doze reais."))
    assert "R$ 12,00" in menu.corpo
    c.responder(tocar(menu))
    assert c.loja.itens[3].centavos == 1200 and len(lidas) == 2


@pytest.mark.parametrize("por_voz", [True, False])
def test_torta_ambigua_mantem_o_valor_e_pede_so_o_tamanho(por_voz: bool) -> None:
    def ler(texto: str, itens: tuple[Item, ...]) -> tuple[Item, ...]:
        return interpretar_livre(texto, itens, modelo(acao("torta", "G")))

    c = Conversa(Ensaio(), Lock(), ler)
    opcoes = c.responder(falar("Torta por 15 reais"))
    assert isinstance(opcoes, Escolha) and not c.loja.pendentes
    assert [o.rotulo for o in opcoes.opcoes] == ["Torta pequena", "Torta grande"]
    assert c.responder(falar("a torta")) == opcoes
    menu = c.responder(falar("A grande.") if por_voz else tocar(opcoes, 1))
    assert "Torta grande" in menu.corpo and "R$ 15,00" in menu.corpo
    assert c.loja.versao == 1


def test_modelo_fora_da_trava_e_versao_conferida_depois() -> None:
    trava = Lock()
    loja = Ensaio()

    def ler(texto: str, itens: tuple[Item, ...]) -> tuple[Item, ...]:
        assert not trava.locked()
        with pytest.raises(ValueError):
            c.responder(falar("Acabou o suco de laranja"))
        loja.versao += 1
        return interpretar(texto, itens)

    c = Conversa(loja, trava, ler)
    assert "mudou" in c.responder(falar("Acabou o café coado")).corpo
    assert not loja.pendentes and not loja.eventos


def test_reentrega_divergente_e_indisponibilidade() -> None:
    def indisponivel(*args: object) -> tuple[Item, ...]:
        raise Indisponivel

    c = Conversa(Ensaio(), Lock(), indisponivel)
    entrada = falar("Acabou o café coado")
    assert "novamente" in c.responder(entrada).corpo
    with pytest.raises(ValueError):
        c.responder(entrada.model_copy(update={"texto": "Acabou a torta grande"}))
    assert not c.loja.pendentes


@pytest.mark.parametrize(
    "campos",
    [
        {"texto": " "},
        {"texto": "Sim", "opcao": "a" * 32},
        {"origem": "botao", "opcao": "Confirmar"},
        {"origem": "botao", "texto": "sim", "opcao": "b" * 32},
        {"texto": "Oi", "acao": "aprovar"},
        {"texto": "x" * 361},
    ],
)
def test_recusa_formato_invalido(campos: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        Fala.model_validate({"evento": uuid4().hex, **campos})


def test_http_origem_rejeitada_perfil_e_fluxo() -> None:
    loja = Ensaio()
    with servidor(loja, falhar) as porta:
        http = HTTPConnection("127.0.0.1", porta, timeout=3)
        headers = {"Content-Type": "application/json", "Origin": "null"}
        entrada = falar("Acabou o café coado").model_dump_json().encode()

        def enviar(mensagem: bytes, esperado: int) -> bytes:
            http.request("POST", "/conversa", mensagem, headers)
            r = http.getresponse()
            assert r.status == esperado
            return r.read()

        try:
            enviar(entrada, 403)
            headers["Origin"] = f"http://127.0.0.1:{porta}"
            assert b"privado" not in enviar(b'{"texto":"privado"}', 400)
            menu = Escolha.model_validate_json(enviar(entrada, 200))
            http.request("GET", "/conversa/atual")
            assert json.loads(http.getresponse().read())["menu"]["corpo"] == menu.corpo
            loja.papel = "equipe"
            enviar(entrada, 403)
            http.request("GET", "/conversa/atual")
            assert json.loads(http.getresponse().read())["menu"] is None
            loja.papel = "gerente"
            enviar(tocar(menu).model_dump_json().encode(), 200)
            assert loja.versao == 2
        finally:
            http.close()
