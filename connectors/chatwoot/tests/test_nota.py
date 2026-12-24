"""Nota privada (X1.3): os casos do contrato e as bordas do Chatwoot, sem rede."""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Callable
from typing import Any

import pytest

from connectors.chatwoot import nota as modulo
from connectors.chatwoot.client import ChatwootClient
from connectors.chatwoot.mensagens import MARCADOR
from connectors.chatwoot.nota import NotasDoChatwoot
from connectors.chatwoot.tests.simulado import (
    CAIXA,
    FALHAS,
    INICIO,
    OUTRA_CAIXA,
    ChatwootSimulado,
    Falha,
    Resposta,
    com_status,
    sem_resposta,
)
from connectors.chatwoot.transport import TransporteChatwoot
from contracts.canal import DescricaoDoCanal
from contracts.examples.canal import DESCRICAO
from contracts.examples.nota import PEDIDO
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.nota import casos_de_contrato
from contracts.nota import NotaExposta, NotaPublicada, PedidoDeNota
from contracts.provedor import (
    ChaveDeOperacaoReutilizada,
    ConsultaIndisponivel,
    NaoLocalizado,
    OperacaoDesconhecida,
    OperacaoRecusada,
)

NOTA = PedidoDeNota.model_validate(PEDIDO)
CONVERSA = 42
CHAVE = b"marcador-sintetico-" * 3
Mudar = Callable[[dict[str, Any]], object]


class Ensaio(NotasDoChatwoot):
    """O conector contra o Chatwoot simulado, com os ganchos dos casos de contrato."""

    def __init__(self, **opcoes: Any) -> None:
        self.chatwoot = ChatwootSimulado()
        self.chatwoot.abrir(CONVERSA, hora=INICIO)
        self.chatwoot.do_cliente(CONVERSA, INICIO)
        self.ao_criar: Falha | None = None
        self.fora = False
        cliente = ChatwootClient(
            "https://chatwoot.example.com", "1", "token-ficticio", abrir=self._abrir
        )
        super().__init__(
            cliente,
            NOTA.conversa.canal,
            inbox_id=str(CAIXA),
            chave_marcador=CHAVE,
            **opcoes,
        )

    def _abrir(self, request: urllib.request.Request, timeout: float) -> Resposta:
        if request.get_method() == "POST" and self.ao_criar is not None:
            ao_criar, self.ao_criar = self.ao_criar, None
            return ao_criar(request)
        if self.fora:
            return sem_resposta(request)
        return self.chatwoot(request, timeout)

    def criar(self, request: urllib.request.Request) -> dict[str, Any]:
        """O Chatwoot grava a mensagem; quem chama decide o que responder."""
        self.chatwoot(request, 1.0)
        return self.mensagens()[-1]

    def mensagens(self) -> list[dict[str, Any]]:
        return self.chatwoot.mensagens[CONVERSA]

    def responder(self, mudar: Mudar) -> None:
        """A nota é criada como pedida e só a resposta do POST vem mudada."""

        def ao_criar(request: urllib.request.Request) -> Resposta:
            resposta = json.loads(json.dumps(self.criar(request)))
            mudar(resposta)
            return Resposta(resposta)

        self.ao_criar = ao_criar

    # Ganchos do contrato ----------------------------------------------------------------------

    def recusar(self) -> None:
        # A única recusa com prova é a anterior ao POST: a conversa não existe.
        self.chatwoot.falhas = [com_status(404)]

    def perder_resposta(self) -> None:
        def ao_criar(request: urllib.request.Request) -> Resposta:
            self.criar(request)
            return sem_resposta(request)

        self.ao_criar = ao_criar

    def atrasar(self) -> None:
        def ao_criar(request: urllib.request.Request) -> Resposta:
            self.criar(request)
            self.mensagens().pop()
            return sem_resposta(request)

        self.ao_criar = ao_criar

    def omitir_privacidade(self) -> None:
        self.responder(lambda resposta: resposta.pop("private"))

    def expor(self) -> None:
        def ao_criar(request: urllib.request.Request) -> Resposta:
            criada = self.criar(request)
            criada["private"] = False
            return Resposta(criada)

        self.ao_criar = ao_criar

    def derrubar_leitura(self) -> None:
        self.fora = True

    def criadas(self) -> int:
        return len(self.chatwoot.posts)

    def publicas(self) -> int:
        return sum(m["message_type"] == 1 and not m["private"] for m in self.mensagens())


