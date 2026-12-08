"""Dinheiro em centavos inteiros com moeda (ADR-09, ADR-37). Versão: v1.

``Money`` é o único formato de valor monetário entre o core e o que se pluga nele. Não existe
``float`` em lugar nenhum: o valor é ``int`` em centavos (a menor unidade da moeda) e sempre vem com
a moeda. O contrato descreve o valor; promoção, arredondamento de taxa e regra de preço ficam com
quem consome.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Self

from pydantic import Field

from contracts.classificacao import ClasseDeDado, classe
from contracts.modelo import ModeloImutavel

# Faixa de um bigint do Postgres: todo Money publicado cabe numa coluna bigint.
CENTAVOS_MINIMO = -(2**63)
CENTAVOS_MAXIMO = 2**63 - 1


class Moeda(StrEnum):
    """Moedas aceitas, em código ISO 4217. Versão: v1.

    Só o real no piloto. Moeda nova entra como valor novo do enum, com nota no changelog.
    """

    BRL = "BRL"


class MoedasDiferentes(ValueError):
    """Operação entre valores de moedas diferentes. Não há conversão implícita."""

    def __init__(self, esquerda: Moeda, direita: Moeda) -> None:
        super().__init__(f"moedas diferentes: {esquerda} e {direita}")
        self.esquerda = esquerda
        self.direita = direita


class Money(ModeloImutavel):
    """Valor monetário imutável: centavos inteiros e moeda. Versão: v1.

    Garantias:
    - ``centavos`` é ``int`` estrito: ``float``, ``bool``, ``Decimal`` e texto são rejeitados com
      ``ValidationError``, inclusive ``10.0``.
    - Valor negativo é permitido (desconto, ajuste, estorno); o sinal é de quem monta o valor.
    - O valor cabe num bigint do Postgres; fora da faixa levanta ``ValidationError``.
    - Campos extras são rejeitados. Igualdade compara centavos e moeda.
    - ``model_copy(update=...)`` e ``model_construct`` revalidam (``ModeloImutavel``): não há
      caminho público para um ``Money`` com ``float``.
    """

    centavos: Annotated[
        int,
        Field(strict=True, ge=CENTAVOS_MINIMO, le=CENTAVOS_MAXIMO),
        classe(ClasseDeDado.FINANCEIRA_FISCAL),
    ]
    moeda: Annotated[Moeda, classe(ClasseDeDado.PUBLICA)]

    @classmethod
    def zero(cls, moeda: Moeda) -> Self:
        """Valor zero na moeda dada."""
        return cls(centavos=0, moeda=moeda)

    def somar(self, outro: Money) -> Money:
        """Soma exata em centavos.

        Levanta ``MoedasDiferentes`` se as moedas divergem e ``ValidationError`` se o resultado sai
        da faixa do bigint.
        """
        self._exigir_mesma_moeda(outro)
        return Money(centavos=self.centavos + outro.centavos, moeda=self.moeda)

    def subtrair(self, outro: Money) -> Money:
        """Diferença exata em centavos; pode ser negativa. Mesmos erros de ``somar``."""
        self._exigir_mesma_moeda(outro)
        return Money(centavos=self.centavos - outro.centavos, moeda=self.moeda)

    def _exigir_mesma_moeda(self, outro: Money) -> None:
        if outro.moeda != self.moeda:
            raise MoedasDiferentes(self.moeda, outro.moeda)
