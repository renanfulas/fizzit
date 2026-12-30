"""A cobrança, da intenção gravada com o pedido até a prova do que o provedor fez dela.

Três passos por etapa: `admitir` numa transação curta, `executar` sem transação e `concluir` em
outra (ADR-50, ADR-68, ADR-89). Toda etapa trava o pedido antes da cobrança, na ordem do kernel.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError

from contracts.conta import LojaRef
from contracts.dinheiro import Moeda, Money
from contracts.pagamento import (
    COBRANCA_CONTESTADA,
    EMAIL_DO_PAGADOR_INVALIDO,
    AvisoDePagamento,
    Cobranca,
    EmpresaDivergente,
    EstadoDaCobranca,
    LeituraDivergente,
    PedidoDeCancelamento,
    PedidoDeCobranca,
)
from contracts.pedido import (
    AcaoDoPedido,
    AtorDoComando,
    ComandoAplicado,
    ComandoDoPedido,
    EstadoDoPedido,
    ItemPedido,
    PagamentoConferido,
    PedidoRef,
    RevisaoDoPedido,
    SituacaoDoPedido,
    TipoDeAtor,
)
from contracts.provedor import (
    ChaveDeOperacaoReutilizada,
    ConsultaIndisponivel,
    NaoLocalizado,
    OperacaoRecusada,
)
from core.base.api import (
    ChaveDaConta,
    cifrar,
    conta_da_transacao,
    decifrar,
    exigir_chave_da_transacao,
    novo_id,
    ponto_de_salvamento,
)
from core.observabilidade.api import iniciar_span
from core.organizacao.api import empresa_da_loja
from core.pagamentos.dominio.modelos import (
    COM_DINHEIRO,
    COM_DINHEIRO_A_DEVOLVER,
    ENCERRADAS,
    PEDIDO_ENCERRADO,
    PEDIDO_PAGO,
    PODEM_RECEBER,
    SITUACAO_DA_LEITURA,
    AssuntoDoAviso,
    CobrancaNaoPermitida,
    Conexao,
    ConfiguracaoDePagamentoAusente,
    EstadoDoPagamento,
    Falha,
    LeituraDaPaga,
    Modo,
    MotivoDaExcecao,
    PagamentoDoPedido,
    PoliticaDePagamento,
    Resultado,
    ResumoDasCobrancas,
    Situacao,
    Tentativa,
    ainda_vale,
    chave_da_cobranca,
    leitura_da_paga,
)
from core.pagamentos.infra import repositorio as repo
from core.pagamentos.servicos import esquecidas, estorno
from core.pagamentos.servicos.comum import (
    LerDestino,
    LerPolitica,
    PortasDaCobranca,
    alertar,
    avisar,
    destino_de,
    efeitos_liberados,
    empresa_de,
    excecao_da_cobranca,
    inicio_do_pedido,
    restauracao_atual,
    utc,
)
from core.recursos import api as recursos

_ROTINA = AtorDoComando(tipo=TipoDeAtor.ROTINA, id="rotina-pagamentos")
_DE_LEITURA = ("leitura_sem_solucao", "leitura_divergente", "cobranca_divergente", "etapa_falhou")
_VISTA = "vista_por_pessoa"
_LIBERACAO = {
    EstadoDoPedido.CANCELADO: recursos.MotivoDaLiberacao.CANCELAMENTO,
    EstadoDoPedido.RECUSADO: recursos.MotivoDaLiberacao.RECUSA,
    EstadoDoPedido.EXPIRADO: recursos.MotivoDaLiberacao.VENCIMENTO,
}

# --- Portas do kernel ----------------------------------------------------------------------------


def resumir_cobrancas(tx: Connection, pedido: PedidoRef) -> ResumoDasCobrancas:
    """O que o kernel precisa saber para decidir um comando, com o pedido já travado."""
    linhas = repo.cobrancas_do_pedido(tx, _conta(tx, pedido), pedido.id)
    com_dinheiro = [x for x in linhas if x.contestada or x.situacao in COM_DINHEIRO]
    quitou = [x for x in com_dinheiro if x.quitou_em is not None]
    leituras = {leitura_da_paga(x) for x in quitou or com_dinheiro}
    leitura = next((x for x in _PRECEDENCIA if x in leituras), LeituraDaPaga.SEM_LEITURA)
    return ResumoDasCobrancas(
        emitidas={x.chave: x.revisao for x in linhas},
        pode_receber=any(x.situacao in PODEM_RECEBER for x in linhas),
        leitura=leitura,
    )


_PRECEDENCIA = (
    LeituraDaPaga.CONTESTADA,
    LeituraDaPaga.PAGA,
    LeituraDaPaga.DEVOLVIDA,
    LeituraDaPaga.SEM_LEITURA,
)


def gravar_efeitos_do_pedido(
    tx: Connection,
    comando: ComandoDoPedido,
    antes: SituacaoDoPedido,
    depois: SituacaoDoPedido,
    revisao: RevisaoDoPedido,
    *,
    ler_destino: LerDestino,
    ler_politica: LerPolitica,
) -> None:
    """O lado do pagamento de cada comando do pedido, na transação dele. Sem rede.

    Exceção desfaz o comando inteiro: aceite sem cobrança gravada não existe.
    """
    conta, agora = _conta(tx, depois.pedido), depois.atualizado_em
    match comando.acao:
        case AcaoDoPedido.ACEITAR | AcaoDoPedido.CORRIGIR_EMAIL:
            _registrar(tx, conta, depois, revisao, ler_destino, ler_politica)
        case AcaoDoPedido.REGISTRAR_PAGAMENTO:
            assert comando.pagamento is not None
            for linha in repo.cobrancas_do_pedido(tx, conta, depois.pedido.id, travar=True):
                if linha.chave == comando.pagamento.cobranca:
                    repo.mudar_cobranca(tx, conta, linha.id, quitou_em=agora)
                    return
            raise CobrancaNaoPermitida("pagamento de cobrança que este módulo não emitiu")
        case AcaoDoPedido.INICIAR_PREPARO:
            for linha in repo.cobrancas_do_pedido(tx, conta, depois.pedido.id, travar=True):
                repo.mudar_cobranca(tx, conta, linha.id, preparo_em=agora)
        case AcaoDoPedido.CANCELAR | AcaoDoPedido.RECUSAR | AcaoDoPedido.EXPIRAR:
            linhas = repo.cobrancas_do_pedido(tx, conta, depois.pedido.id, travar=True)
            repo.encerrar_pedido(tx, conta, depois.pedido.id, agora)
            for linha in linhas:
                if linha.situacao == Situacao.PAGA:
                    # Dinheiro de pedido que acabou: a devolução é de uma pessoa (ADR-67).
                    politica = ler_politica(tx, empresa_de(conta, linha))
                    if repo.estorno_da_cobranca(tx, conta, linha.id) is None:
                        excecao_da_cobranca(
                            tx, linha, MotivoDaExcecao.DEVOLUCAO, agora=agora, politica=politica
                        )
        case _:
            pass


def _registrar(
    tx: Connection,
    conta: str,
    situacao: SituacaoDoPedido,
    revisao: RevisaoDoPedido,
    ler_destino: LerDestino,
    ler_politica: LerPolitica,
) -> None:
    if (
        situacao.estado is not EstadoDoPedido.ACEITO
        or situacao.prazo is None
        or (situacao.pedido, situacao.revisao) != (revisao.pedido, revisao.revisao)
    ):
        raise CobrancaNaoPermitida("só a revisão aceita se cobra")
    if revisao.preco.total.centavos <= 0:
        raise CobrancaNaoPermitida("pedido sem valor a cobrar")
    destino = ler_destino(tx, situacao.loja)
    politica = None if destino is None else ler_politica(tx, destino.empresa)
    if destino is None or politica is None:
        raise ConfiguracaoDePagamentoAusente("a empresa não publicou como receber")
    loja = UUID(situacao.loja.id)
    empresa = empresa_da_loja(tx, loja)
    if destino.empresa.tenant_id != conta or str(empresa) != destino.empresa.id:
        raise EmpresaDivergente("a empresa que recebe não é a dona da loja")
    linhas = repo.cobrancas_do_pedido(tx, conta, situacao.pedido.id, travar=True)
    if any(x.situacao in PODEM_RECEBER or x.situacao in COM_DINHEIRO for x in linhas):
        raise CobrancaNaoPermitida("outra cobrança do pedido ainda vale")
    desta = [x for x in linhas if x.revisao == revisao.revisao]
    if desta and desta[-1].situacao != Situacao.RECUSADA:
        raise CobrancaNaoPermitida("falta a prova de que o provedor recusou a anterior")
    tentativa = desta[-1].tentativa + 1 if desta else 1
    if tentativa > politica.limite_de_tentativas:
        raise CobrancaNaoPermitida("limite de tentativas da revisão")
    chave = chave_da_cobranca(situacao.pedido, revisao.revisao, tentativa)
    aberta = recursos.abrir_cobranca(
        tx,
        situacao.pedido,
        revisao.revisao,
        chave,
        expira_em=situacao.prazo,
        agora=situacao.atualizado_em,
    )
    if isinstance(aberta, recursos.ReservaNegada):
        raise CobrancaNaoPermitida("a cobrança exige a reserva ativa da revisão")
    repo.inserir_cobranca(
        tx,
        {
            "tenant_id": conta,
            "id": novo_id(),
            "chave": chave,
            "provedor": destino.provedor,
            "recebedor": destino.recebedor,
            "empresa_id": empresa,
            "pedido_id": situacao.pedido.id,
            "revisao": revisao.revisao,
            "tentativa": tentativa,
            "loja_id": loja,
            "valor_centavos": revisao.preco.total.centavos,
            "moeda": revisao.preco.total.moeda.value,
            "expira_em": situacao.prazo,
            "criada_em": situacao.atualizado_em,
            "proxima_em": situacao.atualizado_em,
        },
    )


# --- Consulta e aviso ----------------------------------------------------------------------------


def ler_pagamento_do_pedido(
    tx: Connection, chave: ChaveDaConta, pedido: PedidoRef, *, agora: datetime
) -> PagamentoDoPedido | None:
    """O que mostrar a quem paga. O código Pix só sai da cobrança aberta, no valor do pedido.

    Autorizar quem lê é de quem chama. `None`: o pedido não tem cobrança.
    """
    conta, agora = exigir_chave_da_transacao(tx, chave), utc(agora)
    linhas = repo.cobrancas_do_pedido(tx, _conta(tx, pedido), pedido.id)
    if not linhas:
        return None
    linha = next((x for x in linhas if x.quitou_em is not None), linhas[-1])
    valor, e = _valor(linha), EstadoDoPagamento
    if linha.contestada or linha.sem_solucao_desde is not None:
        return PagamentoDoPedido(e.EM_CONFERENCIA, valor)
    if linha.situacao in COM_DINHEIRO:
        certo = linha.situacao == Situacao.PAGA and linha.quitou_em is not None
        limpo = certo and not linha.devolvida_em_parte and not linha.pedido_encerrado
        return PagamentoDoPedido(e.PAGO if limpo else e.EM_CONFERENCIA, valor)
    if linha.pedido_encerrado or linha.situacao in ENCERRADAS or agora >= linha.expira_em:
        return PagamentoDoPedido(e.ENCERRADO, valor)
    if linha.situacao != Situacao.EMITIDA:
        return PagamentoDoPedido(e.PREPARANDO, valor)
    lida = _abrir(chave, linha)
    assert lida is not None and conta == lida.empresa.tenant_id
    expira = min(linha.expira_em, lida.expira_em)
    if lida.valor != valor:
        return PagamentoDoPedido(e.EM_CONFERENCIA, valor)
    if agora >= expira:
        return PagamentoDoPedido(e.ENCERRADO, valor)
    return PagamentoDoPedido(e.ABERTO, valor, pix=lida.pix, expira_em=expira)


def registrar_aviso(
    tx: Connection, provedor: str, recebedor: str, aviso: AvisoDePagamento, *, agora: datetime
) -> bool:
    """Põe a cobrança do aviso na frente da varredura. O aviso não muda estado nenhum.

    Confirme a transação antes de responder ao provedor. Aviso repetido vale uma leitura só por
    volta, e "paga" depois de "criada" é lida. `False`: a cobrança não é conhecida aqui; pode ser
    venda por fora, ou uma nossa sem resposta, que a varredura e a conferência acham.
    """
    conta = conta_da_transacao(tx)
    linha = repo.achar_no_provedor(
        tx, conta, (provedor, recebedor), externo=aviso.cobranca, chave=None
    )
    if linha is None:
        return repo.reler_esquecida(tx, conta, (provedor, recebedor), aviso.cobranca, utc(agora))
    repo.reler_ja(tx, conta, [linha.id], utc(agora))
    return True


# --- Admissão ------------------------------------------------------------------------------------


def admitir_etapa(
    tx: Connection,
    id_: UUID,
    *,
    portas: PortasDaCobranca,
    agora: datetime,
    em_voo_ate: datetime,
) -> Tentativa | None:
    """Confere prazos, escolhe a próxima chamada e a prende a esta admissão até `em_voo_ate`.

    `None`: nada a chamar agora. Confirme a transação também nesse caso: ela pode ter alertado.
    """
    conta, agora = conta_da_transacao(tx), utc(agora)
    if utc(em_voo_ate) <= agora:
        raise ValueError("a chamada precisa de prazo futuro")
    travada = _travar(tx, conta, id_, portas)
    if travada is None:
        return None
    linha, atual, politica = travada
    if politica is None:
        alertar(tx, id_, "politica_ausente")
    else:
        _alertar_prazos(tx, linha, atual, politica, portas, agora)
    if linha.admissao_ate is not None and linha.admissao_ate > agora:
        return None
    if linha.proxima_em > agora and not _falta_vencer(tx, conta, linha, atual, agora):
        return None
    modo = _escolher(tx, linha, atual, politica, portas, agora)
    if modo is None:
        return None
    tentativa = Tentativa(
        id=id_,
        admissao=novo_id(),
        modo=modo,
        destino=destino_de(conta, linha),
        chave=linha.chave,
        externo=linha.id_externo or linha.id_na_lista,
        releituras=linha.releituras,
    )
    mudancas: dict[str, object] = {
        "admissao_id": tentativa.admissao,
        "admissao_modo": modo.value,
        "admissao_ate": em_voo_ate,
    }
    if modo is Modo.COBRAR:
        assert politica is not None
        tentativa = _montar_cobranca(tx, tentativa, linha, atual, politica, portas)
        mudancas |= {
            "situacao": Situacao.INCERTA.value,
            "enviada_em": linha.enviada_em or agora,
        }
    elif modo is Modo.BUSCAR and linha.situacao == Situacao.INCERTA and politica is not None:
        # O envio que não chegou a ser gravado pode ter fechado a cobrança de outra revisão.
        tentativa = replace(tentativa, chaves_antigas=_chaves(linha, atual, politica)[1])
    elif modo is Modo.CANCELAR:
        mudancas["cancelamentos"] = linha.cancelamentos + 1
    repo.mudar_cobranca(tx, conta, id_, **mudancas)
    return tentativa


def _escolher(
    tx: Connection,
    linha: Any,
    atual: SituacaoDoPedido,
    politica: PoliticaDePagamento | None,
    portas: PortasDaCobranca,
    agora: datetime,
) -> Modo | None:
    quer = _espera_pagamento(linha, atual, agora)
    if linha.situacao == Situacao.PENDENTE and quer:
        if politica is None or not efeitos_liberados(tx):
            alertar(tx, linha.id, "cobranca_espera_liberacao")
            return Modo.BUSCAR
        if repo.recebedores_por_confirmar(tx, linha.tenant_id):
            # O banco restaurado pode ter esquecido um recebedor onde o pedido já tem cobrança.
            alertar(tx, linha.id, "recebedores_sem_confirmacao")
            return Modo.BUSCAR
        if not _reserva_alinhada(tx, linha, atual):
            alertar(tx, linha.id, "reserva_divergente")
            return None
        conta, lugar = linha.tenant_id, (linha.provedor, linha.recebedor)
        desta, antigas = _chaves(linha, atual, politica)
        if any(
            x.vale and (x.provedor, x.recebedor) != lugar
            for x in repo.esquecidas_com_chave(tx, conta, (*desta, *antigas))
        ):
            # A empresa trocou de recebedor, e o antigo ainda pode receber por este pedido.
            alertar(tx, linha.id, "cobranca_em_outro_recebedor")
            return Modo.BUSCAR
        inicio = inicio_do_pedido(tx, portas, linha.loja_id, atual.pedido)
        if repo.outro_destino_sem_prova_desde(tx, conta, lugar, inicio):
            # A busca neste provedor não diz nada sobre o que o banco esqueceu no outro.
            alertar(tx, linha.id, "outro_recebedor_sem_prova")
            return Modo.BUSCAR
        return Modo.COBRAR
    if linha.id_externo is None:
        # O estado daqui nunca prova que nada saiu: um banco restaurado esquece o envio.
        return Modo.BUSCAR
    if (
        linha.situacao == Situacao.EMITIDA
        and not quer
        and not linha.contestada
        and politica is not None
        and efeitos_liberados(tx)
    ):
        if linha.cancelamentos < politica.limite_de_cancelamentos:
            return Modo.CANCELAR
        alertar(tx, linha.id, "cancelamento_esgotado")
    return Modo.CONSULTAR


def _montar_cobranca(
    tx: Connection,
    tentativa: Tentativa,
    linha: Any,
    atual: SituacaoDoPedido,
    politica: PoliticaDePagamento,
    portas: PortasDaCobranca,
) -> Tentativa:
    desta, antigas = _chaves(linha, atual, politica)
    lugar = (linha.provedor, linha.recebedor)
    guardadas = [
        x
        for x in repo.esquecidas_com_chave(tx, linha.tenant_id, (*desta, *antigas))
        if (x.provedor, x.recebedor) == lugar
    ]
    vistas = [linha.id_na_lista] if linha.id_na_lista else []
    vistas += [x.id_externo for x in guardadas if x.chave in desta]
    return replace(
        tentativa,
        chaves=desta,
        primeira=linha.enviada_em is None,
        inedita=linha.enviada_em is None
        and not linha.da_restauracao
        and not _em_duvida(tx, linha, atual, portas),
        esquecidas=tuple(dict.fromkeys(vistas)),
        esquecidas_antigas=tuple(x.id_externo for x in guardadas if x.chave in antigas),
        chaves_antigas=antigas,
        pedido=PedidoDeCobranca(
            chave=linha.chave,
            empresa=tentativa.destino.empresa,
            pedido=atual.pedido,
            revisao=linha.revisao,
            valor=_valor(linha),
            expira_em=linha.expira_em,
            pagador=portas.ler_email(tx, atual.pedido),
        ),
    )


def _chaves(
    linha: Any, atual: SituacaoDoPedido, politica: PoliticaDePagamento
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """As que esta revisão e as anteriores podem já ter usado."""
    ultima = max(linha.tentativa, politica.limite_de_tentativas)

    def da_revisao(revisao: int) -> tuple[str, ...]:
        return tuple(chave_da_cobranca(atual.pedido, revisao, n) for n in range(1, ultima + 1))

    antigas = tuple(x for n in range(1, linha.revisao) for x in da_revisao(n))
    return da_revisao(linha.revisao), antigas


def _em_duvida(
    tx: Connection, linha: Any, atual: SituacaoDoPedido, portas: PortasDaCobranca
) -> bool:
    """O banco restaurado pode ter esquecido um envio deste pedido, e a lista não o desmentiu."""
    return _VISTA in linha.alertas or repo.restaurada_sem_prova_desde(
        tx,
        linha.tenant_id,
        (linha.provedor, linha.recebedor),
        inicio_do_pedido(tx, portas, linha.loja_id, atual.pedido),
    )


def _alertar_prazos(
    tx: Connection,
    linha: Any,
    atual: SituacaoDoPedido,
    politica: PoliticaDePagamento,
    portas: PortasDaCobranca,
    agora: datetime,
) -> None:
    """Uma vez cada. Nada aqui muda estado: só chama uma pessoa e avisa o cliente."""
    limite = politica.prazo_sem_solucao
    sem_leitura = linha.sem_solucao_desde is not None and agora >= linha.sem_solucao_desde + limite
    aberta = linha.contestada or linha.situacao in PODEM_RECEBER
    sem_fim = (
        aberta or (linha.situacao in COM_DINHEIRO and atual.estado is EstadoDoPedido.ACEITO)
    ) and agora >= linha.expira_em + limite
    if sem_leitura or sem_fim:
        abriu = excecao_da_cobranca(
            tx, linha, MotivoDaExcecao.LEITURA_SEM_SOLUCAO, agora=agora, politica=politica
        )
        if abriu and linha.situacao not in ENCERRADAS:
            avisar(tx, portas, linha, AssuntoDoAviso.EM_CONFERENCIA)
    if (
        linha.quitou_em is not None
        and linha.preparo_em is None
        and atual.estado is EstadoDoPedido.PAGO
    ):
        if agora >= linha.quitou_em + politica.prazo_do_preparo:
            alertar(tx, linha.id, "pago_sem_preparo_loja")
        if agora >= linha.quitou_em + politica.prazo_do_preparo_para_o_operador:
            alertar(tx, linha.id, "pago_sem_preparo_operador")


# --- Execução, fora de transação -----------------------------------------------------------------


def executar_etapa(tentativa: Tentativa, conexao: Conexao) -> Resultado:
    """Uma chamada ao provedor. Nunca levanta: o que não se sabe é `incerta` ou `nao_enviada`."""
    modo = tentativa.modo
    with iniciar_span(
        "pagamentos.etapa",
        {
            "fizzit.modulo": "pagamentos",
            "fizzit.operacao": (Modo.CONSULTAR if modo is Modo.BUSCAR else modo).value,
            "fizzit.tenant": tentativa.destino.empresa.tenant_id,
        },
    ) as span:
        resultado = _executar(tentativa, conexao)
        span.definir_atributo("fizzit.resultado", "ok" if resultado.leitura else "ignorado")
        return resultado


def _executar(t: Tentativa, conexao: Conexao) -> Resultado:
    if t.modo is Modo.COBRAR:
        return _cobrar(t, conexao)
    cancela = True
    if t.modo is Modo.CANCELAR:
        cancela = _cancelar(t, conexao)
    try:
        if t.externo is not None:
            lida = conexao.consulta.consultar(t.externo)
            falha = Falha.SUMIU if lida is None else None
            return Resultado(leitura=lida, falha=falha, cancela=cancela)
        if not conexao.provedor.descrever().localiza_cobranca_por_chave:
            return Resultado(falha=Falha.INCERTA)
        antigas = _ler_antigas(t, conexao)
        if antigas is None:
            return Resultado(falha=Falha.INCERTA)
        achada = conexao.consulta.consultar_por_chave(t.chave)
        if isinstance(achada, NaoLocalizado):
            falha = Falha.AUSENTE if achada.conclusiva else Falha.INCERTA
            return Resultado(falha=falha, antigas=antigas)
        return Resultado(leitura=achada, antigas=antigas)
    except ConsultaIndisponivel as erro:
        return Resultado(falha=_da_consulta(erro), codigo=erro.codigo, cancela=cancela)
    except Exception:  # noqa: BLE001 - o core não confia no conector; a mensagem é descartada
        return Resultado(falha=Falha.INCERTA, cancela=cancela)


def _cobrar(t: Tentativa, conexao: Conexao) -> Resultado:
    """Devolve também as de outra revisão, qualquer que seja o desfecho: a fechada ainda recebe."""
    antigas: dict[str, Cobranca] = {}
    resultado = _emitir(t, conexao, antigas)
    return replace(resultado, antigas=tuple(antigas.values()))


def _emitir(t: Tentativa, conexao: Conexao, lidas: dict[str, Cobranca]) -> Resultado:
    """Lê tudo o que o pedido já pode ter no provedor antes de emitir.

    A desta revisão se adota. A de outra se fecha, com a consulta como prova; se ainda vale, nada
    sai, porque o cliente pagaria duas vezes.
    """
    assert t.pedido is not None
    try:
        busca = conexao.provedor.descrever().localiza_cobranca_por_chave
        achadas, falha = _procurar(conexao, t.esquecidas, t.chaves if busca else ())
        if falha is not None:
            return Resultado(falha=falha)
        antigas, falha = _procurar(conexao, t.esquecidas_antigas, t.chaves_antigas if busca else ())
        if falha is not None and not achadas:
            return Resultado(falha=Falha.NAO_ENVIADA)
        lidas |= {x.id_externo: x for x in antigas}
        for x in antigas:
            if ainda_vale(x):
                lidas[x.id_externo] = _encerrar_antiga(x, conexao)
        if achadas:
            vivas = [x for x in achadas if ainda_vale(x)]
            if len(vivas) > 1:
                return Resultado(falha=Falha.CONFLITO)
            return Resultado(leitura=(vivas or achadas)[0])
        if any(ainda_vale(x) for x in lidas.values()):
            return Resultado(falha=Falha.OUTRA_REVISAO)
        if not busca and not t.inedita:
            return Resultado(falha=Falha.INCERTA)
    except ConsultaIndisponivel as erro:
        falha = _da_consulta(erro)
        # `chave_duplicada` e disputa provam que há cobrança; o resto não diz nada.
        existe = falha is Falha.CONTESTADA or erro.codigo == "chave_duplicada"
        return Resultado(falha=falha if existe else Falha.NAO_ENVIADA, codigo=erro.codigo)
    except Exception:  # noqa: BLE001 - nada foi enviado ainda
        return Resultado(falha=Falha.NAO_ENVIADA)
    try:
        return Resultado(leitura=conexao.provedor.cobrar(t.pedido), enviada=True)
    except OperacaoRecusada as erro:
        falha = Falha.RECUSADA if erro.definitiva else Falha.RECUSA_PASSAGEIRA
        return Resultado(falha=falha, codigo=erro.codigo)
    except (EmpresaDivergente, ChaveDeOperacaoReutilizada):
        return Resultado(falha=Falha.CONFLITO)
    except Exception:  # noqa: BLE001 - pode ter saído
        return Resultado(falha=Falha.INCERTA)


def _ler_antigas(t: Tentativa, conexao: Conexao) -> tuple[Cobranca, ...] | None:
    """`None`: alguma não se deixou ler. O erro é dela, e nunca vira o desta cobrança."""
    try:
        antigas, falha = _procurar(conexao, (), t.chaves_antigas)
    except Exception:  # noqa: BLE001 - o core não confia no conector; a mensagem é descartada
        return None
    return None if falha is not None else tuple(antigas)


def _procurar(
    conexao: Conexao, ids: tuple[str, ...], chaves: tuple[str, ...]
) -> tuple[list[Cobranca], Falha | None]:
    achadas: dict[str, Cobranca] = {}
    for id_ in ids:
        lida = conexao.consulta.consultar(id_)
        if lida is None:
            return [], Falha.SUMIU
        achadas[lida.id_externo] = lida
    for chave in chaves:
        achada = conexao.consulta.consultar_por_chave(chave)
        if isinstance(achada, Cobranca):
            achadas[achada.id_externo] = achada
        elif not achada.conclusiva:
            return [], Falha.NAO_ENVIADA
    return list(achadas.values()), None


def _encerrar_antiga(antiga: Cobranca, conexao: Conexao) -> Cobranca:
    """Pede o fechamento e devolve a leitura seguinte, que é a prova."""
    if antiga.estado is not EstadoDaCobranca.ABERTA:
        return antiga
    try:
        if conexao.provedor.descrever().cancela:
            conexao.provedor.cancelar(
                PedidoDeCancelamento(
                    chave=f"cancelar-{antiga.chave}",
                    empresa=antiga.empresa,
                    cobranca=antiga.id_externo,
                )
            )
    except Exception:  # noqa: BLE001 - recusa e tempo esgotado se resolvem na consulta
        pass
    return conexao.consulta.consultar(antiga.id_externo) or antiga


def _cancelar(t: Tentativa, conexao: Conexao) -> bool:
    """Pede o fechamento. A resposta não conta: a prova é a consulta que vem em seguida."""
    assert t.externo is not None
    try:
        if not conexao.provedor.descrever().cancela:
            return False
        conexao.provedor.cancelar(
            PedidoDeCancelamento(
                chave=f"cancelar-{t.id}", empresa=t.destino.empresa, cobranca=t.externo
            )
        )
    except Exception:  # noqa: BLE001 - recusa e tempo esgotado se resolvem na consulta
        return True
    return True


def _da_consulta(erro: ConsultaIndisponivel) -> Falha:
    return Falha.CONTESTADA if erro.codigo == COBRANCA_CONTESTADA else Falha.INCERTA


# --- Conclusão -----------------------------------------------------------------------------------


def concluir_etapa(
    tx: Connection,
    chave: ChaveDaConta,
    tentativa: Tentativa,
    resultado: Resultado,
    *,
    portas: PortasDaCobranca,
    agora: datetime,
) -> bool:
    """Grava o que a chamada provou, com o pedido relido e travado.

    `False`: outra admissão já tomou o lugar desta, e nada mudou.
    """
    conta, agora = exigir_chave_da_transacao(tx, chave), utc(agora)
    travada = _travar(tx, conta, tentativa.id, portas)
    if travada is None:
        return False
    linha, atual, politica = travada
    if linha.admissao_id != tentativa.admissao:
        return False
    repo.mudar_cobranca(
        tx, conta, linha.id, admissao_id=None, admissao_modo=None, admissao_ate=None
    )
    c = _Etapa(tx, chave, conta, linha, atual, politica, portas, agora)
    if not resultado.cancela:
        repo.mudar_cobranca(tx, conta, linha.id, cancelamentos=linha.cancelamentos - 1)
        alertar(tx, linha.id, "cancelamento_sem_suporte")
    for antiga in resultado.antigas:
        c.de_outra_revisao(antiga)
    if resultado.leitura is not None:
        c.com_leitura(tentativa, resultado, resultado.leitura)
    else:
        assert resultado.falha is not None
        c.sem_leitura(tentativa, resultado.falha, resultado.codigo)
    c.agendar(cruzada=linha.releituras != tentativa.releituras)
    portas.ao_mudar(tx, atual.pedido, agora)
    return True


class _Etapa:
    """Uma conclusão, com o pedido e a cobrança travados."""

    def __init__(
        self,
        tx: Connection,
        chave: ChaveDaConta,
        conta: str,
        linha: Any,
        atual: SituacaoDoPedido,
        politica: PoliticaDePagamento | None,
        portas: PortasDaCobranca,
        agora: datetime,
    ) -> None:
        self.tx, self.chave, self.conta, self.linha = tx, chave, conta, linha
        self.atual, self.politica, self.portas, self.agora = atual, politica, portas, agora
        # A leitura desta etapa cobre a janela do pagamento tardio.
        self.conclusiva = False

    def mudar(self, **valores: object) -> None:
        repo.mudar_cobranca(self.tx, self.conta, self.linha.id, **valores)
        self.reler()

    def reler(self) -> None:
        linha = repo.ler_cobranca(self.tx, self.conta, self.linha.id)
        assert linha is not None
        self.linha = linha

    def excecao(self, motivo: MotivoDaExcecao) -> bool:
        return excecao_da_cobranca(
            self.tx, self.linha, motivo, agora=self.agora, politica=self.politica
        )

    def alertar(self, motivo: str) -> bool:
        return alertar(self.tx, self.linha.id, motivo)

    def de_outra_revisao(self, outra: Cobranca) -> None:
        """Segue lida, porque a fechada ainda pode receber. A que ainda vale chama uma pessoa."""
        destino = destino_de(self.conta, self.linha)
        vale = ainda_vale(outra)
        if vale:
            self.alertar("cobranca_de_outra_revisao")
        nossa = repo.achar_no_provedor(
            self.tx,
            self.conta,
            (destino.provedor, destino.recebedor),
            externo=outra.id_externo,
            chave=outra.chave,
        )
        if nossa is not None:
            repo.mudar_cobranca(
                self.tx,
                self.conta,
                nossa.id,
                id_na_lista=nossa.id_na_lista or outra.id_externo,
            )
            repo.reler_ja(self.tx, self.conta, [nossa.id], self.agora)
            return
        motivo = MotivoDaExcecao.COBRANCA_SEM_PAR
        if vale:
            esquecidas.registrar(
                self.tx, destino, motivo, outra, politica=self.politica, agora=self.agora
            )
        else:
            esquecidas.guardar(self.tx, destino, motivo, outra, agora=self.agora)

    # --- Com leitura -----------------------------------------------------------------------------

    def com_leitura(self, tentativa: Tentativa, resultado: Resultado, lida: Cobranca) -> None:
        de_outra = lida.chave != self.linha.chave and lida.chave in tentativa.chaves
        if de_outra and not self.adotar(tentativa.chaves.index(lida.chave) + 1, lida):
            return
        if (
            not de_outra
            and tentativa.modo is Modo.COBRAR
            and tentativa.primeira
            and not resultado.enviada
        ):
            # Já existia: nasceu antes desta admissão, e não se sabe quando.
            self.mudar(enviada_em=None)
        try:
            vale = self.conferir(tentativa, lida)
        except LeituraDivergente:
            self.divergir()
            return
        antes = self.linha
        nasceu = antes.nascida_em or (
            self.agora if antes.enviada_em is not None and not antes.da_restauracao else None
        )
        situacao = SITUACAO_DA_LEITURA[vale.estado]
        fechou = None if situacao is Situacao.EMITIDA else antes.fechada_em or self.agora
        conteudo = cifrar(
            self.chave, vale.model_dump_json().encode(), associado=_associado(antes.id)
        )
        try:
            with ponto_de_salvamento(self.tx):
                self.mudar(
                    situacao=situacao.value,
                    id_externo=vale.id_externo,
                    leitura=conteudo,
                    nascida_em=nasceu,
                    fechada_em=fechou,
                    sem_solucao_desde=None,
                    divergencias=0,
                    contestada=False,
                    da_restauracao=False,
                    devolvida_em_parte=vale.estado is EstadoDaCobranca.ESTORNADA_EM_PARTE,
                )
        except IntegrityError:
            # O mesmo id do provedor já é de outra cobrança: uma cobrança quita um pedido só.
            self.alertar("cobranca_divergente")
            self.sem_solucao()
            return
        self.conclusiva = True
        repo.soltar_alertas(self.tx, self.conta, antes.id, _DE_LEITURA)
        if antes.leitura is None:
            self.portas.apagar_email(self.tx, self.atual.pedido)
            if vale.valor != _valor(antes):
                self.excecao(MotivoDaExcecao.COBRANCA_DE_OUTRO_ACEITE)
        if situacao is Situacao.EMITIDA:
            if antes.situacao in ENCERRADAS:
                self.alertar("cobranca_reabriu")
        elif situacao is Situacao.FECHADA:
            self.fechar()
        elif vale.estado is EstadoDaCobranca.PAGA:
            self.receber(antes, vale)
        else:
            self.devolvida(antes, vale)

    def conferir(self, tentativa: Tentativa, lida: Cobranca) -> Cobranca:
        """Da mesma empresa, chave e id, e só para a frente."""
        if (
            lida.empresa != tentativa.destino.empresa
            or lida.chave != self.linha.chave
            or self.linha.id_externo not in (None, lida.id_externo)
        ):
            raise LeituraDivergente("leitura de outra cobrança")
        anterior = _abrir(self.chave, self.linha)
        return lida if anterior is None else anterior.avancar(lida)

    def divergir(self) -> None:
        """Duas leituras podem se cruzar: a segunda seguida é que chama uma pessoa."""
        if self.linha.divergencias:
            self.alertar("leitura_divergente")
            self.excecao(MotivoDaExcecao.LEITURA_SEM_SOLUCAO)
        self.mudar(divergencias=self.linha.divergencias + 1)
        self.sem_solucao()

    def adotar(self, tentativa: int, lida: Cobranca) -> bool:
        """Outra tentativa desta revisão, que o banco restaurado esqueceu, já existe no provedor.

        A busca provou que a chave daqui nunca foi usada. A reserva passa para a que existe.
        """
        antes, pedido = self.linha, self.atual.pedido
        if not _espera_pagamento(antes, self.atual, self.agora) or any(
            x.chave == lida.chave
            for x in repo.cobrancas_do_pedido(self.tx, self.conta, antes.pedido_id)
        ):
            self.mudar(situacao=Situacao.PENDENTE.value)
            self.alertar("cobranca_divergente")
            self.sem_solucao()
            return False
        self.mudar(situacao=Situacao.FECHADA.value, fechada_em=self.agora, acompanhar=False)
        recursos.encerrar_cobranca(
            self.tx, pedido, antes.revisao, antes.chave, recursos.DesfechoDaCobranca.FECHADA
        )
        aberta = recursos.abrir_cobranca(
            self.tx,
            pedido,
            antes.revisao,
            lida.chave,
            expira_em=antes.expira_em,
            agora=self.agora,
        )
        if isinstance(aberta, recursos.ReservaNegada):
            raise CobrancaNaoPermitida("a reserva não acompanha a cobrança que já existe")
        id_ = novo_id()
        iguais = (
            "provedor",
            "recebedor",
            "empresa_id",
            "pedido_id",
            "revisao",
            "loja_id",
            "valor_centavos",
            "moeda",
            "expira_em",
            "criada_em",
        )
        repo.inserir_cobranca(
            self.tx,
            {
                "tenant_id": self.conta,
                "id": id_,
                "chave": lida.chave,
                "tentativa": tentativa,
                "proxima_em": self.agora,
                **{nome: getattr(antes, nome) for nome in iguais},
            },
        )
        linha = repo.ler_cobranca(self.tx, self.conta, id_)
        assert linha is not None
        self.linha = linha
        return True

    # --- Desfechos -------------------------------------------------------------------------------

    def fechar(self) -> None:
        """A cobrança não recebe mais: solta a reserva e, se for a hora, vence o pedido."""
        linha, atual = self.linha, self.atual
        recursos.encerrar_cobranca(
            self.tx,
            atual.pedido,
            linha.revisao,
            linha.chave,
            recursos.DesfechoDaCobranca.FECHADA,
        )
        if atual.estado in PEDIDO_ENCERRADO:
            reserva = recursos.ler_reserva(self.tx, atual.pedido, linha.revisao)
            if reserva is not None and reserva.estado is recursos.EstadoDaReserva.ATIVA:
                recursos.liberar(
                    self.tx,
                    atual.pedido,
                    linha.revisao,
                    _LIBERACAO[atual.estado],
                    agora=self.agora,
                )
        elif _falta_vencer(self.tx, self.conta, linha, atual, self.agora):
            self.vencer()
        elif linha.situacao == Situacao.FECHADA and atual.estado is EstadoDoPedido.ACEITO:
            self.alertar("cobranca_fechada_antes_do_prazo")

    def vencer(self) -> None:
        if not self.comandar(AcaoDoPedido.EXPIRAR):
            self.alertar("vencimento_negado")
        elif self.linha.id_externo is None:
            # A loja aceitou, e o cliente nunca teve como pagar.
            self.alertar("pedido_expirou_sem_cobranca")
            avisar(self.tx, self.portas, self.linha, AssuntoDoAviso.ENCERRADO_SEM_COBRANCA)
        self.reler()

    def receber(self, antes: Any, vale: Cobranca) -> None:
        """O dinheiro entrou. Só quita o pedido aceito, pelo valor exato; o resto não o reabre."""
        linha, atual = self.linha, self.atual
        recursos.encerrar_cobranca(
            self.tx,
            atual.pedido,
            linha.revisao,
            linha.chave,
            recursos.DesfechoDaCobranca.PAGA,
        )
        if linha.quitou_em is not None:
            return
        if antes.situacao == Situacao.PAGA and atual.estado is not EstadoDoPedido.ACEITO:
            return  # já está com uma pessoa ou na fila de estorno
        valor = _valor(linha)
        if not vale.quitada or vale.valor != valor:
            self.excecao(MotivoDaExcecao.VALOR_DIVERGENTE)
        elif atual.estado is EstadoDoPedido.ACEITO:
            if self.comandar(
                AcaoDoPedido.REGISTRAR_PAGAMENTO,
                PagamentoConferido(cobranca=linha.chave, valor=valor),
            ):
                self.reler()
                repo.resolver_da_cobranca(
                    self.tx,
                    self.conta,
                    linha.id,
                    (MotivoDaExcecao.PAGAMENTO_SEM_REGISTRO,),
                    por=_ROTINA.id,
                    decisao="registrado",
                    agora=self.agora,
                )
            else:
                self.excecao(MotivoDaExcecao.PAGAMENTO_SEM_REGISTRO)
        elif not self.estornar():
            self.excecao(MotivoDaExcecao.DEVOLUCAO)

    def estornar(self) -> bool:
        """Só os dois casos da ADR-63. `False`: a devolução é de uma pessoa."""
        linha, atual = self.linha, self.atual
        if atual.estado in PEDIDO_PAGO:
            outras = repo.cobrancas_do_pedido(self.tx, self.conta, linha.pedido_id)
            quitou = next((x for x in outras if x.quitou_em is not None), None)
            if quitou is None or quitou.situacao != Situacao.PAGA or quitou.contestada:
                return False
            return estorno.registrar_duplicada(
                self.tx, linha, quitou, self.politica, self.portas, self.agora
            )
        if atual.estado is not EstadoDoPedido.EXPIRADO or atual.revisao != linha.revisao:
            return False
        if self.ainda_ha_recurso():
            return False
        return estorno.registrar_tardio(self.tx, linha, self.politica, self.portas, self.agora)

    def ainda_ha_recurso(self) -> bool:
        """Se a reserva pudesse ser refeita, não é pagamento tardio **sem recurso** (ADR-51)."""
        pedido, revisao = self.atual.pedido, self.linha.revisao
        reserva = recursos.ler_reserva(self.tx, pedido, revisao)
        if reserva is None or reserva.estado is recursos.EstadoDaReserva.ATIVA:
            return True
        coube = False
        try:
            with ponto_de_salvamento(self.tx):
                nova = recursos.reservar(
                    self.tx,
                    self.atual.loja,
                    pedido,
                    revisao,
                    [ItemPedido(item=x.item, quantidade=x.quantidade) for x in reserva.linhas],
                    expira_em=self.agora + timedelta(seconds=1),
                    agora=self.agora,
                )
                coube = isinstance(nova, recursos.ReservaAplicada)
                raise _SoEnsaio
        except _SoEnsaio:
            return coube

    def devolvida(self, antes: Any, vale: Cobranca) -> None:
        total = vale.estado is EstadoDaCobranca.ESTORNADA
        nunca_paga = antes.situacao not in COM_DINHEIRO
        d = recursos.DesfechoDaCobranca
        recursos.encerrar_cobranca(
            self.tx,
            self.atual.pedido,
            self.linha.revisao,
            self.linha.chave,
            d.FECHADA if total and nunca_paga else d.PAGA,
        )
        nosso = repo.estorno_da_cobranca(self.tx, self.conta, self.linha.id)
        if total:
            fechadas = repo.resolver_da_cobranca(
                self.tx,
                self.conta,
                self.linha.id,
                COM_DINHEIRO_A_DEVOLVER,
                por=_ROTINA.id,
                decisao="devolucao_confirmada",
                agora=self.agora,
            )
            if fechadas:
                avisar(self.tx, self.portas, self.linha, AssuntoDoAviso.DEVOLUCAO_CONCLUIDA)
            esperada = fechadas > 0 or nosso is not None or antes.situacao == Situacao.DEVOLVIDA
        else:
            abertas = repo.excecoes_da_cobranca(self.tx, self.conta, self.linha.id)
            esperada = nosso is not None or bool(abertas) or antes.devolvida_em_parte
        if not esperada:
            self.excecao(MotivoDaExcecao.DEVOLVIDA_FORA)
        if total and _falta_vencer(self.tx, self.conta, self.linha, self.atual, self.agora):
            self.vencer()

    def comandar(self, acao: AcaoDoPedido, pagamento: PagamentoConferido | None = None) -> bool:
        """A chave leva a versão: comando que valeu mudou a versão e nunca se repete."""
        atual = self.atual
        resposta = self.portas.executar_comando(
            self.tx,
            ComandoDoPedido(
                acao=acao,
                chave=f"{acao.value}:{self.linha.id}:{atual.versao}",
                pedido=atual.pedido,
                loja=atual.loja,
                revisao=atual.revisao,
                versao_esperada=atual.versao,
                valida_ate=self.agora + timedelta(minutes=1),
                ator=_ROTINA,
                pagamento=pagamento,
            ),
            self.agora,
        )
        if not isinstance(resposta, ComandoAplicado):
            return False
        self.atual = resposta.atual
        return True

    # --- Sem leitura -----------------------------------------------------------------------------

    def sem_leitura(self, tentativa: Tentativa, falha: Falha, codigo: str | None) -> None:
        linha, f = self.linha, Falha
        nunca_vista = linha.id_externo is None
        if falha is f.AUSENTE:
            self.conclusiva = True
            self.mudar(da_restauracao=False, sem_solucao_desde=None, contestada=False)
            if linha.situacao not in PODEM_RECEBER:
                if linha.situacao == Situacao.SEM_DESFECHO:
                    self.mudar(situacao=Situacao.FECHADA.value)
            elif _espera_pagamento(linha, self.atual, self.agora):
                self.mudar(situacao=Situacao.PENDENTE.value)
                return
            else:
                self.mudar(situacao=Situacao.FECHADA.value, fechada_em=self.agora)
        elif falha is f.RECUSADA:
            self.conclusiva = True
            self.mudar(
                situacao=Situacao.RECUSADA.value, fechada_em=self.agora, sem_solucao_desde=None
            )
            self.recusar(codigo)
        elif falha in (f.NAO_ENVIADA, f.RECUSA_PASSAGEIRA, f.OUTRA_REVISAO):
            # Provado que esta admissão não criou nada: a intenção volta como estava.
            enviada = None if tentativa.primeira else linha.enviada_em
            if linha.situacao in PODEM_RECEBER:
                self.mudar(situacao=Situacao.PENDENTE.value, enviada_em=enviada)
                self.sem_solucao()
            else:
                # Uma pessoa a encerrou com a chamada em voo: não volta à fila de envio.
                self.mudar(enviada_em=enviada)
        elif falha is f.CONTESTADA:
            self.mudar(contestada=True, da_restauracao=False)
            self.excecao(MotivoDaExcecao.COBRANCA_CONTESTADA)
        elif falha is f.SUMIU:
            self.excecao(MotivoDaExcecao.COBRANCA_SUMIU)
            self.sem_solucao()
        else:
            if falha is f.CONFLITO:
                self.alertar("cobranca_divergente")
            self.sem_solucao()
        if nunca_vista and self.pode_encerrar_sem_resposta():
            self.mudar(situacao=Situacao.SEM_DESFECHO.value, fechada_em=self.agora)
            self.excecao(MotivoDaExcecao.COBRANCA_SEM_DESFECHO)
        if self.linha.situacao in ENCERRADAS:
            self.fechar()

    def recusar(self, codigo: str | None) -> None:
        """Uma vez por tentativa: a cobrança recusada nunca mais é enviada."""
        if codigo == EMAIL_DO_PAGADOR_INVALIDO:
            linha = self.linha
            if self.portas.recusar_email(self.tx, self.atual.pedido, linha.revisao):
                avisar(self.tx, self.portas, linha, AssuntoDoAviso.EMAIL_RECUSADO)
        else:
            self.alertar("cobranca_recusada")

    def sem_solucao(self) -> None:
        self.mudar(sem_solucao_desde=self.linha.sem_solucao_desde or self.agora)
        if self.linha.da_restauracao:
            restauracao = restauracao_atual(self.tx)
            if restauracao is not None:
                excecao_da_cobranca(
                    self.tx,
                    self.linha,
                    MotivoDaExcecao.COBRANCA_SEM_PAR,
                    agora=self.agora,
                    politica=self.politica,
                    restauracao=restauracao,
                )

    def pode_encerrar_sem_resposta(self) -> bool:
        """Venceu, o provedor não resolve, e ninguém viu o código: ninguém tem como pagar.

        Não vale em banco restaurado, que pode ter esquecido que o código foi exibido.
        """
        linha = self.linha
        return (
            linha.situacao in PODEM_RECEBER
            and not linha.contestada
            and not linha.da_restauracao
            and self.politica is not None
            and self.agora >= linha.expira_em + self.politica.prazo_sem_solucao
            and efeitos_liberados(self.tx)
            and not _em_duvida(self.tx, linha, self.atual, self.portas)
        )

    # --- Próxima leitura -------------------------------------------------------------------------

    def agendar(self, *, cruzada: bool) -> None:
        """Encerrada ou paga, espera o intervalo; e sai da varredura só quando a janela acaba.

        `cruzada`: um aviso, a conferência ou o próprio pedido quis outra leitura com esta em voo. O
        que esta provou já está gravado, mas ela não adia nem encerra o acompanhamento.
        """
        self.reler()
        linha, politica = self.linha, self.politica
        if cruzada:
            repo.mudar_cobranca(
                self.tx, self.conta, linha.id, acompanhar=True, proxima_em=self.agora
            )
            return
        if linha.situacao in PODEM_RECEBER or politica is None:
            repo.mudar_cobranca(self.tx, self.conta, linha.id, proxima_em=self.agora)
            return
        acabou = linha.pedido_encerrado or linha.preparo_em is not None or linha.quitou_em is None
        fim = max(x for x in (linha.expira_em, linha.fechada_em, linha.preparo_em) if x is not None)
        lida = _abrir(self.chave, linha)
        if lida is not None:
            fim = max(fim, lida.expira_em)
        coberta = (
            self.conclusiva
            and acabou
            and self.atual.estado is not EstadoDoPedido.ACEITO
            and self.agora >= fim + politica.janela_do_pagamento_tardio
            and not (
                linha.situacao == Situacao.PAGA
                and repo.excecoes_da_cobranca(self.tx, self.conta, linha.id)
            )
        )
        repo.mudar_cobranca(
            self.tx,
            self.conta,
            linha.id,
            acompanhar=linha.acompanhar and not coberta,
            proxima_em=self.agora + politica.intervalo_de_releitura,
        )


class _SoEnsaio(Exception):
    """Desfaz a reserva feita só para saber se caberia."""


# --- Apoio ---------------------------------------------------------------------------------------


def _travar(
    tx: Connection, conta: str, id_: UUID, portas: PortasDaCobranca
) -> tuple[Any, SituacaoDoPedido, PoliticaDePagamento | None] | None:
    linha = repo.ler_cobranca(tx, conta, id_)
    if linha is None:
        return None
    atual = portas.travar_pedido(
        tx,
        LojaRef(tenant_id=conta, id=str(linha.loja_id)),
        PedidoRef(tenant_id=conta, id=linha.pedido_id),
        f"pagamentos:{id_}",
    )
    linha = repo.ler_cobranca(tx, conta, id_, travar=True)
    if atual is None or linha is None:
        raise RuntimeError("cobrança sem o pedido dela")
    return linha, atual, portas.ler_politica(tx, empresa_de(conta, linha))


def _espera_pagamento(linha: Any, atual: SituacaoDoPedido, agora: datetime) -> bool:
    return (
        atual.estado is EstadoDoPedido.ACEITO
        and atual.revisao == linha.revisao
        and agora < linha.expira_em
    )


def _falta_vencer(
    tx: Connection, conta: str, linha: Any, atual: SituacaoDoPedido, agora: datetime
) -> bool:
    """O pedido aceito passou do prazo, e esta é a cobrança que responde por ele."""
    if (
        atual.estado is not EstadoDoPedido.ACEITO
        or atual.prazo is None
        or agora < atual.prazo
        or atual.revisao != linha.revisao
    ):
        return False
    reserva = recursos.ler_reserva(tx, atual.pedido, atual.revisao)
    return reserva is None or reserva.cobranca_id in (None, linha.chave)


def _reserva_alinhada(tx: Connection, linha: Any, atual: SituacaoDoPedido) -> bool:
    reserva = recursos.ler_reserva(tx, atual.pedido, linha.revisao)
    return (
        reserva is not None
        and reserva.estado is recursos.EstadoDaReserva.ATIVA
        and reserva.cobranca is recursos.SituacaoDaCobranca.ABERTA
        and reserva.cobranca_id == linha.chave
    )


def _valor(linha: Any) -> Money:
    return Money(centavos=linha.valor_centavos, moeda=Moeda(linha.moeda))


def _associado(id_: UUID) -> bytes:
    return b"\x1f".join((b"core.pagamentos_cobranca", id_.bytes, b"leitura"))


def _abrir(chave: ChaveDaConta, linha: Any) -> Cobranca | None:
    if linha.leitura is None:
        return None
    return Cobranca.model_validate_json(
        decifrar(chave, bytes(linha.leitura), associado=_associado(linha.id))
    )


def ler_cobranca_gravada(tx: Connection, chave: ChaveDaConta, id_: UUID) -> Cobranca | None:
    linha = repo.ler_cobranca(tx, exigir_chave_da_transacao(tx, chave), id_)
    return None if linha is None else _abrir(chave, linha)


def _conta(tx: Connection, pedido: PedidoRef) -> str:
    conta = conta_da_transacao(tx)
    if conta != pedido.tenant_id:
        raise EmpresaDivergente("pedido de outra conta")
    return conta


def travar_cobranca(tx: Connection, id_: UUID, portas: PortasDaCobranca) -> Any:
    """Para outro serviço do módulo: o pedido e, depois dele, a cobrança."""
    travada = _travar(tx, conta_da_transacao(tx), id_, portas)
    return None if travada is None else travada[0]


def marcar_vista(tx: Connection, linha: Any) -> None:
    """Uma pessoa conferiu a cobrança: ela deixa de prender a restauração.

    Num banco restaurado, o código pode ter sido exibido: sem resposta, ela não encerra sozinha. E
    num provedor que não busca pela chave ela não é emitida, porque ninguém prova que não saiu.
    """
    if linha.da_restauracao:
        repo.marcar_alerta(tx, conta_da_transacao(tx), linha.id, _VISTA)
        repo.mudar_cobranca(tx, conta_da_transacao(tx), linha.id, da_restauracao=False)
