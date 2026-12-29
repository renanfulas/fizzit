"""Revisão gravada e transições do pedido v1, na transação de quem chamou (ADR-54, ADR-82).

Uma negativa pode gravar alerta: quem chama confirma a transação também nesse caso.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import NAMESPACE_OID, UUID, uuid5

from sqlalchemy import Connection

from contracts.canal import DeliveryStatus
from contracts.catalogo import Disponibilidade, EscopoDoCatalogo, ItensConsultados, SemCatalogo
from contracts.conta import LojaRef
from contracts.pagador import Pagador
from contracts.pedido import (
    ESTADOS_ABERTOS,
    ESTADOS_COM_PAGAMENTO,
    ESTADOS_EDITAVEIS,
    TRANSICOES,
    AtorDoComando,
    ChaveDeComandoReutilizada,
    ComandoAplicado,
    ComandoDoPedido,
    ComandoNegado,
    ItemPedido,
    PedidoDeRevisao,
    PedidoRef,
    ReciboDoComando,
    RevisaoCriada,
    RevisaoDoPedido,
    SituacaoDoPedido,
    TipoDeAtor,
)
from contracts.pedido import AcaoDoPedido as Acao
from contracts.pedido import EstadoDoPedido as Estado
from contracts.pedido import MotivoDaNegativa as Motivo
from core.base.api import ChaveDaConta, conta_da_transacao, exigir_chave_da_transacao
from core.efeitos import api as efeitos
from core.kernel.dominio.pedido import (
    CobrancasDoPedido,
    DadosDaVenda,
    conferir_comando,
    impede_o_preparo,
)
from core.kernel.dominio.preco_do_pedido import precificar
from core.kernel.infra import pedido as repositorio
from core.kernel.infra.pedido import PedidoGravado
from core.observabilidade.api import iniciar_span
from core.recursos import api as recursos

_CONFIRMADOS = ESTADOS_ABERTOS | ESTADOS_COM_PAGAMENTO

type LeituraDaVenda = Callable[
    [Connection, EscopoDoCatalogo, tuple[str, ...], str | None, datetime], DadosDaVenda | None
]
"""O que a loja publicou, para os itens e o destino; `None` se falta alguma configuração."""

type LeituraDasCobrancas = Callable[[Connection, PedidoRef], CobrancasDoPedido]
"""As cobranças do pedido, lidas do banco com o pedido já travado."""

type AutorizacaoDoPedido = Callable[[Connection, AtorDoComando, LojaRef, Acao | None], bool]
"""O acesso de agora. Sem ação, é a revisão."""

type EfeitosDoPedido = Callable[
    [Connection, ComandoDoPedido, SituacaoDoPedido, SituacaoDoPedido, RevisaoDoPedido], None
]
"""Grava as intenções na outbox, com a situação anterior, a nova e a revisão vigente."""


@dataclass(frozen=True, slots=True)
class PortasDoPedido:
    """O que o ponto de entrada liga ao kernel. Todas usam a transação recebida, sem rede."""

    ler_venda: LeituraDaVenda
    ler_cobrancas: LeituraDasCobrancas
    autorizar: AutorizacaoDoPedido
    gravar_efeitos: EfeitosDoPedido


# --- Revisão -------------------------------------------------------------------------------------


def revisar_pedido(
    tx: Connection,
    chave: ChaveDaConta,
    pedido: PedidoDeRevisao,
    *,
    agora: datetime,
    portas: PortasDoPedido,
) -> RevisaoCriada | ComandoNegado:
    """Calcula o preço publicado e grava uma revisão imutável antes de exibi-la.

    Garantias de `ComandosDoPedido.revisar`. Preço publicado incoerente levanta `ErroDePedido`.
    """
    conta = exigir_chave_da_transacao(tx, chave)
    if conta != pedido.pedido.tenant_id:
        return _negar(Motivo.NAO_ENCONTRADO)
    agora = _utc(agora)
    repositorio.travar(tx, pedido.pedido, pedido.chave)
    gravado = repositorio.ler_pedido(tx, pedido.pedido)
    atual = None if gravado is None else gravado.situacao
    if gravado is None:
        if pedido.versao_esperada is not None:
            return _negar(Motivo.NAO_ENCONTRADO)
    elif (
        gravado.cliente != pedido.cliente
        or _revisao_vigente(tx, chave, gravado.situacao).escopo != pedido.escopo
    ):
        return _negar(Motivo.NAO_ENCONTRADO)
    if not portas.autorizar(tx, pedido.ator, pedido.escopo.loja, None):
        return _negar(Motivo.NAO_AUTORIZADO)
    comparavel = pedido.model_dump(mode="json")
    recibo = _repeticao(tx, conta, pedido.chave, comparavel)
    if isinstance(recibo, int) and atual is not None:
        criada = repositorio.ler_revisao(tx, chave, pedido.pedido, recibo)
        assert criada is not None
        return RevisaoCriada(revisao=criada, atual=atual, repetido=True)
    if agora >= pedido.valida_ate:
        return _negar(Motivo.COMANDO_VENCIDO, atual)
    if pedido.versao_esperada != (None if atual is None else atual.versao):
        return _negar(Motivo.VERSAO_OBSOLETA, atual)
    if atual is not None and atual.estado not in ESTADOS_EDITAVEIS:
        return _negar(Motivo.ESTADO_NAO_PERMITE, atual)

    ids = tuple(item.item for item in pedido.itens)
    dados = portas.ler_venda(tx, pedido.escopo, ids, pedido.destino, agora)
    if dados is None:
        return _negar(Motivo.CONFIGURACAO_AUSENTE, atual)
    motivo, faltam = _venda_impede(dados, pedido.escopo, ids, pedido.destino)
    if motivo is not None:
        return _negar(motivo, atual, faltam)
    preco = precificar(pedido, dados.catalogo, taxa_de_entrega=dados.taxa_de_entrega)
    if isinstance(preco, ComandoNegado):
        return _negar(preco.motivo, atual, preco.itens)
    assert isinstance(dados.catalogo, ItensConsultados)
    revisao = RevisaoDoPedido(
        pedido=pedido.pedido,
        escopo=pedido.escopo,
        cliente=pedido.cliente,
        revisao=1 if atual is None else atual.revisao + 1,
        versao=1 if atual is None else atual.versao + 1,
        modalidade=pedido.modalidade,
        destino=pedido.destino,
        preco=preco,
        versao_do_catalogo=dados.catalogo.versao,
        versao_da_configuracao=dados.versao_da_configuracao,
        criada_em=agora,
        valida_ate=agora + dados.validade_da_revisao,
    )
    if atual is not None and atual.estado is Estado.AGUARDANDO_ACEITE:
        solta = recursos.liberar(
            tx, pedido.pedido, atual.revisao, recursos.MotivoDaLiberacao.REVISAO, agora=agora
        )
        if isinstance(solta, recursos.ReservaNegada):
            return _negar(Motivo.COBRANCA_ABERTA, atual)
        repositorio.apagar_pagador(tx, pedido.pedido)
    nova = SituacaoDoPedido(
        pedido=pedido.pedido,
        loja=pedido.escopo.loja,
        revisao=revisao.revisao,
        estado=Estado.RASCUNHO,
        versao=revisao.versao,
        prazo=revisao.valida_ate,
        atualizado_em=agora,
    )
    repositorio.gravar_situacao(tx, nova, atual, cliente=pedido.cliente)
    repositorio.gravar_revisao(tx, chave, revisao)
    repositorio.gravar_recibo(tx, pedido.pedido, pedido.chave, comparavel, revisao.revisao)
    return RevisaoCriada(revisao=revisao, atual=nova, repetido=False)


# --- Comando -------------------------------------------------------------------------------------


def executar_comando_do_pedido(
    tx: Connection,
    chave: ChaveDaConta,
    comando: ComandoDoPedido,
    *,
    agora: datetime,
    portas: PortasDoPedido,
) -> ComandoAplicado | ComandoNegado:
    """Aplica uma transição, a reserva, o recibo e as intenções na mesma transação, ou nada.

    Garantias de `ComandosDoPedido.executar`. Exceção de uma porta desfaz tudo no ponto de entrada.
    """
    conta = exigir_chave_da_transacao(tx, chave)
    with iniciar_span(
        "kernel.executar_comando",
        {
            "fizzit.modulo": "kernel",
            "fizzit.operacao": comando.acao.value,
            "fizzit.tenant": conta,
            "fizzit.loja_id": comando.loja.id,
            "fizzit.pedido_id": comando.pedido.id,
            "fizzit.revisao": comando.revisao,
        },
    ) as span:
        saida = _executar(tx, chave, comando, _utc(agora), portas)
        if isinstance(saida, ComandoNegado):
            span.definir_atributos({"fizzit.resultado": "recusado"})
        else:
            resultado = "repetido" if saida.repetido else "ok"
            span.definir_atributos({"fizzit.resultado": resultado})
        return saida


def _executar(
    tx: Connection,
    chave: ChaveDaConta,
    comando: ComandoDoPedido,
    agora: datetime,
    portas: PortasDoPedido,
) -> ComandoAplicado | ComandoNegado:
    conta, pedido, acao = chave.conta, comando.pedido, comando.acao
    if conta != pedido.tenant_id:
        return _negar(Motivo.NAO_ENCONTRADO)
    repositorio.travar(tx, pedido, comando.chave)
    gravado = repositorio.ler_pedido(tx, pedido)
    if (
        gravado is None
        or gravado.situacao.loja != comando.loja
        or (comando.ator.tipo is TipoDeAtor.CLIENTE and comando.ator.id != gravado.cliente)
    ):
        return _negar(Motivo.NAO_ENCONTRADO)
    if not portas.autorizar(tx, comando.ator, comando.loja, acao):
        return _negar(Motivo.NAO_AUTORIZADO)
    atual = gravado.situacao
    comparavel = comando.para_comparar()
    anterior = _repeticao(tx, conta, comando.chave, comparavel)
    if isinstance(anterior, ReciboDoComando):
        return ComandoAplicado(recibo=anterior, atual=atual, repetido=True)
    motivo = conferir_comando(comando, atual, agora)
    if motivo is not None:
        return _negar(motivo, atual)
    revisao = _revisao_vigente(tx, chave, atual)

    prazo = _preparar(_Contexto(tx, comando, gravado, revisao, agora, portas))
    if isinstance(prazo, ComandoNegado):
        return prazo
    nova = SituacaoDoPedido(
        pedido=pedido,
        loja=atual.loja,
        revisao=atual.revisao,
        versao=atual.versao + 1,
        estado=TRANSICOES[atual.estado, acao],
        prazo=prazo,
        atualizado_em=agora,
    )
    recibo = ReciboDoComando(
        chave=comando.chave,
        acao=acao,
        pedido=pedido,
        revisao=nova.revisao,
        de=atual.estado,
        para=nova.estado,
        versao=nova.versao,
        ator=comando.ator,
        aplicado_em=agora,
        origem=comando.origem,
    )
    repositorio.gravar_situacao(
        tx, nova, atual, cliente=gravado.cliente, corrige_email=acao is Acao.CORRIGIR_EMAIL
    )
    repositorio.gravar_recibo(tx, pedido, comando.chave, comparavel, recibo)
    if nova.estado not in ESTADOS_ABERTOS:
        repositorio.apagar_pagador(tx, pedido)
    elif comando.pagador is not None:
        repositorio.gravar_pagador(tx, chave, pedido, comando.pagador)
    if acao is Acao.EXPIRAR and atual.estado is Estado.AGUARDANDO_ACEITE:
        alertar_pedido(tx, pedido, "prazo_de_aceite_vencido")
    if acao is Acao.CANCELAR and atual.estado in ESTADOS_COM_PAGAMENTO:
        alertar_pedido(tx, pedido, "pedido_pago_cancelado")
    portas.gravar_efeitos(tx, comando, atual, nova, revisao)
    return ComandoAplicado(recibo=recibo, atual=nova, repetido=False)


@dataclass(frozen=True, slots=True)
class _Contexto:
    """O comando já conferido contra a situação gravada, com o pedido travado."""

    tx: Connection
    comando: ComandoDoPedido
    gravado: PedidoGravado
    revisao: RevisaoDoPedido
    agora: datetime
    portas: PortasDoPedido

    @property
    def atual(self) -> SituacaoDoPedido:
        return self.gravado.situacao

    @property
    def itens(self) -> tuple[str, ...]:
        return tuple(linha.item for linha in self.revisao.preco.linhas)

    def negar(self, motivo: Motivo, itens: tuple[str, ...] = ()) -> ComandoNegado:
        return _negar(motivo, self.atual, itens)

    def ler_venda(self) -> DadosDaVenda | None:
        r = self.revisao
        return self.portas.ler_venda(self.tx, r.escopo, self.itens, r.destino, self.agora)

    def ler_cobrancas(self) -> CobrancasDoPedido:
        return self.portas.ler_cobrancas(self.tx, self.atual.pedido)


def _preparar(c: _Contexto) -> datetime | ComandoNegado | None:
    """Confere o que depende da ação e mexe na reserva. Devolve o prazo do estado seguinte."""
    match c.comando.acao:
        case Acao.CONFIRMAR:
            return _confirmar(c)
        case Acao.ACEITAR:
            return _aceitar(c)
        case Acao.REGISTRAR_PAGAMENTO:
            return _registrar_pagamento(c)
        case Acao.INICIAR_PREPARO:
            return _iniciar_preparo(c)
        case Acao.CORRIGIR_EMAIL:
            return _corrigir_email(c)
        case _:
            return _encerrar(c)


def _confirmar(c: _Contexto) -> datetime | ComandoNegado:
    tx, atual, revisao = c.tx, c.atual, c.revisao
    dados = c.ler_venda()
    if dados is None:
        return c.negar(Motivo.CONFIGURACAO_AUSENTE)
    motivo, faltam = _venda_impede(dados, revisao.escopo, c.itens, revisao.destino)
    if motivo is not None and motivo is not Motivo.INDISPONIVEL:
        return c.negar(motivo)
    if revisao.destino is not None and not _destino_mostrado(tx, atual.pedido, atual.revisao):
        return c.negar(Motivo.DESTINO_NAO_MOSTRADO)
    if dados.exige_email and c.comando.pagador is None:
        return c.negar(Motivo.EMAIL_AUSENTE)
    do_cliente, da_loja = repositorio.contar_abertos(tx, atual.loja, c.gravado.cliente)
    if do_cliente >= dados.limite_por_cliente:
        alertar_pedido(tx, atual.pedido, "limite_do_cliente")
        return c.negar(Motivo.LIMITE_DO_CLIENTE)
    if da_loja >= dados.limite_por_loja:
        _alertar_limite_da_loja(tx, atual)
        return c.negar(Motivo.LIMITE_DA_LOJA)
    if motivo is not None:
        return c.negar(motivo, faltam)
    prazo = c.agora + dados.espera_do_aceite
    reservada = recursos.reservar(
        tx,
        atual.loja,
        atual.pedido,
        atual.revisao,
        [ItemPedido(item=x.item, quantidade=x.quantidade) for x in revisao.preco.linhas],
        expira_em=prazo,
        agora=c.agora,
    )
    if isinstance(reservada, recursos.ReservaNegada):
        return c.negar(Motivo.INDISPONIVEL, reservada.itens)
    return prazo


def _aceitar(c: _Contexto) -> datetime | ComandoNegado:
    dados = c.ler_venda()
    if dados is None:
        return c.negar(Motivo.CONFIGURACAO_AUSENTE)
    motivo, faltam = _venda_impede(dados, c.revisao.escopo, c.itens, c.revisao.destino)
    if motivo is not None:
        return c.negar(motivo, faltam)
    pedido = c.atual.pedido
    conferida = recursos.conferir_saldo_da_reserva(c.tx, pedido, c.atual.revisao)
    if isinstance(conferida, recursos.ReservaNegada):
        em_falta = conferida.itens
    else:
        # O saldo cobre este pedido, mas a contagem pode não cobrir todos os já prometidos. As
        # travas da conferência seguram os recursos até o fim da transação.
        em_falta = tuple(
            linha.item
            for linha in conferida.reserva.linhas
            if (recurso := recursos.ler_recurso(c.tx, linha.local, linha.item)) is None
            or recurso.falta > 0
        )
    if em_falta or isinstance(conferida, recursos.ReservaNegada):
        alertar_pedido(c.tx, pedido, "reserva_em_falta")
        return c.negar(Motivo.INDISPONIVEL, em_falta)
    return c.agora + dados.espera_do_pagamento


def _registrar_pagamento(c: _Contexto) -> ComandoNegado | None:
    pagamento, atual = c.comando.pagamento, c.atual
    assert pagamento is not None
    if c.ler_cobrancas().emitidas.get(pagamento.cobranca) != atual.revisao:
        return c.negar(Motivo.COBRANCA_DIVERGENTE)
    if pagamento.valor != c.revisao.preco.total:
        return c.negar(Motivo.VALOR_DIVERGENTE)
    # Pedido pago e reserva paga mudam juntos; repetir o que a cobrança já registrou não muda nada.
    paga = recursos.encerrar_cobranca(
        c.tx,
        atual.pedido,
        atual.revisao,
        pagamento.cobranca,
        recursos.DesfechoDaCobranca.PAGA,
    )
    if isinstance(paga, recursos.ReservaNegada):
        return c.negar(Motivo.COBRANCA_DIVERGENTE)
    return None


def _iniciar_preparo(c: _Contexto) -> ComandoNegado | None:
    impede = impede_o_preparo(c.ler_cobrancas().leitura)
    if impede is not None:
        return c.negar(impede)
    dados = c.ler_venda()
    if dados is None:
        return c.negar(Motivo.CONFIGURACAO_AUSENTE)
    motivo, faltam = _venda_impede(dados, c.revisao.escopo, c.itens, c.revisao.destino)
    if motivo is not None:
        return c.negar(motivo, faltam)
    pedido, revisao = c.atual.pedido, c.atual.revisao
    conferida = recursos.conferir_saldo_da_reserva(c.tx, pedido, revisao)
    if isinstance(conferida, recursos.ReservaNegada):
        alertar_pedido(c.tx, pedido, "pedido_pago_sem_estoque")
        return c.negar(Motivo.INDISPONIVEL, conferida.itens)
    if conferida.reserva.cobranca is not recursos.SituacaoDaCobranca.PAGA:
        return c.negar(Motivo.COBRANCA_DIVERGENTE)
    # Na mesma transação e com as mesmas travas da conferência: o próximo pedido vê o saldo menor.
    consumida = recursos.consumir(c.tx, pedido, revisao, agora=c.agora)
    if isinstance(consumida, recursos.ReservaNegada):
        raise RuntimeError("reserva mudou com a trava em mãos")
    return None


def _corrigir_email(c: _Contexto) -> datetime | ComandoNegado:
    """Só troca o e-mail: o prazo é o mesmo, e a cobrança nova sai em `gravar_efeitos`."""
    prazo = c.atual.prazo
    assert prazo is not None
    dados = c.ler_venda()
    if dados is not None and c.agora + dados.vencimento_minimo > prazo:
        return c.negar(Motivo.PRAZO_VENCIDO)
    if not c.gravado.email_recusado:
        return c.negar(Motivo.CORRECAO_NAO_PEDIDA)
    if dados is None:
        return c.negar(Motivo.CONFIGURACAO_AUSENTE)
    if c.gravado.correcoes >= dados.limite_de_correcoes:
        return c.negar(Motivo.LIMITE_DE_CORRECOES)
    return prazo


def _encerrar(c: _Contexto) -> ComandoNegado | None:
    """Recusa, cancelamento e vencimento. Solta a reserva, menos se ainda se pode receber.

    Com cobrança aberta, a reserva fica até o módulo de pagamentos provar que ela fechou (ADR-51).
    """
    acao, atual, cobrancas = c.comando.acao, c.atual, c.ler_cobrancas()
    reserva = recursos.ler_reserva(c.tx, atual.pedido, atual.revisao)
    ativa = reserva is not None and reserva.estado is recursos.EstadoDaReserva.ATIVA
    presa = [recursos.SituacaoDaCobranca.ABERTA]
    if acao is not Acao.CANCELAR:
        presa.append(recursos.SituacaoDaCobranca.PAGA)
    recebe = cobrancas.pode_receber or (reserva is not None and ativa and reserva.cobranca in presa)
    if recebe:
        return c.negar(Motivo.COBRANCA_ABERTA) if acao is Acao.EXPIRAR else None
    if not ativa:
        return None
    motivo = {
        Acao.CANCELAR: recursos.MotivoDaLiberacao.CANCELAMENTO,
        Acao.RECUSAR: recursos.MotivoDaLiberacao.RECUSA,
        Acao.EXPIRAR: recursos.MotivoDaLiberacao.VENCIMENTO,
    }[acao]
    solta = recursos.liberar(c.tx, atual.pedido, atual.revisao, motivo, agora=c.agora)
    if isinstance(solta, recursos.ReservaNegada):
        if solta.motivo is recursos.MotivoDaRecusa.PRAZO_NAO_VENCEU:
            return c.negar(Motivo.PRAZO_NAO_VENCEU)
        return c.negar(Motivo.COBRANCA_ABERTA)
    return None


def _venda_impede(
    dados: DadosDaVenda, escopo: EscopoDoCatalogo, ids: tuple[str, ...], destino: str | None
) -> tuple[Motivo | None, tuple[str, ...]]:
    """O que impede vender agora e, só com `indisponivel`, os itens que faltam."""
    if dados.catalogo.escopo != escopo:
        raise ValueError("venda lida de outro escopo")
    if destino is not None and not dados.destino_atendido:
        return Motivo.DESTINO_NAO_ATENDIDO, ()
    if not dados.loja_aberta or isinstance(dados.catalogo, SemCatalogo):
        return Motivo.INDISPONIVEL, ()
    vendaveis = {
        item.id
        for item in dados.catalogo.itens
        if item.disponibilidade is Disponibilidade.DISPONIVEL
    }
    faltam = tuple(item for item in ids if item not in vendaveis)
    return (Motivo.INDISPONIVEL if faltam else None), faltam


# --- Destino da entrega --------------------------------------------------------------------------


def registrar_envio_do_destino(
    tx: Connection, pedido: PedidoRef, revisao: int, operacao: UUID
) -> None:
    """Liga à revisão o envio, já na outbox, da mensagem que mostra o endereço dela.

    Chame na transação que registrou a operação. Cada reenvio é outro registro. Levanta
    `ValueError` se a operação não existe, se a mensagem não vai ao cliente do pedido ou se ela já
    mostra outra revisão: a exceção desfaz também o envio, e o endereço não sai para outra pessoa.
    """
    gravado = repositorio.ler_pedido(tx, pedido)
    envio = efeitos.situacao(tx, operacao)
    if gravado is None or envio is None or str(envio.destinatario) != gravado.cliente:
        raise ValueError("o envio do destino não é para o cliente do pedido")
    repositorio.gravar_envio_do_destino(tx, pedido, revisao, operacao)


def conferir_envio_do_destino(tx: Connection, operacao: UUID) -> bool:
    """Alerta se um envio que falhou deixou sem endereço mostrado um pedido já confirmado.

    Chame na transação que gravou a falha, para todo envio que falha depois do aceite do canal. A
    confirmação não se desfaz: uma pessoa da loja confere o endereço. `False`: nada a alertar.
    """
    registrado = repositorio.revisao_do_envio(tx, operacao)
    if registrado is None:
        return False
    pedido, revisao = registrado
    # Depois da trava: ou a confirmação já é vista aqui, ou ela verá a falha gravada antes.
    repositorio.travar_pedido(tx, pedido)
    gravado = repositorio.ler_pedido(tx, pedido)
    if (
        gravado is None
        or gravado.situacao.revisao != revisao
        or gravado.situacao.estado not in _CONFIRMADOS
        or _destino_mostrado(tx, pedido, revisao)
    ):
        return False
    return alertar_pedido(tx, pedido, "destino_nao_entregue")


def _destino_mostrado(tx: Connection, pedido: PedidoRef, revisao: int) -> bool:
    """Vale o último resultado conhecido de cada envio, e basta um efetivado."""
    for operacao in repositorio.ler_envios_do_destino(tx, pedido, revisao):
        envio = efeitos.situacao(tx, operacao)
        if (
            envio is not None
            and envio.estado is efeitos.EstadoDaOperacao.ACEITA
            and envio.status_de_entrega != DeliveryStatus.FALHOU.value
        ):
            return True
    return False


# --- E-mail do pagador ---------------------------------------------------------------------------


def ler_email_do_pagador(tx: Connection, chave: ChaveDaConta, pedido: PedidoRef) -> Pagador | None:
    """O e-mail vigente, para montar a cobrança. Dado pessoal: só vai ao provedor."""
    return repositorio.ler_pagador(tx, chave, pedido)


def apagar_email_do_pagador(tx: Connection, pedido: PedidoRef) -> None:
    """Chame na transação em que a cobrança nasce (ADR-136, item 6). Repetir não muda nada."""
    repositorio.apagar_pagador(tx, pedido)


def registrar_email_recusado(tx: Connection, pedido: PedidoRef, revisao: int) -> bool:
    """O provedor recusou a cobrança pelo e-mail vigente: o cliente pode corrigi-lo.

    Chame uma vez por tentativa recusada, na transação que grava a recusa. `False`: o pedido não
    espera pagamento nesta revisão, e nada mudou.
    """
    repositorio.travar_pedido(tx, pedido)
    return repositorio.marcar_email_recusado(tx, pedido, revisao)


# --- Consulta e alerta ---------------------------------------------------------------------------


def ler_situacao_do_pedido(
    tx: Connection, loja: LojaRef, pedido: PedidoRef
) -> SituacaoDoPedido | None:
    """Consulta para identidade e loja já autorizadas por quem chama."""
    gravado = repositorio.ler_pedido(tx, pedido)
    return None if gravado is None or gravado.situacao.loja != loja else gravado.situacao


def ler_revisao_do_pedido(
    tx: Connection, chave: ChaveDaConta, loja: LojaRef, pedido: PedidoRef, numero: int | None = None
) -> RevisaoDoPedido | None:
    """Uma revisão, ou a vigente sem `numero`, no escopo que o chamador já autorizou."""
    atual = ler_situacao_do_pedido(tx, loja, pedido)
    if atual is None:
        return None
    return repositorio.ler_revisao(tx, chave, pedido, atual.revisao if numero is None else numero)


def travar_situacao_do_pedido(
    tx: Connection, loja: LojaRef, pedido: PedidoRef, *, chave_de_comando: str
) -> SituacaoDoPedido | None:
    """Trava e relê o pedido, na mesma ordem de travas do comando que virá na mesma transação."""
    if conta_da_transacao(tx) != pedido.tenant_id:
        return None
    repositorio.travar(tx, pedido, chave_de_comando)
    return ler_situacao_do_pedido(tx, loja, pedido)


def listar_pedidos_sem_aceite(
    tx: Connection, *, agora: datetime, limite: int, apos: SituacaoDoPedido | None = None
) -> tuple[SituacaoDoPedido, ...]:
    """Pedidos da conta que a loja não aceitou no prazo, do mais antigo ao mais novo.

    Só lê: quem chama expira cada um por `executar_comando_do_pedido`. `apos`: o último lido.
    """
    if limite < 1:
        raise ValueError("limite precisa ser positivo")
    return repositorio.ler_vencidos_sem_aceite(
        tx, conta_da_transacao(tx), _utc(agora), limite, apos
    )


def referencia_do_pedido(pedido: PedidoRef) -> UUID:
    """O pedido nos alertas, cuja referência só aceita UUID: o próprio id, se já é um."""
    try:
        ident = UUID(pedido.id)
    except ValueError:
        ident = None
    if ident is not None and str(ident) == pedido.id:
        return ident
    return uuid5(NAMESPACE_OID, f"pedido:{pedido.tenant_id}:{pedido.id}")


def alertar_pedido(tx: Connection, pedido: PedidoRef, motivo: str) -> bool:
    """Alerta uma vez por motivo enquanto a situação do pedido não muda, mesmo depois de entregue.

    `False`: este alerta já tinha saído.
    """
    if not repositorio.marcar_alerta(tx, pedido, motivo):
        return False
    efeitos.registrar_alerta(
        tx, modulo="kernel", motivo=motivo, referencia=referencia_do_pedido(pedido)
    )
    return True


def _alertar_limite_da_loja(tx: Connection, atual: SituacaoDoPedido) -> None:
    """Um alerta da loja por vez: na hora cheia, cada cliente barrado repetiria o mesmo aviso.

    A trava de `contar_abertos` serializa a gravação.
    """
    if repositorio.marcar_alerta(tx, atual.pedido, "limite_da_loja"):
        efeitos.registrar_alerta(
            tx,
            modulo="kernel",
            motivo="limite_da_loja",
            referencia=UUID(atual.loja.id),
            enquanto_pendente=True,
        )


# --- Apoio ---------------------------------------------------------------------------------------


def _repeticao(
    tx: Connection, conta: str, chave: str, comparavel: dict[str, object]
) -> int | ReciboDoComando | None:
    lido = repositorio.ler_recibo(tx, conta, chave)
    if lido is None:
        return None
    if lido[0] != comparavel:
        raise ChaveDeComandoReutilizada("a chave do comando já foi usada")
    return lido[1]


def _revisao_vigente(
    tx: Connection, chave: ChaveDaConta, atual: SituacaoDoPedido
) -> RevisaoDoPedido:
    revisao = repositorio.ler_revisao(tx, chave, atual.pedido, atual.revisao)
    if revisao is None:
        raise RuntimeError("pedido sem revisão vigente")
    return revisao


def _negar(
    motivo: Motivo, atual: SituacaoDoPedido | None = None, itens: tuple[str, ...] = ()
) -> ComandoNegado:
    return ComandoNegado(motivo=motivo, atual=atual, itens=itens)


def _utc(agora: datetime) -> datetime:
    if agora.utcoffset() is None:
        raise ValueError("data sem fuso")
    return agora.astimezone(UTC)
