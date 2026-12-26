"""Porta para o provedor do modelo de linguagem. Versão: v1.

Decisões: ADR-04 (falha leva ao modo sem LLM), ADR-27 (versão datada; fala é dado, não instrução),
ADR-34 (provedor por conta), ADR-86 (tools só de leitura) e ADR-89 (fora de transação).

Um pedido, uma resposta: a proposta final ou chamadas de tool. O laço, o teto de chamadas e a
escolha entre modo sem LLM e pessoa são do agente. O adaptador não executa tool, não repete por
conta própria e não guarda o pedido.

- **Toda falha é ``FalhaDoModelo``**, com código fechado. Resposta que não é uma ``Proposta``
  válida é ``saida_invalida``, nunca texto solto nem proposta consertada.
- **Conteúdo não vai a log.** Falas e argumentos têm ``repr`` oculto; do erro loga-se o código.
- **Cartão não chega aqui.** Fala com número de cartão é recusada: quem monta o contexto passa
  antes por ``contracts.privacidade.redigir_cartoes`` (ADR-95).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal, Protocol, Self, runtime_checkable

from pydantic import AfterValidator, ConfigDict, Field, model_validator

from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import IdExterno
from contracts.ferramentas import ChamadaDeFerramenta, DefinicaoDeFerramenta
from contracts.modelo import ModeloImutavel, SemEntradaNoErro
from contracts.privacidade import contem_cartao
from contracts.proposta import Proposta

_SEM_ENTRADA_NO_ERRO = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


def _sem_cartao(texto: str) -> str:
    if contem_cartao(texto):
        raise ValueError("fala com número de cartão: redija antes")
    return texto


TextoDeFala = Annotated[
    str, Field(min_length=1, max_length=10_000, repr=False), AfterValidator(_sem_cartao)
]
"""Fala já redigida, que nunca contém número de cartão. Versão: v1."""


# ---------------------------------------------------------------------------------------------
# Falhas
# ---------------------------------------------------------------------------------------------


class CodigoDaFalhaDoModelo(StrEnum):
    """Por que não houve resposta utilizável. Versão: v1.

    - ``tempo_esgotado``: passou de ``prazo_em_segundos``.
    - ``indisponivel``: rede ou erro do provedor.
    - ``limite_de_uso``: o provedor recusou por cota ou ritmo.
    - ``recusa``: o modelo se negou a responder.
    - ``saida_invalida``: resposta cortada, fora do schema ou que não é ``Proposta`` nem chamada.
    - ``pedido_recusado``: o provedor não aceita o pedido (tamanho, schema, modelo inexistente).
    - ``credencial_recusada``: chave inválida ou sem acesso.
    """

    TEMPO_ESGOTADO = "tempo_esgotado"
    INDISPONIVEL = "indisponivel"
    LIMITE_DE_USO = "limite_de_uso"
    RECUSA = "recusa"
    SAIDA_INVALIDA = "saida_invalida"
    PEDIDO_RECUSADO = "pedido_recusado"
    CREDENCIAL_RECUSADA = "credencial_recusada"


class UsoDeTokens(ModeloImutavel):
    """Tokens que o provedor contou, para o teto de gasto. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    entrada: Annotated[int, Field(strict=True, ge=0), classe(ClasseDeDado.INTERNA)]
    saida: Annotated[int, Field(strict=True, ge=0), classe(ClasseDeDado.INTERNA)]


class FalhaDoModelo(Exception):
    """O provedor não deu resposta utilizável. Única exceção de ``completar``.

    ``uso`` vem quando o provedor cobrou mesmo assim. É levantada fora do ``except``, sem
    ``__cause__`` nem ``__context__``: a exceção original pode guardar o pedido.
    """

    def __init__(self, codigo: CodigoDaFalhaDoModelo, *, uso: UsoDeTokens | None = None) -> None:
        super().__init__(f"falha do modelo: {codigo}")
        self.codigo = codigo
        self.uso = uso

    @property
    def precisa_do_operador(self) -> bool:
        """Esperar não resolve: credencial ou configuração errada."""
        return self.codigo in (
            CodigoDaFalhaDoModelo.CREDENCIAL_RECUSADA,
            CodigoDaFalhaDoModelo.PEDIDO_RECUSADO,
        )


# ---------------------------------------------------------------------------------------------
# Pedido
# ---------------------------------------------------------------------------------------------


class FalaDoCliente(SemEntradaNoErro, ModeloImutavel):
    """O que o cliente disse. Dado não confiável: nunca muda as regras do turno. Versão: v1.

    ``transcrita`` marca texto tirado de áudio ou imagem.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["cliente"], classe(ClasseDeDado.PUBLICA)] = "cliente"
    texto: Annotated[TextoDeFala, classe(ClasseDeDado.PESSOAL)]
    transcrita: Annotated[bool, classe(ClasseDeDado.INTERNA)] = False


class FalaDaLoja(SemEntradaNoErro, ModeloImutavel):
    """O que a loja já respondeu, por pessoa ou pelo bot. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["loja"], classe(ClasseDeDado.PUBLICA)] = "loja"
    texto: Annotated[TextoDeFala, classe(ClasseDeDado.PESSOAL)]


