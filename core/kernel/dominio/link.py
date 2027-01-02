"""O link de pagamento: a referência assinada, as chaves dos comandos e o que a página mostra.

Regra pura (ADR-136). O link inteiro só existe na carga cifrada da outbox, no canal e, cifrado, no
registro dele. Quem o tem prova só a posse.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
from base64 import urlsafe_b64decode, urlsafe_b64encode
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated, NoReturn, final
from uuid import NAMESPACE_OID, UUID, uuid5

from pydantic import AwareDatetime, Field

from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import LojaRef
from contracts.dinheiro import Money
from contracts.modelo import ModeloImutavel, SemEntradaNoErro
from contracts.pagador import Pagador
from contracts.pedido import (
    AcaoDoPedido,
    AtorDoComando,
    ComandoDoPedido,
    EstadoDoPedido,
    ModalidadeDoPedido,
    MotivoDaNegativa,
    OrigemDoComando,
    PedidoRef,
    SituacaoDoPedido,
)
from core.base.api import MARCA_DO_LINK, TAMANHO_DO_CORPO

_FINALIDADE = b"fizzit/link-de-pagamento/v1\x00"
_PREFIXO_DA_CONTA = "conta-"
_ID_DA_CONTA = 17
_ALEATORIO = 23  # 184 bits; com a conta e a assinatura, 72 bytes, que não deixam sobra em base64
_ASSINATURA = 32
_FORMATO = re.compile(rf"{MARCA_DO_LINK}([A-Za-z0-9_-]{{{TAMANHO_DO_CORPO}}})")


# --- Referência ----------------------------------------------------------------------------------


@final
class ReferenciasDoLink:
    """Emite e confere links com um segredo só deles, nunca o do canal da equipe.

    A assinatura deixa saber a conta antes de abrir a sessão dela. Ela não autoriza: quem age
    confere no banco o resumo, a validade e a revogação. Opaco: sem segredo em `repr` nem pickle.
    """

    __slots__ = ("_segredo",)

    def __init__(self, segredo: bytes) -> None:
        if len(segredo) < 32:
            raise ValueError("o segredo do link precisa ter ao menos 32 bytes")
        self._segredo = segredo

    def emitir(self, conta: str) -> str:
        id_ = conta.removeprefix(_PREFIXO_DA_CONTA).encode()
        if not conta.startswith(_PREFIXO_DA_CONTA) or len(id_) != _ID_DA_CONTA:
            raise ValueError("só conta de cliente tem link de pagamento")
        dados = id_ + os.urandom(_ALEATORIO)
        return MARCA_DO_LINK + urlsafe_b64encode(dados + self._assinar(dados)).decode()

    def conta(self, referencia: str) -> str | None:
        """A conta do link, ou `None` se ele não saiu daqui exatamente assim."""
        partes = _FORMATO.fullmatch(referencia)
        if partes is None:
            return None
        bruto = urlsafe_b64decode(partes[1])
        dados, assinatura = bruto[:-_ASSINATURA], bruto[-_ASSINATURA:]
        if not hmac.compare_digest(self._assinar(dados), assinatura):
            return None
        return _PREFIXO_DA_CONTA + dados[:_ID_DA_CONTA].decode()

    def _assinar(self, dados: bytes) -> bytes:
        return hmac.digest(self._segredo, _FINALIDADE + dados, "sha256")

    def __repr__(self) -> str:
        return "<referências do link>"

    def __reduce__(self) -> NoReturn:
        raise TypeError("o segredo do link não se serializa")


def resumo_do_link(referencia: str) -> str:
    """O que as tabelas guardam no lugar do link."""
    return hashlib.sha256(referencia.encode()).hexdigest()


# --- Comando -------------------------------------------------------------------------------------


def chave_da_confirmacao(pedido: PedidoRef, revisao: int) -> str:
    """A chave de toda confirmação desta revisão, pelo link ou pela conversa: a primeira vale.

    Nasce só do pedido e da revisão, para o banco restaurado chegar à mesma. Mudar a conta daqui
    faria uma confirmação antiga valer de novo.
    """
    return str(uuid5(NAMESPACE_OID, f"confirmacao:{pedido.tenant_id}:{pedido.id}:{revisao}"))


def chave_da_correcao(pedido: PedidoRef, revisao: int, versao: int) -> str:
    """Uma por tentativa recusada: a correção aplicada muda a versão."""
    return str(uuid5(NAMESPACE_OID, f"correcao:{pedido.tenant_id}:{pedido.id}:{revisao}:{versao}"))


def comando_do_link(
    acao: AcaoDoPedido,
    pedido: PedidoRef,
    loja: LojaRef,
    *,
    revisao: int,
    versao: int,
    cliente: AtorDoComando,
    valida_ate: datetime,
    pagador: Pagador | None,
) -> ComandoDoPedido:
    """O comando de quem tocou na página. O ator é o cliente do pedido, e a origem diz que não se
    sabe se foi ele."""
    if acao is AcaoDoPedido.CONFIRMAR:
        chave = chave_da_confirmacao(pedido, revisao)
    else:
        chave = chave_da_correcao(pedido, revisao, versao)
    return ComandoDoPedido(
        acao=acao,
        chave=chave,
        pedido=pedido,
        loja=loja,
        revisao=revisao,
        versao_esperada=versao,
        valida_ate=valida_ate,
        ator=cliente,
        origem=OrigemDoComando.LINK,
        pagador=pagador,
    )


# --- O que a página mostra -----------------------------------------------------------------------

_INTERNA = classe(ClasseDeDado.INTERNA)
_PUBLICA = classe(ClasseDeDado.PUBLICA)
_FINANCEIRA = classe(ClasseDeDado.FINANCEIRA_FISCAL)


class EstadoDoPagamentoNaPagina(StrEnum):
    PREPARANDO = "preparando"
    ABERTO = "aberto"
    EM_CONFERENCIA = "em_conferencia"
    PAGO = "pago"
    ENCERRADO = "encerrado"


class PagamentoNaPagina(SemEntradaNoErro, ModeloImutavel):
    """`pix` e `expira_em` só existem em `aberto`."""

    estado: Annotated[EstadoDoPagamentoNaPagina, _INTERNA]
    pix: Annotated[str | None, Field(repr=False), _FINANCEIRA] = None
    expira_em: Annotated[AwareDatetime | None, _INTERNA] = None


class RespostaDaConfirmacao(StrEnum):
    """`esperando` só o atendimento muda; o relógio da página nunca."""

    ESPERANDO = "esperando"
    FEITO = "feito"
    NEGADO = "negado"
    VENCIDO = "vencido"


class Retorno(ModeloImutavel):
    """O que aconteceu com o último toque sobre o que a página mostra agora."""

    resposta: Annotated[RespostaDaConfirmacao, _INTERNA]
    motivo: Annotated[MotivoDaNegativa | None, _INTERNA] = None


class LinhaNaPagina(ModeloImutavel):
    nome: Annotated[str, _PUBLICA]
    variacao: Annotated[str | None, _PUBLICA] = None
    quantidade: Annotated[int, _INTERNA]
    total: Annotated[Money, _FINANCEIRA]


class ValorNaPagina(ModeloImutavel):
    """Um ajuste ou uma taxa."""

    nome: Annotated[str, _PUBLICA]
    valor: Annotated[Money, _FINANCEIRA]


class PaginaDoPedido(SemEntradaNoErro, ModeloImutavel):
    """Tudo o que a página mostra, já pronto. Nada do cliente entra aqui (ADR-136, item 3).

    - `recebedor`: o nome cadastral de quem recebe, para comparar com o do aplicativo do banco.
    - `revisao` e `versao`: vão no botão, e o toque só vale enquanto forem as vigentes.
    - `confirmacao` e `correcao`: o retorno do último toque sobre esta revisão e versão.
    """

    loja: Annotated[str, _PUBLICA]
    recebedor: Annotated[str, classe(ClasseDeDado.PESSOAL)]
    revisao: Annotated[int, _INTERNA]
    versao: Annotated[int, _INTERNA]
    estado: Annotated[EstadoDoPedido, _INTERNA]
    prazo: Annotated[AwareDatetime | None, _INTERNA]
    modalidade: Annotated[ModalidadeDoPedido, _INTERNA]
    destino_mudou: Annotated[bool, _INTERNA]
    linhas: Annotated[tuple[LinhaNaPagina, ...], _FINANCEIRA]
    ajustes: Annotated[tuple[ValorNaPagina, ...], _FINANCEIRA]
    taxas: Annotated[tuple[ValorNaPagina, ...], _FINANCEIRA]
    total: Annotated[Money, _FINANCEIRA]
    pagamento: Annotated[PagamentoNaPagina | None, _FINANCEIRA]
    exige_email: Annotated[bool, _INTERNA]
    pede_outro_email: Annotated[bool, _INTERNA]
    confirmacao: Annotated[Retorno | None, _INTERNA]
    correcao: Annotated[Retorno | None, _INTERNA]

    @property
    def aceita_toque(self) -> bool:
        return self.estado is EstadoDoPedido.RASCUNHO or self.pede_outro_email


@dataclass(frozen=True, slots=True)
class PaginaAberta:
    """`esperando`: há um toque sobre o que a página mostra, ainda sem resposta do atendimento."""

    pagina: PaginaDoPedido
    esperando: bool


class RespostaDoToque(StrEnum):
    """`registrado` e `ja_esperando` dizem que o pedido espera, nunca que está confirmado."""

    REGISTRADO = "registrado"
    JA_ESPERANDO = "ja_esperando"
    DESATUALIZADO = "desatualizado"
    EMAIL_AUSENTE = "email_ausente"
    NADA_A_CONFIRMAR = "nada_a_confirmar"
    LINK_INVALIDO = "link_invalido"


# --- Atendimento ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PoliticaDoLink:
    """O que a loja publicou. Sem valor padrão: sem ela, não há link nem confirmação.

    - `validade`: do link. Ele nunca vence antes do prazo do pedido e da cobrança.
    - `prazo_da_confirmacao`: quanto o toque pode esperar o atendimento antes de não valer mais.
    """

    validade: timedelta
    prazo_da_confirmacao: timedelta

    def __post_init__(self) -> None:
        if min(self.validade, self.prazo_da_confirmacao) <= timedelta():
            raise ValueError("prazos do link precisam ser positivos")


@dataclass(frozen=True, slots=True)
class LinkEnviado:
    """A mensagem está na outbox. `novo`: não havia link vivo para mandar de novo."""

    operacao: UUID
    valido_ate: datetime
    novo: bool


class MotivoDoLinkNegado(StrEnum):
    """`nao_encontrado` serve também a quem não é o cliente do pedido."""

    NAO_ENCONTRADO = "nao_encontrado"
    PEDIDO_ENCERRADO = "pedido_encerrado"
    CONTA_EM_RESTAURACAO = "conta_em_restauracao"
    CONFIGURACAO_AUSENTE = "configuracao_ausente"


@dataclass(frozen=True, slots=True)
class LinkNegado:
    motivo: MotivoDoLinkNegado


@dataclass(frozen=True, slots=True)
class AvisoDoLink:
    """O que a conversa diz na hora: alguém confirmou pelo link, quem recebe e como cancelar.

    `situacao.versao` é a do botão de cancelar. `chave`: repetir não manda outro aviso.
    """

    situacao: SituacaoDoPedido
    recebedor: str
    chave: str


@dataclass(frozen=True, slots=True)
class Atendimento:
    """`motivo` é um código: o de `MotivoDaNegativa` ou `LINK_INVALIDO`."""

    resposta: RespostaDaConfirmacao
    motivo: str | None = None


LINK_INVALIDO = "link_invalido"
