from contextlib import nullcontext
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from contracts.canal import (
    Envio,
    Escolha,
    ForaDaJanela,
    Recibo,
    RecusadoPeloProvedor,
    ResultadoDesconhecido,
    Texto,
)
from contracts.fakes.canal import (
    CONTATO_FICTICIO,
    CONVERSA_FICTICIA,
    INSTANTE_PADRAO,
    OUTRA_CONVERSA_FICTICIA,
    TransporteFalso,
)
from contracts.interpretacao import MensagemRecebida

from . import atendimento, avaliar
from . import canal as canal_ficticio
from .atendimento import CARDAPIO, Conversa, Revisao
from .avaliar import CATALOGO_IMPORTADO
from .canal import CanalFicticio
from .test_vendas import modelo, tocar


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
    assert canal.despachar_pendente() is None
    with pytest.raises(ValueError, match="sem resultado conhecido"):
        canal.receber(mensagem(2, "Quero um suco."))


def test_roteiro_de_compra_recupera_a_resposta_sem_repetir_o_audio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transporte = TransporteFalso()
    transporte.programar_falha(RecusadoPeloProvedor("ocupado", definitivo=False))
    monkeypatch.setattr(canal_ficticio, "TransporteFalso", lambda: transporte)
    monkeypatch.setattr(avaliar, "_pcm", lambda caminho: caminho.name.encode())
    falas = iter(p.fala for p in avaliar.COMPRA.passos[:2])
    alterar = modelo(("CF", "fixar", 1), ("SL", "tirar", 1), ("PQ", "somar", 1))

    resultados = avaliar.executar_canal(
        alterar, lambda _: next(falas), [Path("pedido.wav"), Path("alteracao.wav")]
    )
    assert len(resultados) == len(transporte.enviadas) == len(avaliar.COMPRA.passos)
    assert all(not passo.falhas for passo in resultados)


