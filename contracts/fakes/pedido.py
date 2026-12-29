"""Fake do pedido v1 e casos de contrato compartilhados. Contrato: pedido v1.

- ``PedidoFalso``: kernel em memória, com ``comandos`` e ``consulta`` em objetos separados.
- ``casos_de_contrato``: para quem implementa as duas portas (core). Recebem uma
  ``ImplementacaoDePedido``, que soma às portas os ganchos do ensaio.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from contracts.catalogo import Disponibilidade, EscopoDoCatalogo, ItemDeCatalogo
from contracts.conta import LojaRef
from contracts.dinheiro import Moeda, Money
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.catalogo import escopo_ficticio, item_ficticio
from contracts.pedido import (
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


@dataclass(frozen=True, slots=True)
class LojaFalsa:
    """O que a loja publicou. Os prazos não têm valor padrão: quem ensaia escolhe (ADR-119).

    ``taxas`` dá a taxa de entrega de cada destino atendido; destino ausente não é atendido.
    """

    itens: tuple[ItemDeCatalogo, ...]
    validade_da_revisao: timedelta
    prazo_de_aceite: timedelta
    prazo_de_pagamento: timedelta
    taxas: Mapping[str, Money]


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
            antiga = self._repeticao(pedido.pedido.tenant_id, pedido.chave, pedido)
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
            e.aplicados[(pedido.pedido.tenant_id, pedido.chave)] = (pedido, revisao)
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
            recibo = self._repeticao(comando.pedido.tenant_id, comando.chave, comando)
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
            registro.atual = SituacaoDoPedido(
                pedido=antes.pedido,
                loja=antes.loja,
                revisao=antes.revisao,
                estado=para,
                versao=antes.versao + 1,
                prazo=e.agora + prazos[para] if para in prazos else None,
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
            )
            e.aplicados[(comando.pedido.tenant_id, comando.chave)] = (comando, recibo)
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
            (acao in (_A.CONFIRMAR, _A.ACEITAR) and vencido, _M.PRAZO_VENCIDO),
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
            (acao in (_A.CONFIRMAR, _A.ACEITAR) and not e.configurada, _M.CONFIGURACAO_AUSENTE),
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
        """As lojas ficam sem prazo publicado."""

    def emitir_cobranca(self, cobranca: str, pedido: PedidoRef, revisao: int) -> None:
        """Grava a cobrança como emitida para essa revisão e ainda aberta.

        Só grava, sem conferir o estado: a revisão existe, mas pode não ser a vigente, e o pedido da
        outra conta segue em rascunho. Os casos não repetem o id na mesma conta nem deixam duas
        cobranças abertas no mesmo pedido.
        """


@dataclass(frozen=True, slots=True)
class CenarioDePedido:
    """O que a implementação sob teste precisa ter cadastrado, nos três escopos.

    ``itens`` são dois, disponíveis, e ``taxas`` tem o ``destino``. Cliente e equipe existem na
    conta de ``escopo`` e de ``outra_loja``. Os prazos são do ensaio, não sugestão para loja.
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
        itens=(item_ficticio(), item_ficticio("S", "Suco", 750)),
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

    def fazer(self, acao: AcaoDoPedido, **mudancas: Any) -> ComandoAplicado | ComandoNegado:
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
    relógio em ``cenario.inicio``.
    """
    c = cenario or cenario_ficticio()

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
        precos = {linha.item: linha.unitario for linha in lida.preco.linhas}
        _exigir(precos == {i.id: i.preco for i in c.itens}, "preço que não é o do catálogo")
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
