"""Fake do provedor de modelo e casos de contrato. Contrato: provedor de modelo v1.

``ProvedorFalso`` responde um roteiro, na ordem, sem rede e sem acaso. ``casos_do_provedor`` são as
verificações para o adaptador real, com respostas sintéticas do provedor (ADR-112).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from contracts.examples.proposta import ARGUMENTOS, PROPOSTA
from contracts.fakes.canal import CasoDeContrato
from contracts.ferramentas import FERRAMENTAS, ChamadaDeFerramenta, NomeDaFerramenta
from contracts.proposta import Proposta, esquema_da_proposta
from contracts.provedor_de_modelo import (
    CodigoDaFalhaDoModelo,
    FalaDoCliente,
    FalhaDoModelo,
    PedidoAoModelo,
    ProvedorDeModelo,
    RespostaDoModelo,
    UsoDeTokens,
)

MODELO_FICTICIO = "modelo-ficticio-2026-01-01"
USO_FICTICIO = UsoDeTokens(entrada=100, saida=20)
PROPOSTA_FICTICIA = Proposta.model_validate(PROPOSTA)
CHAMADA_FICTICIA = ChamadaDeFerramenta(
    id="chamada-0001", nome=NomeDaFerramenta.BUSCAR_ITENS.value, argumentos=ARGUMENTOS
)


def pedido_ficticio(texto: str = "Quanto custa a torta grande?") -> PedidoAoModelo:
    """Pedido fictício com uma fala do cliente e todas as tools."""
    return PedidoAoModelo(
        modelo=MODELO_FICTICIO,
        instrucoes="Interprete a fala e proponha ids e intenções.",
        mensagens=(FalaDoCliente(texto=texto),),
        ferramentas=FERRAMENTAS,
        esquema_da_proposta=esquema_da_proposta(["consultar_item", "consultar_informacao"]),
        maximo_de_tokens=500,
        prazo_em_segundos=5,
    )


class RoteiroEsgotado(AssertionError):
    """O teste chamou o modelo mais vezes do que o roteiro prevê."""


class ProvedorFalso:
    """``ProvedorDeModelo`` com roteiro. Contrato: provedor de modelo v1.

    Cada passo é uma ``Proposta``, uma ou mais chamadas (tupla) ou um ``CodigoDaFalhaDoModelo``,
    levantado como ``FalhaDoModelo``. ``pedidos`` guarda o que foi recebido.
    """

    def __init__(
        self,
        *roteiro: Proposta | tuple[ChamadaDeFerramenta, ...] | CodigoDaFalhaDoModelo,
        uso: UsoDeTokens = USO_FICTICIO,
    ) -> None:
        self._roteiro = list(roteiro)
        self._uso = uso
        self.pedidos: list[PedidoAoModelo] = []

    def completar(self, pedido: PedidoAoModelo) -> RespostaDoModelo:
        self.pedidos.append(pedido)
        if not self._roteiro:
            raise RoteiroEsgotado("chamada ao modelo além do roteiro")
        passo = self._roteiro.pop(0)
        if isinstance(passo, CodigoDaFalhaDoModelo):
            raise FalhaDoModelo(passo)
        if isinstance(passo, Proposta):
            return RespostaDoModelo(modelo=pedido.modelo, uso=self._uso, proposta=passo)
        return RespostaDoModelo(modelo=pedido.modelo, uso=self._uso, chamadas=passo)


@dataclass(frozen=True, slots=True)
class CenarioDoProvedor:
    """Adaptadores preparados com resposta sintética, um por situação.

    - ``com_proposta`` responde ``PROPOSTA_FICTICIA``; ``com_chamada``, ``CHAMADA_FICTICIA``.
    - ``falhas`` tem um adaptador para cada ``CodigoDaFalhaDoModelo``.
    """

    com_proposta: ProvedorDeModelo
    com_chamada: ProvedorDeModelo
    falhas: Mapping[CodigoDaFalhaDoModelo, ProvedorDeModelo]


def cenario_do_provedor_falso() -> CenarioDoProvedor:
    """Cenário montado com ``ProvedorFalso``; modelo para o adaptador real."""
    return CenarioDoProvedor(
        com_proposta=ProvedorFalso(PROPOSTA_FICTICIA),
        com_chamada=ProvedorFalso((CHAMADA_FICTICIA,)),
        falhas={codigo: ProvedorFalso(codigo) for codigo in CodigoDaFalhaDoModelo},
    )


def casos_do_provedor() -> list[CasoDeContrato]:
    """Verificações de ``ProvedorDeModelo`` v1. Cada caso recebe um ``CenarioDoProvedor`` novo."""

    def exigir(condicao: bool, mensagem: str) -> None:
        if not condicao:
            raise AssertionError(mensagem)

    def verificar_proposta(resposta: Any) -> None:
        exigir(resposta.proposta == PROPOSTA_FICTICIA, "proposta diferente da resposta")
        exigir(resposta.chamadas == (), "chamada que não existiu")

    def verificar_chamada(resposta: Any) -> None:
        exigir(resposta.proposta is None, "proposta que não existiu")
        exigir(resposta.chamadas == (CHAMADA_FICTICIA,), "chamada diferente da resposta")

    def falhar(codigo: CodigoDaFalhaDoModelo) -> Callable[[CenarioDoProvedor], Any]:
        def executar(cenario: CenarioDoProvedor) -> Any:
            exigir(codigo in cenario.falhas, f"cenário sem a falha {codigo}")
            try:
                return cenario.falhas[codigo].completar(pedido_ficticio())
            except FalhaDoModelo as erro:
                return erro

        return executar

    def verificar_falha(codigo: CodigoDaFalhaDoModelo) -> Callable[[Any], None]:
        def verificar(saida: Any) -> None:
            exigir(isinstance(saida, FalhaDoModelo), f"falha virou resposta: {saida!r}")
            exigir(saida.codigo is codigo, f"código errado: {saida.codigo}")
            exigir(
                saida.__cause__ is None and saida.__context__ is None, "erro com a cadeia original"
            )

        return verificar

    return [
        CasoDeContrato(
            "devolve a proposta",
            lambda c: c.com_proposta.completar(pedido_ficticio()),
            verificar_proposta,
        ),
        CasoDeContrato(
            "devolve a chamada de tool sem executar",
            lambda c: c.com_chamada.completar(pedido_ficticio()),
            verificar_chamada,
        ),
        *(
            CasoDeContrato(f"falha tipada: {codigo}", falhar(codigo), verificar_falha(codigo))
            for codigo in CodigoDaFalhaDoModelo
        ),
    ]
