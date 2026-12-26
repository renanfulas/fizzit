"""Entrega: cotação, despacho, consulta e aviso, sem nada de um provedor só. Versão: v1.

Decisões: ADR-45 (credencial no escopo dono), ADR-50 e ADR-68 (efeito e reconciliação), ADR-123
(desconhecido não se repete) e ADR-124. O provedor ainda não foi escolhido.

- **Uma instância por loja.** Conta e credencial entram na fábrica do conector; pedido de outra
  loja levanta ``LojaDivergente`` antes de qualquer chamada.
- **Uma chave, um entregador.** Resultado desconhecido se consulta com a mesma chave e nunca
  autoriza outro despacho, nem com chave nova nem por outro meio, enquanto a primeira entrega
  puder estar viva; ver ``contracts/provedor.py``.
- **A cotação é o custo da loja,** não a taxa do cliente, que está na revisão e não muda.
- **O estado só avança** (``Entrega.avancar``), e aviso só diz qual entrega consultar.
- **Endereço, nome e telefone são dado pessoal:** vão ao provedor e a mais ninguém. Não aparecem
  em ``repr``, erro (nem em ``errors()``), log, trace nem template.
- **Quando despachar, quanto esperar e o plano B** são da configuração da loja, lida pelo core. O
  contrato não tem valor para eles (ADR-119).

Chamadas síncronas, com tempo-limite total, sem retry próprio e fora de transação (ADR-89).
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Literal, Protocol, Self, runtime_checkable

from pydantic import AfterValidator, AwareDatetime, ConfigDict, Field, model_validator

from contracts.catalogo import NomeDeCatalogo
from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import IdExterno, IdOpaco, LojaRef
from contracts.dinheiro import Money
from contracts.modelo import ModeloImutavel, SemEntradaNoErro
from contracts.pagamento import ValorPositivo
from contracts.pedido import LIMITE_DE_LINHAS, NumeroDaRevisao, PedidoRef, Quantidade
from contracts.privacidade import contem_cartao
from contracts.provedor import NaoLocalizado

_SEM_ENTRADA_NO_ERRO = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


def _sem_cartao(texto: str) -> str:
    if contem_cartao(texto):
        raise ValueError("texto com número de cartão")
    return texto


def _nao_negativo(valor: Money) -> Money:
    if valor.centavos < 0:
        raise ValueError("custo negativo")
    return valor


TextoDeEndereco = Annotated[
    str, Field(min_length=1, max_length=200, pattern=r"^[^\p{C}]+$"), AfterValidator(_sem_cartao)
]
"""Texto de endereço ou contato em uma linha, sem número de cartão. Versão: v1."""

Telefone = Annotated[str, Field(pattern=r"^\+[1-9][0-9]{7,14}$")]
"""Telefone em E.164, com ``+``. Versão: v1."""

Custo = Annotated[Money, AfterValidator(_nao_negativo)]
"""O que o provedor cobra da loja. Versão: v1."""


class ErroDeEntrega(Exception):
    """Base dos erros de uso do contrato de entrega v1. Sem dado pessoal."""


class LojaDivergente(ErroDeEntrega):
    """O pedido é de outra loja ou conta. Nada foi enviado."""


class CotacaoVencida(ErroDeEntrega):
    """A cotação passou de ``expira_em``. Nada foi enviado: cote de novo, com a mesma chave."""


class LeituraDeEntregaDivergente(ErroDeEntrega):
    """A leitura é de outra entrega, ou contradiz um fim já conhecido. Alerte uma pessoa."""


# ---------------------------------------------------------------------------------------------
# Pontos e cotação
# ---------------------------------------------------------------------------------------------


class Endereco(SemEntradaNoErro, ModeloImutavel):
    """Endereço no Brasil, em partes. Versão: v1. ``numero`` aceita "s/n"."""

    model_config = _SEM_ENTRADA_NO_ERRO

    logradouro: Annotated[TextoDeEndereco, Field(repr=False), classe(ClasseDeDado.PESSOAL)]
    numero: Annotated[TextoDeEndereco, Field(repr=False), classe(ClasseDeDado.PESSOAL)]
    complemento: Annotated[
        TextoDeEndereco | None, Field(repr=False), classe(ClasseDeDado.PESSOAL)
    ] = None
    referencia: Annotated[
        TextoDeEndereco | None, Field(repr=False), classe(ClasseDeDado.PESSOAL)
    ] = None
    bairro: Annotated[TextoDeEndereco, Field(repr=False), classe(ClasseDeDado.PESSOAL)]
    cidade: Annotated[TextoDeEndereco, Field(repr=False), classe(ClasseDeDado.PESSOAL)]
    uf: Annotated[str, Field(pattern=r"^[A-Z]{2}$", repr=False), classe(ClasseDeDado.PESSOAL)]
    cep: Annotated[str, Field(pattern=r"^[0-9]{8}$", repr=False), classe(ClasseDeDado.PESSOAL)]


class PontoDaEntrega(SemEntradaNoErro, ModeloImutavel):
    """Onde coletar ou entregar, e com quem falar lá. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    nome: Annotated[TextoDeEndereco, Field(repr=False), classe(ClasseDeDado.PESSOAL)]
    telefone: Annotated[Telefone, Field(repr=False), classe(ClasseDeDado.PESSOAL)]
    endereco: Annotated[Endereco, Field(repr=False), classe(ClasseDeDado.PESSOAL)]


