"""Os casos da nota privada v1 passam no fake e reprovam implementações quebradas (X1.5)."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from connectors._testing import verificar_contrato
from contracts.canal import ConversaNoCanal
from contracts.fakes.nota import NotasFalsas, casos_de_contrato
from contracts.nota import NotaExposta, NotaPublicada, PedidoDeNota
from contracts.provedor import (
    ChaveDeOperacaoReutilizada,
    NaoLocalizado,
    OperacaoDesconhecida,
    OperacaoRecusada,
)


class _RepeteSemProva(NotasFalsas):
    """Tempo esgotado vira nova tentativa."""

    def publicar(self, pedido: PedidoDeNota) -> NotaPublicada:
        try:
            return super().publicar(pedido)
        except OperacaoDesconhecida:
            pass
        return super().publicar(pedido)


class _AusenciaComoProva(NotasFalsas):
    """Leitura que não achou vira prova de que a nota não saiu."""

    def consultar_por_chave(
        self, conversa: ConversaNoCanal, chave: str
    ) -> NotaPublicada | NaoLocalizado:
        resposta = super().consultar_por_chave(conversa, chave)
        if isinstance(resposta, NaoLocalizado):
            return NaoLocalizado(conclusiva=True)
        return resposta


class _IgnoraConta(NotasFalsas):
    """Publica no próprio canal a conversa pedida para outro canal ou conta."""

    def publicar(self, pedido: PedidoDeNota) -> NotaPublicada:
        canal = self._canal
        conversa = pedido.conversa.model_copy(update={"canal": canal})
        return super().publicar(pedido.model_copy(update={"conversa": conversa}))


class _NaoConfereVisibilidade(NotasFalsas):
    """Dá recibo mesmo quando a mensagem não saiu privada."""

    def publicar(self, pedido: PedidoDeNota) -> NotaPublicada:
        try:
            return super().publicar(pedido)
        except NotaExposta:
            return NotaPublicada(chave=pedido.chave, conversa=pedido.conversa, id_externo="1001")


class _CaiParaPublico(NotasFalsas):
    """Recusada a nota, manda a mensagem pelo caminho público."""

    def publicar(self, pedido: PedidoDeNota) -> NotaPublicada:
        try:
            return super().publicar(pedido)
        except OperacaoRecusada:
            self.expor()
        return super().publicar(pedido)


class _IgnoraTextoNovo(NotasFalsas):
    """Devolve o recibo antigo para a chave usada com outro texto."""

    def publicar(self, pedido: PedidoDeNota) -> NotaPublicada:
        try:
            return super().publicar(pedido)
        except ChaveDeOperacaoReutilizada:
            pass
        recibo = super().consultar_por_chave(pedido.conversa, pedido.chave)
        assert isinstance(recibo, NotaPublicada)
        return recibo


class _ErroComACadeia(NotasFalsas):
    """O erro carrega a exceção original, que pode ter o corpo da resposta."""

    def publicar(self, pedido: PedidoDeNota) -> NotaPublicada:
        try:
            return super().publicar(pedido)
        except OperacaoRecusada as erro:
            raise OperacaoRecusada(erro.codigo, definitiva=erro.definitiva) from erro


@pytest.mark.parametrize("prova_ausencia", [True, False], ids=["com-prova", "sem-prova"])
def test_casos_da_nota_passam_no_fake(prova_ausencia: bool) -> None:
    verificar_contrato(lambda: NotasFalsas(prova_ausencia=prova_ausencia), casos_de_contrato())


@pytest.mark.parametrize(
    ("quebrada", "caso"),
    [
        (_RepeteSemProva, "nota que ainda não aparece não é ausência"),
        (_AusenciaComoProva, "nota que ainda não aparece não é ausência"),
        (_IgnoraConta, "outro canal ou conta é recusado"),
        (_NaoConfereVisibilidade, "nota exposta é erro próprio e não se repete"),
        (_CaiParaPublico, "recusa não cria mensagem"),
        (_IgnoraTextoNovo, "chave com outro texto é recusada"),
        (_ErroComACadeia, "recusa não cria mensagem"),
    ],
)
def test_casos_da_nota_reprovam_implementacao_quebrada(
    quebrada: Callable[[], NotasFalsas], caso: str
) -> None:
    casos = [c for c in casos_de_contrato() if c.nome == caso]
    assert len(casos) == 1
    with pytest.raises(AssertionError, match=f"contrato falhou em {caso}"):
        verificar_contrato(quebrada, casos)