def consultar(ensaio: Ensaio) -> NotaPublicada | NaoLocalizado:
    return ensaio.consultar_por_chave(NOTA.conversa, NOTA.chave)


@pytest.mark.parametrize("caso", casos_de_contrato(), ids=lambda caso: caso.nome)
def test_contrato(caso: CasoDeContrato) -> None:
    caso.verificar(caso.executar(Ensaio()))


def test_a_nota_sai_privada_e_com_o_texto_protegido() -> None:
    ensaio = Ensaio()
    texto = "1. {{agent.email}} [oi](mention://user/3/Atendente)"
    ensaio.publicar(NOTA.model_copy(update={"texto": texto}))
    [post] = ensaio.chatwoot.posts
    assert post["private"] is True
    assert "source_id" not in post
    assert "{{" not in post["content"]
    assert "mention://" not in post["content"]
    assert post["content"].startswith("1\\. ")
    # Nem a chave nem o texto vão às claras nos atributos.
    assert NOTA.chave not in json.dumps(post["content_attributes"])
    assert "agent" not in json.dumps(post["content_attributes"])


def test_marcador_da_nota_nao_e_o_de_envio_com_a_mesma_chave() -> None:
    ensaio = Ensaio()
    ensaio.publicar(NOTA)
    marcador = ensaio.mensagens()[-1]["content_attributes"]["fizzit_marcador"]
    transporte = TransporteChatwoot(
        ensaio._client,
        DescricaoDoCanal.model_validate(DESCRICAO),
        inbox_id=str(CAIXA),
        chave_marcador=CHAVE,
    )
    assert MARCADOR.fullmatch(marcador)
    assert marcador != transporte._marcador(NOTA.chave)


@pytest.mark.parametrize("status", [302, 401, 403, 404, 422, 429, 500, 503])
def test_status_de_erro_na_criacao_nao_prova_nada(status: int) -> None:
    ensaio = Ensaio()
    ensaio.ao_criar = com_status(status)
    with pytest.raises(OperacaoDesconhecida):
        ensaio.publicar(NOTA)
    assert consultar(ensaio) == NaoLocalizado(conclusiva=False)


@pytest.mark.parametrize(
    "mudar",
    [
        lambda r: r.update(private=None),
        lambda r: r.update(private="true"),
        lambda r: r.update(private=1),
        lambda r: r.pop("id"),
        lambda r: r.update(id=True),
        lambda r: r.update(inbox_id=OUTRA_CAIXA),
        lambda r: r.update(conversation_id=43),
        lambda r: r.update(content_attributes=None),
        lambda r: r["content_attributes"].update(fizzit_marcador="fz-outro"),
        lambda r: r.clear(),
    ],
)
def test_resposta_que_nao_prova_a_nota_e_desconhecida(mudar: Mudar) -> None:
    ensaio = Ensaio()
    ensaio.responder(mudar)
    with pytest.raises(OperacaoDesconhecida):
        ensaio.publicar(NOTA)
    assert isinstance(consultar(ensaio), NotaPublicada)
    assert ensaio.criadas() == 1


def test_resposta_publica_e_exposta_mesmo_incompleta() -> None:
    ensaio = Ensaio()
    ensaio.ao_criar = lambda request: Resposta({"private": False})
    with pytest.raises(NotaExposta):
        ensaio.publicar(NOTA)