class PedidoDeCotacao(SemEntradaNoErro, ModeloImutavel):
    """Pergunta se o provedor entrega nesse destino e por quanto. Não reserva nada. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    loja: Annotated[LojaRef, classe(ClasseDeDado.INTERNA)]
    coleta: Annotated[PontoDaEntrega, Field(repr=False), classe(ClasseDeDado.PESSOAL)]
    destino: Annotated[PontoDaEntrega, Field(repr=False), classe(ClasseDeDado.PESSOAL)]
    valor_dos_itens: Annotated[ValorPositivo, classe(ClasseDeDado.FINANCEIRA_FISCAL)]


class Cotacao(ModeloImutavel):
    """Custo do despacho até ``expira_em``. Versão: v1.

    A validade é a que o provedor informou; o conector não a inventa. Provedor que não informa
    nenhuma recusa a cotação com ``validade_ausente``.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["cotacao"], classe(ClasseDeDado.PUBLICA)] = "cotacao"
    id_externo: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]
    custo: Annotated[Custo, classe(ClasseDeDado.FINANCEIRA_FISCAL)]
    expira_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]


class MotivoSemCobertura(StrEnum):
    """Por que o provedor não atende agora. Versão: v1."""

    DESTINO_FORA_DA_AREA = "destino_fora_da_area"
    SEM_ENTREGADOR = "sem_entregador"
    LOJA_NAO_HABILITADA = "loja_nao_habilitada"


class SemCobertura(ModeloImutavel):
    """O provedor respondeu que não entrega. É resposta, não falha: leva ao plano B. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["sem_cobertura"], classe(ClasseDeDado.PUBLICA)] = "sem_cobertura"
    motivo: Annotated[MotivoSemCobertura, classe(ClasseDeDado.INTERNA)]


# ---------------------------------------------------------------------------------------------
# Despacho e entrega
# ---------------------------------------------------------------------------------------------


class ItemDaEntrega(ModeloImutavel):
    """O que o entregador leva, com o nome da revisão. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    nome: Annotated[NomeDeCatalogo, classe(ClasseDeDado.PUBLICA)]
    quantidade: Annotated[Quantidade, classe(ClasseDeDado.INTERNA)]