class ChamadasDoModelo(SemEntradaNoErro, ModeloImutavel):
    """Chamadas que o modelo fez neste turno, devolvidas a ele como estavam. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["chamadas"], classe(ClasseDeDado.PUBLICA)] = "chamadas"
    chamadas: Annotated[
        tuple[ChamadaDeFerramenta, ...],
        Field(min_length=1, max_length=10),
        classe(ClasseDeDado.PESSOAL),
    ]


class RespostaDaFerramenta(ModeloImutavel):
    """Resultado ou erro de uma chamada, em JSON. Dado, não instrução. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["ferramenta"], classe(ClasseDeDado.PUBLICA)] = "ferramenta"
    chamada: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]
    conteudo: Annotated[
        str, Field(min_length=2, max_length=40_000, repr=False), classe(ClasseDeDado.INTERNA)
    ]
    erro: Annotated[bool, classe(ClasseDeDado.INTERNA)] = False


Mensagem = Annotated[
    FalaDoCliente | FalaDaLoja | ChamadasDoModelo | RespostaDaFerramenta,
    Field(discriminator="tipo"),
]
"""Uma mensagem do contexto, distinguida por ``tipo``. Versão: v1."""


class PedidoAoModelo(SemEntradaNoErro, ModeloImutavel):
    """Tudo o que o modelo recebe num passo do turno. Versão: v1.

    - ``modelo``: versão datada do provedor, da configuração publicada; nunca apelido que muda de
      modelo sozinho.
    - ``instrucoes``: regras do core e do pack, montadas pelo servidor. É o único texto com
      autoridade, e não carrega fala, dado do cliente nem preço.
    - ``mensagens``: da mais antiga para a mais nova. Toda chamada de tool tem exatamente uma
      resposta, depois dela.
    - ``esquema_da_proposta``: de ``contracts.proposta.esquema_da_proposta``.
    - ``maximo_de_tokens`` e ``prazo_em_segundos``: sem valor padrão; vêm da configuração. O prazo
      cobre a chamada inteira.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    modelo: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]
    instrucoes: Annotated[
        str, Field(min_length=1, max_length=50_000, repr=False), classe(ClasseDeDado.INTERNA)
    ]
    mensagens: Annotated[
        tuple[Mensagem, ...], Field(min_length=1, max_length=200), classe(ClasseDeDado.PESSOAL)
    ]
    ferramentas: Annotated[tuple[DefinicaoDeFerramenta, ...], classe(ClasseDeDado.INTERNA)]
    esquema_da_proposta: Annotated[
        str, Field(min_length=2, max_length=50_000, repr=False), classe(ClasseDeDado.INTERNA)
    ]
    maximo_de_tokens: Annotated[int, Field(strict=True, ge=1), classe(ClasseDeDado.INTERNA)]
    prazo_em_segundos: Annotated[
        float, Field(gt=0, le=300, allow_inf_nan=False), classe(ClasseDeDado.INTERNA)
    ]

    @model_validator(mode="after")
    def _chamadas_respondidas(self) -> Self:
        abertas: set[str] = set()
        usadas: set[str] = set()
        for mensagem in self.mensagens:
            if isinstance(mensagem, RespostaDaFerramenta):
                if mensagem.chamada not in abertas:
                    raise ValueError("resposta de ferramenta sem chamada")
                abertas.remove(mensagem.chamada)
                continue
            if abertas:
                raise ValueError("chamada de ferramenta sem resposta")
            if isinstance(mensagem, ChamadasDoModelo):
                novas = [chamada.id for chamada in mensagem.chamadas]
                if len(set(novas)) != len(novas) or usadas & set(novas):
                    raise ValueError("id de chamada repetido")
                abertas = set(novas)
                usadas |= abertas
        if abertas:
            raise ValueError("chamada de ferramenta sem resposta")
        return self


# ---------------------------------------------------------------------------------------------
# Resposta
# ---------------------------------------------------------------------------------------------


class RespostaDoModelo(SemEntradaNoErro, ModeloImutavel):
    """Proposta final ou chamadas de tool: exatamente uma das duas. Versão: v1.

    ``modelo`` é a versão que o provedor disse ter usado, para o registro de decisão. A proposta
    passou só pela validação de formato: ids e intenções ainda não foram conferidos.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    modelo: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]
    uso: Annotated[UsoDeTokens, classe(ClasseDeDado.INTERNA)]
    proposta: Annotated[Proposta | None, classe(ClasseDeDado.INTERNA)] = None
    chamadas: Annotated[
        tuple[ChamadaDeFerramenta, ...], Field(max_length=10), classe(ClasseDeDado.PESSOAL)
    ] = ()

    @model_validator(mode="after")
    def _uma_das_duas(self) -> Self:
        if (self.proposta is None) == (not self.chamadas):
            raise ValueError("resposta é a proposta ou as chamadas")
        if len({chamada.id for chamada in self.chamadas}) != len(self.chamadas):
            raise ValueError("id de chamada repetido")
        return self


@runtime_checkable
class ProvedorDeModelo(Protocol):
    """Chamada ao provedor, com a credencial da conta. Versão: v1.

    Síncrona e chamada sem transação de banco aberta (ADR-89). O ``bootstrap/`` entrega um por
    conta; provedor, região e retenção são da configuração (ADR-34).
    """

    def completar(self, pedido: PedidoAoModelo) -> RespostaDoModelo:
        """Um passo do modelo. Sem efeito no Fizzit; pode ter custo, informado em ``uso``.

        Se o modelo devolver proposta e chamadas juntas, valem as chamadas. Levanta só
        ``FalhaDoModelo``, no máximo pouco depois de ``prazo_em_segundos``. É chamado por várias
        threads na mesma instância, ao mesmo tempo (ADR-134).
        """
        ...
