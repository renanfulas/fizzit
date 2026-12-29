"""Pedido: preço decomposto, revisão, comandos autenticados e consulta. Versão: v1.

Decisões: ADR-09 (preço decomposto), ADR-54 (atualização condicional), ADR-67 (aceite antes da
cobrança), ADR-69 (preço guardado na revisão), ADR-88 (consulta separada de comando), ADR-90
(preparo e repetição), ADR-91 (referência do comando), ADR-122 (estados e regras do v1) e ADR-136
(confirmação pelo link de pagamento).

- **A revisão é o que o cliente vê e confirma.** O valor exibido sai dela, nunca do modelo. Editar
  cria outra revisão, calculada de novo pelo catálogo vigente.
- **Todo comando diz sobre o quê decide:** conta, loja, pedido, revisão, versão do estado que a
  pessoa viu e validade. A versão atual nunca é lida só para preencher o comando.
- **Recibo não é autorização.** Repetir devolve o recibo antigo e o estado de agora, sem executar;
  só ``ComandoAplicado.atual`` diz o que vale.
- **Sem prazo no contrato.** Validade da revisão, prazo de aceite e prazo de pagamento são
  configuração publicada da loja (ADR-119). Sem ela, a resposta é ``configuracao_ausente``.
- **O link prova só a posse.** Confirmação que vem por ele fica marcada no recibo. O e-mail do
  pagador é dado pessoal: entra só no comando e não sai em resultado, ``repr``, erro nem log.
- **Resultado esperado é valor de retorno;** exceção (``ErroDePedido``) é uso errado.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Any, Literal, Protocol, Self, runtime_checkable

from pydantic import AwareDatetime, ConfigDict, Field, model_validator

from contracts.catalogo import EscopoDoCatalogo, NomeDeCatalogo, PrecoDeCatalogo, VersaoDoCatalogo
from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import IdOpaco, LojaRef, _Referencia
from contracts.dinheiro import Money
from contracts.modelo import ModeloImutavel, SemEntradaNoErro
from contracts.pagador import Pagador
from contracts.reconciliacao import IdDoDestinatario

LIMITE_DE_LINHAS = 50
"""Itens distintos de um pedido; cabe numa chamada a ``ConsultaDeCatalogo.obter``. Versão: v1."""

_SEM_ENTRADA_NO_ERRO = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

Quantidade = Annotated[int, Field(strict=True, ge=1, le=999)]
"""Unidades de um item. Versão: v1."""

NumeroDaRevisao = Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)]
"""Revisão do pedido: começa em 1 e só cresce. Versão: v1."""

VersaoDoEstado = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
"""Versão do estado do pedido: soma um a cada revisão e a cada transição. Versão: v1."""


class ErroDePedido(Exception):
    """Base dos erros do contrato de pedido v1. A mensagem nunca carrega conteúdo do pedido."""


class ChaveDeComandoReutilizada(ErroDePedido):
    """A chave já foi usada nesta conta com outro comando. Nada mudou."""


class PedidoRef(_Referencia):
    """Referência a um pedido da conta, do rascunho ao fim. Versão: v1."""

    tipo: Annotated[Literal["pedido"], classe(ClasseDeDado.PUBLICA)] = "pedido"


# ---------------------------------------------------------------------------------------------
# Preço decomposto
# ---------------------------------------------------------------------------------------------


class TipoDeOrigem(StrEnum):
    """De que cadastro da loja saiu um valor. Versão: v1."""

    CATALOGO = "catalogo"
    PROMOCAO = "promocao"
    CUPOM = "cupom"
    CONVENIO = "convenio"
    PRECO_POR_CANAL = "preco_por_canal"
    TABELA_DE_TAXA = "tabela_de_taxa"


class OrigemDoValor(ModeloImutavel):
    """O registro e a versão de que o valor saiu. Versão: v1.

    ``id`` é o do item, da promoção ou da faixa da tabela; ``versao`` é a publicada na hora do
    cálculo. O modelo e a planilha do cliente nunca são origem.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[TipoDeOrigem, classe(ClasseDeDado.INTERNA)]
    id: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    versao: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]


