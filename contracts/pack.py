"""Interface mínima do pack de segmento para o copiloto. Versão: v1.

Decisões: ADR-17 e ADR-23 (plugin em ``fizzit.packs``, lista fechada), ADR-24 (compromisso só de
dado aprovado), ADR-33 (payload versionado) e ADR-121.

O pack declara o que entende (``ManifestoDoPack``) e transforma a proposta conferida em texto para
o atendente (``avaliar``). Ele não consulta nada: recebe o catálogo e as informações já lidos pelo
servidor, no escopo do turno. O core não conhece o segmento, e o pack não conhece conta, canal nem
conector.

Caminho de uma proposta no servidor:

1. ``conferir_proposta`` contra o manifesto;
2. ``ConsultaDeCatalogo.obter`` com ``proposta.ids_de_itens`` e ``ConsultaDeInformacoes.listar``;
3. ``EntradaDoPack`` e ``Pack.avaliar``;
4. ``conferir_resposta``, e revalidação da versão antes de gravar.

Pedido, pagamento e ações com efeito não estão aqui: entram na fase que os consome.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal, Protocol, Self, runtime_checkable

from pydantic import ConfigDict, Field, model_validator

from contracts.catalogo import ItensConsultados
from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import IdOpaco
from contracts.informacoes import InformacoesAprovadas
from contracts.modelo import ModeloImutavel
from contracts.proposta import LIMITE_DE_CANDIDATOS, MotivoDePessoa, NomeDeIntencao, Proposta

_SEM_ENTRADA_NO_ERRO = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

TextoAoAtendente = Annotated[str, Field(min_length=1, max_length=4000, repr=False)]
"""Texto que o pack montou, sem formato de canal. Versão: v1."""


# ---------------------------------------------------------------------------------------------
# Erros
# ---------------------------------------------------------------------------------------------


class ErroDePack(Exception):
    """Base dos erros do contrato de pack v1."""


class PropostaForaDoManifesto(ErroDePack):
    """A proposta usa intenção que o pack não declarou, ou item numa intenção sem item."""


class RespostaForaDoEscopo(ErroDePack):
    """O pack citou item ou informação que não recebeu. Nada pode ser exibido."""


# ---------------------------------------------------------------------------------------------
# Manifesto
# ---------------------------------------------------------------------------------------------


class CapacidadeDoPack(StrEnum):
    """Consulta de que o pack precisa; o ``bootstrap/`` confere que existe. Versão: v1."""

    CATALOGO = "catalogo"
    INFORMACOES_APROVADAS = "informacoes_aprovadas"


class IntencaoDeclarada(ModeloImutavel):
    """Uma intenção que o modelo pode propor. Versão: v1.

    ``descricao`` vai às instruções do modelo. ``usa_itens`` diz se a intenção aceita itens.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    nome: Annotated[NomeDeIntencao, classe(ClasseDeDado.INTERNA)]
    descricao: Annotated[str, Field(min_length=1, max_length=500), classe(ClasseDeDado.INTERNA)]
    usa_itens: Annotated[bool, classe(ClasseDeDado.INTERNA)]


class ManifestoDoPack(ModeloImutavel):
    """O que o pack declara, igual para toda conta. Versão: v1.

    - ``instrucoes``: persona e estilo padrão do segmento, somados às regras do core. Sem preço,
      horário, prazo nem política.
    - ``versao_do_payload``: versão do formato do dado próprio do pack (ADR-33), a partir de 1.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    nome: Annotated[NomeDeIntencao, classe(ClasseDeDado.INTERNA)]
    versao: Annotated[
        str, Field(max_length=32, pattern=r"^\d+\.\d+\.\d+$"), classe(ClasseDeDado.INTERNA)
    ]
    versao_do_payload: Annotated[int, Field(strict=True, ge=1), classe(ClasseDeDado.INTERNA)]
    instrucoes: Annotated[str, Field(min_length=1, max_length=8000), classe(ClasseDeDado.INTERNA)]
    intencoes: Annotated[
        tuple[IntencaoDeclarada, ...],
        Field(min_length=1, max_length=20),
        classe(ClasseDeDado.INTERNA),
    ]
    capacidades: Annotated[frozenset[CapacidadeDoPack], classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _intencoes_distintas(self) -> Self:
        if len({intencao.nome for intencao in self.intencoes}) != len(self.intencoes):
            raise ValueError("intenção repetida")
        return self


# ---------------------------------------------------------------------------------------------
# Entrada e resposta
# ---------------------------------------------------------------------------------------------


class EntradaDoPack(ModeloImutavel):
    """A proposta com os dados do servidor que ela cita. Versão: v1.

    Levanta ``ValidationError`` se algum id de item citado não foi consultado, se há informação
    citada sem ``informacoes`` ou se as duas consultas são de escopos diferentes.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    proposta: Annotated[Proposta, classe(ClasseDeDado.INTERNA)]
    itens: Annotated[ItensConsultados | None, classe(ClasseDeDado.INTERNA)] = None
    informacoes: Annotated[InformacoesAprovadas | None, classe(ClasseDeDado.INTERNA)] = None

    @model_validator(mode="after")
    def _consultas_cobrem_a_proposta(self) -> Self:
        consultados: set[str] = set()
        if self.itens is not None:
            consultados = {i.id for i in self.itens.itens} | set(self.itens.nao_encontrados)
        if not set(self.proposta.ids_de_itens) <= consultados:
            raise ValueError("item da proposta sem consulta")
        if self.proposta.ids_de_informacoes and self.informacoes is None:
            raise ValueError("informação da proposta sem consulta")
        if (
            self.itens is not None
            and self.informacoes is not None
            and self.itens.escopo != self.informacoes.escopo
        ):
            raise ValueError("consultas de escopos diferentes")
        return self