class PedidoDeDespacho(SemEntradaNoErro, ModeloImutavel):
    """Chamar um entregador para um pedido. Versão: v1.

    - ``chave``: nossa, gravada antes da chamada. A mesma em toda tentativa deste despacho.
    - ``ordem``: 1 no primeiro despacho do pedido. Reentrega é outro despacho, com a ordem seguinte
      e chave nova, e só depois de a entrega anterior ter chegado ao fim.
    - Versão esperada e precondições do pedido ficam na operação da outbox, que as confere na
      admissão (ADR-68); o provedor não as recebe.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    chave: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    loja: Annotated[LojaRef, classe(ClasseDeDado.INTERNA)]
    pedido: Annotated[PedidoRef, classe(ClasseDeDado.INTERNA)]
    revisao: Annotated[NumeroDaRevisao, classe(ClasseDeDado.INTERNA)]
    ordem: Annotated[int, Field(strict=True, ge=1, le=99), classe(ClasseDeDado.INTERNA)]
    cotacao: Annotated[Cotacao, classe(ClasseDeDado.FINANCEIRA_FISCAL)]
    coleta: Annotated[PontoDaEntrega, Field(repr=False), classe(ClasseDeDado.PESSOAL)]
    destino: Annotated[PontoDaEntrega, Field(repr=False), classe(ClasseDeDado.PESSOAL)]
    itens: Annotated[
        tuple[ItemDaEntrega, ...],
        Field(min_length=1, max_length=LIMITE_DE_LINHAS),
        classe(ClasseDeDado.INTERNA),
    ]
    valor_dos_itens: Annotated[ValorPositivo, classe(ClasseDeDado.FINANCEIRA_FISCAL)]

    @model_validator(mode="after")
    def _mesma_conta(self) -> Self:
        if self.loja.tenant_id != self.pedido.tenant_id:
            raise ValueError("loja e pedido são de contas diferentes")
        return self


class EstadoDaEntrega(StrEnum):
    """Estado conferido no provedor, na ordem em que avança. Versão: v1.

    - ``solicitada``: aceita, sem entregador ainda.
    - ``a_caminho_da_coleta``, ``coletada`` e ``em_devolucao``: há entregador.
    - Fins: ``entregue``; ``devolvida`` (o pacote voltou à loja); ``cancelada``; e
      ``sem_entregador`` (o provedor desistiu de achar um: gatilho do plano B).

    Estado do provedor sem tradução certa é ``ConsultaIndisponivel``, nunca o mais parecido.
    """

    SOLICITADA = "solicitada"
    A_CAMINHO_DA_COLETA = "a_caminho_da_coleta"
    COLETADA = "coletada"
    EM_DEVOLUCAO = "em_devolucao"
    ENTREGUE = "entregue"
    DEVOLVIDA = "devolvida"
    CANCELADA = "cancelada"
    SEM_ENTREGADOR = "sem_entregador"


FINS_DA_ENTREGA = frozenset(
    {
        EstadoDaEntrega.ENTREGUE,
        EstadoDaEntrega.DEVOLVIDA,
        EstadoDaEntrega.CANCELADA,
        EstadoDaEntrega.SEM_ENTREGADOR,
    }
)
"""Estados em que não há mais entregador com o pedido nem a caminho. Versão: v1."""

_ORDEM = {
    EstadoDaEntrega.SOLICITADA: 1,
    EstadoDaEntrega.A_CAMINHO_DA_COLETA: 2,
    EstadoDaEntrega.COLETADA: 3,
    EstadoDaEntrega.EM_DEVOLUCAO: 4,
} | dict.fromkeys(FINS_DA_ENTREGA, 5)


class Entrega(SemEntradaNoErro, ModeloImutavel):
    """Uma entrega como o provedor a mostra agora. Versão: v1.

    - ``custo`` e ``previsao``: ``None`` se o provedor não informa. A previsão é dele: só se mostra
      ao cliente como previsão, nunca como promessa (ADR-24).
    - ``rastreio``: endereço da página do provedor para o cliente. Mostra a posição do entregador,
      então é dado pessoal e fica fora de log.
    - Nome, telefone e placa do entregador, foto e assinatura não entram no v1.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    chave: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    loja: Annotated[LojaRef, classe(ClasseDeDado.INTERNA)]
    id_externo: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]
    estado: Annotated[EstadoDaEntrega, classe(ClasseDeDado.INTERNA)]
    custo: Annotated[Custo | None, classe(ClasseDeDado.FINANCEIRA_FISCAL)] = None
    previsao: Annotated[AwareDatetime | None, classe(ClasseDeDado.INTERNA)] = None
    rastreio: Annotated[
        str | None,
        Field(max_length=1000, pattern=r"^https://[!-~]+$", repr=False),
        classe(ClasseDeDado.PESSOAL),
    ] = None
    lida_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]

    @property
    def terminou(self) -> bool:
        """Se não há mais entregador: só então cabe reentrega ou plano B."""
        return self.estado in FINS_DA_ENTREGA

    def avancar(self, leitura: Entrega) -> Entrega:
        """A mais avançada entre esta e a ``leitura`` da mesma entrega.

        Leitura anterior ou fora de ordem devolve a própria entrega. No mesmo estado vale a mais
        recente, que pode trazer previsão nova. Levanta ``LeituraDeEntregaDivergente`` se chave,
        loja ou id não são os mesmos, se as duas dizem fins diferentes, ou se uma leitura mais
        nova mostra viva uma entrega terminada: pode haver entregador onde se pensava que não.
        """
        iguais = ("chave", "loja", "id_externo")
        if any(getattr(self, campo) != getattr(leitura, campo) for campo in iguais):
            raise LeituraDeEntregaDivergente("leitura de outra entrega")
        if self.terminou and leitura.terminou and self.estado is not leitura.estado:
            raise LeituraDeEntregaDivergente("dois fins para a mesma entrega")
        if self.terminou and not leitura.terminou and leitura.lida_em > self.lida_em:
            raise LeituraDeEntregaDivergente("entrega terminada voltou a ter entregador")
        antes = (_ORDEM[self.estado], self.lida_em)
        return leitura if (_ORDEM[leitura.estado], leitura.lida_em) > antes else self