def test_recusas_transitorias_repetem_so_o_envio_da_confirmacao(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pedidos: list[Revisao] = []

    def registrar(revisao: Revisao) -> str:
        pedidos.append(revisao)
        return "pedido-ficticio"

    canal = CanalFicticio(Conversa(None, registrar_pedido=registrar), lambda _: "")
    canal.receber(mensagem(1, "Quero um café."))
    revisao = canal.conversa.revisao
    assert revisao is not None
    confirma, opcao = mensagem(2), botao(canal)
    tentativas: list[Envio] = []
    enviar = canal.transporte.enviar

    def contar(envio: Envio) -> Recibo:
        tentativas.append(envio)
        return enviar(envio)

    monkeypatch.setattr(canal.transporte, "enviar", contar)
    for _ in range(2):
        canal.transporte.programar_falha(RecusadoPeloProvedor("ocupado", definitivo=False))
    with pytest.raises(RecusadoPeloProvedor):
        canal.receber(confirma, opcao=opcao)
    assert pedidos == [revisao]
    assert canal.receber(confirma, opcao=opcao) is None
    assert len(tentativas) == 1

    canal.transporte.relogio = lambda: INSTANTE_PADRAO + timedelta(minutes=1)
    with pytest.raises(RecusadoPeloProvedor):
        canal.despachar_pendente()
    assert len(tentativas) == 2
    recibo = canal.despachar_pendente()
    assert recibo is not None and recibo.chave_idempotencia == tentativas[0].chave_idempotencia
    assert canal.receber(confirma, opcao=opcao) == recibo
    assert canal.despachar_pendente() is None
    assert tentativas == [tentativas[0]] * 3
    assert len(canal.transporte.enviadas) == 2
    assert "Aguarde o aceite" in ultima(canal).corpo
    assert pedidos == [revisao]


def test_evento_novo_aguarda_envio_da_revisao_sem_mudar_a_conversa() -> None:
    canal = CanalFicticio(Conversa(None), lambda _: "")
    canal.transporte.programar_falha(RecusadoPeloProvedor("ocupado", definitivo=False))
    pedido = mensagem(1, "Quero um café.")
    with pytest.raises(RecusadoPeloProvedor):
        canal.receber(pedido)
    estado = canal.conversa.estado()
    novo = mensagem(2, "Quero um suco.")
    with pytest.raises(ValueError, match="pendente"):
        canal.receber(novo)
    assert canal.conversa.estado() == estado
    assert canal.receber(pedido) is None
    assert not canal.transporte.enviadas

    recibo = canal.despachar_pendente()
    assert recibo is not None and canal.receber(pedido) == recibo
    assert botao(canal) == f"confirmar:pedido-teste:{estado['confirmar']}"
    assert canal.receber(novo) is not None
    assert len(canal.transporte.enviadas) == 2
    assert "R$ 12,50" in ultima(canal).corpo


def test_despacho_nao_renova_a_janela_da_entrada() -> None:
    canal = CanalFicticio(Conversa(None), lambda _: "")
    canal.transporte.programar_falha(RecusadoPeloProvedor("ocupado", definitivo=False))
    with pytest.raises(RecusadoPeloProvedor):
        canal.receber(mensagem(1, "Quanto custa um café?"))
    canal.transporte.relogio = lambda: INSTANTE_PADRAO + timedelta(days=1)
    with pytest.raises(ForaDaJanela):
        canal.despachar_pendente()
    assert canal.despachar_pendente() is None
    assert not canal.transporte.enviadas
    assert canal.receber(mensagem(2, "Quanto custa um café?")) is not None


@pytest.mark.parametrize("no_despacho", [False, True])
@pytest.mark.parametrize("falha", ["definitiva", "desconhecida", "saiu-sem-recibo"])
def test_falha_sem_permissao_para_repetir_nao_volta_a_fila(falha: str, no_despacho: bool) -> None:
    canal = CanalFicticio(Conversa(None), lambda _: "")
    pedido = mensagem(1, "Quero um café.")
    if no_despacho:
        canal.transporte.programar_falha(RecusadoPeloProvedor("ocupado", definitivo=False))
        with pytest.raises(RecusadoPeloProvedor):
            canal.receber(pedido)

    erro = (
        RecusadoPeloProvedor("invalido", definitivo=True)
        if falha == "definitiva"
        else ResultadoDesconhecido()
    )
    saiu = falha == "saiu-sem-recibo"
    canal.transporte.programar_falha(erro, saiu_mesmo_assim=saiu)
    with pytest.raises(type(erro)):
        if no_despacho:
            canal.despachar_pendente()
        else:
            canal.receber(pedido)
    assert canal.receber(pedido) is None
    assert canal.despachar_pendente() is None
    assert len(canal.transporte.enviadas) == int(saiu)
    novo = mensagem(2, "Quero um suco.")
    if falha == "definitiva":
        assert canal.receber(novo) is not None
    else:
        with pytest.raises(ValueError, match="resultado conhecido"):
            canal.receber(novo)
        assert len(canal.transporte.enviadas) == int(saiu)


@pytest.mark.parametrize(
    ("texto", "motivo"),
    [
        ("Quero um café.", "vencimento"),
        ("Quero um café.", "esgotamento"),
        ("Quero um café.", "nova-revisao"),
        ("Quanto custa um café?", "oferta-alterada"),
        ("Quero falar com um atendente.", "handoff"),
    ],
)
def test_despacho_descarta_resposta_sem_vigencia(
    texto: str, motivo: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalogo = CARDAPIO.copy()
    conversa = Conversa(None, abrir_catalogo=lambda: nullcontext(catalogo.copy()))
    canal = CanalFicticio(conversa, lambda _: "")
    canal.transporte.programar_falha(RecusadoPeloProvedor("ocupado", definitivo=False))
    pedido = mensagem(1, texto)
    with pytest.raises(RecusadoPeloProvedor):
        canal.receber(pedido)

    if motivo == "vencimento":
        revisao = conversa.revisao
        assert revisao is not None
        monkeypatch.setattr(atendimento, "monotonic", lambda: revisao.limite)
    elif motivo == "esgotamento":
        catalogo["CF"] = replace(catalogo["CF"], disponivel=False)
    elif motivo == "nova-revisao":
        tocar(conversa, "mais", "SL")
    elif motivo == "oferta-alterada":
        assert conversa.escolha is not None
        catalogo["CF"] = replace(catalogo["CF"], centavos=700)
    else:
        assert conversa.fim == "humano"

    with pytest.raises(ValueError, match="vigente"):
        canal.despachar_pendente()
    assert canal.despachar_pendente() is None
    assert canal.receber(pedido) is None
    assert not canal.transporte.enviadas