class Sugestao(ModeloImutavel):
    """Resposta pronta para o atendente revisar. Não autoriza envio nem pedido. Versão: v1.

    Preço e disponibilidade do ``texto`` são os de ``EntradaDoPack.itens``, e a informação
    aprovada aparece como está. ``itens`` e ``informacoes`` são os ids citados.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["sugestao"], classe(ClasseDeDado.PUBLICA)] = "sugestao"
    texto: Annotated[TextoAoAtendente, classe(ClasseDeDado.INTERNA)]
    itens: Annotated[tuple[IdOpaco, ...], classe(ClasseDeDado.INTERNA)] = ()
    informacoes: Annotated[tuple[IdOpaco, ...], classe(ClasseDeDado.INTERNA)] = ()


class PedidoDeEscolha(ModeloImutavel):
    """Falta o cliente dizer qual: a pergunta e as opções, sem escolher por ele. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["escolha"], classe(ClasseDeDado.PUBLICA)] = "escolha"
    texto: Annotated[TextoAoAtendente, classe(ClasseDeDado.INTERNA)]
    opcoes: Annotated[
        tuple[IdOpaco, ...],
        Field(min_length=2, max_length=LIMITE_DE_CANDIDATOS),
        classe(ClasseDeDado.INTERNA),
    ]

    @model_validator(mode="after")
    def _opcoes_distintas(self) -> Self:
        if len(set(self.opcoes)) != len(self.opcoes):
            raise ValueError("opção repetida")
        return self


class Encaminhamento(ModeloImutavel):
    """Uma pessoa precisa responder; o pack não sugere texto. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["pessoa"], classe(ClasseDeDado.PUBLICA)] = "pessoa"
    motivo: Annotated[MotivoDePessoa, classe(ClasseDeDado.INTERNA)]


RespostaDoPack = Annotated[Sugestao | PedidoDeEscolha | Encaminhamento, Field(discriminator="tipo")]
"""Resultado de ``Pack.avaliar``, distinguido por ``tipo``. Versão: v1."""


@runtime_checkable
class Pack(Protocol):
    """Pack de segmento. O entry point ``fizzit.packs`` aponta para uma fábrica sem argumento.

    Versão: v1.
    """

    @property
    def manifesto(self) -> ManifestoDoPack:
        """Sempre o mesmo valor."""
        ...

    def avaliar(self, entrada: EntradaDoPack) -> Sugestao | PedidoDeEscolha | Encaminhamento:
        """Transforma a proposta conferida em resposta para o atendente.

        Garantias:
        1. Pura: sem banco, rede, relógio nem modelo; a mesma entrada dá a mesma resposta.
        2. ``proposta.pessoa`` preenchido dá ``Encaminhamento`` com o mesmo motivo.
        3. Mais de um candidato encontrado dá ``PedidoDeEscolha``, nunca uma escolha pelo preço,
           pela ordem ou pela disponibilidade.
        4. Id em ``nao_encontrados`` nunca é exibido nem citado: a resposta diz que não localizou
           ou encaminha, sem revelar se ele existe em outro lugar.
        5. Item esgotado é dito esgotado, sem trocar por outro.
        6. Informação citada que não está em ``informacoes`` dá ``Encaminhamento``.
        """
        ...


# ---------------------------------------------------------------------------------------------
# Conferências do servidor
# ---------------------------------------------------------------------------------------------


def conferir_proposta(proposta: Proposta, manifesto: ManifestoDoPack) -> None:
    """Levanta ``PropostaForaDoManifesto`` se a proposta sai do que o pack declarou."""
    usa_itens = {intencao.nome: intencao.usa_itens for intencao in manifesto.intencoes}
    for intencao in proposta.intencoes:
        if intencao.nome not in usa_itens:
            raise PropostaForaDoManifesto("intenção não declarada pelo pack")
        if intencao.itens and not usa_itens[intencao.nome]:
            raise PropostaForaDoManifesto("item em intenção que não usa item")


def conferir_resposta(
    entrada: EntradaDoPack, resposta: Sugestao | PedidoDeEscolha | Encaminhamento
) -> None:
    """Levanta ``RespostaForaDoEscopo`` se a resposta cita id que não veio encontrado.

    **O texto não é conferido:** preço ou item escrito nele sem id passa. Isso depende do pack,
    que é de lista fechada, e de uma pessoa revisar. Antes de qualquer envio sem revisão, o
    servidor precisa montar ou conferir os valores.
    """
    if isinstance(resposta, Encaminhamento):
        return
    itens = {i.id for i in entrada.itens.itens} if entrada.itens is not None else set()
    informacoes = (
        {i.id for i in entrada.informacoes.itens} if entrada.informacoes is not None else set()
    )
    citados = resposta.itens if isinstance(resposta, Sugestao) else resposta.opcoes
    if not set(citados) <= itens:
        raise RespostaForaDoEscopo("item citado não foi encontrado no escopo")
    if isinstance(resposta, Sugestao) and not set(resposta.informacoes) <= informacoes:
        raise RespostaForaDoEscopo("informação citada não está aprovada no escopo")
