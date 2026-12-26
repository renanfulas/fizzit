"""Informações aprovadas pela loja: horário, política e outros textos fixos. Versão: v1.

Decisões: ADR-24 (compromisso só de dado estruturado ou texto aprovado), ADR-88 (consulta separada
de comando) e ADR-121 (o modelo escolhe o id do assunto, nunca escreve nem lê o texto).

A publicação é da configuração versionada (ADR-22), fora deste contrato. Assunto sem texto
aprovado não tem resposta automática: vai a uma pessoa.
"""

from __future__ import annotations

from typing import Annotated, Protocol, Self, runtime_checkable

from pydantic import ConfigDict, Field, model_validator

from contracts.catalogo import EscopoDoCatalogo, NomeDeCatalogo
from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import IdOpaco
from contracts.modelo import ModeloImutavel

LIMITE_DE_INFORMACOES = 50
"""Informações publicadas num escopo. Versão: v1."""

_SEM_ENTRADA_NO_ERRO = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class InformacaoAprovada(ModeloImutavel):
    """Um texto que a loja aprovou para ser repetido como está. Versão: v1.

    ``titulo`` diz o assunto e é o que o modelo vê ("Horário de funcionamento"); não carrega o
    dado. ``texto`` é copiado sem mudança por quem monta a resposta.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    id: Annotated[IdOpaco, classe(ClasseDeDado.PUBLICA)]
    titulo: Annotated[NomeDeCatalogo, classe(ClasseDeDado.PUBLICA)]
    texto: Annotated[str, Field(min_length=1, max_length=1000), classe(ClasseDeDado.PUBLICA)]


class InformacoesAprovadas(ModeloImutavel):
    """Tudo o que está aprovado num escopo, de uma só versão da configuração. Versão: v1.

    ``versao`` é ``None`` se e só se nada foi publicado, e então ``itens`` é vazio.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    escopo: Annotated[EscopoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    versao: Annotated[IdOpaco | None, classe(ClasseDeDado.INTERNA)]
    itens: Annotated[
        tuple[InformacaoAprovada, ...],
        Field(max_length=LIMITE_DE_INFORMACOES),
        classe(ClasseDeDado.PUBLICA),
    ] = ()

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        if self.versao is None and self.itens:
            raise ValueError("informação sem versão publicada")
        if len({item.id for item in self.itens}) != len(self.itens):
            raise ValueError("informação repetida")
        return self


@runtime_checkable
class ConsultaDeInformacoes(Protocol):
    """Leitura das informações aprovadas. Só leitura, sem efeito (ADR-88). Versão: v1."""

    def listar(self, escopo: EscopoDoCatalogo) -> InformacoesAprovadas:
        """Informações vigentes do escopo, dado pelo servidor.

        Escopo sem publicação ou desconhecido devolve ``versao`` ``None``. Nunca traz texto de
        outra loja nem de outra conta.
        """
        ...