class LinhaDePreco(ModeloImutavel):
    """Um item do pedido, com o preço cheio do catálogo. Versão: v1.

    A variação, quando existe, vem junto do nome e do preço da mesma versão comercial.
    Revisões anteriores ao campo continuam legíveis com `variacao=None`.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    item: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    nome: Annotated[NomeDeCatalogo, classe(ClasseDeDado.PUBLICA)]
    variacao: Annotated[NomeDeCatalogo | None, classe(ClasseDeDado.PUBLICA)] = None
    quantidade: Annotated[Quantidade, classe(ClasseDeDado.INTERNA)]
    unitario: Annotated[PrecoDeCatalogo, classe(ClasseDeDado.FINANCEIRA_FISCAL)]
    origem: Annotated[OrigemDoValor, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _do_catalogo(self) -> Self:
        if self.origem.tipo is not TipoDeOrigem.CATALOGO or self.origem.id != self.item:
            raise ValueError("preço de linha vem do próprio item no catálogo")
        return self

    @property
    def total(self) -> Money:
        """Preço unitário vezes quantidade."""
        return Money(centavos=self.unitario.centavos * self.quantidade, moeda=self.unitario.moeda)


class AjusteDePreco(ModeloImutavel):
    """Desconto (negativo) ou acréscimo (positivo) sobre as linhas; nunca zero. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    nome: Annotated[NomeDeCatalogo, classe(ClasseDeDado.PUBLICA)]
    valor: Annotated[Money, classe(ClasseDeDado.FINANCEIRA_FISCAL)]
    origem: Annotated[OrigemDoValor, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        if self.valor.centavos == 0:
            raise ValueError("ajuste sem valor")
        if self.origem.tipo in (TipoDeOrigem.CATALOGO, TipoDeOrigem.TABELA_DE_TAXA):
            raise ValueError("origem que não é de ajuste")
        return self


class TipoDeTaxa(StrEnum):
    """O que a taxa cobra. Versão: v1."""

    ENTREGA = "entrega"
    SERVICO = "servico"


class TaxaDePreco(ModeloImutavel):
    """Taxa da tabela da loja. Zero é taxa grátis declarada, com origem. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[TipoDeTaxa, classe(ClasseDeDado.INTERNA)]
    nome: Annotated[NomeDeCatalogo, classe(ClasseDeDado.PUBLICA)]
    valor: Annotated[Money, classe(ClasseDeDado.FINANCEIRA_FISCAL)]
    origem: Annotated[OrigemDoValor, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        if self.valor.centavos < 0:
            raise ValueError("taxa negativa: use um ajuste")
        if self.origem.tipo is not TipoDeOrigem.TABELA_DE_TAXA:
            raise ValueError("taxa vem da tabela de taxa da loja")
        return self


class PrecoDecomposto(ModeloImutavel):
    """Linhas, ajustes, taxas e o total que é a soma exata deles. Versão: v1.

    Levanta ``ValidationError`` se o total não é a soma, se fica negativo, se há moedas diferentes
    ou se um item ou um tipo de taxa se repete. ``compor`` calcula o total.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    linhas: Annotated[
        tuple[LinhaDePreco, ...],
        Field(min_length=1, max_length=LIMITE_DE_LINHAS),
        classe(ClasseDeDado.FINANCEIRA_FISCAL),
    ]
    ajustes: Annotated[
        tuple[AjusteDePreco, ...], Field(max_length=20), classe(ClasseDeDado.FINANCEIRA_FISCAL)
    ] = ()
    taxas: Annotated[tuple[TaxaDePreco, ...], classe(ClasseDeDado.FINANCEIRA_FISCAL)] = ()
    total: Annotated[Money, classe(ClasseDeDado.FINANCEIRA_FISCAL)]

    @model_validator(mode="after")
    def _soma_exata(self) -> Self:
        if len({linha.item for linha in self.linhas}) != len(self.linhas):
            raise ValueError("item repetido: some as quantidades")
        if len({taxa.tipo for taxa in self.taxas}) != len(self.taxas):
            raise ValueError("tipo de taxa repetido")
        if _somar(self.linhas, self.ajustes, self.taxas) != self.total:
            raise ValueError("total diferente da soma")
        if self.total.centavos < 0:
            raise ValueError("total negativo")
        return self

    @classmethod
    def compor(
        cls,
        linhas: tuple[LinhaDePreco, ...],
        ajustes: tuple[AjusteDePreco, ...] = (),
        taxas: tuple[TaxaDePreco, ...] = (),
    ) -> Self:
        """Monta o preço com o total calculado. Mesmos erros do construtor."""
        if not linhas:
            raise ValueError("pedido sem linha")
        total = _somar(linhas, ajustes, taxas)
        return cls(linhas=linhas, ajustes=ajustes, taxas=taxas, total=total)


def _somar(
    linhas: tuple[LinhaDePreco, ...],
    ajustes: tuple[AjusteDePreco, ...],
    taxas: tuple[TaxaDePreco, ...],
) -> Money:
    soma = Money.zero(linhas[0].unitario.moeda)
    for linha in linhas:
        soma = soma.somar(linha.total)
    for ajuste in ajustes:
        soma = soma.somar(ajuste.valor)
    for taxa in taxas:
        soma = soma.somar(taxa.valor)
    return soma


# ---------------------------------------------------------------------------------------------
# Estados e ações
# ---------------------------------------------------------------------------------------------


class EstadoDoPedido(StrEnum):
    """Onde o pedido está. Versão: v1.

    - ``rascunho``: a revisão vigente espera a confirmação do cliente.
    - ``aguardando_aceite``: confirmada, com reserva; espera a loja. Nada é cobrado.
    - ``aceito``: a loja aceitou; a cobrança pode existir. Não prepare.
    - ``pago``: pagamento conferido no provedor; espera ``iniciar_preparo``.
    - ``em_preparo``: a equipe começou. O que vem depois entra com a fase que o consumir.
    - ``recusado``, ``expirado`` e ``cancelado``: fim; nunca reabrem.
    """

    RASCUNHO = "rascunho"
    AGUARDANDO_ACEITE = "aguardando_aceite"
    ACEITO = "aceito"
    PAGO = "pago"
    EM_PREPARO = "em_preparo"
    RECUSADO = "recusado"
    EXPIRADO = "expirado"
    CANCELADO = "cancelado"


class AcaoDoPedido(StrEnum):
    """O que um comando faz. Versão: v1."""

    CONFIRMAR = "confirmar"
    ACEITAR = "aceitar"
    RECUSAR = "recusar"
    REGISTRAR_PAGAMENTO = "registrar_pagamento"
    INICIAR_PREPARO = "iniciar_preparo"
    CANCELAR = "cancelar"
    EXPIRAR = "expirar"
    CORRIGIR_EMAIL = "corrigir_email"


_E = EstadoDoPedido
_A = AcaoDoPedido

TRANSICOES: Mapping[tuple[EstadoDoPedido, AcaoDoPedido], EstadoDoPedido] = MappingProxyType(
    {
        (_E.RASCUNHO, _A.CONFIRMAR): _E.AGUARDANDO_ACEITE,
        (_E.AGUARDANDO_ACEITE, _A.ACEITAR): _E.ACEITO,
        (_E.AGUARDANDO_ACEITE, _A.RECUSAR): _E.RECUSADO,
        (_E.AGUARDANDO_ACEITE, _A.EXPIRAR): _E.EXPIRADO,
        (_E.ACEITO, _A.REGISTRAR_PAGAMENTO): _E.PAGO,
        (_E.ACEITO, _A.EXPIRAR): _E.EXPIRADO,
        (_E.ACEITO, _A.CORRIGIR_EMAIL): _E.ACEITO,
        (_E.PAGO, _A.INICIAR_PREPARO): _E.EM_PREPARO,
        (_E.RASCUNHO, _A.CANCELAR): _E.CANCELADO,
        (_E.AGUARDANDO_ACEITE, _A.CANCELAR): _E.CANCELADO,
        (_E.ACEITO, _A.CANCELAR): _E.CANCELADO,
        (_E.PAGO, _A.CANCELAR): _E.CANCELADO,
        (_E.EM_PREPARO, _A.CANCELAR): _E.CANCELADO,
    }
)
"""As únicas transições que existem: estado e ação dão o estado seguinte. Versão: v1.

``corrigir_email`` fica no mesmo estado: soma um à versão e não renova o prazo.
"""

ESTADOS_COM_PRAZO = frozenset({_E.RASCUNHO, _E.AGUARDANDO_ACEITE, _E.ACEITO})
"""Estados em que o pedido espera alguém até um prazo publicado pela loja. Versão: v1."""

ESTADOS_ABERTOS = frozenset({_E.AGUARDANDO_ACEITE, _E.ACEITO})
"""Confirmados e ainda não pagos, que prendem reserva: os que contam no limite. Versão: v1."""

ESTADOS_EDITAVEIS = frozenset({_E.RASCUNHO, _E.AGUARDANDO_ACEITE})
"""Estados em que ``revisar`` cria outra revisão: antes de poder haver cobrança. Versão: v1."""

ESTADOS_COM_PAGAMENTO = frozenset({_E.PAGO, _E.EM_PREPARO})
"""Estados em que só a equipe cancela, porque há dinheiro a devolver. Versão: v1."""


class TipoDeAtor(StrEnum):
    """Quem age. Versão: v1. ``rotina`` é o próprio servidor (prazo, pagamento consultado)."""

    CLIENTE = "cliente"
    EQUIPE = "equipe"
    ROTINA = "rotina"


ATORES: Mapping[AcaoDoPedido, frozenset[TipoDeAtor]] = MappingProxyType(
    {
        _A.CONFIRMAR: frozenset({TipoDeAtor.CLIENTE}),
        _A.ACEITAR: frozenset({TipoDeAtor.EQUIPE}),
        _A.RECUSAR: frozenset({TipoDeAtor.EQUIPE}),
        _A.REGISTRAR_PAGAMENTO: frozenset({TipoDeAtor.ROTINA}),
        _A.INICIAR_PREPARO: frozenset({TipoDeAtor.EQUIPE}),
        _A.CANCELAR: frozenset({TipoDeAtor.CLIENTE, TipoDeAtor.EQUIPE}),
        _A.EXPIRAR: frozenset({TipoDeAtor.ROTINA}),
        _A.CORRIGIR_EMAIL: frozenset({TipoDeAtor.CLIENTE}),
    }
)
"""Que tipo de ator pode pedir cada ação. O crachá é conferido à parte, no servidor. Versão: v1."""


class OrigemDoComando(StrEnum):
    """Por onde o cliente agiu. Versão: v1.

    - ``conversa``: botão na própria conversa.
    - ``link``: página de pagamento. Prova só que alguém tinha o link, que pode ser encaminhado:
      ``ator`` é o cliente do pedido, e não se sabe se foi ele quem tocou (ADR-136).

    É constante do ponto de entrada no servidor: quem executa o que a página gravou manda sempre
    ``link``, e o botão da conversa, ``conversa``. Nunca é lida do formulário nem do pedido de
    confirmação que a página grava: quem os forja escolheria o que o recibo diz.
    """

    CONVERSA = "conversa"
    LINK = "link"


ACOES_COM_ORIGEM = frozenset({_A.CONFIRMAR, _A.CORRIGIR_EMAIL})
"""Ações que dizem a origem e podem levar o pagador. Versão: v1."""


class AtorDoComando(ModeloImutavel):
    """Identidade já autenticada por quem recebeu o comando. Versão: v1.

    ``id`` é o id opaco do contato, da pessoa da equipe ou da rotina na conta; nunca telefone.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[TipoDeAtor, classe(ClasseDeDado.INTERNA)]
    id: Annotated[IdDoDestinatario, classe(ClasseDeDado.INTERNA)]


# ---------------------------------------------------------------------------------------------
# Revisão
# ---------------------------------------------------------------------------------------------


class ModalidadeDoPedido(StrEnum):
    """Como o cliente recebe o pedido. Versão: v1."""

    RETIRADA = "retirada"
    ENTREGA = "entrega"


class ItemPedido(ModeloImutavel):
    """Um item escolhido e a quantidade; o preço é do servidor. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    item: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    quantidade: Annotated[Quantidade, classe(ClasseDeDado.INTERNA)]


def _conferir_destino(modalidade: ModalidadeDoPedido, destino: str | None) -> None:
    if (modalidade is ModalidadeDoPedido.ENTREGA) != (destino is not None):
        raise ValueError("destino existe se e só se a modalidade é entrega")


class PedidoDeRevisao(ModeloImutavel):
    """Comando que cria a primeira revisão de um pedido ou a seguinte. Versão: v1.

    - ``pedido``: id gerado por quem chama; ``versao_esperada`` ``None`` quer dizer pedido novo.
    - ``destino``: id opaco de um endereço já guardado e cifrado, que não muda depois; o endereço
      em si não trafega aqui.
    - Não há campo para preço, desconto, taxa, prazo nem texto livre: observação de item precisa
      de uma pessoa no v1 (ADR-122).
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    chave: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    pedido: Annotated[PedidoRef, classe(ClasseDeDado.INTERNA)]
    escopo: Annotated[EscopoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    cliente: Annotated[IdDoDestinatario, classe(ClasseDeDado.INTERNA)]
    itens: Annotated[
        tuple[ItemPedido, ...],
        Field(min_length=1, max_length=LIMITE_DE_LINHAS),
        classe(ClasseDeDado.INTERNA),
    ]
    modalidade: Annotated[ModalidadeDoPedido, classe(ClasseDeDado.INTERNA)]
    destino: Annotated[IdDoDestinatario | None, classe(ClasseDeDado.INTERNA)] = None
    versao_esperada: Annotated[VersaoDoEstado | None, classe(ClasseDeDado.INTERNA)]
    valida_ate: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]
    ator: Annotated[AtorDoComando, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        if self.pedido.tenant_id != self.escopo.tenant_id:
            raise ValueError("pedido e loja são de contas diferentes")
        if len({item.item for item in self.itens}) != len(self.itens):
            raise ValueError("item repetido: some as quantidades")
        if self.ator.tipo is TipoDeAtor.CLIENTE and self.ator.id != self.cliente:
            raise ValueError("cliente só revisa o próprio pedido")
        if self.ator.tipo is TipoDeAtor.ROTINA:
            raise ValueError("revisão é pedida por cliente ou equipe")
        _conferir_destino(self.modalidade, self.destino)
        return self


class RevisaoDoPedido(ModeloImutavel):
    """Fotografia comercial imutável: o que se mostra, se confirma e se cobra. Versão: v1.

    - ``versao``: a do estado logo depois de criada. É a ``versao_esperada`` do botão de confirmar
      desta revisão.
    - ``valida_ate``: até quando o preço vale para confirmar, pela configuração da loja.
    - Pedido de entrega tem sempre a taxa de entrega, mesmo que zero; o de retirada, nunca.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    pedido: Annotated[PedidoRef, classe(ClasseDeDado.INTERNA)]
    revisao: Annotated[NumeroDaRevisao, classe(ClasseDeDado.INTERNA)]
    versao: Annotated[VersaoDoEstado, classe(ClasseDeDado.INTERNA)]
    escopo: Annotated[EscopoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    cliente: Annotated[IdDoDestinatario, classe(ClasseDeDado.INTERNA)]
    modalidade: Annotated[ModalidadeDoPedido, classe(ClasseDeDado.INTERNA)]
    destino: Annotated[IdDoDestinatario | None, classe(ClasseDeDado.INTERNA)] = None
    preco: Annotated[PrecoDecomposto, classe(ClasseDeDado.FINANCEIRA_FISCAL)]
    versao_do_catalogo: Annotated[VersaoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    versao_da_configuracao: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    criada_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]
    valida_ate: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        if self.pedido.tenant_id != self.escopo.tenant_id:
            raise ValueError("pedido e loja são de contas diferentes")
        if self.valida_ate <= self.criada_em:
            raise ValueError("revisão sem validade")
        _conferir_destino(self.modalidade, self.destino)
        com_taxa = any(taxa.tipo is TipoDeTaxa.ENTREGA for taxa in self.preco.taxas)
        if com_taxa != (self.modalidade is ModalidadeDoPedido.ENTREGA):
            raise ValueError("taxa de entrega existe se e só se a modalidade é entrega")
        return self


# ---------------------------------------------------------------------------------------------
# Comando e resultado
# ---------------------------------------------------------------------------------------------


class PagamentoConferido(ModeloImutavel):
    """Pagamento que o servidor consultou no provedor, nunca o que um aviso disse. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    cobranca: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    valor: Annotated[Money, classe(ClasseDeDado.FINANCEIRA_FISCAL)]


class ComandoDoPedido(SemEntradaNoErro, ModeloImutavel):
    """Uma ação sobre um pedido, com tudo o que ela pressupõe. Versão: v1.

    - ``chave``: idempotência, única por conta e fixa entre as repetições do mesmo toque.
    - ``versao_esperada``: a do estado que a pessoa viu, gravada quando o botão foi montado.
    - ``valida_ate``: fim da validade da referência; nesse instante ela já não vale.
    - ``pagamento``: só em ``registrar_pagamento``.
    - ``origem``: só em ``ACOES_COM_ORIGEM``. ``None`` é de quem não a informa, como todo comando
      anterior ao campo.
    - ``pagador``: dado pessoal, só com origem ``link``: o e-mail se digita na página, nunca na
      conversa. Obrigatório em ``corrigir_email``.

    No link, ``valida_ate`` é a validade do próprio link. Quem monta o comando já autenticou o ator,
    ou conferiu o link, e verificou a referência (ADR-91, ADR-136). Ação que o tipo de ator não pode
    pedir levanta ``ValidationError``.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    acao: Annotated[AcaoDoPedido, classe(ClasseDeDado.INTERNA)]
    chave: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    pedido: Annotated[PedidoRef, classe(ClasseDeDado.INTERNA)]
    loja: Annotated[LojaRef, classe(ClasseDeDado.INTERNA)]
    revisao: Annotated[NumeroDaRevisao, classe(ClasseDeDado.INTERNA)]
    versao_esperada: Annotated[VersaoDoEstado, classe(ClasseDeDado.INTERNA)]
    valida_ate: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]
    ator: Annotated[AtorDoComando, classe(ClasseDeDado.INTERNA)]
    pagamento: Annotated[PagamentoConferido | None, classe(ClasseDeDado.FINANCEIRA_FISCAL)] = None
    origem: Annotated[OrigemDoComando | None, classe(ClasseDeDado.INTERNA)] = None
    pagador: Annotated[Pagador | None, Field(repr=False), classe(ClasseDeDado.PESSOAL)] = None

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        if self.pedido.tenant_id != self.loja.tenant_id:
            raise ValueError("pedido e loja são de contas diferentes")
        if self.ator.tipo not in ATORES[self.acao]:
            raise ValueError("ação não permitida a este tipo de ator")
        if (self.acao is AcaoDoPedido.REGISTRAR_PAGAMENTO) != (self.pagamento is not None):
            raise ValueError("pagamento existe se e só se a ação é registrar_pagamento")
        if self.origem is not None and self.acao not in ACOES_COM_ORIGEM:
            raise ValueError("origem não existe nesta ação")
        if self.pagador is not None and self.origem is not OrigemDoComando.LINK:
            raise ValueError("pagador só vem pelo link")
        if self.acao is AcaoDoPedido.CORRIGIR_EMAIL and self.pagador is None:
            raise ValueError("correção sem pagador")
        return self

    def para_comparar(self) -> dict[str, Any]:
        """O que faz deste comando o mesmo de antes, em JSON e sem dado pessoal.

        É o que se guarda junto da chave: chave igual com resultado igual aqui é repetição. O
        pagador nunca entra. Em ``ACOES_COM_ORIGEM``, a origem e a validade também não: dois
        toques, duas pessoas, ou a conversa e o link são a mesma confirmação, e vale a primeira.
        Nas outras ações é o JSON do comando como era antes de ``origem`` e ``pagador`` existirem:
        o que já foi guardado continua comparável.
        """
        fora = {"pagador", "origem"}
        if self.acao in ACOES_COM_ORIGEM:
            fora.add("valida_ate")
        return self.model_dump(mode="json", exclude=fora)


class SituacaoDoPedido(ModeloImutavel):
    """O estado de agora. Sem dado pessoal nem valor: pode ir a log e trace. Versão: v1.

    ``prazo`` é até quando o estado espera; existe só em ``ESTADOS_COM_PRAZO``. No rascunho, é a
    validade da revisão vigente.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    pedido: Annotated[PedidoRef, classe(ClasseDeDado.INTERNA)]
    loja: Annotated[LojaRef, classe(ClasseDeDado.INTERNA)]
    revisao: Annotated[NumeroDaRevisao, classe(ClasseDeDado.INTERNA)]
    estado: Annotated[EstadoDoPedido, classe(ClasseDeDado.INTERNA)]
    versao: Annotated[VersaoDoEstado, classe(ClasseDeDado.INTERNA)]
    prazo: Annotated[AwareDatetime | None, classe(ClasseDeDado.INTERNA)] = None
    atualizado_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        if self.pedido.tenant_id != self.loja.tenant_id:
            raise ValueError("pedido e loja são de contas diferentes")
        if (self.prazo is not None) != (self.estado in ESTADOS_COM_PRAZO):
            raise ValueError("prazo existe se e só se o estado espera alguém")
        return self


class ReciboDoComando(ModeloImutavel):
    """O que um comando fez, uma vez, naquela hora. É história, não autorização. Versão: v1.

    ``origem`` é a do comando que valeu: ``link`` diz que a confirmação não prova quem tocou. Recibo
    anterior ao campo, ou de comando sem origem, tem ``None``. O recibo nunca diz quem é o pagador.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    chave: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    acao: Annotated[AcaoDoPedido, classe(ClasseDeDado.INTERNA)]
    pedido: Annotated[PedidoRef, classe(ClasseDeDado.INTERNA)]
    revisao: Annotated[NumeroDaRevisao, classe(ClasseDeDado.INTERNA)]
    de: Annotated[EstadoDoPedido, classe(ClasseDeDado.INTERNA)]
    para: Annotated[EstadoDoPedido, classe(ClasseDeDado.INTERNA)]
    versao: Annotated[VersaoDoEstado, classe(ClasseDeDado.INTERNA)]
    ator: Annotated[AtorDoComando, classe(ClasseDeDado.INTERNA)]
    aplicado_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]
    origem: Annotated[OrigemDoComando | None, classe(ClasseDeDado.INTERNA)] = None

    @model_validator(mode="after")
    def _transicao_existe(self) -> Self:
        if TRANSICOES.get((self.de, self.acao)) is not self.para:
            raise ValueError("transição que não existe")
        if self.origem is not None and self.acao not in ACOES_COM_ORIGEM:
            raise ValueError("origem não existe nesta ação")
        return self