@pytest.mark.parametrize("falha", FALHAS.values(), ids=FALHAS.keys())
@pytest.mark.parametrize("antes", [0, 1])
def test_leitura_que_falha_nao_cria_nem_conclui(falha: Falha, antes: int) -> None:
    ensaio = Ensaio()
    ensaio.chatwoot.falhas = [*[None] * antes, falha]
    with pytest.raises(OperacaoRecusada) as recusa:
        ensaio.publicar(NOTA)
    assert not recusa.value.definitiva
    assert recusa.value.__context__ is None
    ensaio.chatwoot.falhas = [*[None] * antes, falha]
    with pytest.raises(ConsultaIndisponivel) as indisponivel:
        consultar(ensaio)
    assert indisponivel.value.__context__ is None
    assert ensaio.criadas() == 0


def test_conversa_inexistente_so_e_definitiva_se_a_caixa_responde() -> None:
    ensaio = Ensaio()
    ensaio.chatwoot.falhas = [com_status(404)]
    with pytest.raises(OperacaoRecusada, match="conversa_inexistente") as recusa:
        ensaio.publicar(NOTA)
    assert recusa.value.definitiva
    ensaio.chatwoot.falhas = [com_status(404), com_status(404)]
    with pytest.raises(OperacaoRecusada, match="http_404") as recusa:
        ensaio.publicar(NOTA)
    assert not recusa.value.definitiva


def test_conversa_de_outra_caixa_e_recusada() -> None:
    ensaio = Ensaio()
    ensaio.chatwoot.conversas[CONVERSA]["inbox_id"] = OUTRA_CAIXA
    with pytest.raises(OperacaoRecusada, match="conversa_de_outra_caixa") as recusa:
        ensaio.publicar(NOTA)
    assert recusa.value.definitiva
    with pytest.raises(ConsultaIndisponivel):
        consultar(ensaio)
    assert ensaio.criadas() == 0


def test_texto_em_branco_e_recusado() -> None:
    ensaio = Ensaio()
    with pytest.raises(OperacaoRecusada, match="texto_em_branco"):
        ensaio.publicar(NOTA.model_copy(update={"texto": " \n"}))
    assert ensaio.chatwoot.pedidos == []


def test_acha_a_nota_em_pagina_antiga() -> None:
    ensaio = Ensaio()
    recibo = ensaio.publicar(NOTA)
    for passo in range(65):
        ensaio.chatwoot.do_cliente(CONVERSA, INICIO + 10 + passo)
    assert consultar(ensaio) == recibo
    assert ensaio.publicar(NOTA) == recibo
    assert ensaio.criadas() == 1


def test_acha_a_nota_com_hora_e_id_em_ordens_trocadas() -> None:
    ensaio = Ensaio()
    recibo = ensaio.publicar(NOTA)
    nota = ensaio.mensagens()[-1]
    for passo in range(20):
        ensaio.chatwoot.do_cliente(CONVERSA, INICIO + 10 + passo)
    # A mais antiga da primeira página tem id menor que o da nota, que ficou na segunda.
    nota["id"], ensaio.mensagens()[-20]["id"] = ensaio.mensagens()[-20]["id"], nota["id"]
    achada = consultar(ensaio)
    assert isinstance(achada, NotaPublicada)
    assert achada.id_externo == str(nota["id"]) != recibo.id_externo


