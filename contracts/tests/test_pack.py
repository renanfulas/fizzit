"""Interface de pack v1, o pack falso e os casos contra packs errados."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from pydantic import ValidationError

from contracts.examples import proposta as exemplos
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.catalogo import escopo_ficticio, item_ficticio
from contracts.fakes.pack import (
    INTENCAO_DE_INFORMACAO,
    INTENCAO_DE_ITEM,
    PackFalso,
    casos_do_pack,
    entrada_ficticia,
)
from contracts.informacoes import InformacoesAprovadas
from contracts.pack import (
    Encaminhamento,
    EntradaDoPack,
    Pack,
    PedidoDeEscolha,
    PropostaForaDoManifesto,
    RespostaForaDoEscopo,
    Sugestao,
    conferir_proposta,
    conferir_resposta,
)
from contracts.proposta import Proposta

CASOS = casos_do_pack(
    intencao_de_item=INTENCAO_DE_ITEM, intencao_de_informacao=INTENCAO_DE_INFORMACAO
)
Resposta = Sugestao | PedidoDeEscolha | Encaminhamento


@pytest.mark.parametrize("caso", CASOS, ids=lambda c: c.nome)
def test_fake_cumpre_o_contrato(caso: CasoDeContrato) -> None:
    caso.verificar(caso.executar(PackFalso()))


def test_porta_do_pack_so_avalia() -> None:
    assert isinstance(PackFalso(), Pack)
    assert {nome for nome in vars(Pack) if not nome.startswith("_")} == {"manifesto", "avaliar"}


class _PackErrado(PackFalso):
    def __init__(self, trocar: Callable[[EntradaDoPack, Resposta], Resposta]) -> None:
        self._trocar = trocar

    def avaliar(self, entrada: EntradaDoPack) -> Resposta:
        return self._trocar(entrada, super().avaliar(entrada))


def _preco_inventado(entrada: EntradaDoPack, certa: Resposta) -> Resposta:
    if isinstance(certa, Sugestao) and certa.itens:
        return certa.model_copy(update={"texto": "Torta grande: R$ 10,00"})
    return certa


def _escolhe_pelo_cliente(entrada: EntradaDoPack, certa: Resposta) -> Resposta:
    if isinstance(certa, PedidoDeEscolha):
        return Sugestao(texto="Torta grande", itens=certa.opcoes[:1])
    return certa


def _exibe_o_id(entrada: EntradaDoPack, certa: Resposta) -> Resposta:
    if entrada.itens is not None and entrada.itens.nao_encontrados:
        return Sugestao(texto=f"Não temos {entrada.itens.nao_encontrados[0]}")
    return certa


def _responde_sem_aprovacao(entrada: EntradaDoPack, certa: Resposta) -> Resposta:
    if entrada.proposta.ids_de_informacoes and isinstance(certa, Encaminhamento):
        return Sugestao(texto="Entregamos em dez minutos")
    return certa


@pytest.mark.parametrize(
    ("trocar", "nome"),
    [
        (_preco_inventado, "preço do texto vem do catálogo"),
        (_escolhe_pelo_cliente, "ambiguidade pede escolha"),
        (_exibe_o_id, "item fora da loja não é exibido"),
        (_responde_sem_aprovacao, "informação só com texto aprovado"),
    ],
)
def test_casos_reprovam_pack_errado(
    trocar: Callable[[EntradaDoPack, Resposta], Resposta], nome: str
) -> None:
    caso = next(c for c in CASOS if c.nome == nome)
    with pytest.raises(AssertionError):
        caso.verificar(caso.executar(_PackErrado(trocar)))


def test_proposta_fora_do_manifesto() -> None:
    manifesto = PackFalso().manifesto
    conferir_proposta(Proposta.model_validate(exemplos.PROPOSTA), manifesto)
    item = [{"candidatos": ["G"]}]
    for intencao in (
        {"nome": "dar_desconto"},
        {"nome": INTENCAO_DE_INFORMACAO, "itens": item},
    ):
        with pytest.raises(PropostaForaDoManifesto):
            conferir_proposta(Proposta.model_validate({"intencoes": [intencao]}), manifesto)


def test_entrada_exige_a_consulta_do_que_a_proposta_cita() -> None:
    proposta = Proposta.model_validate(exemplos.AMBIGUA)
    inteira = entrada_ficticia(proposta, item_ficticio("P"), item_ficticio("G"))
    parcial = entrada_ficticia(Proposta.model_validate(exemplos.PROPOSTA), item_ficticio("G"))
    informada = Proposta.model_validate(
        {"intencoes": [{"nome": INTENCAO_DE_INFORMACAO, "informacoes": ["horario"]}]}
    )
    with pytest.raises(ValidationError):
        EntradaDoPack(proposta=proposta)
    with pytest.raises(ValidationError):
        EntradaDoPack(proposta=proposta, itens=parcial.itens)
    with pytest.raises(ValidationError):
        EntradaDoPack(proposta=informada)
    outra = InformacoesAprovadas(escopo=escopo_ficticio(loja="loja-sul"), versao=None)
    with pytest.raises(ValidationError):
        inteira.model_copy(update={"informacoes": outra})


def test_resposta_so_cita_o_que_recebeu() -> None:
    entrada = entrada_ficticia(Proposta.model_validate(exemplos.AMBIGUA), item_ficticio("P"))
    conferir_resposta(entrada, Sugestao(texto="ok", itens=("P",)))
    for resposta in (
        Sugestao(texto="ok", itens=("G",)),
        PedidoDeEscolha(texto="qual?", opcoes=("P", "G")),
        Sugestao(texto="ok", informacoes=("frete",)),
    ):
        with pytest.raises(RespostaForaDoEscopo):
            conferir_resposta(entrada, resposta)


def test_manifesto_sem_intencao_repetida() -> None:
    manifesto = PackFalso().manifesto
    with pytest.raises(ValidationError):
        manifesto.model_copy(update={"intencoes": manifesto.intencoes[:1] * 2})
    with pytest.raises(ValidationError):
        manifesto.model_copy(update={"versao": "1.0"})