def _conferir_atual(
    pedido: PedidoRef, versao: int, atual: SituacaoDoPedido, *, repetido: bool
) -> None:
    if atual.pedido != pedido:
        raise ValueError("estado de outro pedido")
    if atual.versao < versao or (not repetido and atual.versao != versao):
        raise ValueError("estado atual incompatível com o recibo")


class ComandoAplicado(ModeloImutavel):
    """O comando valeu, agora ou antes. Versão: v1.

    ``repetido``: esta chave já tinha sido aplicada, e nada foi executado de novo. O que mostrar e
    o que fazer sai de ``atual``: um recibo de preparo num pedido depois cancelado não autoriza
    preparar.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["aplicado"], classe(ClasseDeDado.PUBLICA)] = "aplicado"
    recibo: Annotated[ReciboDoComando, classe(ClasseDeDado.INTERNA)]
    atual: Annotated[SituacaoDoPedido, classe(ClasseDeDado.INTERNA)]
    repetido: Annotated[bool, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        _conferir_atual(self.recibo.pedido, self.recibo.versao, self.atual, repetido=self.repetido)
        if not self.repetido and self.atual.estado is not self.recibo.para:
            raise ValueError("estado atual incompatível com o recibo")
        return self


class RevisaoCriada(ModeloImutavel):
    """A revisão gravada e o estado de agora. ``repetido`` como em ``ComandoAplicado``. Versão: v1.

    Na repetição, ``revisao`` é a que aquela chave criou e pode não ser mais a vigente.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["revisao_criada"], classe(ClasseDeDado.PUBLICA)] = "revisao_criada"
    revisao: Annotated[RevisaoDoPedido, classe(ClasseDeDado.FINANCEIRA_FISCAL)]
    atual: Annotated[SituacaoDoPedido, classe(ClasseDeDado.INTERNA)]
    repetido: Annotated[bool, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        r = self.revisao
        _conferir_atual(r.pedido, r.versao, self.atual, repetido=self.repetido)
        if not self.repetido and self.atual.estado is not EstadoDoPedido.RASCUNHO:
            raise ValueError("revisão recém-criada deixa o pedido em rascunho")
        return self


class MotivoDaNegativa(StrEnum):
    """Por que o comando não valeu. Versão: v1. Conferidos nesta ordem.

    - ``nao_encontrado``: não há esse pedido nesta conta e loja, ou é de outro cliente. Um pedido
      de outra conta dá a mesma resposta.
    - ``nao_autorizado``: a identidade não tem crachá ou escopo agora, mesmo que já tenha tido.
    - ``comando_vencido``: passou de ``valida_ate``.
    - ``revisao_obsoleta`` e ``versao_obsoleta``: o pedido mudou desde o que a pessoa viu.
    - ``estado_nao_permite``: a ação não existe neste estado.
    - ``exige_equipe``: o cliente quer cancelar um pedido já pago; uma pessoa da loja decide.
    - ``prazo_vencido``: confirmação, aceite ou correção de e-mail depois do prazo, ou correção sem
      tempo para o vencimento mínimo que o provedor aceita.
    - ``prazo_nao_venceu``: ``expirar`` antes da hora.
    - ``cobranca_aberta``: ``expirar`` com cobrança que o provedor ainda pode receber (ADR-51).
    - ``cobranca_divergente``: a cobrança conferida não foi emitida para este pedido e esta revisão,
      ou já quitou outro pedido.
    - ``valor_divergente``: o valor pago não é o total da revisão.
    - ``cobranca_devolvida``, ``cobranca_contestada`` e ``cobranca_sem_leitura``: só em
      ``iniciar_preparo``. A última leitura da cobrança paga mostra devolução, mesmo em parte, ou
      disputa, ou nenhuma leitura resolve o que ela é agora.
    - ``correcao_nao_pedida``: o provedor não recusou o e-mail vigente.
    - ``configuracao_ausente``: a loja não publicou prazo, taxa ou limite que a ação exige.
    - ``destino_nao_atendido``: a loja não entrega nesse destino.
    - ``destino_nao_mostrado``: pedido de entrega cujo endereço, nesta revisão, a conversa ainda não
      mostrou ao cliente. Só conta o envio efetivado no canal, com o endereço desta revisão, na
      conversa deste cliente. Enfileirado, recusado ou de resultado desconhecido não conta, nem o de
      outra revisão ou de outra conversa.
    - ``email_ausente``: o provedor exige o e-mail do pagador, e a confirmação veio sem ele.
    - ``limite_do_cliente`` e ``limite_da_loja``: já há nesta loja, do cliente ou de todos, o máximo
      publicado de pedidos em ``ESTADOS_ABERTOS``.
    - ``limite_de_correcoes``: o pedido já usou o máximo publicado de correções de e-mail.
    - ``indisponivel``: item fora do catálogo, esgotado ou sem reserva, ou loja pausada ou fechada.
    """

    NAO_ENCONTRADO = "nao_encontrado"
    NAO_AUTORIZADO = "nao_autorizado"
    COMANDO_VENCIDO = "comando_vencido"
    REVISAO_OBSOLETA = "revisao_obsoleta"
    VERSAO_OBSOLETA = "versao_obsoleta"
    ESTADO_NAO_PERMITE = "estado_nao_permite"
    EXIGE_EQUIPE = "exige_equipe"
    PRAZO_VENCIDO = "prazo_vencido"
    PRAZO_NAO_VENCEU = "prazo_nao_venceu"
    COBRANCA_ABERTA = "cobranca_aberta"
    COBRANCA_DIVERGENTE = "cobranca_divergente"
    VALOR_DIVERGENTE = "valor_divergente"
    COBRANCA_DEVOLVIDA = "cobranca_devolvida"
    COBRANCA_CONTESTADA = "cobranca_contestada"
    COBRANCA_SEM_LEITURA = "cobranca_sem_leitura"
    CORRECAO_NAO_PEDIDA = "correcao_nao_pedida"
    CONFIGURACAO_AUSENTE = "configuracao_ausente"
    DESTINO_NAO_ATENDIDO = "destino_nao_atendido"
    DESTINO_NAO_MOSTRADO = "destino_nao_mostrado"
    EMAIL_AUSENTE = "email_ausente"
    LIMITE_DO_CLIENTE = "limite_do_cliente"
    LIMITE_DA_LOJA = "limite_da_loja"
    LIMITE_DE_CORRECOES = "limite_de_correcoes"
    INDISPONIVEL = "indisponivel"


class ComandoNegado(ModeloImutavel):
    """Nada mudou. Versão: v1.

    - ``atual``: ``None`` se e só se não há pedido que se possa mostrar a quem pediu
      (``nao_encontrado``, ``nao_autorizado``) ou se ele nem chegou a existir (primeira revisão
      negada).
    - ``itens``: os itens que impedem, só com ``indisponivel``.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["negado"], classe(ClasseDeDado.PUBLICA)] = "negado"
    motivo: Annotated[MotivoDaNegativa, classe(ClasseDeDado.INTERNA)]
    atual: Annotated[SituacaoDoPedido | None, classe(ClasseDeDado.INTERNA)] = None
    itens: Annotated[
        tuple[IdOpaco, ...], Field(max_length=LIMITE_DE_LINHAS), classe(ClasseDeDado.INTERNA)
    ] = ()

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        m = MotivoDaNegativa
        if self.motivo in (m.NAO_ENCONTRADO, m.NAO_AUTORIZADO) and self.atual is not None:
            raise ValueError("estado mostrado a quem não pode ver o pedido")
        if self.itens and self.motivo is not m.INDISPONIVEL:
            raise ValueError("itens só existem com indisponivel")
        return self


# ---------------------------------------------------------------------------------------------
# Portas
# ---------------------------------------------------------------------------------------------


@runtime_checkable
class ComandosDoPedido(Protocol):
    """Mudanças no pedido. Nunca é entregue ao agente (ADR-88). Versão: v1.

    Quem implementa a porta abre e confirma a transação curta de cada chamada (ADR-82). Estado,
    recibo, reserva e efeitos na outbox entram nela juntos, ou nada entra.
    """

    def revisar(self, pedido: PedidoDeRevisao) -> RevisaoCriada | ComandoNegado:
        """Calcula e grava uma revisão nova, que passa a ser a vigente.

        1. O preço inteiro é recalculado do catálogo e da configuração vigentes; nada vem da
           revisão anterior. A diferença se mostra comparando as duas.
        2. O pedido volta a ``rascunho``: confirmação e aceite anteriores deixam de valer, e a
           reserva é solta. Só em ``ESTADOS_EDITAVEIS``.
        3. Item ausente ou esgotado nega tudo com ``indisponivel``; nenhum é trocado ou omitido.
        4. Repetição, concorrência e negativas como em ``executar``. Pedido que já existe com
           ``versao_esperada`` ``None`` é ``versao_obsoleta``.

        Levanta ``ChaveDeComandoReutilizada``.
        """
        ...

    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        """Confere tudo no estado atual e faz a transição de ``TRANSICOES``, ou nada.

        1. **Atômico.** A versão só avança se ainda é ``versao_esperada``: de dois comandos com a
           mesma versão, como iniciar preparo e cancelar, um vale.
        2. **Repetição.** A mesma chave com o mesmo comando devolve o recibo original e o estado
           de agora, com ``repetido``, mesmo depois da validade. O acesso atual é conferido antes:
           quem perdeu o crachá recebe ``nao_autorizado``. "Mesmo comando" é
           ``ComandoDoPedido.para_comparar`` igual: outro e-mail na mesma confirmação é repetição,
           e vale o primeiro.
        3. **Negativa não consome a chave** e não muda nada. Os motivos são conferidos na ordem de
           ``MotivoDaNegativa``.
        4. ``confirmar`` revalida disponibilidade e reserva, sem mudar o preço da revisão.
        5. ``iniciar_preparo`` só sai de ``pago``, estado que exige aceite e pagamento conferido da
           mesma revisão. Aviso de pagamento, recibo e mensagem não substituem o comando. Cobrança
           devolvida, contestada ou sem leitura que resolva nega, e a equipe ainda pode cancelar.
        6. ``registrar_pagamento`` em pedido encerrado é negado e nunca o reabre; quem chama abre a
           exceção de devolução (ADR-63). Vale mesmo depois do prazo, se o pedido segue ``aceito``.
        7. Cancelar pedido pago não estorna: abre a exceção de devolução (ADR-67). Cancelar com
           cobrança aberta também pede o fechamento dela pela outbox (ADR-68), e a reserva só é
           solta quando ela já não pode receber (ADR-51).
        8. Uma cobrança quita um pedido só: ``registrar_pagamento`` exige a que foi emitida para
           este pedido e esta revisão.
        9. O e-mail do pagador é gravado cifrado na transação da confirmação, ou nada é gravado.
           Sai quando a cobrança nasce, quando o pedido encerra ou quando uma revisão nova desfaz a
           confirmação (ADR-136), e repetir o comando não o traz de volta. Só vai ao provedor.
        10. ``corrigir_email`` só vale depois de o provedor recusar o e-mail vigente
            (``EMAIL_DO_PAGADOR_INVALIDO``). Troca o e-mail e pede a cobrança, com chave nova, na
            mesma transação. O prazo do pedido não muda. A chave do comando nasce da tentativa
            recusada: assim dois toques são uma correção só.
        11. Os limites valem também para confirmações simultâneas: contar e confirmar é um passo só.

        Levanta ``ChaveDeComandoReutilizada`` se a chave é de outro comando da conta.
        """
        ...


@runtime_checkable
class ConsultaDePedido(Protocol):
    """Leitura do pedido, com a loja dada pelo servidor. Só leitura (ADR-88). Versão: v1.

    Quem chama já conferiu a identidade. Pedido inexistente, de outra loja ou de outra conta dá
    ``None``, sem distinção.
    """

    def situacao(self, loja: LojaRef, pedido: PedidoRef) -> SituacaoDoPedido | None:
        """O estado de agora."""
        ...

    def revisao(
        self, loja: LojaRef, pedido: PedidoRef, numero: int | None = None
    ) -> RevisaoDoPedido | None:
        """Uma revisão, ou a vigente sem ``numero``. A antiga continua legível, sem mudança."""
        ...
