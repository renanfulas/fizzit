"""Fatos de medição do copiloto: o que aconteceu, sem dizer quem nem o quê. Versão: v1.

Decisões: ADR-76 (comparação com conversas sem sugestão, sorteadas por conversa), ADR-15 (uso
cobrável é outro registro: aqui não há token, custo nem valor vendido) e ADR-37 (classe por campo).

O core produz os fatos; quem mede (``learning/``) os grava por ``RegistroDeFatos``, ligado pelo
``bootstrap/``. Este contrato não calcula métrica, não sorteia o grupo e não fixa amostra, janela
nem meta.

- **Sem dado pessoal.** Todo campo é id nosso, versão, enum, número ou instante. Id é UUID gerado
  pelo core: telefone, WAMID e id de conversa do provedor não cabem no formato. Nenhum campo leva
  texto da conversa, motivo escrito nem resumo (hash) de conteúdo.
- **Origem deduplicável.** ``(tenant_id, tipo, origem)`` identifica o fato. Repetir por falha ou
  recuperação usa a mesma ``origem`` e o mesmo ``ocorrido_em``, e não conta de novo.
- **Versão em todo fato.** ``versoes`` é a configuração publicada que valia quando ele ocorreu.
- **O grupo é da conversa** e não muda, nem quando a configuração muda.
- Os fatos podem chegar fora de ordem: o registro não exige o anterior. Fato que falta é "não
  medido", nunca zero.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Annotated, Literal, Protocol, Self, runtime_checkable

from pydantic import AfterValidator, AwareDatetime, ConfigDict, Field, model_validator

from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import TenantContext, TenantId
from contracts.modelo import ModeloImutavel
from contracts.proposta import NomeDeIntencao

_SEM_ENTRADA_NO_ERRO = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

IdDoFato = Annotated[
    str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
]
"""UUID do core, em minúsculas e com hífen. Nunca um id do provedor. Versão: v1."""

_DEZ_DIGITOS = re.compile(r"[0-9]{10}")


def _sem_forma_de_contato(valor: str) -> str:
    if _DEZ_DIGITOS.search(valor) or valor.casefold().startswith("wamid"):
        raise ValueError("versão com forma de telefone ou de id de mensagem")
    return valor


VersaoPublicada = Annotated[
    str,
    Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$"),
    AfterValidator(_sem_forma_de_contato),
]
"""Identificador de versão. Recusa ``@``, ``+``, espaço, ``wamid`` no início e 10 dígitos seguidos.

A data de um modelo datado (8 dígitos) passa. Telefone com separador também passaria: a garantia é
de quem monta, que só usa versão publicada. Versão: v1.
"""


# ---------------------------------------------------------------------------------------------
# Erros
# ---------------------------------------------------------------------------------------------


class ErroDeMedicao(Exception):
    """Base dos erros de medição v1. Nada foi gravado; a mensagem não repete valores."""


class OrigemReutilizada(ErroDeMedicao):
    """A mesma origem já registrou um fato do mesmo tipo com outro conteúdo."""

    def __init__(self) -> None:
        super().__init__("origem já usada com outro fato")


class GrupoDivergente(ErroDeMedicao):
    """A conversa já tem fatos do outro grupo. Quem chama alerta: a comparação está errada."""

    def __init__(self) -> None:
        super().__init__("conversa já está em outro grupo")


# ---------------------------------------------------------------------------------------------
# Fatos
# ---------------------------------------------------------------------------------------------


class GrupoDaConversa(StrEnum):
    """Grupo de comparação, sorteado antes da observação (ADR-76). Versão: v1.

    ``sem_sugestao`` serve de comparação: nenhuma sugestão é exibida nela.
    """

    COM_SUGESTAO = "com_sugestao"
    SEM_SUGESTAO = "sem_sugestao"


class UsoDaSugestao(StrEnum):
    """O que o atendente fez com a sugestão. Versão: v1.

    Sem como saber, não há fato: nunca se supõe ``descartada``.
    """

    USADA = "usada"
    USADA_COM_MUDANCA = "usada_com_mudanca"
    DESCARTADA = "descartada"


class DesfechoDaConversa(StrEnum):
    """Como o atendimento terminou. Versão: v1."""

    CONCLUIDA = "concluida"
    ABANDONADA = "abandonada"


class VersoesDoCopiloto(ModeloImutavel):
    """A configuração publicada em vigor e o que ela fixa. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    configuracao: Annotated[VersaoPublicada, classe(ClasseDeDado.INTERNA)]
    modelo: Annotated[VersaoPublicada, classe(ClasseDeDado.INTERNA)]
    prompt: Annotated[VersaoPublicada, classe(ClasseDeDado.INTERNA)]
    pack: Annotated[NomeDeIntencao, classe(ClasseDeDado.INTERNA)]
    versao_do_pack: Annotated[VersaoPublicada, classe(ClasseDeDado.INTERNA)]


