"""Proposta do modelo: ids e intenções, nada mais. Versão: v1.

Decisões: ADR-24 e ADR-86 (o modelo só propõe), ADR-121 (intenções fechadas pelo pack).

É a única saída do modelo com consequência, e não autoriza nada: o servidor confere cada id contra
o escopo do turno, o pack monta o texto e uma pessoa ou o kernel decide.

- **Sem texto livre, valor, prazo nem política.** Não há campo para isso, e campo extra é recusado.
- **Id não conferido não se exibe.** Um id aceita qualquer texto do formato ``IdOpaco``; só depois
  de ``ConsultaDeCatalogo.obter`` ele quer dizer alguma coisa.
- **Ambiguidade é dado.** Mais de um candidato num item quer dizer "o cliente precisa escolher".
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from contracts.catalogo import LIMITE_DE_IDS
from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import IdOpaco
from contracts.esquema_json import em_texto, esquema_do_modelo
from contracts.modelo import ModeloImutavel

LIMITE_DE_CANDIDATOS = 10
"""Candidatos de um item proposto. Versão: v1."""

_SEM_ENTRADA_NO_ERRO = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

NomeDeIntencao = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
"""Nome de intenção declarado pelo pack: minúsculas, dígitos e ``_``, até 40. Versão: v1."""


class MotivoDePessoa(StrEnum):
    """Por que a conversa precisa de uma pessoa. Versão: v1.

    - ``pediu_pessoa``: o cliente pediu.
    - ``sem_informacao``: a resposta não está no catálogo nem nas informações aprovadas.
    - ``seguranca``: saúde, alergia ou risco; nunca se responde por dedução.
    - ``reclamacao``: o cliente reclama de algo que já aconteceu.
    - ``fora_do_alcance``: não foi entendido ou não é assunto deste atendimento.
    """

    PEDIU_PESSOA = "pediu_pessoa"
    SEM_INFORMACAO = "sem_informacao"
    SEGURANCA = "seguranca"
    RECLAMACAO = "reclamacao"
    FORA_DO_ALCANCE = "fora_do_alcance"


class ItemProposto(ModeloImutavel):
    """Um item de que o cliente falou. Versão: v1.

    ``quantidade`` só quando o cliente disse o número; não é reserva nem pedido.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    candidatos: Annotated[
        tuple[IdOpaco, ...],
        Field(
            min_length=1,
            max_length=LIMITE_DE_CANDIDATOS,
            # Id não conferido pode ser um telefone ou outro número: fora do repr e do log.
            repr=False,
            description="Ids do catálogo. Mais de um só se não dá para saber qual o cliente quer.",
        ),
        classe(ClasseDeDado.INTERNA),
    ]
    quantidade: Annotated[
        int | None,
        Field(strict=True, ge=1, le=999, description="Só se o cliente disse quantos."),
        classe(ClasseDeDado.INTERNA),
    ] = None

    @model_validator(mode="after")
    def _candidatos_distintos(self) -> Self:
        if len(set(self.candidatos)) != len(self.candidatos):
            raise ValueError("candidato repetido")
        return self


class IntencaoProposta(ModeloImutavel):
    """O que o cliente quer, entre as intenções declaradas pelo pack. Versão: v1.

    Intenção de item com ``itens`` vazio quer dizer que o modelo não localizou o que o cliente
    pediu: o pack responde que não localizou, nunca inventa.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    nome: Annotated[NomeDeIntencao, classe(ClasseDeDado.INTERNA)]
    itens: Annotated[
        tuple[ItemProposto, ...],
        Field(max_length=10, description="Vazio se o item não foi localizado."),
        classe(ClasseDeDado.INTERNA),
    ] = ()
    informacoes: Annotated[
        tuple[IdOpaco, ...],
        Field(
            max_length=5,
            description="Ids de informações aprovadas que respondem ao cliente.",
            repr=False,
        ),
        classe(ClasseDeDado.INTERNA),
    ] = ()


class Proposta(ModeloImutavel):
    """Saída tipada do modelo num turno. Versão: v1.

    Tem ao menos uma intenção ou um motivo de pessoa; com motivo de pessoa, ele prevalece. Cita no
    máximo ``LIMITE_DE_IDS`` itens distintos, o que cabe numa chamada a ``obter``.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    esquema: Annotated[Literal[1], classe(ClasseDeDado.INTERNA)] = 1
    intencoes: Annotated[
        tuple[IntencaoProposta, ...], Field(max_length=5), classe(ClasseDeDado.INTERNA)
    ] = ()
    pessoa: Annotated[
        MotivoDePessoa | None,
        Field(description="Preencha se uma pessoa da loja precisa responder."),
        classe(ClasseDeDado.INTERNA),
    ] = None

    @model_validator(mode="after")
    def _propoe_algo(self) -> Self:
        if not self.intencoes and self.pessoa is None:
            raise ValueError("proposta vazia")
        if len(self.ids_de_itens) > LIMITE_DE_IDS:
            raise ValueError("itens demais na proposta")
        return self

    @property
    def ids_de_itens(self) -> tuple[str, ...]:
        """Ids de item citados, sem repetição: o que o servidor confere com ``obter``."""
        ids = (c for i in self.intencoes for item in i.itens for c in item.candidatos)
        return tuple(dict.fromkeys(ids))

    @property
    def ids_de_informacoes(self) -> tuple[str, ...]:
        """Ids de informação citados, sem repetição."""
        return tuple(dict.fromkeys(i for p in self.intencoes for i in p.informacoes))


def esquema_da_proposta(intencoes: Iterable[str]) -> str:
    """JSON Schema da proposta com ``nome`` restrito às intenções dadas, em texto estável.

    Levanta ``ValueError`` sem nenhuma intenção. O schema orienta o modelo; a conferência é
    ``contracts.pack.conferir_proposta``.
    """
    nomes = sorted(set(intencoes))
    if not nomes:
        raise ValueError("nenhuma intenção declarada")
    esquema = esquema_do_modelo(Proposta)
    esquema["$defs"]["IntencaoProposta"]["properties"]["nome"] = {"enum": nomes, "type": "string"}
    return em_texto(esquema)