class PedidoDeCancelamentoDaEntrega(ModeloImutavel):
    """Desistir de uma entrega em andamento. Versão: v1. ``chave`` é própria do cancelamento."""

    model_config = _SEM_ENTRADA_NO_ERRO

    chave: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    loja: Annotated[LojaRef, classe(ClasseDeDado.INTERNA)]
    entrega: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]


class ResultadoDoCancelamento(SemEntradaNoErro, ModeloImutavel):
    """Como a entrega ficou depois do pedido de cancelar. Versão: v1.

    - ``cancelada`` ``False``: o provedor não cancela mais, e a entrega segue viva como em
      ``entrega``. Não despache outra.
    - ``custo``: o que o provedor disse que cobra por cancelar; ``None`` quer dizer que não disse,
      não que é grátis.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    cancelada: Annotated[bool, classe(ClasseDeDado.INTERNA)]
    entrega: Annotated[Entrega, classe(ClasseDeDado.PESSOAL)]
    custo: Annotated[Custo | None, classe(ClasseDeDado.FINANCEIRA_FISCAL)] = None

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        if self.cancelada != (self.entrega.estado is EstadoDaEntrega.CANCELADA):
            raise ValueError("resultado incompatível com o estado da entrega")
        return self


# ---------------------------------------------------------------------------------------------
# Capacidades, aviso e portas
# ---------------------------------------------------------------------------------------------


class CapacidadesDeEntrega(ModeloImutavel):
    """O que o provedor comprovadamente faz; na dúvida, ``False``. Versão: v1.

    ``localiza_por_chave``: acha a entrega pela nossa chave. Sem isso, resultado desconhecido só se
    resolve com uma pessoa conferindo no provedor, antes de qualquer plano B.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    localiza_por_chave: Annotated[bool, classe(ClasseDeDado.INTERNA)]
    cancela: Annotated[bool, classe(ClasseDeDado.INTERNA)]


