"""Respostas gravadas do modelo, para os testes da candidata e do comando de publicação."""

from __future__ import annotations

import json
from collections.abc import Sequence

from pydantic import ValidationError

from bootstrap.atendimento.avaliacao import Passo
from contracts.fakes.provedor_de_modelo import USO_FICTICIO
from contracts.ferramentas import ChamadaDeFerramenta
from contracts.proposta import Proposta
from contracts.provedor_de_modelo import (
    CodigoDaFalhaDoModelo,
    FalhaDoModelo,
    PedidoAoModelo,
    RespostaDoModelo,
)


class Gravacao:
    """`ProvedorDeModelo` que repete respostas gravadas e as valida como o adaptador real."""

    def __init__(self, passos: Sequence[Passo]) -> None:
        self._passos = list(passos)
        self._chamadas = 0

    def completar(self, pedido: PedidoAoModelo) -> RespostaDoModelo:
        passo = self._passos.pop(0)
        if passo.proposta is not None:
            try:
                proposta = Proposta.model_validate_json(json.dumps(passo.proposta))
            except ValidationError:
                proposta = None
            if proposta is None:
                raise FalhaDoModelo(CodigoDaFalhaDoModelo.SAIDA_INVALIDA, uso=USO_FICTICIO)
            return RespostaDoModelo(modelo=pedido.modelo, uso=USO_FICTICIO, proposta=proposta)
        chamadas = []
        for chamada in passo.chamadas:
            self._chamadas += 1
            chamadas.append(
                ChamadaDeFerramenta(
                    id=f"chamada-{self._chamadas:04d}",
                    nome=chamada.nome,
                    argumentos=json.dumps(chamada.argumentos),
                )
            )
        return RespostaDoModelo(modelo=pedido.modelo, uso=USO_FICTICIO, chamadas=tuple(chamadas))
