"""Fake das informações aprovadas. Contrato: informações v1."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from contracts.catalogo import EscopoDoCatalogo
from contracts.informacoes import InformacaoAprovada, InformacoesAprovadas

HORARIO_FICTICIO = InformacaoAprovada(
    id="horario", titulo="Horário de funcionamento", texto="Abrimos de terça a domingo, às 11h."
)


class InformacoesFalsas:
    """``ConsultaDeInformacoes`` em memória, com o que está publicado em cada escopo."""

    def __init__(
        self,
        publicadas: Mapping[EscopoDoCatalogo, Sequence[InformacaoAprovada]],
        *,
        versao: str = "config-0001",
    ) -> None:
        self._publicadas = {
            escopo: InformacoesAprovadas(escopo=escopo, versao=versao, itens=tuple(itens))
            for escopo, itens in publicadas.items()
        }

    def listar(self, escopo: EscopoDoCatalogo) -> InformacoesAprovadas:
        vazia = InformacoesAprovadas(escopo=escopo, versao=None)
        return self._publicadas.get(escopo, vazia)
