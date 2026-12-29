"""Fake do pedido v1 e casos de contrato compartilhados. Contrato: pedido v1.

- ``PedidoFalso``: kernel em memória, com ``comandos`` e ``consulta`` em objetos separados.
- ``casos_de_contrato``: para quem implementa as duas portas (core). Recebem uma
  ``ImplementacaoDePedido``, que soma às portas os ganchos do ensaio.
- ``casos_do_link``: os que o link de pagamento acrescenta. Lista e ganchos à parte
  (``ImplementacaoDoLink``), para quem foi escrito antes deles seguir passando na primeira.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from functools import partial
from typing import Any, Protocol

from contracts.catalogo import Disponibilidade, EscopoDoCatalogo, ItemDeCatalogo
from contracts.conta import LojaRef
from contracts.dinheiro import Moeda, Money
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.catalogo import escopo_ficticio, item_ficticio
from contracts.pagador import Pagador
from contracts.pedido import (
    ESTADOS_ABERTOS,
    ESTADOS_COM_PAGAMENTO,
    ESTADOS_EDITAVEIS,
    TRANSICOES,
    AcaoDoPedido,
    AtorDoComando,
    ChaveDeComandoReutilizada,
    ComandoAplicado,
    ComandoDoPedido,
    ComandoNegado,
    ComandosDoPedido,
    ConsultaDePedido,
    EstadoDoPedido,
    ItemPedido,
    LinhaDePreco,
    ModalidadeDoPedido,
    MotivoDaNegativa,
    OrigemDoComando,
    OrigemDoValor,
    PagamentoConferido,
    PedidoDeRevisao,
    PedidoRef,
    PrecoDecomposto,
    ReciboDoComando,
    RevisaoCriada,
    RevisaoDoPedido,
    SituacaoDoPedido,
    TaxaDePreco,
    TipoDeAtor,
    TipoDeOrigem,
    TipoDeTaxa,
)

_E, _A, _M = EstadoDoPedido, AcaoDoPedido, MotivoDaNegativa

IMPEDEM_O_PREPARO = (_M.COBRANCA_DEVOLVIDA, _M.COBRANCA_CONTESTADA, _M.COBRANCA_SEM_LEITURA)
"""O que a última leitura de uma cobrança paga pode dizer para negar o preparo."""


class EnvioDoDestino(StrEnum):
    """O que houve com a mensagem que leva o endereço. Só ``EFETIVADO`` o mostra ao cliente."""

    EFETIVADO = "efetivado"
    ENFILEIRADO = "enfileirado"
    RECUSADO = "recusado"
    DESCONHECIDO = "desconhecido"
    OUTRA_CONVERSA = "outra_conversa"
    """Efetivado, mas na conversa de outro cliente da conta."""


@dataclass(frozen=True, slots=True)
class LojaFalsa:
    """O que a loja publicou. Prazo e limite não têm valor padrão: quem ensaia escolhe (ADR-119).

    ``taxas`` dá a taxa de entrega de cada destino atendido; destino ausente não é atendido.
    """

    itens: tuple[ItemDeCatalogo, ...]
    validade_da_revisao: timedelta
    prazo_de_aceite: timedelta
    prazo_de_pagamento: timedelta
    taxas: Mapping[str, Money]
    limite_por_cliente: int
    limite_por_loja: int
    limite_de_correcoes: int


@dataclass
class _Registro:
    revisoes: list[RevisaoDoPedido]
    atual: SituacaoDoPedido


@dataclass
class _Estado:
    lojas: dict[LojaRef, LojaFalsa]
    marcas: dict[LojaRef, EscopoDoCatalogo]
    agora: datetime
    configurada: bool = True
    esgotados: set[str] = field(default_factory=set)
    revogados: set[AtorDoComando] = field(default_factory=set)
    cobrancas: dict[tuple[str, str], tuple[PedidoRef, int]] = field(default_factory=dict)
    pedidos: dict[PedidoRef, _Registro] = field(default_factory=dict)
    aplicados: dict[tuple[str, str], tuple[Any, Any]] = field(default_factory=dict)
    trava: threading.Lock = field(default_factory=threading.Lock)
    exige_email: bool = False
    exige_destino: bool = False
    envios: set[tuple[PedidoRef, int, EnvioDoDestino]] = field(default_factory=set)
    emails: dict[PedidoRef, str] = field(default_factory=dict)
    recusados: set[PedidoRef] = field(default_factory=set)
    correcoes: dict[PedidoRef, int] = field(default_factory=dict)
    leituras: dict[PedidoRef, MotivoDaNegativa] = field(default_factory=dict)

    def abertos(self, loja: LojaRef) -> list[str]:
        """O cliente de cada pedido confirmado e não pago da loja."""
        return [
            r.revisoes[0].cliente
            for r in self.pedidos.values()
            if r.atual.loja == loja and r.atual.estado in ESTADOS_ABERTOS
        ]

    def achar(self, loja: LojaRef, pedido: PedidoRef) -> _Registro | None:
        registro = self.pedidos.get(pedido)
        return registro if registro is not None and registro.atual.loja == loja else None


class _ComandosFalsos:
    def __init__(self, estado: _Estado) -> None:
        self._estado = estado

    def revisar(self, pedido: PedidoDeRevisao) -> RevisaoCriada | ComandoNegado:
        e = self._estado
        with e.trava:
            loja = pedido.escopo.loja
            registro = e.achar(loja, pedido.pedido)
            cliente = registro.revisoes[0].cliente if registro else pedido.cliente
            existe_em_outra = registro is None and pedido.pedido in e.pedidos
            if e.marcas.get(loja) != pedido.escopo or existe_em_outra or cliente != pedido.cliente:
                return ComandoNegado(motivo=_M.NAO_ENCONTRADO)
            if registro is None and pedido.versao_esperada is not None:
                return ComandoNegado(motivo=_M.NAO_ENCONTRADO)
            if pedido.ator in e.revogados:
                return ComandoNegado(motivo=_M.NAO_AUTORIZADO)
            atual = registro.atual if registro else None
            comparavel = pedido.model_dump(mode="json")
            antiga = self._repeticao(pedido.pedido.tenant_id, pedido.chave, comparavel)
            if antiga is not None and atual is not None:
                return RevisaoCriada(revisao=antiga, atual=atual, repetido=True)
            motivo = self._negativa_da_revisao(pedido, atual)
            if motivo is not None:
                return ComandoNegado(motivo=motivo, atual=atual)
            publicada = e.lojas[loja]
            por_id = {item.id: item for item in publicada.itens}
            faltam = tuple(i.item for i in pedido.itens if not self._vendavel(por_id, i.item))
            if faltam:
                return ComandoNegado(motivo=_M.INDISPONIVEL, atual=atual, itens=faltam)
            versao = atual.versao + 1 if atual else 1
            revisao = RevisaoDoPedido(
                pedido=pedido.pedido,
                revisao=len(registro.revisoes) + 1 if registro else 1,
                versao=versao,
                escopo=pedido.escopo,
                cliente=pedido.cliente,
                modalidade=pedido.modalidade,
                destino=pedido.destino,
                preco=_calcular(pedido, por_id, publicada.taxas),
                versao_do_catalogo=1,
                versao_da_configuracao="config-1",
                criada_em=e.agora,
                valida_ate=e.agora + publicada.validade_da_revisao,
            )
            nova = SituacaoDoPedido(
                pedido=pedido.pedido,
                loja=loja,
                revisao=revisao.revisao,
                estado=_E.RASCUNHO,
                versao=versao,
                prazo=revisao.valida_ate,
                atualizado_em=e.agora,
            )
            anteriores = registro.revisoes if registro else []
            e.pedidos[pedido.pedido] = _Registro([*anteriores, revisao], nova)
            e.emails.pop(pedido.pedido, None)
            e.aplicados[(pedido.pedido.tenant_id, pedido.chave)] = (comparavel, revisao)
            return RevisaoCriada(revisao=revisao, atual=nova, repetido=False)

    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        e = self._estado
        with e.trava:
            registro = e.achar(comando.loja, comando.pedido)
            if registro is None or (
                comando.ator.tipo is TipoDeAtor.CLIENTE
                and comando.ator.id != registro.revisoes[0].cliente
            ):
                return ComandoNegado(motivo=_M.NAO_ENCONTRADO)
            if comando.ator in e.revogados:
                return ComandoNegado(motivo=_M.NAO_AUTORIZADO)
            comparavel = comando.para_comparar()
            recibo = self._repeticao(comando.pedido.tenant_id, comando.chave, comparavel)
            if recibo is not None:
                return ComandoAplicado(recibo=recibo, atual=registro.atual, repetido=True)
            motivo, itens = self._negativa(comando, registro)
            if motivo is not None:
                return ComandoNegado(motivo=motivo, atual=registro.atual, itens=itens)
            antes = registro.atual
            para = TRANSICOES[(antes.estado, comando.acao)]
            publicada = e.lojas[comando.loja]
            prazos = {
                _E.AGUARDANDO_ACEITE: publicada.prazo_de_aceite,
                _E.ACEITO: publicada.prazo_de_pagamento,
            }
            prazo = e.agora + prazos[para] if para in prazos else None
            if comando.acao is _A.CORRIGIR_EMAIL:
                prazo = antes.prazo
            registro.atual = SituacaoDoPedido(
                pedido=antes.pedido,
                loja=antes.loja,
                revisao=antes.revisao,
                estado=para,
                versao=antes.versao + 1,
                prazo=prazo,
                atualizado_em=e.agora,
            )
            recibo = ReciboDoComando(
                chave=comando.chave,
                acao=comando.acao,
                pedido=comando.pedido,
                revisao=comando.revisao,
                de=antes.estado,
                para=para,
                versao=antes.versao + 1,
                ator=comando.ator,
                aplicado_em=e.agora,
                origem=comando.origem,
            )
            if para not in ESTADOS_ABERTOS:
                e.emails.pop(comando.pedido, None)
            elif comando.pagador is not None:
                e.emails[comando.pedido] = comando.pagador.email
            if comando.acao is _A.CORRIGIR_EMAIL:
                e.recusados.discard(comando.pedido)
                e.correcoes[comando.pedido] = e.correcoes.get(comando.pedido, 0) + 1
            e.aplicados[(comando.pedido.tenant_id, comando.chave)] = (comparavel, recibo)
            return ComandoAplicado(recibo=recibo, atual=registro.atual, repetido=False)

    def _repeticao(self, conta: str, chave: str, pedido: object) -> Any:
        anterior = self._estado.aplicados.get((conta, chave))
        if anterior is None:
            return None
        if anterior[0] != pedido:
            raise ChaveDeComandoReutilizada("chave já usada com outro comando")
        return anterior[1]

    def _vendavel(self, por_id: Mapping[str, ItemDeCatalogo], item: str) -> bool:
        achado = por_id.get(item)
        return (
            achado is not None
            and achado.disponibilidade is Disponibilidade.DISPONIVEL
            and item not in self._estado.esgotados
        )

    def _negativa_da_revisao(
        self, pedido: PedidoDeRevisao, atual: SituacaoDoPedido | None
    ) -> MotivoDaNegativa | None:
        e = self._estado
        if e.agora >= pedido.valida_ate:
            return _M.COMANDO_VENCIDO
        if pedido.versao_esperada != (atual.versao if atual else None):
            return _M.VERSAO_OBSOLETA
        if atual is not None and atual.estado not in ESTADOS_EDITAVEIS:
            return _M.ESTADO_NAO_PERMITE
        if not e.configurada:
            return _M.CONFIGURACAO_AUSENTE
        if pedido.destino is not None and pedido.destino not in e.lojas[pedido.escopo.loja].taxas:
            return _M.DESTINO_NAO_ATENDIDO
        return None

    def _negativa(
        self, comando: ComandoDoPedido, registro: _Registro
    ) -> tuple[MotivoDaNegativa | None, tuple[str, ...]]:
        e, atual, acao = self._estado, registro.atual, comando.acao
        revisao = registro.revisoes[-1]
        vencido = atual.prazo is not None and e.agora >= atual.prazo
        cliente = comando.ator.tipo is TipoDeAtor.CLIENTE
        pagamento = comando.pagamento
        publicada, abertos = e.lojas[comando.loja], e.abertos(comando.loja)
        confirma, corrige = acao is _A.CONFIRMAR, acao is _A.CORRIGIR_EMAIL
        leitura = e.leituras.get(comando.pedido)
        emitida = pagamento and e.cobrancas.get((comando.pedido.tenant_id, pagamento.cobranca))
        condicoes = (
            (e.agora >= comando.valida_ate, _M.COMANDO_VENCIDO),
            (comando.revisao != atual.revisao, _M.REVISAO_OBSOLETA),
            (comando.versao_esperada != atual.versao, _M.VERSAO_OBSOLETA),
            ((atual.estado, acao) not in TRANSICOES, _M.ESTADO_NAO_PERMITE),
            (
                acao is _A.CANCELAR and cliente and atual.estado in ESTADOS_COM_PAGAMENTO,
                _M.EXIGE_EQUIPE,
            ),
            (acao in (_A.CONFIRMAR, _A.ACEITAR, _A.CORRIGIR_EMAIL) and vencido, _M.PRAZO_VENCIDO),
            (acao is _A.EXPIRAR and not vencido, _M.PRAZO_NAO_VENCEU),
            (
                acao is _A.EXPIRAR and any(p == comando.pedido for p, _ in e.cobrancas.values()),
                _M.COBRANCA_ABERTA,
            ),
            (
                pagamento is not None and emitida != (comando.pedido, comando.revisao),
                _M.COBRANCA_DIVERGENTE,
            ),
            (
                pagamento is not None and pagamento.valor != revisao.preco.total,
                _M.VALOR_DIVERGENTE,
            ),
            *((acao is _A.INICIAR_PREPARO and leitura is m, m) for m in IMPEDEM_O_PREPARO),
            (corrige and comando.pedido not in e.recusados, _M.CORRECAO_NAO_PEDIDA),
            (
                acao in (_A.CONFIRMAR, _A.ACEITAR, _A.CORRIGIR_EMAIL) and not e.configurada,
                _M.CONFIGURACAO_AUSENTE,
            ),
            (
                confirma
                and e.exige_destino
                and revisao.destino is not None
                and (comando.pedido, comando.revisao, EnvioDoDestino.EFETIVADO) not in e.envios,
                _M.DESTINO_NAO_MOSTRADO,
            ),
            (confirma and e.exige_email and comando.pagador is None, _M.EMAIL_AUSENTE),
            (
                confirma and abertos.count(revisao.cliente) >= publicada.limite_por_cliente,
                _M.LIMITE_DO_CLIENTE,
            ),
            (confirma and len(abertos) >= publicada.limite_por_loja, _M.LIMITE_DA_LOJA),
            (
                corrige and e.correcoes.get(comando.pedido, 0) >= publicada.limite_de_correcoes,
                _M.LIMITE_DE_CORRECOES,
            ),
        )
        for negada, motivo in condicoes:
            if negada:
                return motivo, ()
        if acao is _A.CONFIRMAR:
            por_id = {item.id: item for item in e.lojas[comando.loja].itens}
            faltam = tuple(
                linha.item
                for linha in revisao.preco.linhas
                if not self._vendavel(por_id, linha.item)
            )
            if faltam:
                return _M.INDISPONIVEL, faltam
        return None, ()


def _calcular(
    pedido: PedidoDeRevisao, por_id: Mapping[str, ItemDeCatalogo], taxas: Mapping[str, Money]
) -> PrecoDecomposto:
    linhas = tuple(
        LinhaDePreco(
            item=i.item,
            nome=por_id[i.item].nome,
            variacao=por_id[i.item].variacao,
            quantidade=i.quantidade,
            unitario=por_id[i.item].preco,
            origem=OrigemDoValor(tipo=TipoDeOrigem.CATALOGO, id=i.item, versao="1"),
        )
        for i in pedido.itens
    )
    if pedido.destino is None:
        return PrecoDecomposto.compor(linhas)
    entrega = TaxaDePreco(
        tipo=TipoDeTaxa.ENTREGA,
        nome="Entrega",
        valor=taxas[pedido.destino],
        origem=OrigemDoValor(tipo=TipoDeOrigem.TABELA_DE_TAXA, id="zona-1", versao="config-1"),
    )
    return PrecoDecomposto.compor(linhas, taxas=(entrega,))


class _ConsultaFalsa:
    def __init__(self, estado: _Estado) -> None:
        self._achar = estado.achar

    def situacao(self, loja: LojaRef, pedido: PedidoRef) -> SituacaoDoPedido | None:
        registro = self._achar(loja, pedido)
        return registro.atual if registro else None

    def revisao(
        self, loja: LojaRef, pedido: PedidoRef, numero: int | None = None
    ) -> RevisaoDoPedido | None:
        registro = self._achar(loja, pedido)
        if registro is None:
            return None
        procurado = registro.atual.revisao if numero is None else numero
        return next((r for r in registro.revisoes if r.revisao == procurado), None)


class PedidoFalso:
    """Pedidos em memória, com relógio parado. Contrato: pedido v1.

    ``lojas`` diz o que cada loja publicou. Os outros métodos são ganchos do ensaio.
    """

    def __init__(self, lojas: Mapping[EscopoDoCatalogo, LojaFalsa], agora: datetime) -> None:
        self._estado = _Estado(
            {escopo.loja: loja for escopo, loja in lojas.items()},
            {escopo.loja: escopo for escopo in lojas},
            agora,
        )
        self.comandos: ComandosDoPedido = _ComandosFalsos(self._estado)
        self.consulta: ConsultaDePedido = _ConsultaFalsa(self._estado)

    def agora(self) -> datetime:
        return self._estado.agora

    def ir_para(self, instante: datetime) -> None:
        self._estado.agora = instante

    def esgotar(self, item: str) -> None:
        self._estado.esgotados.add(item)

    def revogar(self, ator: AtorDoComando) -> None:
        self._estado.revogados.add(ator)

    def despublicar_configuracao(self) -> None:
        self._estado.configurada = False

    def emitir_cobranca(self, cobranca: str, pedido: PedidoRef, revisao: int) -> None:
        # O id é único na conta: emitido de novo, segue sendo do primeiro pedido.
        self._estado.cobrancas.setdefault((pedido.tenant_id, cobranca), (pedido, revisao))
        self._estado.emails.pop(pedido, None)

    def mostrar_destino(
        self, pedido: PedidoRef, revisao: int, envio: EnvioDoDestino = EnvioDoDestino.EFETIVADO
    ) -> None:
        self._estado.envios.add((pedido, revisao, envio))

    def limitar(self, *, cliente: int = 10, loja: int = 10, correcoes: int = 10) -> None:
        self._estado.lojas = {
            ref: replace(
                publicada,
                limite_por_cliente=cliente,
                limite_por_loja=loja,
                limite_de_correcoes=correcoes,
            )
            for ref, publicada in self._estado.lojas.items()
        }

    def exigir_email(self) -> None:
        self._estado.exige_email = True

    def exigir_destino_mostrado(self) -> None:
        self._estado.exige_destino = True

    def recusar_email(self, pedido: PedidoRef) -> None:
        self._estado.recusados.add(pedido)

    def ler_cobranca(self, pedido: PedidoRef, impede: MotivoDaNegativa | None) -> None:
        self._estado.leituras.pop(pedido, None)
        if impede is not None:
            self._estado.leituras[pedido] = impede

    def email_gravado(self, pedido: PedidoRef) -> str | None:
        return self._estado.emails.get(pedido)


# ---------------------------------------------------------------------------------------------
# Casos de contrato
# ---------------------------------------------------------------------------------------------


class ImplementacaoDePedido(Protocol):
    """As portas sob teste e os ganchos do ensaio, como ``PedidoFalso`` os oferece."""

    @property
    def comandos(self) -> ComandosDoPedido: ...

    @property
    def consulta(self) -> ConsultaDePedido: ...

    def agora(self) -> datetime: ...

    def ir_para(self, instante: datetime) -> None: ...

    def esgotar(self, item: str) -> None:
        """O item deixa de estar disponível em todas as lojas."""

    def revogar(self, ator: AtorDoComando) -> None:
        """A identidade perde o crachá."""

    def despublicar_configuracao(self) -> None:
        """As lojas ficam sem prazo nem limite publicado."""

    def emitir_cobranca(self, cobranca: str, pedido: PedidoRef, revisao: int) -> None:
        """Grava a cobrança como emitida para essa revisão e ainda aberta.

        Só grava, sem conferir o estado: a revisão existe, mas pode não ser a vigente, e o pedido da
        outra conta segue em rascunho. Os casos não repetem o id na mesma conta nem deixam duas
        cobranças abertas no mesmo pedido.
        """


class ImplementacaoDoLink(ImplementacaoDePedido, Protocol):
    """Os ganchos que ``casos_do_link`` pede a mais.

    Quem confere o destino oferece ``mostrar_destino`` também em ``casos_de_contrato``: o
    ``Roteiro`` o chama antes de confirmar. Lá o e-mail não é exigido, e os limites publicados não
    atrapalham (dez ou mais).

    A entrega só se confirma depois de o destino ser mostrado. O ``PedidoFalso`` cobra isso só
    depois de ``exigir_destino_mostrado()``, para não mudar quem o usa como no v1; os casos do
    destino chamam o gancho se ele existe. Implementação real cobra sempre.

    ``comandos`` aceita chamadas de várias threads, cada uma na própria transação. Em
    ``casos_do_link``, ``emitir_cobranca`` é o nascimento da cobrança: o e-mail sai ali.
    """

    def mostrar_destino(
        self, pedido: PedidoRef, revisao: int, envio: EnvioDoDestino = EnvioDoDestino.EFETIVADO
    ) -> None:
        """Manda o endereço desta revisão, com este fim. Sem ``envio``, a conversa o mostrou."""

    def limitar(self, *, cliente: int = 10, loja: int = 10, correcoes: int = 10) -> None:
        """As lojas publicam estes limites de pedidos abertos e de correções de e-mail."""

    def exigir_email(self) -> None:
        """O provedor da empresa passa a exigir o e-mail do pagador."""

    def recusar_email(self, pedido: PedidoRef) -> None:
        """O provedor recusou a cobrança deste pedido pelo e-mail vigente."""

    def ler_cobranca(self, pedido: PedidoRef, impede: MotivoDaNegativa | None) -> None:
        """A última leitura da cobrança paga passa a dizer isto; ``None`` é paga e sem ressalva."""

    def email_gravado(self, pedido: PedidoRef) -> str | None:
        """O e-mail do pagador guardado agora para o pedido, já decifrado."""


@dataclass(frozen=True, slots=True)
class CenarioDePedido:
    """O que a implementação sob teste precisa ter cadastrado, nos três escopos.

    ``itens`` são dois, disponíveis, e ao menos um tem grupo e variação. As lojas atendem o
    ``destino`` pela ``taxa``. Clientes e equipe existem na conta de ``escopo`` e de
    ``outra_loja``. Os prazos são do ensaio, não sugestão para loja.
    """

    escopo: EscopoDoCatalogo
    outra_loja: EscopoDoCatalogo
    outra_conta: EscopoDoCatalogo
    itens: tuple[ItemDeCatalogo, ItemDeCatalogo]
    destino: str
    taxa: Money
    cliente: AtorDoComando
    outro_cliente: AtorDoComando
    equipe: AtorDoComando
    rotina: AtorDoComando
    inicio: datetime

    @property
    def escopos(self) -> tuple[EscopoDoCatalogo, ...]:
        return (self.escopo, self.outra_loja, self.outra_conta)


def cenario_ficticio() -> CenarioDePedido:
    """Cenário inventado; quem usa banco cadastra o equivalente com os próprios ids."""
    return CenarioDePedido(
        escopo=escopo_ficticio(),
        outra_loja=escopo_ficticio(loja="loja-sul"),
        outra_conta=escopo_ficticio("conta-bbbbbbbbbbbbbbbbr"),
        itens=(item_ficticio(grupo="Torta", variacao="Pequena"), item_ficticio("S", "Suco", 750)),
        destino="endereco-0001",
        taxa=Money(centavos=600, moeda=Moeda.BRL),
        cliente=AtorDoComando(tipo=TipoDeAtor.CLIENTE, id="contato-0001"),
        outro_cliente=AtorDoComando(tipo=TipoDeAtor.CLIENTE, id="contato-0002"),
        equipe=AtorDoComando(tipo=TipoDeAtor.EQUIPE, id="pessoa-0001"),
        rotina=AtorDoComando(tipo=TipoDeAtor.ROTINA, id="rotina-prazos"),
        inicio=datetime(2027, 1, 15, 12, 0, tzinfo=UTC),
    )


def pedido_falso(cenario: CenarioDePedido | None = None) -> PedidoFalso:
    """``PedidoFalso`` com o cenário cadastrado e prazos do ensaio."""
    c = cenario or cenario_ficticio()
    loja = LojaFalsa(
        itens=c.itens,
        validade_da_revisao=timedelta(minutes=30),
        prazo_de_aceite=timedelta(minutes=10),
        prazo_de_pagamento=timedelta(minutes=15),
        taxas={c.destino: c.taxa},
        limite_por_cliente=10,
        limite_por_loja=10,
        limite_de_correcoes=10,
    )
    return PedidoFalso(dict.fromkeys(c.escopos, loja), c.inicio)


class Roteiro:
    """Atalhos para levar um pedido até um estado, com chaves e versões certas."""

    def __init__(
        self, impl: ImplementacaoDePedido, cenario: CenarioDePedido, numero: int = 1
    ) -> None:
        self.impl = impl
        self.c = cenario
        self.pedido = PedidoRef(tenant_id=cenario.escopo.tenant_id, id=f"pedido-{numero:04}")
        # Chaves são por conta: o segundo pedido do mesmo caso precisa das suas.
        self.sufixo = "" if numero == 1 else f"-{numero}"
        self.cobranca = f"cobranca-{numero:04}"

    def pedir(self, chave: str = "rev-1", **mudancas: Any) -> PedidoDeRevisao:
        """Pedido de revisão de entrega, com os dois itens."""
        dados: dict[str, Any] = {
            "chave": f"{chave}{self.sufixo}",
            "pedido": self.pedido,
            "escopo": self.c.escopo,
            "cliente": self.c.cliente.id,
            "itens": (
                ItemPedido(item=self.c.itens[0].id, quantidade=2),
                ItemPedido(item=self.c.itens[1].id, quantidade=1),
            ),
            "modalidade": ModalidadeDoPedido.ENTREGA,
            "destino": self.c.destino,
            "versao_esperada": None,
            "valida_ate": self.impl.agora() + timedelta(days=1),
            "ator": self.c.cliente,
        }
        return PedidoDeRevisao.model_validate(dados | mudancas)

    def atual(self) -> SituacaoDoPedido:
        situacao = self.impl.consulta.situacao(self.c.escopo.loja, self.pedido)
        if situacao is None:
            raise AssertionError("pedido não encontrado na própria loja")
        return situacao

    def total(self) -> Money:
        revisao = self.impl.consulta.revisao(self.c.escopo.loja, self.pedido)
        if revisao is None:
            raise AssertionError("revisão vigente não encontrada")
        return revisao.preco.total

    def cobrar(self) -> None:
        """Emite a cobrança deste pedido para a revisão vigente."""
        self.impl.emitir_cobranca(self.cobranca, self.pedido, self.atual().revisao)

    def pagamento(self, **mudancas: Any) -> PagamentoConferido:
        """A cobrança deste pedido, paga pelo total da revisão vigente."""
        dados = {"cobranca": self.cobranca, "valor": self.total()}
        return PagamentoConferido.model_validate(dados | mudancas)

    def comando(self, acao: AcaoDoPedido, **mudancas: Any) -> ComandoDoPedido:
        """Comando sobre o estado atual, com o ator certo para a ação."""
        atual = self.atual()
        atores = {_A.CONFIRMAR: self.c.cliente, _A.CANCELAR: self.c.equipe}
        for da_equipe in (_A.ACEITAR, _A.RECUSAR, _A.INICIAR_PREPARO):
            atores[da_equipe] = self.c.equipe
        dados: dict[str, Any] = {
            "acao": acao,
            "chave": f"{acao.value}-{atual.versao}{self.sufixo}",
            "pedido": self.pedido,
            "loja": self.c.escopo.loja,
            "revisao": atual.revisao,
            "versao_esperada": atual.versao,
            "valida_ate": self.impl.agora() + timedelta(days=1),
            "ator": atores.get(acao, self.c.rotina),
        }
        if acao is _A.REGISTRAR_PAGAMENTO:
            dados["pagamento"] = self.pagamento()
        return ComandoDoPedido.model_validate(dados | mudancas)

    def mostrar_destino(self) -> None:
        """Mostra o endereço da revisão vigente, se quem está sob teste tem esse gancho."""
        mostrar = getattr(self.impl, "mostrar_destino", None)
        if mostrar is not None:
            mostrar(self.pedido, self.atual().revisao)

    def fazer(self, acao: AcaoDoPedido, **mudancas: Any) -> ComandoAplicado | ComandoNegado:
        """Executa o comando sobre o estado atual. Antes de confirmar, mostra o destino."""
        if acao is _A.CONFIRMAR:
            self.mostrar_destino()
        return self.impl.comandos.executar(self.comando(acao, **mudancas))

    def levar_a(self, estado: EstadoDoPedido) -> None:
        """Cria o pedido e o leva até ``estado`` pelo caminho feliz.

        A cobrança só é emitida a caminho de ``pago``; em ``aceito``, use ``cobrar``.
        """
        caminho = {
            _E.RASCUNHO: (),
            _E.AGUARDANDO_ACEITE: (_A.CONFIRMAR,),
            _E.ACEITO: (_A.CONFIRMAR, _A.ACEITAR),
            _E.PAGO: (_A.CONFIRMAR, _A.ACEITAR, _A.REGISTRAR_PAGAMENTO),
            _E.EM_PREPARO: (
                _A.CONFIRMAR,
                _A.ACEITAR,
                _A.REGISTRAR_PAGAMENTO,
                _A.INICIAR_PREPARO,
            ),
        }[estado]
        saidas: list[Any] = [self.impl.comandos.revisar(self.pedir())]
        for acao in caminho:
            if acao is _A.REGISTRAR_PAGAMENTO:
                self.cobrar()
            saidas.append(self.fazer(acao))
        for saida in saidas:
            _exigir(not isinstance(saida, ComandoNegado), f"caminho feliz negado: {saida!r}")
        _exigir(self.atual().estado is estado, f"o pedido não chegou a {estado.value}")

    def vencer_prazo(self) -> None:
        """Leva o relógio ao instante exato do prazo do estado atual."""
        prazo = self.atual().prazo
        if prazo is None:
            raise AssertionError("estado sem prazo")
        self.impl.ir_para(prazo)


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise AssertionError(mensagem)


def _tentar(acao: Callable[[], Any]) -> Any:
    try:
        return acao()
    except ChaveDeComandoReutilizada as erro:
        return erro


def _exigir_negado(saida: Any, motivo: MotivoDaNegativa) -> None:
    _exigir(
        isinstance(saida, ComandoNegado) and saida.motivo is motivo,
        f"esperava {motivo.value}: {saida!r}",
    )


def _todos_negados(motivo: MotivoDaNegativa, saidas: Iterable[Any]) -> None:
    for saida in saidas:
        _exigir_negado(saida, motivo)


def casos_de_contrato(cenario: CenarioDePedido | None = None) -> list[CasoDeContrato]:
    """Verificações de ``ComandosDoPedido`` e ``ConsultaDePedido`` v1.

    Cada caso recebe uma ``ImplementacaoDePedido`` sem pedidos, com o ``cenario`` cadastrado e o
    relógio em ``cenario.inicio``. Levanta ``ValueError`` se nenhum item do cenário tem variação:
    sem ela ninguém veria um kernel que esquece o rótulo.
    """
    c = cenario or cenario_ficticio()
    if all(item.variacao is None for item in c.itens):
        raise ValueError("o cenário precisa de um item com grupo e variação")

    def revisao(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        criada = impl.comandos.revisar(r.pedir())
        return criada, r.atual(), impl.consulta.revisao(c.escopo.loja, r.pedido)

    def verificar_revisao(saida: Any) -> None:
        criada, atual, lida = saida
        _exigir(isinstance(criada, RevisaoCriada) and not criada.repetido, "revisão não criada")
        _exigir(criada.revisao == lida and criada.atual == atual, "consulta diferente do gravado")
        _exigir(atual.estado is _E.RASCUNHO and atual.versao == lida.versao, "estado errado")
        _exigir(atual.prazo == lida.valida_ate, "o rascunho não vence com a revisão")
        linhas = {
            linha.item: (linha.nome, linha.variacao, linha.unitario) for linha in lida.preco.linhas
        }
        _exigir(
            linhas == {i.id: (i.nome, i.variacao, i.preco) for i in c.itens},
            "nome, variação ou preço que não é o do catálogo",
        )
        esperado = 2 * c.itens[0].preco.centavos + c.itens[1].preco.centavos + c.taxa.centavos
        _exigir(lida.preco.total.centavos == esperado, "total errado")

    def caminho(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.EM_PREPARO)
        return r.atual()

    def verificar_caminho(atual: Any) -> None:
        _exigir(atual.versao == 5 and atual.revisao == 1, "a versão não somou um por transição")

    def fora_de_ordem(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        saidas = []
        r.levar_a(_E.RASCUNHO)
        saidas += [r.fazer(a) for a in (_A.ACEITAR, _A.REGISTRAR_PAGAMENTO, _A.INICIAR_PREPARO)]
        r.fazer(_A.CONFIRMAR)
        saidas += [r.fazer(_A.REGISTRAR_PAGAMENTO), r.fazer(_A.INICIAR_PREPARO)]
        r.fazer(_A.ACEITAR)
        saidas += [r.fazer(_A.INICIAR_PREPARO), r.fazer(_A.RECUSAR)]
        return saidas, r.atual()

    def verificar_fora_de_ordem(saida: Any) -> None:
        _todos_negados(_M.ESTADO_NAO_PERMITE, saida[0])
        _exigir(saida[1].estado is _E.ACEITO, "ação fora de ordem mudou o pedido")

    def edita(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.AGUARDANDO_ACEITE)
        velho = r.comando(_A.ACEITAR)
        nova = impl.comandos.revisar(
            r.pedir(
                "rev-2",
                versao_esperada=r.atual().versao,
                itens=(ItemPedido(item=c.itens[1].id, quantidade=3),),
                modalidade=ModalidadeDoPedido.RETIRADA,
                destino=None,
            )
        )
        aceite = impl.comandos.executar(velho)
        antiga = impl.consulta.revisao(c.escopo.loja, r.pedido, 1)
        return nova, aceite, antiga, r.atual()

    def verificar_edita(saida: Any) -> None:
        nova, aceite, antiga, atual = saida
        _exigir(isinstance(nova, RevisaoCriada) and nova.revisao.revisao == 2, "não criou revisão")
        _exigir(
            nova.revisao.preco.total.centavos == 3 * c.itens[1].preco.centavos,
            "revisão nova misturada com a anterior",
        )
        _exigir_negado(aceite, _M.REVISAO_OBSOLETA)
        _exigir(antiga is not None and antiga.revisao == 1, "revisão antiga sumiu")
        _exigir(atual.estado is _E.RASCUNHO, "editar não pediu nova confirmação")

    def edita_tarde(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.ACEITO)
        versao = r.atual().versao
        return (
            impl.comandos.revisar(r.pedir("rev-2", versao_esperada=versao)),
            impl.comandos.revisar(r.pedir("rev-3")),
        )

    def verificar_edita_tarde(saida: Any) -> None:
        _exigir_negado(saida[0], _M.ESTADO_NAO_PERMITE)
        _exigir_negado(saida[1], _M.VERSAO_OBSOLETA)

    def repete(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.PAGO)
        preparo = r.comando(_A.INICIAR_PREPARO)
        primeiro = impl.comandos.executar(preparo)
        r.fazer(_A.CANCELAR)
        impl.ir_para(preparo.valida_ate + timedelta(days=1))
        segundo = impl.comandos.executar(preparo)
        return (
            primeiro,
            segundo,
            r.atual(),
            _tentar(
                lambda: impl.comandos.executar(preparo.model_copy(update={"acao": _A.CANCELAR}))
            ),
        )

    def verificar_repete(saida: Any) -> None:
        primeiro, segundo, atual, outra = saida
        _exigir(isinstance(primeiro, ComandoAplicado), f"preparo negado: {primeiro!r}")
        _exigir(isinstance(segundo, ComandoAplicado), f"repetição sem o recibo: {segundo!r}")
        _exigir(segundo.repetido and segundo.recibo == primeiro.recibo, "recibo refeito")
        _exigir(segundo.atual == atual, "repetição sem o estado de agora")
        _exigir(atual.estado is _E.CANCELADO, "a repetição reabriu o pedido")
        _exigir(isinstance(outra, ChaveDeComandoReutilizada), "chave serviu a outro comando")

    def repete_revisao(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        pedido = r.pedir()
        primeira = impl.comandos.revisar(pedido)
        r.fazer(_A.CONFIRMAR)
        return primeira, impl.comandos.revisar(pedido), r.atual()

    def verificar_repete_revisao(saida: Any) -> None:
        primeira, segunda, atual = saida
        _exigir(isinstance(segunda, RevisaoCriada) and segunda.repetido, "criou outra revisão")
        _exigir(segunda.revisao == primeira.revisao, "a revisão da chave mudou")
        _exigir(
            segunda.atual == atual and atual.estado is _E.AGUARDANDO_ACEITE,
            "a repetição desfez a confirmação",
        )

    def corrida(impl: ImplementacaoDePedido) -> Any:
        saidas = []
        ordens = ((_A.INICIAR_PREPARO, _A.CANCELAR), (_A.CANCELAR, _A.INICIAR_PREPARO))
        for numero, (primeira, segunda) in enumerate(ordens, 1):
            r = Roteiro(impl, c, numero)
            r.levar_a(_E.PAGO)
            antes, depois = r.comando(primeira), r.comando(segunda)
            saidas.append((impl.comandos.executar(antes), impl.comandos.executar(depois)))
        return saidas

    def verificar_corrida(saidas: Any) -> None:
        for vence, perde in saidas:
            _exigir(isinstance(vence, ComandoAplicado), f"ninguém venceu: {vence!r}")
            _exigir_negado(perde, _M.VERSAO_OBSOLETA)
            _exigir(perde.atual == vence.atual, "negativa sem o estado de agora")

    def vencidos(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.RASCUNHO)
        curto = r.comando(_A.CONFIRMAR, valida_ate=impl.agora())
        comando_vencido = impl.comandos.executar(curto)
        r.vencer_prazo()
        confirmacao = r.fazer(_A.CONFIRMAR)
        return comando_vencido, confirmacao

    def verificar_vencidos(saida: Any) -> None:
        _exigir_negado(saida[0], _M.COMANDO_VENCIDO)
        _exigir_negado(saida[1], _M.PRAZO_VENCIDO)

    def aceite_tardio(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.AGUARDANDO_ACEITE)
        cedo = r.fazer(_A.EXPIRAR)
        r.vencer_prazo()
        tarde = r.fazer(_A.ACEITAR)
        expira = r.fazer(_A.EXPIRAR)
        return cedo, tarde, expira, r.fazer(_A.ACEITAR)

    def verificar_aceite_tardio(saida: Any) -> None:
        cedo, tarde, expira, depois = saida
        _exigir_negado(cedo, _M.PRAZO_NAO_VENCEU)
        _exigir_negado(tarde, _M.PRAZO_VENCIDO)
        _exigir(isinstance(expira, ComandoAplicado), f"prazo vencido não encerrou: {expira!r}")
        _exigir_negado(depois, _M.ESTADO_NAO_PERMITE)

    def pagamento(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.ACEITO)
        r.cobrar()
        menos = Money(centavos=r.total().centavos - 1, moeda=r.total().moeda)
        errado = r.fazer(_A.REGISTRAR_PAGAMENTO, pagamento=r.pagamento(valor=menos))
        r.vencer_prazo()
        aberta = r.fazer(_A.EXPIRAR)
        no_limite = r.fazer(_A.REGISTRAR_PAGAMENTO)
        return errado, aberta, no_limite

    def verificar_pagamento(saida: Any) -> None:
        errado, aberta, no_limite = saida
        _exigir_negado(errado, _M.VALOR_DIVERGENTE)
        _exigir_negado(aberta, _M.COBRANCA_ABERTA)
        _exigir(isinstance(no_limite, ComandoAplicado), "pagamento conferido no limite negado")

    def pago_tarde(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.ACEITO)
        r.cobrar()
        velho = r.comando(_A.REGISTRAR_PAGAMENTO)
        r.fazer(_A.CANCELAR)
        return impl.comandos.executar(velho), r.fazer(_A.REGISTRAR_PAGAMENTO), r.atual()

    def verificar_pago_tarde(saida: Any) -> None:
        _exigir_negado(saida[0], _M.VERSAO_OBSOLETA)
        _exigir_negado(saida[1], _M.ESTADO_NAO_PERMITE)
        _exigir(saida[2].estado is _E.CANCELADO, "pagamento reabriu o pedido")

    def mesma_cobranca(impl: ImplementacaoDePedido) -> Any:
        quitado, outro = Roteiro(impl, c), Roteiro(impl, c, numero=2)
        quitado.levar_a(_E.PAGO)
        outro.levar_a(_E.ACEITO)
        outro.cobrar()
        return outro.fazer(_A.REGISTRAR_PAGAMENTO, pagamento=quitado.pagamento()), outro.atual()

    def verificar_mesma_cobranca(saida: Any) -> None:
        _exigir_negado(saida[0], _M.COBRANCA_DIVERGENTE)
        _exigir(saida[1].estado is _E.ACEITO, "a mesma cobrança quitou dois pedidos")

    def de_outro_pedido(impl: ImplementacaoDePedido) -> Any:
        dono, outro = Roteiro(impl, c), Roteiro(impl, c, numero=2)
        for r in (dono, outro):
            r.levar_a(_E.ACEITO)
            r.cobrar()
        trocada = outro.fazer(_A.REGISTRAR_PAGAMENTO, pagamento=dono.pagamento())
        return (trocada,), outro.atual(), dono.fazer(_A.REGISTRAR_PAGAMENTO)

    def aceitar_editado(impl: ImplementacaoDePedido, **mudancas: Any) -> Roteiro:
        """Pedido editado antes do aceite e aceito na revisão 2, ainda sem cobrança."""
        r = Roteiro(impl, c)
        r.levar_a(_E.AGUARDANDO_ACEITE)
        impl.comandos.revisar(r.pedir("rev-2", versao_esperada=r.atual().versao, **mudancas))
        r.fazer(_A.CONFIRMAR)
        r.fazer(_A.ACEITAR)
        return r

    def editado(impl: ImplementacaoDePedido) -> Any:
        # Menos itens dão outro total: vale o da revisão 2.
        r = aceitar_editado(impl, itens=(ItemPedido(item=c.itens[0].id, quantidade=1),))
        r.cobrar()
        return r.fazer(_A.REGISTRAR_PAGAMENTO), r.atual()

    def verificar_editado(saida: Any) -> None:
        paga, atual = saida
        _exigir(isinstance(paga, ComandoAplicado), f"pedido editado não foi quitado: {paga!r}")
        _exigir(atual.estado is _E.PAGO and atual.revisao == 2, "a revisão 2 não ficou paga")

    def de_outra_revisao(impl: ImplementacaoDePedido) -> Any:
        # Os mesmos itens dão o mesmo total: só a revisão distingue a cobrança certa.
        r = aceitar_editado(impl)
        impl.emitir_cobranca(r.cobranca, r.pedido, 1)
        r.vencer_prazo()
        return r.fazer(_A.EXPIRAR), r.fazer(_A.REGISTRAR_PAGAMENTO), r.atual()

    def verificar_de_outra_revisao(saida: Any) -> None:
        expira, paga, atual = saida
        _exigir_negado(expira, _M.COBRANCA_ABERTA)
        _exigir_negado(paga, _M.COBRANCA_DIVERGENTE)
        _exigir(atual.estado is _E.ACEITO and atual.revisao == 2, "a revisão 2 não seguiu aceita")

    def de_outra_conta(impl: ImplementacaoDePedido) -> Any:
        cobrado, sem_cobranca = Roteiro(impl, c), Roteiro(impl, c, numero=2)
        for r in (cobrado, sem_cobranca):
            r.levar_a(_E.ACEITO)
        cobrado.cobrar()
        for r in (cobrado, sem_cobranca):
            # O mesmo id de pedido e de cobrança em outra conta são outro pedido e outra cobrança.
            alheio = PedidoRef(tenant_id=c.outra_conta.tenant_id, id=r.pedido.id)
            impl.comandos.revisar(r.pedir(pedido=alheio, escopo=c.outra_conta))
            impl.emitir_cobranca(r.cobranca, alheio, 1)
        negada = sem_cobranca.fazer(_A.REGISTRAR_PAGAMENTO)
        return (negada,), sem_cobranca.atual(), cobrado.fazer(_A.REGISTRAR_PAGAMENTO)

    def nao_emitida(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.ACEITO)
        antes = r.fazer(_A.REGISTRAR_PAGAMENTO)
        r.cobrar()
        # Com o valor também errado, o motivo é a cobrança, conferida antes.
        inexistente = r.pagamento(cobranca="cobranca-inexistente", valor=c.taxa)
        outra = r.fazer(_A.REGISTRAR_PAGAMENTO, pagamento=inexistente)
        return (antes, outra), r.atual(), r.fazer(_A.REGISTRAR_PAGAMENTO)

    def verificar_emissao(saida: Any) -> None:
        negadas, atual, certa = saida
        _todos_negados(_M.COBRANCA_DIVERGENTE, negadas)
        _exigir(atual.estado is _E.ACEITO, "cobrança alheia quitou o pedido")
        _exigir(isinstance(certa, ComandoAplicado), f"a cobrança certa foi negada: {certa!r}")

    def aceito_sem_cobranca(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.ACEITO)
        r.vencer_prazo()
        return r.fazer(_A.EXPIRAR)

    def verificar_aceito_sem_cobranca(saida: Any) -> None:
        _exigir(isinstance(saida, ComandoAplicado), f"sem cobrança e não expirou: {saida!r}")

    def cancela_pago(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.PAGO)
        return r.fazer(_A.CANCELAR, ator=c.cliente, chave="cliente-1"), r.fazer(_A.CANCELAR)

    def verificar_cancela_pago(saida: Any) -> None:
        _exigir_negado(saida[0], _M.EXIGE_EQUIPE)
        _exigir(isinstance(saida[1], ComandoAplicado), "a equipe não conseguiu cancelar")

    def indisponivel(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        ausente = impl.comandos.revisar(
            r.pedir("rev-0", itens=(ItemPedido(item="item-inexistente", quantidade=1),))
        )
        r.levar_a(_E.RASCUNHO)
        impl.esgotar(c.itens[0].id)
        return ausente, r.fazer(_A.CONFIRMAR), r.atual()

    def verificar_indisponivel(saida: Any) -> None:
        ausente, confirmacao, atual = saida
        _todos_negados(_M.INDISPONIVEL, (ausente, confirmacao))
        _exigir(ausente.itens == ("item-inexistente",), "não disse qual item falta")
        _exigir(ausente.atual is None, "estado de pedido que não existe")
        _exigir(confirmacao.itens == (c.itens[0].id,), "não disse qual item esgotou")
        _exigir(atual.estado is _E.RASCUNHO, "confirmou item esgotado")

    def sem_configuracao(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        fora = impl.comandos.revisar(r.pedir("rev-0", destino="endereco-fora"))
        r.levar_a(_E.RASCUNHO)
        impl.despublicar_configuracao()
        nova = impl.comandos.revisar(r.pedir("rev-2", versao_esperada=r.atual().versao))
        return fora, nova, r.fazer(_A.CONFIRMAR)

    def verificar_sem_configuracao(saida: Any) -> None:
        _exigir_negado(saida[0], _M.DESTINO_NAO_ATENDIDO)
        _todos_negados(_M.CONFIGURACAO_AUSENTE, saida[1:])

    def isolado(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.RASCUNHO)
        alheia = PedidoRef(tenant_id=c.outra_conta.tenant_id, id=r.pedido.id)
        certo = r.comando(_A.CONFIRMAR)
        negados = (
            impl.comandos.executar(certo.model_copy(update={"loja": c.outra_loja.loja})),
            impl.comandos.executar(
                certo.model_copy(update={"loja": c.outra_conta.loja, "pedido": alheia})
            ),
            impl.comandos.executar(certo.model_copy(update={"ator": c.outro_cliente})),
            impl.comandos.revisar(r.pedir("rev-2", escopo=c.outra_loja, versao_esperada=1)),
        )
        lidos = (
            impl.consulta.situacao(c.outra_loja.loja, r.pedido),
            impl.consulta.situacao(c.outra_conta.loja, alheia),
            impl.consulta.revisao(c.outra_loja.loja, r.pedido, 1),
        )
        # O mesmo id e a mesma chave em outra conta são outro pedido.
        outro = impl.comandos.revisar(r.pedir(pedido=alheia, escopo=c.outra_conta))
        return negados, lidos, outro, r.atual()

    def verificar_isolado(saida: Any) -> None:
        negados, lidos, outro, atual = saida
        _todos_negados(_M.NAO_ENCONTRADO, negados)
        _exigir(lidos == (None, None, None), "pedido visto por outra loja ou conta")
        _exigir(isinstance(outro, RevisaoCriada) and not outro.repetido, "contas misturadas")
        _exigir(atual.versao == 1, "comando de fora mudou o pedido")

    def revogado(impl: ImplementacaoDePedido) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.AGUARDANDO_ACEITE)
        aceite = r.comando(_A.ACEITAR)
        impl.comandos.executar(aceite)
        impl.revogar(c.equipe)
        return impl.comandos.executar(aceite), r.fazer(_A.CANCELAR)

    def verificar_revogado(saida: Any) -> None:
        _todos_negados(_M.NAO_AUTORIZADO, saida)

    return [
        CasoDeContrato("revisão com preço do catálogo e taxa", revisao, verificar_revisao),
        CasoDeContrato("confirma, aceita, paga e prepara", caminho, verificar_caminho),
        CasoDeContrato("ação fora de ordem é negada", fora_de_ordem, verificar_fora_de_ordem),
        CasoDeContrato("editar desfaz confirmação e aceite", edita, verificar_edita),
        CasoDeContrato("não edita depois do aceite", edita_tarde, verificar_edita_tarde),
        CasoDeContrato("repetição traz recibo antigo e estado atual", repete, verificar_repete),
        CasoDeContrato(
            "repetir a revisão não cria outra", repete_revisao, verificar_repete_revisao
        ),
        CasoDeContrato("preparo e cancelamento: um vence", corrida, verificar_corrida),
        CasoDeContrato("comando e revisão vencidos", vencidos, verificar_vencidos),
        CasoDeContrato("aceite tardio não revive", aceite_tardio, verificar_aceite_tardio),
        CasoDeContrato("pagamento conferido e cobrança aberta", pagamento, verificar_pagamento),
        CasoDeContrato("pagamento tardio não reabre", pago_tarde, verificar_pago_tarde),
        CasoDeContrato(
            "uma cobrança não quita dois pedidos", mesma_cobranca, verificar_mesma_cobranca
        ),
        CasoDeContrato("cobrança de outro pedido não quita", de_outro_pedido, verificar_emissao),
        CasoDeContrato("pedido editado é quitado pela revisão 2", editado, verificar_editado),
        CasoDeContrato(
            "cobrança de outra revisão não quita nem deixa expirar",
            de_outra_revisao,
            verificar_de_outra_revisao,
        ),
        CasoDeContrato("cobrança de outra conta não se mistura", de_outra_conta, verificar_emissao),
        CasoDeContrato("cobrança que ninguém emitiu não quita", nao_emitida, verificar_emissao),
        CasoDeContrato(
            "aceito sem cobrança expira", aceito_sem_cobranca, verificar_aceito_sem_cobranca
        ),
        CasoDeContrato("só a equipe cancela pedido pago", cancela_pago, verificar_cancela_pago),
        CasoDeContrato("item indisponível nega tudo", indisponivel, verificar_indisponivel),
        CasoDeContrato(
            "sem configuração não há padrão", sem_configuracao, verificar_sem_configuracao
        ),
        CasoDeContrato("loja, conta e cliente isolados", isolado, verificar_isolado),
        CasoDeContrato("crachá revogado nega até a repetição", revogado, verificar_revogado),
    ]


def _cobrar_destino(impl: ImplementacaoDoLink) -> None:
    """Liga a exigência do destino mostrado em quem, como o fake, a traz desligada."""
    exigir = getattr(impl, "exigir_destino_mostrado", None)
    if exigir is not None:
        exigir()


def casos_do_link(cenario: CenarioDePedido | None = None) -> list[CasoDeContrato]:
    """Verificações do que o link de pagamento acrescenta ao pedido v1 (ADR-136).

    Cada caso recebe uma ``ImplementacaoDoLink`` nas mesmas condições de ``casos_de_contrato``.
    """
    c = cenario or cenario_ficticio()
    primeiro, segundo, terceiro = (
        f"{nome}@example.com" for nome in ("primeiro", "segundo", "terceiro")
    )
    pelo_link = OrigemDoComando.LINK

    def do_link(email: str) -> dict[str, Any]:
        return {"origem": pelo_link, "pagador": Pagador(email=email)}

    def corrigir(r: Roteiro, email: str) -> ComandoDoPedido:
        return r.comando(_A.CORRIGIR_EMAIL, ator=c.cliente, **do_link(email))

    def do_outro_cliente(impl: ImplementacaoDoLink, numero: int) -> Roteiro:
        return Roteiro(
            impl, replace(c, cliente=c.outro_cliente, outro_cliente=c.cliente), numero=numero
        )

    def sem_email(*saidas: Any) -> None:
        for saida in saidas:
            _exigir("@" not in f"{saida!r}{saida}", "o e-mail do pagador saiu no resultado")

    def confirma(impl: ImplementacaoDoLink) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.RASCUNHO)
        r.mostrar_destino()
        comando = r.comando(_A.CONFIRMAR, **do_link(primeiro))
        saidas = [impl.comandos.executar(comando)]
        gravado = impl.email_gravado(r.pedido)
        mais_tarde = comando.valida_ate + timedelta(hours=1)
        mudancas: tuple[dict[str, Any], ...] = (
            {"pagador": Pagador(email=segundo)},
            {"pagador": None, "origem": OrigemDoComando.CONVERSA, "valida_ate": mais_tarde},
        )
        for mudanca in mudancas:
            repetido = comando.model_copy(update=mudanca)
            saidas.append(_tentar(partial(impl.comandos.executar, repetido)))
        outra_acao = comando.model_copy(
            update={"acao": _A.CANCELAR, "origem": None, "pagador": None}
        )
        erro = _tentar(lambda: impl.comandos.executar(outra_acao))
        return saidas, gravado, impl.email_gravado(r.pedido), erro, r.atual()

    def verificar_confirma(saida: Any) -> None:
        saidas, gravado, depois, erro, atual = saida
        for numero, feita in enumerate(saidas):
            _exigir(isinstance(feita, ComandoAplicado), f"não é repetição: {feita!r}")
            _exigir(feita.repetido is (numero > 0), "a repetição confirmou de novo")
            _exigir(feita.recibo == saidas[0].recibo, "a repetição mudou o recibo")
        _exigir(saidas[0].recibo.origem is pelo_link, "o recibo não diz que veio pelo link")
        _exigir(gravado == primeiro, "a confirmação não gravou o e-mail")
        _exigir(depois == primeiro, "o segundo e-mail trocou o primeiro")
        _exigir(atual.versao == 2, "a repetição mudou o pedido")
        _exigir(isinstance(erro, ChaveDeComandoReutilizada), "a chave serviu a outra ação")
        sem_email(*saidas, erro, atual)

    def origem(impl: ImplementacaoDoLink) -> Any:
        recibos = []
        for numero, de_onde in enumerate((OrigemDoComando.CONVERSA, None), 1):
            r = Roteiro(impl, c, numero)
            r.levar_a(_E.RASCUNHO)
            recibos.append(r.fazer(_A.CONFIRMAR, origem=de_onde))
        return recibos

    def verificar_origem(saidas: Any) -> None:
        for feita, esperada in zip(saidas, (OrigemDoComando.CONVERSA, None), strict=True):
            _exigir(isinstance(feita, ComandoAplicado), f"confirmação negada: {feita!r}")
            _exigir(feita.recibo.origem is esperada, "o recibo inventou a origem")

    def negada(impl: ImplementacaoDoLink) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.RASCUNHO)
        r.mostrar_destino()
        impl.esgotar(c.itens[0].id)
        return r.fazer(_A.CONFIRMAR, **do_link(primeiro)), impl.email_gravado(r.pedido)

    def verificar_negada(saida: Any) -> None:
        _exigir_negado(saida[0], _M.INDISPONIVEL)
        _exigir(saida[1] is None, "confirmação negada deixou o e-mail gravado")
        sem_email(saida[0])

    def nasce(impl: ImplementacaoDoLink) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.RASCUNHO)
        r.mostrar_destino()
        confirmacao = r.comando(_A.CONFIRMAR, **do_link(primeiro))
        impl.comandos.executar(confirmacao)
        r.fazer(_A.ACEITAR)
        impl.recusar_email(r.pedido)
        correcao = corrigir(r, segundo)
        impl.comandos.executar(correcao)
        antes = impl.email_gravado(r.pedido)
        r.cobrar()
        restos = [impl.email_gravado(r.pedido)]
        repetidas = []
        for comando in (confirmacao, correcao):
            repetidas.append(impl.comandos.executar(comando))
            restos.append(impl.email_gravado(r.pedido))
        return antes, restos, repetidas

    def verificar_nasce(saida: Any) -> None:
        antes, restos, repetidas = saida
        _exigir(antes == segundo, "sem e-mail para cobrar")
        _exigir(restos[0] is None, "a cobrança nasceu e o e-mail ficou")
        _exigir(restos[1:] == [None, None], "a repetição trouxe o e-mail de volta")
        for repetida in repetidas:
            _exigir(isinstance(repetida, ComandoAplicado) and repetida.repetido, "não repetiu")

    def encerra(impl: ImplementacaoDoLink) -> Any:
        restos = []
        for numero, fim in enumerate((_A.CANCELAR, _A.RECUSAR, _A.EXPIRAR, None), 1):
            r = Roteiro(impl, c, numero)
            r.levar_a(_E.RASCUNHO)
            r.fazer(_A.CONFIRMAR, **do_link(primeiro))
            gravado = impl.email_gravado(r.pedido)
            if fim is None:
                impl.comandos.revisar(r.pedir("rev-2", versao_esperada=r.atual().versao))
            else:
                if fim is _A.EXPIRAR:
                    r.vencer_prazo()
                r.fazer(fim)
            restos.append((gravado, impl.email_gravado(r.pedido)))
        return restos

    def verificar_encerra(restos: Any) -> None:
        _exigir(restos == [(primeiro, None)] * 4, "o e-mail ficou depois de a confirmação cair")

    def destino(impl: ImplementacaoDoLink) -> Any:
        _cobrar_destino(impl)
        r = Roteiro(impl, c)
        r.levar_a(_E.RASCUNHO)
        antes = r.comando(_A.CONFIRMAR, **do_link(primeiro))
        negados = [impl.comandos.executar(antes)]
        resto = impl.email_gravado(r.pedido)
        r.mostrar_destino()
        impl.comandos.revisar(r.pedir("rev-2", versao_esperada=r.atual().versao))
        vigente = r.comando(_A.CONFIRMAR)
        negados.append(impl.comandos.executar(vigente))
        r.mostrar_destino()
        busca = Roteiro(impl, c, 2)
        impl.comandos.revisar(
            busca.pedir(modalidade=ModalidadeDoPedido.RETIRADA, destino=None),
        )
        feitos = (
            impl.comandos.executar(vigente),
            impl.comandos.executar(busca.comando(_A.CONFIRMAR)),
        )
        return negados, resto, feitos

    def verificar_destino(saida: Any) -> None:
        negados, resto, feitos = saida
        _todos_negados(_M.DESTINO_NAO_MOSTRADO, negados)
        _exigir(resto is None, "confirmação negada deixou o e-mail gravado")
        for feito in feitos:
            _exigir(isinstance(feito, ComandoAplicado), f"destino mostrado e negou: {feito!r}")

    def envio_do_destino(impl: ImplementacaoDoLink) -> Any:
        _cobrar_destino(impl)
        saidas = []
        sem_efeito = [envio for envio in EnvioDoDestino if envio is not EnvioDoDestino.EFETIVADO]
        for numero, envio in enumerate(sem_efeito, 1):
            r = Roteiro(impl, c, numero)
            r.levar_a(_E.RASCUNHO)
            impl.mostrar_destino(r.pedido, r.atual().revisao, envio)
            comando = r.comando(_A.CONFIRMAR, **do_link(primeiro))
            negado = impl.comandos.executar(comando)
            resto = impl.email_gravado(r.pedido)
            r.mostrar_destino()
            saidas.append((negado, resto, impl.comandos.executar(comando)))
        return saidas

    def verificar_envio_do_destino(saidas: Any) -> None:
        for negado, resto, feito in saidas:
            _exigir_negado(negado, _M.DESTINO_NAO_MOSTRADO)
            _exigir(resto is None, "confirmação negada deixou o e-mail gravado")
            _exigir(isinstance(feito, ComandoAplicado), f"destino mostrado e negou: {feito!r}")

    def exige_email(impl: ImplementacaoDoLink) -> Any:
        impl.exigir_email()
        r = Roteiro(impl, c)
        r.levar_a(_E.RASCUNHO)
        return (
            r.fazer(_A.CONFIRMAR, origem=OrigemDoComando.CONVERSA),
            r.fazer(_A.CONFIRMAR, origem=pelo_link),
            r.fazer(_A.CONFIRMAR, **do_link(primeiro)),
        )

    def verificar_exige_email(saidas: Any) -> None:
        _todos_negados(_M.EMAIL_AUSENTE, saidas[:2])
        _exigir(isinstance(saidas[2], ComandoAplicado), f"com e-mail e negou: {saidas[2]!r}")

    def limite_do_cliente(impl: ImplementacaoDoLink) -> Any:
        impl.limitar(cliente=1)
        aberto, barrado, alheio = Roteiro(impl, c), Roteiro(impl, c, 2), do_outro_cliente(impl, 3)
        na_outra_loja = Roteiro(impl, replace(c, escopo=c.outra_loja, outra_loja=c.escopo), 4)
        aberto.levar_a(_E.RASCUNHO)
        confirmacao = aberto.comando(_A.CONFIRMAR)
        aberto.mostrar_destino()
        impl.comandos.executar(confirmacao)
        aberto.fazer(_A.ACEITAR)
        for r in (barrado, alheio, na_outra_loja):
            r.levar_a(_E.RASCUNHO)
        negada = barrado.fazer(_A.CONFIRMAR)
        livres = [impl.comandos.executar(confirmacao)]
        livres += [r.fazer(_A.CONFIRMAR) for r in (alheio, na_outra_loja)]
        aberto.cobrar()
        aberto.fazer(_A.REGISTRAR_PAGAMENTO)
        return negada, [*livres, barrado.fazer(_A.CONFIRMAR)]

    def verificar_limite_do_cliente(saida: Any) -> None:
        _exigir_negado(saida[0], _M.LIMITE_DO_CLIENTE)
        for livre in saida[1]:
            _exigir(isinstance(livre, ComandoAplicado), f"fora do limite e negou: {livre!r}")
        _exigir(saida[1][0].repetido, "quem já confirmou não viu o próprio recibo")

    def limite_da_loja(impl: ImplementacaoDoLink) -> Any:
        impl.limitar(loja=1)
        aberto, barrado = Roteiro(impl, c), do_outro_cliente(impl, 2)
        # O pedido aberto na outra loja não ocupa a vaga desta; o já aceito ocupa.
        Roteiro(impl, replace(c, escopo=c.outra_loja, outra_loja=c.escopo), 3).levar_a(
            _E.AGUARDANDO_ACEITE
        )
        aberto.levar_a(_E.ACEITO)
        barrado.levar_a(_E.RASCUNHO)
        negada = barrado.fazer(_A.CONFIRMAR, **do_link(primeiro))
        resto = impl.email_gravado(barrado.pedido)
        aberto.fazer(_A.CANCELAR)
        return negada, resto, barrado.fazer(_A.CONFIRMAR)

    def verificar_limite_da_loja(saida: Any) -> None:
        _exigir_negado(saida[0], _M.LIMITE_DA_LOJA)
        _exigir(saida[1] is None, "confirmação negada deixou o e-mail gravado")
        _exigir(isinstance(saida[2], ComandoAplicado), "a vaga aberta não foi usada")

    def simultaneas(impl: ImplementacaoDoLink) -> Any:
        rodadas = []
        limites: tuple[dict[str, int], ...] = ({"loja": 1}, {"cliente": 1})
        for rodada, limite in enumerate(limites):
            impl.limitar(**limite)
            roteiros = [Roteiro(impl, c, rodada * 4 + n) for n in range(1, 5)]
            comandos = []
            for r in roteiros:
                r.levar_a(_E.RASCUNHO)
                r.mostrar_destino()
                comandos.append(r.comando(_A.CONFIRMAR, **do_link(primeiro)))
            largada = threading.Barrier(len(comandos))

            def confirmar(
                comando: ComandoDoPedido, largada: threading.Barrier = largada
            ) -> ComandoAplicado | ComandoNegado:
                largada.wait(timeout=30)
                return impl.comandos.executar(comando)

            with ThreadPoolExecutor(len(comandos)) as executor:
                saidas = list(executor.map(confirmar, comandos))
            rodadas.append((saidas, [impl.email_gravado(r.pedido) for r in roteiros]))
            for r, saida in zip(roteiros, saidas, strict=True):
                if isinstance(saida, ComandoAplicado):
                    r.fazer(_A.CANCELAR)
        return rodadas

    def verificar_simultaneas(rodadas: Any) -> None:
        motivos = (_M.LIMITE_DA_LOJA, _M.LIMITE_DO_CLIENTE)
        for (saidas, emails), motivo in zip(rodadas, motivos, strict=True):
            negadas = [saida for saida in saidas if isinstance(saida, ComandoNegado)]
            _exigir(len(saidas) - len(negadas) == 1, "simultâneas passaram do limite")
            _todos_negados(motivo, negadas)
            for saida, email in zip(saidas, emails, strict=True):
                esperado = primeiro if isinstance(saida, ComandoAplicado) else None
                _exigir(email == esperado, "o e-mail não seguiu a confirmação")

    def confere_a_correcao(impl: ImplementacaoDoLink) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.RASCUNHO)
        r.fazer(_A.CONFIRMAR, **do_link(primeiro))
        r.fazer(_A.ACEITAR)
        impl.recusar_email(r.pedido)
        certo = corrigir(r, segundo)
        mudancas: tuple[dict[str, Any], ...] = (
            {"chave": "errada-1", "ator": c.outro_cliente},
            {"chave": "errada-2", "valida_ate": impl.agora()},
            {"chave": "errada-3", "versao_esperada": certo.versao_esperada - 1},
        )
        saidas = [impl.comandos.executar(certo.model_copy(update=m)) for m in mudancas]
        impl.despublicar_configuracao()
        saidas.append(impl.comandos.executar(certo))
        return saidas, impl.email_gravado(r.pedido), certo.versao_esperada, r.atual()

    def verificar_confere_a_correcao(saida: Any) -> None:
        saidas, email, versao, atual = saida
        motivos = (
            _M.NAO_ENCONTRADO,
            _M.COMANDO_VENCIDO,
            _M.VERSAO_OBSOLETA,
            _M.CONFIGURACAO_AUSENTE,
        )
        for negada, motivo in zip(saidas, motivos, strict=True):
            _exigir_negado(negada, motivo)
        _exigir(email != segundo and atual.versao == versao, "correção negada mudou o pedido")

    def corrige(impl: ImplementacaoDoLink) -> Any:
        r = Roteiro(impl, c)
        r.levar_a(_E.RASCUNHO)
        r.fazer(_A.CONFIRMAR, **do_link(primeiro))
        r.fazer(_A.ACEITAR)
        antes = r.atual()
        cedo = impl.comandos.executar(corrigir(r, segundo))
        impl.recusar_email(r.pedido)
        impl.ir_para(impl.agora() + timedelta(seconds=1))
        comando = corrigir(r, segundo)
        feita = impl.comandos.executar(comando)
        gravados = [impl.email_gravado(r.pedido)]
        outro = comando.model_copy(update={"pagador": Pagador(email=terceiro)})
        repetida = _tentar(lambda: impl.comandos.executar(outro))
        gravados.append(impl.email_gravado(r.pedido))
        de_novo = impl.comandos.executar(corrigir(r, terceiro))
        depois = r.atual()
        r.cobrar()
        return (
            (cedo, de_novo),
            feita,
            repetida,
            gravados,
            (antes, depois),
            r.fazer(_A.REGISTRAR_PAGAMENTO),
        )

    def verificar_corrige(saida: Any) -> None:
        negadas, feita, repetida, gravados, (antes, depois), paga = saida
        _todos_negados(_M.CORRECAO_NAO_PEDIDA, negadas)
        _exigir(isinstance(feita, ComandoAplicado), f"correção negada: {feita!r}")
        _exigir(feita.recibo.origem is pelo_link, "o recibo não diz que veio pelo link")
        _exigir(
            isinstance(repetida, ComandoAplicado) and repetida.repetido,
            f"outro e-mail na mesma correção não é repetição: {repetida!r}",
        )
        _exigir(gravados == [segundo, segundo], "o e-mail corrigido não é o primeiro da correção")
        _exigir(depois.estado is _E.ACEITO, "corrigir o e-mail mudou o estado")
        _exigir(depois.versao == antes.versao + 1, "a versão não somou um")
        _exigir(depois.prazo == antes.prazo, "corrigir o e-mail renovou o prazo")
        _exigir(isinstance(paga, ComandoAplicado), f"pedido corrigido não foi quitado: {paga!r}")
        sem_email(*negadas, feita, repetida)

    def limite_de_correcoes(impl: ImplementacaoDoLink) -> Any:
        impl.limitar(correcoes=1)
        r, vencido = Roteiro(impl, c), Roteiro(impl, c, 2)
        for pedido in (r, vencido):
            pedido.levar_a(_E.ACEITO)
            impl.recusar_email(pedido.pedido)
        primeira = impl.comandos.executar(corrigir(r, segundo))
        impl.recusar_email(r.pedido)
        segunda = impl.comandos.executar(corrigir(r, terceiro))
        vencido.vencer_prazo()
        return primeira, segunda, impl.comandos.executar(corrigir(vencido, segundo))

    def verificar_limite_de_correcoes(saida: Any) -> None:
        _exigir(isinstance(saida[0], ComandoAplicado), f"correção negada: {saida[0]!r}")
        _exigir_negado(saida[1], _M.LIMITE_DE_CORRECOES)
        _exigir_negado(saida[2], _M.PRAZO_VENCIDO)

    def preparo(impl: ImplementacaoDoLink) -> Any:
        saidas = []
        for numero, motivo in enumerate(IMPEDEM_O_PREPARO, 1):
            r = Roteiro(impl, c, numero)
            r.levar_a(_E.PAGO)
            comando = r.comando(_A.INICIAR_PREPARO)
            impl.ler_cobranca(r.pedido, motivo)
            negado = impl.comandos.executar(comando)
            depois = None
            if motivo is not _M.COBRANCA_DEVOLVIDA:
                impl.ler_cobranca(r.pedido, None)
                depois = impl.comandos.executar(comando)
            saidas.append((motivo, negado, depois))
        return saidas

    def verificar_preparo(saidas: Any) -> None:
        for motivo, negado, depois in saidas:
            _exigir_negado(negado, motivo)
            _exigir(negado.atual.estado is _E.PAGO, "a negativa mudou o pedido")
            if motivo is not _M.COBRANCA_DEVOLVIDA:
                _exigir(isinstance(depois, ComandoAplicado), f"resolvida e negou: {depois!r}")

    def cancela_com_ressalva(impl: ImplementacaoDoLink) -> Any:
        saidas = []
        for numero, motivo in enumerate(IMPEDEM_O_PREPARO, 1):
            r = Roteiro(impl, c, numero)
            r.levar_a(_E.PAGO)
            impl.ler_cobranca(r.pedido, motivo)
            saidas.append((r.fazer(_A.CANCELAR), r.atual()))
        return saidas

    def verificar_cancela_com_ressalva(saidas: Any) -> None:
        for cancelado, atual in saidas:
            _exigir(isinstance(cancelado, ComandoAplicado), f"a equipe não cancela: {cancelado!r}")
            _exigir(atual.estado is _E.CANCELADO, "o pedido não foi cancelado")

    return [
        CasoDeContrato("o link grava o primeiro e-mail e a origem", confirma, verificar_confirma),
        CasoDeContrato("o recibo não inventa a origem", origem, verificar_origem),
        CasoDeContrato("confirmação negada não grava o e-mail", negada, verificar_negada),
        CasoDeContrato("o e-mail sai com a confirmação desfeita", encerra, verificar_encerra),
        CasoDeContrato("entrega exige o destino da revisão mostrado", destino, verificar_destino),
        CasoDeContrato(
            "só o envio efetivado mostra o destino", envio_do_destino, verificar_envio_do_destino
        ),
        CasoDeContrato("o e-mail sai quando a cobrança nasce", nasce, verificar_nasce),
        CasoDeContrato("e-mail exigido e ausente nega", exige_email, verificar_exige_email),
        CasoDeContrato(
            "limite de pedidos abertos do cliente", limite_do_cliente, verificar_limite_do_cliente
        ),
        CasoDeContrato(
            "limite de pedidos abertos da loja", limite_da_loja, verificar_limite_da_loja
        ),
        CasoDeContrato(
            "confirmações simultâneas respeitam o limite", simultaneas, verificar_simultaneas
        ),
        CasoDeContrato(
            "a correção confere cliente, validade, versão e configuração",
            confere_a_correcao,
            verificar_confere_a_correcao,
        ),
        CasoDeContrato("corrige o e-mail só depois da recusa", corrige, verificar_corrige),
        CasoDeContrato(
            "teto e prazo da correção", limite_de_correcoes, verificar_limite_de_correcoes
        ),
        CasoDeContrato("cobrança com ressalva impede o preparo", preparo, verificar_preparo),
        CasoDeContrato(
            "a equipe cancela cobrança com ressalva",
            cancela_com_ressalva,
            verificar_cancela_com_ressalva,
        ),
    ]