class _Fato(ModeloImutavel):
    model_config = _SEM_ENTRADA_NO_ERRO

    esquema: Annotated[Literal[1], classe(ClasseDeDado.INTERNA)] = 1
    tenant_id: Annotated[TenantId, classe(ClasseDeDado.INTERNA)]
    origem: Annotated[IdDoFato, classe(ClasseDeDado.INTERNA)]
    conversa: Annotated[IdDoFato, classe(ClasseDeDado.INTERNA)]
    grupo: Annotated[GrupoDaConversa, classe(ClasseDeDado.INTERNA)]
    versoes: Annotated[VersoesDoCopiloto, classe(ClasseDeDado.INTERNA)]
    ocorrido_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]


class _FatoDeSugestaoVista(_Fato):
    sugestao: Annotated[IdDoFato, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _so_no_grupo_com_sugestao(self) -> Self:
        if self.grupo is not GrupoDaConversa.COM_SUGESTAO:
            raise ValueError("sugestão vista em conversa do grupo sem sugestão")
        return self


class ConversaAtribuida(_Fato):
    """A conversa entrou na observação, neste grupo: o denominador por conversa. Versão: v1."""

    tipo: Annotated[Literal["conversa_atribuida"], classe(ClasseDeDado.PUBLICA)] = (
        "conversa_atribuida"
    )


class SugestaoElegivel(_Fato):
    """Houve um momento em que cabia sugerir: o denominador por sugestão. Versão: v1.

    Vale nos dois grupos; no ``sem_sugestao``, nada é exibido. ``sugestao`` é o id desse momento, o
    mesmo nos fatos seguintes.
    """

    tipo: Annotated[Literal["sugestao_elegivel"], classe(ClasseDeDado.PUBLICA)] = (
        "sugestao_elegivel"
    )
    sugestao: Annotated[IdDoFato, classe(ClasseDeDado.INTERNA)]


class SugestaoExibida(_FatoDeSugestaoVista):
    """A sugestão ficou visível ao atendente, com prova da saída. Versão: v1.

    Resultado desconhecido não é exibição: o fato só sai depois de a leitura confirmar.
    """

    tipo: Annotated[Literal["sugestao_exibida"], classe(ClasseDeDado.PUBLICA)] = "sugestao_exibida"


class SugestaoRevisada(_FatoDeSugestaoVista):
    """O atendente decidiu sobre a sugestão. Versão: v1."""

    tipo: Annotated[Literal["sugestao_revisada"], classe(ClasseDeDado.PUBLICA)] = (
        "sugestao_revisada"
    )
    uso: Annotated[UsoDaSugestao, classe(ClasseDeDado.INTERNA)]


class IntervencaoHumana(_Fato):
    """Uma pessoa da equipe atuou na conversa. Não diz qual pessoa. Versão: v1.

    ``segundos`` é o tempo de trabalho dela; ``None`` é tempo não medido, nunca zero.
    """

    tipo: Annotated[Literal["intervencao_humana"], classe(ClasseDeDado.PUBLICA)] = (
        "intervencao_humana"
    )
    segundos: Annotated[
        Annotated[int, Field(strict=True, ge=0)] | None, classe(ClasseDeDado.INTERNA)
    ]


class ConversaEncerrada(_Fato):
    """O atendimento terminou. Conversa reaberta e encerrada de novo é outra origem. Versão: v1."""

    tipo: Annotated[Literal["conversa_encerrada"], classe(ClasseDeDado.PUBLICA)] = (
        "conversa_encerrada"
    )
    desfecho: Annotated[DesfechoDaConversa, classe(ClasseDeDado.INTERNA)]


FatoDeMedicao = Annotated[
    ConversaAtribuida
    | SugestaoElegivel
    | SugestaoExibida
    | SugestaoRevisada
    | IntervencaoHumana
    | ConversaEncerrada,
    Field(discriminator="tipo"),
]
"""Qualquer fato de medição, distinguido por ``tipo``. Versão: v1.

Ao ler pela união, use ``TypeAdapter(FatoDeMedicao, config=ConfigDict(hide_input_in_errors=True))``:
sem isso o erro do adaptador repete o valor recusado, que pode ser o dado pessoal que se barrou.
"""


# ---------------------------------------------------------------------------------------------
# Porta
# ---------------------------------------------------------------------------------------------


class ResultadoDoRegistro(StrEnum):
    """``registrado`` na primeira vez; ``repetido`` se o mesmo fato já estava lá. Versão: v1."""

    REGISTRADO = "registrado"
    REPETIDO = "repetido"


@runtime_checkable
class RegistroDeFatos(Protocol):
    """Onde o core entrega os fatos. Só insere; não lê, corrige nem apaga. Versão: v1."""

    def registrar(self, contexto: TenantContext, fato: FatoDeMedicao) -> ResultadoDoRegistro:
        """Grava o fato uma vez.

        Garantias:
        1. Fato de outra conta que ``contexto``: ``contracts.conta.ContaDivergente``.
        2. Mesmo ``(tenant_id, tipo, origem)`` e mesmo conteúdo: ``repetido``, e nenhuma contagem
           muda. Conteúdo diferente: ``OrigemReutilizada``, e vale o primeiro.
        3. O primeiro fato da conversa fixa o grupo dela; outro grupo depois: ``GrupoDivergente``.
        4. A mesma origem ou conversa em outra conta é independente.
        5. Atômico: de chamadas concorrentes iguais, uma dá ``registrado``.
        6. Falha de registro nunca impede o atendimento; quem chama repete depois, com o mesmo fato.
        """
        ...
