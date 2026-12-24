"""Nota privada v1: modelos, exemplos, fake e os casos contra implementações erradas."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from contracts.canal import ChannelTransport, ConversaNoCanal
from contracts.examples import nota as exemplos
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.nota import NotasFalsas, casos_de_contrato
from contracts.nota import (
    ConsultaDeNota,
    NotaExposta,
    NotaPublicada,
    PedidoDeNota,
    PublicadorDeNota,
)
from contracts.provedor import NaoLocalizado, OperacaoDesconhecida

CASOS = casos_de_contrato()


def test_exemplos_validos() -> None:
    pedido = PedidoDeNota.model_validate(exemplos.PEDIDO)
    assert pedido.texto not in repr(pedido)
    NotaPublicada.model_validate(exemplos.PUBLICADA)


@pytest.mark.parametrize("nome", exemplos.PEDIDOS_INVALIDOS)
def test_exemplos_invalidos(nome: str) -> None:
    with pytest.raises(ValidationError) as erro:
        PedidoDeNota.model_validate(exemplos.PEDIDOS_INVALIDOS[nome])
    assert "5511999990000" not in str(erro.value)


def test_porta_separada_do_envio_ao_cliente() -> None:
    impl = NotasFalsas()
    assert isinstance(impl, PublicadorDeNota) and isinstance(impl, ConsultaDeNota)
    assert not isinstance(impl, ChannelTransport)


@pytest.mark.parametrize("prova", [True, False])
@pytest.mark.parametrize("caso", CASOS, ids=lambda caso: caso.nome)
def test_fake_cumpre_o_contrato(caso: CasoDeContrato, prova: bool) -> None:
    caso.verificar(caso.executar(NotasFalsas(prova_ausencia=prova)))


class _RepeteSozinha(NotasFalsas):
    """Errada: depois de resultado desconhecido, cria de novo."""

    def publicar(self, pedido: PedidoDeNota) -> NotaPublicada:
        try:
            return super().publicar(pedido)
        except OperacaoDesconhecida:
            self._mensagens[-1].visivel = False
            return super().publicar(pedido)


class _CaiNoPublico(NotasFalsas):
    """Errada: se a nota é recusada, manda como mensagem comum."""

    def recusar(self) -> None:
        self.expor()


class _ConfiaNoPedido(NotasFalsas):
    """Errada: dá recibo pelo que pediu, sem olhar a resposta."""

    def publicar(self, pedido: PedidoDeNota) -> NotaPublicada:
        try:
            return super().publicar(pedido)
        except NotaExposta:
            return NotaPublicada(chave=pedido.chave, conversa=pedido.conversa, id_externo="1")


class _AusenciaEProva(NotasFalsas):
    """Errada: não achou, então não saiu."""

    def consultar_por_chave(
        self, conversa: ConversaNoCanal, chave: str
    ) -> NotaPublicada | NaoLocalizado:
        achada = super().consultar_por_chave(conversa, chave)
        return achada if isinstance(achada, NotaPublicada) else NaoLocalizado(conclusiva=True)


@pytest.mark.parametrize(
    ("nome", "errada"),
    [
        ("tempo esgotado é desconhecido e se consulta", _RepeteSozinha),
        ("recusa não cria mensagem", _CaiNoPublico),
        ("nota exposta é erro próprio e não se repete", _ConfiaNoPedido),
        ("nota que ainda não aparece não é ausência", _AusenciaEProva),
    ],
)
def test_casos_reprovam_implementacao_errada(nome: str, errada: Any) -> None:
    caso = next(caso for caso in CASOS if caso.nome == nome)
    with pytest.raises(AssertionError):
        caso.verificar(caso.executar(errada()))
