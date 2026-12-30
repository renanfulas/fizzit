"""O que a cobrança guarda, o que uma pessoa resolve e o que a empresa configura.

Regra pura: sem banco e sem rede. Prazo, teto e limite não têm valor padrão (ADR-119).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import NAMESPACE_OID, UUID, uuid5

from contracts.conta import EmpresaRef
from contracts.dinheiro import Money
from contracts.pagamento import (
    CapacidadesDePagamento,
    Cobranca,
    CobrancaIlegivel,
    ConsultaDePagamento,
    EstadoDaCobranca,
    Estorno,
    ListagemDeCobrancas,
    MotivoDoEstorno,
    PedidoDeCobranca,
    PedidoDeEstorno,
    ProvedorDePagamento,
)
from contracts.pedido import EstadoDoPedido, PedidoRef


class ErroDePagamentos(Exception):
    """Uso errado do módulo. A transação de quem chama precisa ser desfeita."""


class ConfiguracaoDePagamentoAusente(ErroDePagamentos):
    """A empresa não publicou provedor, recebedor, prazo ou limite. Sem isso não se cobra."""


class CobrancaNaoPermitida(ErroDePagamentos):
    """Outra cobrança do pedido ainda pode receber, ou falta a prova de que a anterior acabou."""


class Situacao(StrEnum):
    """Onde a cobrança está, para este módulo.

    - ``pendente``: a intenção está gravada, e nada foi enviado por este banco.
    - ``incerta``: o envio foi admitido, e não se sabe o que houve.
    - ``emitida``: lida aberta no provedor.
    - ``recusada``: o provedor provou que não a criou.
    - ``fechada``: consultado, o provedor não recebeu nem recebe mais.
    - ``sem_desfecho``: venceu sem que o provedor respondesse, e ninguém viu o código Pix.
    - ``paga``: recebeu, mesmo que outro valor.
    - ``devolvida``: devolveu tudo.
    """

    PENDENTE = "pendente"
    INCERTA = "incerta"
    EMITIDA = "emitida"
    RECUSADA = "recusada"
    FECHADA = "fechada"
    SEM_DESFECHO = "sem_desfecho"
    PAGA = "paga"
    DEVOLVIDA = "devolvida"


PODEM_RECEBER = frozenset({Situacao.PENDENTE, Situacao.INCERTA, Situacao.EMITIDA})
ENCERRADAS = frozenset({Situacao.RECUSADA, Situacao.FECHADA, Situacao.SEM_DESFECHO})
COM_DINHEIRO = frozenset({Situacao.PAGA, Situacao.DEVOLVIDA})

SITUACAO_DA_LEITURA: Mapping[EstadoDaCobranca, Situacao] = {
    EstadoDaCobranca.ABERTA: Situacao.EMITIDA,
    EstadoDaCobranca.EXPIRADA: Situacao.FECHADA,
    EstadoDaCobranca.CANCELADA: Situacao.FECHADA,
    EstadoDaCobranca.PAGA: Situacao.PAGA,
    EstadoDaCobranca.ESTORNADA_EM_PARTE: Situacao.PAGA,
    EstadoDaCobranca.ESTORNADA: Situacao.DEVOLVIDA,
}

PEDIDO_ENCERRADO = frozenset(
    {EstadoDoPedido.CANCELADO, EstadoDoPedido.EXPIRADO, EstadoDoPedido.RECUSADO}
)
PEDIDO_PAGO = frozenset({EstadoDoPedido.PAGO, EstadoDoPedido.EM_PREPARO})


class LeituraDaPaga(StrEnum):
    """O que a última leitura diz da cobrança paga. Mesmos valores do tipo do kernel."""

    PAGA = "paga"
    DEVOLVIDA = "devolvida"
    CONTESTADA = "contestada"
    SEM_LEITURA = "sem_leitura"


@dataclass(frozen=True, slots=True)
class ResumoDasCobrancas:
    """As cobranças de um pedido, no formato da porta `ler_cobrancas` do kernel."""

    emitidas: Mapping[str, int]
    pode_receber: bool
    leitura: LeituraDaPaga


class EstadoDoPagamento(StrEnum):
    """O que a página ou a conversa pode dizer do pagamento de um pedido."""

    PREPARANDO = "preparando"
    ABERTO = "aberto"
    EM_CONFERENCIA = "em_conferencia"
    PAGO = "pago"
    ENCERRADO = "encerrado"


@dataclass(frozen=True, slots=True)
class PagamentoDoPedido:
    """`pix` e `expira_em` só existem em `aberto`."""

    estado: EstadoDoPagamento
    valor: Money
    pix: str | None = field(default=None, repr=False)
    expira_em: datetime | None = None


@dataclass(frozen=True, slots=True)
class DestinoDaCobranca:
    """O provedor e a conta recebedora da empresa. Ficam gravados na cobrança e no estorno."""

    provedor: str
    recebedor: str
    empresa: EmpresaRef


@dataclass(frozen=True, slots=True)
class Conexao:
    """As portas de um provedor para um recebedor, resolvidas fora de transação."""

    provedor: ProvedorDePagamento = field(repr=False)
    consulta: ConsultaDePagamento = field(repr=False)
    listagem: ListagemDeCobrancas | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class PoliticaDePagamento:
    """O que a empresa publicou. Nenhum campo tem valor padrão.

    - `teto_de_estorno`: por operação automática (ADR-63); `None` é nunca devolver sozinho.
    - `prazo_sem_solucao`: leitura que não resolve, ou cobrança vencida que ninguém fecha.
    - `prazo_do_preparo` e `prazo_do_preparo_para_o_operador`: pago sem preparo, contados do
      pagamento; o primeiro alerta a loja, e o segundo, quem opera.
    - `prazo_da_devolucao`: da devolução pedida até ela efetivar.
    - `prazo_da_excecao`: até a pessoa resolver.
    - `janela_do_pagamento_tardio`: por quanto tempo a cobrança encerrada continua sendo lida.
    - `intervalo_de_releitura`: entre leituras da cobrança encerrada ou paga.
    - `limite_de_cancelamentos`: pedidos de fechamento antes de só avisar uma pessoa.
    - `limite_de_tentativas`: cobranças por revisão. É também o que se busca no provedor antes de
      emitir: diminuí-lo com pedidos abertos encurta essa busca.
    """

    teto_de_estorno: Money | None
    prazo_sem_solucao: timedelta
    prazo_do_preparo: timedelta
    prazo_do_preparo_para_o_operador: timedelta
    prazo_da_devolucao: timedelta
    prazo_da_excecao: timedelta
    janela_do_pagamento_tardio: timedelta
    intervalo_de_releitura: timedelta
    limite_de_cancelamentos: int
    limite_de_tentativas: int

    def __post_init__(self) -> None:
        prazos = (
            self.prazo_sem_solucao,
            self.prazo_do_preparo,
            self.prazo_do_preparo_para_o_operador,
            self.prazo_da_devolucao,
            self.prazo_da_excecao,
            self.janela_do_pagamento_tardio,
            self.intervalo_de_releitura,
        )
        if min(prazos) <= timedelta():
            raise ValueError("prazos e janelas de pagamento devem ser positivos")
        if self.prazo_do_preparo_para_o_operador < self.prazo_do_preparo:
            raise ValueError("o alerta ao operador vem depois do da loja")
        if self.limite_de_cancelamentos < 1 or self.limite_de_tentativas < 1:
            raise ValueError("limites de pagamento devem ser positivos")
        if self.teto_de_estorno is not None and self.teto_de_estorno.centavos <= 0:
            raise ValueError("teto de estorno deve ser positivo, ou ausente")


class PublicoDoAviso(StrEnum):
    CLIENTE = "cliente"
    TITULAR = "titular"


class AssuntoDoAviso(StrEnum):
    EM_CONFERENCIA = "em_conferencia"
    ENCERRADO_SEM_COBRANCA = "encerrado_sem_cobranca"
    EMAIL_RECUSADO = "email_recusado"
    DEVOLUCAO_PEDIDA = "devolucao_pedida"
    DEVOLUCAO_CONCLUIDA = "devolucao_concluida"


@dataclass(frozen=True, slots=True)
class AvisoDaCobranca:
    """O que precisa ser dito, e a quem. Quem liga a porta escreve o texto e põe na outbox.

    `chave` é a mesma na repetição, para a outbox não mandar duas vezes.
    """

    publico: PublicoDoAviso
    assunto: AssuntoDoAviso
    pedido: PedidoRef
    chave: str


class MotivoDaExcecao(StrEnum):
    """Por que uma pessoa precisa agir. O valor é também o motivo do alerta.

    - ``devolucao``: há dinheiro a devolver fora do estorno automático da ADR-63.
    - ``valor_divergente``: pagaram outro valor.
    - ``pagamento_sem_registro``: pago, e o kernel não registrou.
    - ``cobranca_contestada``: o pagador abriu disputa.
    - ``devolvida_fora``: o provedor mostra devolução que não saiu daqui.
    - ``leitura_sem_solucao``: passou do prazo sem leitura que resolva.
    - ``cobranca_sem_desfecho``: encerrou sem resposta do provedor.
    - ``cobranca_sumiu``: já lida, o provedor deixou de achar.
    - ``cobranca_de_outro_aceite``: a nossa chave já cobra outro valor (banco restaurado).
    - ``cobranca_sem_par``: existe de um lado só.
    - ``pago_so_aqui``, ``pago_so_no_provedor`` e ``devolvido_so_no_provedor``: a conferência
      achou diferença.
    - ``cobranca_duplicada_no_provedor``: duas com a mesma chave ou do mesmo pedido.
    - ``cobranca_ilegivel``: item da lista que não se traduz.
    - ``provedor_sem_lista``: a conferência depende de uma pessoa.
    """

    DEVOLUCAO = "devolucao"
    VALOR_DIVERGENTE = "valor_divergente"
    PAGAMENTO_SEM_REGISTRO = "pagamento_sem_registro"
    COBRANCA_CONTESTADA = "cobranca_contestada"
    DEVOLVIDA_FORA = "devolvida_fora"
    LEITURA_SEM_SOLUCAO = "leitura_sem_solucao"
    COBRANCA_SEM_DESFECHO = "cobranca_sem_desfecho"
    COBRANCA_SUMIU = "cobranca_sumiu"
    COBRANCA_DE_OUTRO_ACEITE = "cobranca_de_outro_aceite"
    COBRANCA_SEM_PAR = "cobranca_sem_par"
    PAGO_SO_AQUI = "pago_so_aqui"
    PAGO_SO_NO_PROVEDOR = "pago_so_no_provedor"
    DEVOLVIDO_SO_NO_PROVEDOR = "devolvido_so_no_provedor"
    COBRANCA_DUPLICADA_NO_PROVEDOR = "cobranca_duplicada_no_provedor"
    COBRANCA_ILEGIVEL = "cobranca_ilegivel"
    PROVEDOR_SEM_LISTA = "provedor_sem_lista"


COM_DINHEIRO_A_DEVOLVER = frozenset(
    {
        MotivoDaExcecao.DEVOLUCAO,
        MotivoDaExcecao.VALOR_DIVERGENTE,
        MotivoDaExcecao.PAGAMENTO_SEM_REGISTRO,
    }
)
"""Fecham sozinhas quando o provedor mostra a devolução inteira."""


class DecisaoDaPessoa(StrEnum):
    """O que a pessoa viu no painel do provedor.

    - ``conferida``: viu e tratou. O estado segue o que o provedor disser.
    - ``nao_existe``: não há cobrança no provedor. Encerra a que nunca foi lida.
    """

    CONFERIDA = "conferida"
    NAO_EXISTE = "nao_existe"


@dataclass(frozen=True, slots=True)
class Excecao:
    """Sem dado pessoal.

    `visto`: o fato que a pessoa tem na tela, com valores pagos e devolvidos ou o código do erro.
    Volta igual em `resolver_excecao`. Nulo no caso que não depende de um fato do provedor.
    """

    id: UUID
    motivo: MotivoDaExcecao
    cobranca: UUID | None
    provedor: str
    recebedor: str
    id_externo: str | None
    aberta_em: datetime
    prazo: datetime | None
    responsavel: str | None
    visto: str | None = field(repr=False)


# --- Etapas --------------------------------------------------------------------------------------


class Modo(StrEnum):
    COBRAR = "cobrar"
    BUSCAR = "buscar"
    CONSULTAR = "consultar"
    CANCELAR = "cancelar"


class Falha(StrEnum):
    """Como uma etapa terminou sem leitura."""

    AUSENTE = "ausente"  # resposta conclusiva de que não existe
    NAO_ENVIADA = "nao_enviada"  # a busca antes de emitir não resolveu, e nada saiu
    INCERTA = "incerta"
    RECUSADA = "recusada"
    RECUSA_PASSAGEIRA = "recusa_passageira"
    CONTESTADA = "contestada"
    SUMIU = "sumiu"
    CONFLITO = "conflito"
    OUTRA_REVISAO = "outra_revisao"  # a de uma revisão antiga ainda vale; nada saiu


@dataclass(frozen=True, slots=True)
class Tentativa:
    """Uma chamada ao provedor, admitida e confirmada antes de sair.

    `chaves`: todas as que esta revisão pode já ter usado. `inedita`: nada saiu daqui antes, nem
    este banco foi restaurado; só então se emite num provedor que não busca pela nossa chave.
    `primeira`: esta é a primeira admissão de envio que o banco conhece. `esquecidas` e
    `chaves_antigas`: o que se lê antes de emitir, por id e por chave; as de outra revisão são
    fechadas, e nunca adotadas. No modo ``buscar``, `chaves_antigas` só vem depois de um envio sem
    resposta gravada, que pode ter fechado uma delas. `releituras`: a contagem na admissão; se
    subiu até a conclusão, alguém pediu uma leitura mais nova do que esta.
    """

    id: UUID
    admissao: UUID
    modo: Modo
    destino: DestinoDaCobranca
    chave: str
    chaves: tuple[str, ...] = ()
    inedita: bool = False
    externo: str | None = None
    primeira: bool = False
    esquecidas: tuple[str, ...] = ()
    esquecidas_antigas: tuple[str, ...] = ()
    chaves_antigas: tuple[str, ...] = ()
    releituras: int = 0
    pedido: PedidoDeCobranca | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class Resultado:
    """`antigas`: as de outra revisão deste pedido, como a etapa as leu por último."""

    leitura: Cobranca | None = field(default=None, repr=False)
    falha: Falha | None = None
    codigo: str | None = None
    enviada: bool = False
    cancela: bool = True
    antigas: tuple[Cobranca, ...] = field(default=(), repr=False)


class ModoDoEstorno(StrEnum):
    ESTORNAR = "estornar"
    CONSULTAR = "consultar"


@dataclass(frozen=True, slots=True)
class TentativaDeEstorno:
    """`outra_externo`: a cobrança que quitou o pedido, relida antes de devolver a duplicada.

    `em_duvida`: o pedido é anterior a uma restauração, que pode ter esquecido outro envio.
    """

    id: UUID
    admissao: UUID
    modo: ModoDoEstorno
    destino: DestinoDaCobranca
    inedita: bool
    pedido: PedidoDeEstorno = field(repr=False)
    em_duvida: bool = False
    outra_externo: str | None = None
    outro_destino: DestinoDaCobranca | None = None


class FalhaDoEstorno(StrEnum):
    AUSENTE = "ausente"
    NAO_ENVIADO = "nao_enviado"
    INCERTO = "incerto"
    RECUSADO = "recusado"  # não se devolve por aqui: vai a uma pessoa
    JA_DEVOLVIDA = "ja_devolvida"  # o provedor mostra a cobrança inteira devolvida


@dataclass(frozen=True, slots=True)
class ResultadoDoEstorno:
    leitura: Estorno | None = field(default=None, repr=False)
    falha: FalhaDoEstorno | None = None


# --- Regras puras --------------------------------------------------------------------------------


def chave_da_cobranca(pedido: PedidoRef, revisao: int, tentativa: int) -> str:
    """A mesma para a mesma conta, pedido, revisão e tentativa, também num banco restaurado.

    Mudar esta conta faz uma cobrança antiga deixar de ser achada, e outra sair no lugar.
    """
    if revisao < 1 or tentativa < 1:
        raise ValueError("revisão e tentativa começam em 1")
    return _derivar("cobranca", pedido.tenant_id, pedido.id, str(revisao), str(tentativa))


def chave_do_estorno(cobranca: str, motivo: MotivoDoEstorno) -> str:
    return _derivar("estorno", cobranca, motivo.value)


def _derivar(*partes: str) -> str:
    return str(uuid5(NAMESPACE_OID, "\x1f".join(("pagamentos", *partes))))


def ainda_vale(lida: Cobranca) -> bool:
    """Pode receber, ou guarda dinheiro do cliente. Só as outras não impedem cobrar de novo."""
    if lida.estado is EstadoDaCobranca.ABERTA:
        return True
    pago = 0 if lida.valor_pago is None else lida.valor_pago.centavos
    devolvido = 0 if lida.valor_estornado is None else lida.valor_estornado.centavos
    return pago > devolvido


def fato_da_cobranca(item: Cobranca | CobrancaIlegivel) -> str:
    """O que uma pessoa viu ao resolver. Só dinheiro novo, ou outro erro, é fato novo."""
    if isinstance(item, CobrancaIlegivel):
        return item.codigo
    pago = 0 if item.valor_pago is None else item.valor_pago.centavos
    devolvido = 0 if item.valor_estornado is None else item.valor_estornado.centavos
    return f"pago:{pago}:devolvido:{devolvido}"


def conferir_espera_do_pagamento(
    capacidades: CapacidadesDePagamento, espera: timedelta, *, folga: timedelta
) -> timedelta:
    """Para quem publica a configuração: o menor prazo de cobrança, com a folga.

    O tempo corre do aceite até o envio. Levanta `ValueError` se a espera publicada não o cobre ou
    passa do máximo do provedor.
    """
    if folga <= timedelta():
        raise ValueError("a folga do vencimento precisa ser positiva")
    minimo = (capacidades.validade_minima or timedelta()) + folga
    maximo = capacidades.validade_maxima
    if espera < minimo or (maximo is not None and espera > maximo):
        raise ValueError("a espera do pagamento não cabe no que o provedor aceita")
    return minimo


def leitura_da_paga(linha: Any) -> LeituraDaPaga:
    """De uma cobrança que recebeu ou que está em disputa."""
    if linha.contestada:
        return LeituraDaPaga.CONTESTADA
    if linha.situacao == Situacao.DEVOLVIDA or linha.devolvida_em_parte:
        return LeituraDaPaga.DEVOLVIDA
    if linha.situacao != Situacao.PAGA or linha.sem_solucao_desde is not None:
        return LeituraDaPaga.SEM_LEITURA
    return LeituraDaPaga.PAGA