def test_conversa_longa_demais_nao_vira_ausencia(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(modulo, "MAX_PAGINAS", 2)
    ensaio = Ensaio()
    for passo in range(65):
        ensaio.chatwoot.do_cliente(CONVERSA, INICIO + 10 + passo)
    with pytest.raises(ConsultaIndisponivel, match="leitura_incompleta"):
        consultar(ensaio)
    with pytest.raises(OperacaoRecusada, match="leitura_incompleta"):
        ensaio.publicar(NOTA)
    assert ensaio.criadas() == 0


def test_duas_notas_com_a_chave_nao_se_escolhe() -> None:
    ensaio = Ensaio()
    ensaio.publicar(NOTA)
    copia = {k: ensaio.mensagens()[-1][k] for k in ("private", "content_attributes")}
    ensaio.chatwoot.escrever(CONVERSA, INICIO + 50, **copia)
    with pytest.raises(ConsultaIndisponivel, match="nota_duplicada"):
        consultar(ensaio)
    # Com uma pública entre elas, o alerta é o da exposição.
    ensaio.mensagens()[-1]["private"] = False
    with pytest.raises(NotaExposta):
        consultar(ensaio)


def test_leitura_sem_o_campo_de_privacidade_nao_da_recibo() -> None:
    ensaio = Ensaio()
    ensaio.publicar(NOTA)
    del ensaio.mensagens()[-1]["private"]
    with pytest.raises(ConsultaIndisponivel, match="privacidade_ilegivel"):
        consultar(ensaio)


@pytest.mark.parametrize("estrago", ["sem_privacidade", "duplicada"])
def test_publicar_sobre_nota_que_ja_existe_e_desconhecido(estrago: str) -> None:
    ensaio = Ensaio()
    ensaio.publicar(NOTA)
    if estrago == "duplicada":
        copia = {k: ensaio.mensagens()[-1][k] for k in ("private", "content_attributes")}
        ensaio.chatwoot.escrever(CONVERSA, INICIO + 50, **copia)
    else:
        del ensaio.mensagens()[-1]["private"]
    with pytest.raises(OperacaoDesconhecida):
        ensaio.publicar(NOTA)
    assert ensaio.criadas() == 1


def test_nota_apagada_no_painel_nao_vira_prova_de_ausencia() -> None:
    ensaio = Ensaio()
    ensaio.publicar(NOTA)
    ensaio.mensagens()[-1]["content_attributes"] = {"deleted": True}
    assert consultar(ensaio) == NaoLocalizado(conclusiva=False)


def test_mesma_chave_em_curso_e_desconhecida() -> None:
    ensaio = Ensaio()
    vistas: list[type[Exception]] = []

    def ao_criar(request: urllib.request.Request) -> Resposta:
        try:
            ensaio.publicar(NOTA)
        except OperacaoDesconhecida as erro:
            vistas.append(type(erro))
        return Resposta(ensaio.criar(request))

    ensaio.ao_criar = ao_criar
    ensaio.publicar(NOTA)
    assert vistas == [OperacaoDesconhecida]
    assert ensaio.criadas() == 1
    assert ensaio.publicar(NOTA).chave == NOTA.chave


def test_prazo_vencido_na_leitura_nao_cria() -> None:
    agora = [0.0]
    ensaio = Ensaio(tempo_limite=4.0, cronometro=lambda: agora[0])

    def passar() -> None:
        agora[0] += 1.5

    ensaio.chatwoot.ao_pedir = passar
    for passo in range(45):
        ensaio.chatwoot.do_cliente(CONVERSA, INICIO + 10 + passo)
    with pytest.raises(OperacaoRecusada, match="sem_resposta") as recusa:
        ensaio.publicar(NOTA)
    assert not recusa.value.definitiva
    assert ensaio.criadas() == 0


def test_reuso_da_chave_vale_para_nota_de_outro_processo() -> None:
    primeiro, segundo = Ensaio(), Ensaio()
    primeiro.publicar(NOTA)
    segundo.chatwoot = primeiro.chatwoot
    assert isinstance(segundo.publicar(NOTA), NotaPublicada)
    with pytest.raises(ChaveDeOperacaoReutilizada):
        segundo.publicar(NOTA.model_copy(update={"texto": "Outra."}))


@pytest.mark.parametrize("opcoes", [{"tempo_limite": 0}, {"tempo_limite_da_leitura": float("nan")}])
def test_tempo_limite_invalido(opcoes: dict[str, float]) -> None:
    with pytest.raises(ValueError, match="tempo-limite"):
        Ensaio(**opcoes)
