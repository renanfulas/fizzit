import pytest

from contracts.canal import Escolha, Texto
from contracts.fakes.canal import (
    CONTATO_FICTICIO,
    CONVERSA_FICTICIA,
    OUTRA_CONVERSA_FICTICIA,
    TransporteFalso,
)
from contracts.interpretacao import MensagemRecebida

from .atendimento import Conversa
from .avaliar import CATALOGO_IMPORTADO
from .canal import CanalFicticio
from .test_vendas import modelo


def mensagem(
    evento: int,
    texto: str | None = None,
    *,
    midia: str = "",
    conversa: str = CONVERSA_FICTICIA,
) -> MensagemRecebida:
    return MensagemRecebida(
        conversa=conversa,
        remetente=CONTATO_FICTICIO,
        id_mensagem=f"wamid.ficticio-{evento:04}",
        texto=texto,
        midias=(midia,) if midia else (),
    )


def ultima(canal: CanalFicticio) -> Texto | Escolha:
    conteudo = canal.transporte.enviadas[-1].envio.conteudo
    assert isinstance(conteudo, Texto | Escolha)
    return conteudo


def botao(canal: CanalFicticio) -> str:
    conteudo = ultima(canal)
    assert isinstance(conteudo, Escolha)
    return conteudo.opcoes[0].id


def test_audio_muda_a_revisao_e_entrega_duplicada_so_envia_uma_vez() -> None:
    transcricoes: list[str] = []
    pedidos: list[object] = []
    proposta = modelo(("CF", "fixar", 1), ("SL", "tirar", 1), ("PQ", "somar", 1))

    def registrar(revisao: object) -> str:
        pedidos.append(revisao)
        return "pedido-ficticio"

    def transcrever(midia: str) -> str:
        transcricoes.append(midia)
        return {
            "audio-ficticio-pedido": "Quero dois cafés e um suco.",
            "audio-ficticio-edicao": "Deixa só um café, tira o suco e põe pão de queijo.",
        }[midia]

    interpretacoes: list[str] = []

    def interpretar(sistema: str, dados: str, esquema: dict[str, object]) -> str:
        interpretacoes.append(dados)
        return proposta(sistema, dados, esquema)

    canal = CanalFicticio(Conversa(interpretar, registrar_pedido=registrar), transcrever)
    pedido = mensagem(1, midia="audio-ficticio-pedido")
    recibo = canal.receber(pedido)
    anterior = botao(canal)
    assert "R$ 17,50" in ultima(canal).corpo
    assert canal.receber(pedido) == recibo
    assert len(canal.transporte.enviadas) == 1

    canal.receber(mensagem(2, midia="audio-ficticio-edicao"))
    assert "R$ 11,50" in ultima(canal).corpo
    assert "Laranja" not in ultima(canal).corpo
    vigente = botao(canal)
    assert vigente != anterior
    canal.receber(mensagem(3), opcao=anterior)
    assert "não vale mais" in ultima(canal).corpo
    assert pedidos == []

    confirma = mensagem(4)
    recibo = canal.receber(confirma, opcao=vigente)
    assert "Aguarde o aceite" in ultima(canal).corpo
    assert canal.receber(confirma, opcao=vigente) == recibo
    assert len(pedidos) == 1
    assert len(canal.transporte.enviadas) == 4
    assert len(interpretacoes) == 1
    assert transcricoes == ["audio-ficticio-pedido", "audio-ficticio-edicao"]
    assert all(e.envio.conversa == canal.referencia for e in canal.transporte.enviadas)
    assert len({e.envio.chave_idempotencia for e in canal.transporte.enviadas}) == 4


def test_destinatarios_e_conversas_divergentes_e_evento_reusado() -> None:
    transporte = TransporteFalso()
    canal = CanalFicticio(Conversa(None), lambda _: "", transporte=transporte)
    outra = CanalFicticio(
        Conversa(None),
        lambda _: "",
        transporte=transporte,
        conversa_externa=OUTRA_CONVERSA_FICTICIA,
    )
    canal.receber(mensagem(1, "Quero um café."))
    opcao = botao(canal)
    errado = mensagem(2, conversa=OUTRA_CONVERSA_FICTICIA)
    with pytest.raises(ValueError, match="fora da conversa"):
        canal.receber(errado, opcao=opcao)
    with pytest.raises(ValueError, match="fora da conversa"):
        canal.receber(mensagem(2).model_copy(update={"remetente": "contato-ficticio-0002"}))
    outra.receber(errado, opcao=opcao)
    assert outra.conversa.fim == ""
    assert "não vale mais" in ultima(outra).corpo
    assert len(transporte.enviadas) == 2
    with pytest.raises(ValueError, match="divergente"):
        canal.receber(mensagem(1, "Quero outro café."))


def test_voz_ilegivel_pede_repeticao_e_exige_revisar_antes_de_confirmar() -> None:
    canal = CanalFicticio(Conversa(None), lambda _: "")
    canal.receber(mensagem(1, "Quero um café."))
    anterior = botao(canal)
    canal.receber(mensagem(2, midia="audio-ficticio-indisponivel"))
    assert "Pode repetir ou escrever?" in ultima(canal).corpo
    revisar = botao(canal)
    canal.receber(mensagem(3), opcao=anterior)
    assert "não vale mais" in ultima(canal).corpo
    assert canal.conversa.estado()["fim"] == ""
    canal.receber(mensagem(4), opcao=revisar)
    vigente = botao(canal)
    assert vigente != anterior
    canal.receber(mensagem(5), opcao=vigente)
    assert canal.conversa.fim == "confirmado"


def test_depois_do_handoff_nao_envia_nova_resposta() -> None:
    def transcrever(_: str) -> str:
        pytest.fail("Não deveria transcrever depois do handoff.")

    canal = CanalFicticio(Conversa(None), transcrever)
    canal.receber(mensagem(1, "Quero falar com um atendente."))
    assert "Parei o atendimento" in ultima(canal).corpo
    assert canal.receber(mensagem(2, midia="audio-ficticio-tardio")) is None
    assert len(canal.transporte.enviadas) == 1


def test_fala_ambigua_suprime_confirmacao_ate_esclarecer() -> None:
    gerar = modelo(("BL", "somar", 2))
    canal = CanalFicticio(Conversa(gerar, CATALOGO_IMPORTADO), lambda _: "")
    canal.receber(mensagem(1, "Quero um café."))
    anterior = botao(canal)
    canal.receber(mensagem(2, "Quero dois bolos."))
    assert "limão" in ultima(canal).corpo
    assert isinstance(ultima(canal), Texto)
    canal.receber(mensagem(3), opcao=anterior)
    assert "não vale mais" in ultima(canal).corpo
    assert canal.conversa.ambiguidade is not None
    canal.receber(mensagem(4, "O de limão."))
    assert "R$ 37,00" in ultima(canal).corpo
    assert botao(canal) != anterior


def test_reentrega_depois_de_falha_no_envio_nao_repete_o_pedido(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    canal = CanalFicticio(Conversa(None), lambda _: "")

    def cair(_: object) -> None:
        raise ConnectionError("queda ensaiada")

    monkeypatch.setattr(canal.transporte, "enviar", cair)
    with pytest.raises(ConnectionError):
        canal.receber(mensagem(1, "Quero dois cafés."))
    versao = canal.conversa.versao

    monkeypatch.undo()
    assert canal.receber(mensagem(1, "Quero dois cafés.")) is None
    assert canal.conversa.versao == versao