class AvisoDeEntrega(ModeloImutavel):
    """A entrega que vale a pena consultar, e mais nada. Versão: v1.

    Pode ser repetido, atrasado, fora de ordem ou de entrega que não é nossa.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    entrega: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]


@runtime_checkable
class ProvedorDeEntrega(Protocol):
    """Operações com efeito no provedor de uma loja (``DeliveryProvider`` do plano). Versão: v1.

    Só a outbox chama, com a intenção já gravada (ADR-50). Toda operação levanta
    ``LojaDivergente``, ``OperacaoRecusada``, ``OperacaoDesconhecida`` ou
    ``ChaveDeOperacaoReutilizada``, e ``despachar`` também ``CotacaoVencida``.

    Repetir uma chave nunca faz a operação duas vezes: devolve a original como está agora ou, se o
    conector não consegue prová-la, levanta ``OperacaoDesconhecida`` sem enviar. Resposta de
    duplicidade do provedor também é ``OperacaoDesconhecida``: pode haver uma entrega viva.
    """

    def descrever(self) -> CapacidadesDeEntrega:
        """Sempre o mesmo valor, sem rede."""
        ...

    def despachar(self, pedido: PedidoDeDespacho) -> Entrega:
        """Chama um entregador e devolve a entrega aceita.

        Cotação vencida levanta ``CotacaoVencida`` sem enviar, salvo se a chave já despachou. Na
        nova cotação a chave é a mesma, porque nada saiu.
        """
        ...

    def cancelar(self, pedido: PedidoDeCancelamentoDaEntrega) -> ResultadoDoCancelamento:
        """Pede o cancelamento e devolve como a entrega ficou, viva ou não."""
        ...


@runtime_checkable
class ConsultaDeEntrega(Protocol):
    """Leitura no provedor de uma loja, sem efeito (ADR-88). Versão: v1.

    Leitura que falha ou vem incompleta levanta ``ConsultaIndisponivel``, nunca vira resposta.
    """

    def cotar(self, pedido: PedidoDeCotacao) -> Cotacao | SemCobertura:
        """Custo e validade agora. Não chama entregador. Levanta também ``LojaDivergente``."""
        ...

    def consultar(self, entrega: str) -> Entrega | None:
        """A entrega pelo id do provedor; ``None`` se não existe ou não tem chave nossa."""
        ...

    def consultar_por_chave(self, chave: str) -> Entrega | NaoLocalizado:
        """A entrega despachada com esta chave: o caminho depois de ``OperacaoDesconhecida``.

        Mais de uma com a mesma chave é ``ConsultaIndisponivel`` com o código ``chave_duplicada``.
        """
        ...


@runtime_checkable
class LeitorDeAvisoDeEntrega(Protocol):
    """Porta de entrada do webhook, sem rede nem efeito. Versão: v1.

    Provedor sem webhook não a oferece: o core só consulta.
    """

    def ler(
        self, cabecalhos: Mapping[str, str], corpo: bytes, consulta: Mapping[str, str]
    ) -> AvisoDeEntrega | None:
        """Autentica o aviso e diz qual entrega consultar; ``None`` se não é sobre entrega.

        ``consulta`` são os parâmetros da query da URL, já decodificados; vazio se não há. A
        assinatura pode cobrir a query, o corpo ou os dois: o id devolvido sai só do que ela
        cobre, e o resto não muda a resposta.

        Levanta ``AvisoNaoAutenticado`` antes de interpretar o aviso. O estado que ele diz ter é
        ignorado, e nada dele vai a log. A conta vem da rota, nunca do aviso.
        """
        ...
