"""O estorno automático, só nos dois casos da ADR-63 e até o teto da empresa.

Pedido não é feito: a devolução é acompanhada até o provedor a mostrar efetivada. Tudo o que foge
disso vai a uma pessoa, com alerta. As etapas são três, como as da cobrança.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection

from contracts.conta import LojaRef
from contracts.dinheiro import Moeda, Money
from contracts.pagamento import (
    Cobranca,
    EmpresaDivergente,
    EstadoDaCobranca,
    EstadoDoEstorno,
    Estorno,
    EstornoAutomatico,
    LeituraDivergente,
    MotivoDoEstorno,
    PedidoDeEstorno,
)
from contracts.pedido import EstadoDoPedido, PedidoRef, SituacaoDoPedido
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
)
from core.efeitos.api import registrar_alerta
from core.pagamentos.dominio.modelos import (
    PEDIDO_PAGO,
    AssuntoDoAviso,
    Conexao,
    FalhaDoEstorno,
    ModoDoEstorno,
    MotivoDaExcecao,
    PoliticaDePagamento,
    PublicoDoAviso,
    ResultadoDoEstorno,
    Situacao,
    TentativaDeEstorno,
    chave_do_estorno,
)
from core.pagamentos.infra import repositorio as repo
from core.pagamentos.servicos.comum import (
    MODULO,
    PortasDaCobranca,
    avisar,
    destino_de,
    efeitos_liberados,
    empresa_de,
    excecao_da_cobranca,
    inicio_do_pedido,
    restauracao_atual,
    utc,
)

_TARDIO = MotivoDoEstorno.PAGAMENTO_TARDIO_SEM_RECURSO
_DUPLICADA = MotivoDoEstorno.COBRANCA_DUPLICADA
_ABERTOS = ("pendente", "incerta", "solicitada")


# --- Intenção ------------------------------------------------------------------------------------


def registrar_tardio(
    tx: Connection,
    linha: Any,
    politica: PoliticaDePagamento | None,
    portas: PortasDaCobranca,
    agora: datetime,
) -> bool:
    return _registrar(tx, linha, _TARDIO, None, politica, portas, agora)


def registrar_duplicada(
    tx: Connection,
    linha: Any,
    quitou: Any,
    politica: PoliticaDePagamento | None,
    portas: PortasDaCobranca,
    agora: datetime,
) -> bool:
    return _registrar(tx, linha, _DUPLICADA, quitou.id, politica, portas, agora)


def _registrar(
    tx: Connection,
    linha: Any,
    motivo: MotivoDoEstorno,
    outra: UUID | None,
    politica: PoliticaDePagamento | None,
    portas: PortasDaCobranca,
    agora: datetime,
) -> bool:
    """`False`: sem teto publicado ou acima dele. Nada é gravado, e quem chama abre a exceção."""
    if not _cabe(_valor(linha), politica):
        return False
    conta = conta_da_transacao(tx)
    id_ = novo_id()
    novo = repo.inserir_estorno(
        tx,
        {
            "tenant_id": conta,
            "id": id_,
            "cobranca_id": linha.id,
            "motivo": motivo.value,
            "chave": chave_do_estorno(linha.chave, motivo),
            "provedor": linha.provedor,
            "recebedor": linha.recebedor,
            "empresa_id": linha.empresa_id,
            "outra_id": outra,
            "valor_centavos": linha.valor_centavos,
            "moeda": linha.moeda,
            "pedida_em": agora,
        },
    )
    if novo:
        registrar_alerta(tx, modulo=MODULO, motivo="estorno_automatico", referencia=id_)
        avisar(tx, portas, linha, AssuntoDoAviso.DEVOLUCAO_PEDIDA, PublicoDoAviso.TITULAR)
        avisar(tx, portas, linha, AssuntoDoAviso.DEVOLUCAO_PEDIDA)
    return True


# --- Etapas --------------------------------------------------------------------------------------


def admitir_estorno(
    tx: Connection,
    chave: ChaveDaConta,
    id_: UUID,
    *,
    portas: PortasDaCobranca,
    agora: datetime,
    em_voo_ate: datetime,
) -> TentativaDeEstorno | None:
    """Confere de novo pedido, cobrança e teto antes de cada envio. `None`: nada a chamar."""
    conta, agora = exigir_chave_da_transacao(tx, chave), utc(agora)
    if utc(em_voo_ate) <= agora:
        raise ValueError("a chamada precisa de prazo futuro")
    travado = _travar(tx, conta, id_, portas)
    if travado is None:
        return None
    linha, cobranca, atual, politica = travado
    if linha.situacao not in _ABERTOS:
        return None
    if politica is not None and agora >= linha.pedida_em + politica.prazo_da_devolucao:
        _alertar(tx, linha, "devolucao_parada")
        excecao_da_cobranca(tx, cobranca, MotivoDaExcecao.DEVOLUCAO, agora=agora, politica=politica)
    if linha.admissao_ate is not None and linha.admissao_ate > agora:
        return None
    modo = ModoDoEstorno.CONSULTAR
    if linha.situacao == "pendente":
        if not efeitos_liberados(tx):
            _alertar(tx, linha, "devolucao_espera_liberacao")
            if not linha.da_restauracao:
                return None
        elif not _ainda_cabe(tx, conta, linha, cobranca, atual, politica):
            _passar_a_pessoa(tx, conta, linha, cobranca, politica, agora)
            return None
        else:
            modo = ModoDoEstorno.ESTORNAR
    # Só vai no pedido de envio, já conferido acima. Consulta usa só a chave e a cobrança.
    teto = politica.teto_de_estorno if politica is not None else None
    pedido = PedidoDeEstorno(
        chave=linha.chave,
        empresa=empresa_de(conta, linha),
        cobranca=cobranca.id_externo,
        valor=_valor(linha),
        autorizacao=EstornoAutomatico(
            motivo=MotivoDoEstorno(linha.motivo),
            teto=teto if teto is not None and modo is ModoDoEstorno.ESTORNAR else _valor(linha),
        ),
    )
    outra = None if linha.outra_id is None else repo.ler_cobranca(tx, conta, linha.outra_id)
    tentativa = TentativaDeEstorno(
        id=id_,
        admissao=novo_id(),
        modo=modo,
        destino=destino_de(conta, linha),
        inedita=linha.enviada_em is None and not linha.da_restauracao,
        em_duvida=linha.enviada_em is None
        and repo.restaurada_desde(
            tx, conta, inicio_do_pedido(tx, portas, cobranca.loja_id, atual.pedido)
        ),
        pedido=pedido,
        outra_externo=None if outra is None else outra.id_externo,
        outro_destino=None if outra is None else destino_de(conta, outra),
    )
    mudancas: dict[str, object] = {
        "admissao_id": tentativa.admissao,
        "admissao_modo": modo.value,
        "admissao_ate": em_voo_ate,
    }
    if modo is ModoDoEstorno.ESTORNAR:
        mudancas |= {"situacao": "incerta", "enviada_em": linha.enviada_em or agora}
    repo.mudar_estorno(tx, conta, id_, **mudancas)
    return tentativa


def _ainda_cabe(
    tx: Connection,
    conta: str,
    linha: Any,
    cobranca: Any,
    atual: SituacaoDoPedido,
    politica: PoliticaDePagamento | None,
) -> bool:
    if (
        not _cabe(_valor(linha), politica)
        or cobranca.situacao != Situacao.PAGA
        or cobranca.contestada
        or cobranca.devolvida_em_parte
        or cobranca.quitou_em is not None
    ):
        return False
    if linha.motivo == _TARDIO:
        return atual.estado is EstadoDoPedido.EXPIRADO
    outra = repo.ler_cobranca(tx, conta, linha.outra_id)
    return (
        atual.estado in PEDIDO_PAGO
        and outra is not None
        and outra.quitou_em is not None
        and outra.situacao == Situacao.PAGA
        and not outra.contestada
        and not outra.devolvida_em_parte
    )


def executar_estorno(
    tentativa: TentativaDeEstorno, conexao: Conexao, outra: Conexao | None
) -> ResultadoDoEstorno:
    """Fora de transação. Relê a cobrança no provedor antes de mandar o dinheiro de volta.

    `outra` é a conexão da cobrança que quitou o pedido, só na duplicada. Nunca levanta.
    """
    t, f = tentativa, FalhaDoEstorno
    if t.modo is ModoDoEstorno.CONSULTAR:
        return _consultar(t, conexao)
    try:
        capacidades = conexao.provedor.descrever()
        if not capacidades.estorna:
            return ResultadoDoEstorno(falha=f.RECUSADO)
        if capacidades.localiza_estorno_por_chave:
            achado = conexao.consulta.consultar_estorno(t.pedido.cobranca, t.pedido.chave)
            if isinstance(achado, Estorno):
                return ResultadoDoEstorno(leitura=achado)
            if not achado.conclusiva:
                return ResultadoDoEstorno(falha=f.NAO_ENVIADO)
        elif not t.inedita and not t.em_duvida:
            return ResultadoDoEstorno(falha=f.INCERTO)
        lida = conexao.consulta.consultar(t.pedido.cobranca)
        if lida is not None and lida.estado is EstadoDaCobranca.ESTORNADA:
            return ResultadoDoEstorno(falha=f.JA_DEVOLVIDA)
        if t.em_duvida and not capacidades.localiza_estorno_por_chave:
            # Outro pedido de devolução pode estar em andamento, e o provedor não o mostra.
            return ResultadoDoEstorno(falha=f.RECUSADO)
        if not _paga(lida, t.pedido):
            return ResultadoDoEstorno(falha=f.RECUSADO)
        if t.outra_externo is not None:
            quitou = None if outra is None else outra.consulta.consultar(t.outra_externo)
            if quitou is None or not quitou.quitada:
                return ResultadoDoEstorno(falha=f.RECUSADO)
    except ConsultaIndisponivel:
        return ResultadoDoEstorno(falha=f.NAO_ENVIADO)
    except Exception:  # noqa: BLE001 - nada foi enviado ainda
        return ResultadoDoEstorno(falha=f.NAO_ENVIADO)
    try:
        return ResultadoDoEstorno(leitura=conexao.provedor.estornar(t.pedido))
    except OperacaoRecusada as erro:
        return ResultadoDoEstorno(falha=f.RECUSADO if erro.definitiva else f.NAO_ENVIADO)
    except (EmpresaDivergente, ChaveDeOperacaoReutilizada):
        return ResultadoDoEstorno(falha=f.RECUSADO)
    except Exception:  # noqa: BLE001 - pode ter saído
        return ResultadoDoEstorno(falha=f.INCERTO)


def _consultar(t: TentativaDeEstorno, conexao: Conexao) -> ResultadoDoEstorno:
    f = FalhaDoEstorno
    try:
        achado = conexao.consulta.consultar_estorno(t.pedido.cobranca, t.pedido.chave)
        if isinstance(achado, Estorno):
            return ResultadoDoEstorno(leitura=achado)
        # Provedor que não acha o estorno pela chave ainda mostra a cobrança devolvida inteira.
        lida = conexao.consulta.consultar(t.pedido.cobranca)
        if lida is not None and lida.estado is EstadoDaCobranca.ESTORNADA:
            return ResultadoDoEstorno(falha=f.JA_DEVOLVIDA)
        return ResultadoDoEstorno(falha=_ausencia(achado))
    except Exception:  # noqa: BLE001 - leitura que falha não diz nada
        return ResultadoDoEstorno(falha=f.INCERTO)


def _ausencia(achado: NaoLocalizado) -> FalhaDoEstorno:
    return FalhaDoEstorno.AUSENTE if achado.conclusiva else FalhaDoEstorno.INCERTO


def _paga(lida: Cobranca | None, pedido: PedidoDeEstorno) -> bool:
    return (
        lida is not None
        and lida.quitada
        and lida.empresa == pedido.empresa
        and lida.valor == pedido.valor
    )


def concluir_estorno(
    tx: Connection,
    chave: ChaveDaConta,
    tentativa: TentativaDeEstorno,
    resultado: ResultadoDoEstorno,
    *,
    portas: PortasDaCobranca,
    agora: datetime,
) -> bool:
    """`False`: outra admissão já tomou o lugar desta, e nada mudou."""
    conta, agora = exigir_chave_da_transacao(tx, chave), utc(agora)
    travado = _travar(tx, conta, tentativa.id, portas)
    if travado is None:
        return False
    linha, cobranca, _, politica = travado
    if linha.admissao_id != tentativa.admissao:
        return False
    f, falha = FalhaDoEstorno, resultado.falha
    mudancas: dict[str, object] = {
        "admissao_id": None,
        "admissao_modo": None,
        "admissao_ate": None,
    }
    efetivada = falha is f.JA_DEVOLVIDA
    pessoa = falha is f.RECUSADO
    if resultado.leitura is not None:
        try:
            lido = _conferir(chave, linha, tentativa.pedido, resultado.leitura)
        except LeituraDivergente:
            pessoa = True
        else:
            efetivada = lido.estado is EstadoDoEstorno.EFETIVADO
            pessoa = lido.estado is EstadoDoEstorno.RECUSADO
            mudancas |= {
                "situacao": "solicitada",
                "da_restauracao": False,
                "leitura": cifrar(
                    chave, lido.model_dump_json().encode(), associado=_associado(linha.id)
                ),
            }
    elif falha is f.AUSENTE and linha.leitura is None:
        # Provado que nada saiu: volta à fila, com a mesma chave.
        mudancas |= {"situacao": "pendente", "da_restauracao": False}
    elif falha is f.NAO_ENVIADO:
        mudancas["situacao"] = "pendente"
        if tentativa.inedita:
            mudancas["enviada_em"] = None
    if efetivada:
        mudancas |= {"situacao": "efetivada", "da_restauracao": False}
    elif linha.situacao not in _ABERTOS:
        # Passou a uma pessoa com a chamada em voo: só a devolução feita muda isso.
        mudancas.pop("situacao", None)
    repo.mudar_estorno(tx, conta, linha.id, **mudancas)
    if efetivada:
        repo.resolver_da_cobranca(
            tx,
            conta,
            cobranca.id,
            (MotivoDaExcecao.DEVOLUCAO,),
            por="rotina-pagamentos",
            decisao="devolucao_confirmada",
            agora=agora,
        )
        # A releitura da cobrança mostra a devolução inteira.
        repo.reler_ja(tx, conta, [cobranca.id], agora)
        avisar(tx, portas, cobranca, AssuntoDoAviso.DEVOLUCAO_CONCLUIDA)
        avisar(tx, portas, cobranca, AssuntoDoAviso.DEVOLUCAO_CONCLUIDA, PublicoDoAviso.TITULAR)
    elif pessoa:
        _passar_a_pessoa(tx, conta, linha, cobranca, politica, agora)
    elif falha is f.INCERTO and linha.da_restauracao:
        excecao_da_cobranca(
            tx,
            cobranca,
            MotivoDaExcecao.COBRANCA_SEM_PAR,
            agora=agora,
            politica=politica,
            restauracao=restauracao_atual(tx),
        )
    return True


def entregar_a_pessoa(
    tx: Connection, cobranca: Any, portas: PortasDaCobranca, agora: datetime
) -> None:
    """A devolução que a restauração pôs em dúvida e o provedor não resolve fica com uma pessoa."""
    conta = conta_da_transacao(tx)
    linha = repo.estorno_da_cobranca(tx, conta, cobranca.id)
    if linha is not None and linha.da_restauracao and linha.situacao in _ABERTOS:
        politica = portas.ler_politica(tx, empresa_de(conta, linha))
        _passar_a_pessoa(tx, conta, linha, cobranca, politica, agora)


# --- Apoio ---------------------------------------------------------------------------------------


def _passar_a_pessoa(
    tx: Connection,
    conta: str,
    linha: Any,
    cobranca: Any,
    politica: PoliticaDePagamento | None,
    agora: datetime,
) -> None:
    repo.mudar_estorno(tx, conta, linha.id, situacao="com_pessoa", da_restauracao=False)
    repo.reler_ja(tx, conta, [cobranca.id], agora)
    _alertar(tx, linha, "estorno_nao_executado")
    excecao_da_cobranca(tx, cobranca, MotivoDaExcecao.DEVOLUCAO, agora=agora, politica=politica)


def _travar(
    tx: Connection, conta: str, id_: UUID, portas: PortasDaCobranca
) -> tuple[Any, Any, SituacaoDoPedido, PoliticaDePagamento | None] | None:
    """Pedido, cobrança e estorno, nesta ordem."""
    linha = repo.ler_estorno(tx, conta, id_)
    if linha is None:
        return None
    cobranca = repo.ler_cobranca(tx, conta, linha.cobranca_id)
    assert cobranca is not None
    atual = portas.travar_pedido(
        tx,
        LojaRef(tenant_id=conta, id=str(cobranca.loja_id)),
        PedidoRef(tenant_id=conta, id=cobranca.pedido_id),
        f"pagamentos:{id_}",
    )
    cobranca = repo.ler_cobranca(tx, conta, linha.cobranca_id, travar=True)
    linha = repo.ler_estorno(tx, conta, id_, travar=True)
    if atual is None or cobranca is None or linha is None:
        raise RuntimeError("estorno sem o pedido dele")
    return linha, cobranca, atual, portas.ler_politica(tx, empresa_de(conta, linha))


def _conferir(chave: ChaveDaConta, linha: Any, pedido: PedidoDeEstorno, lido: Estorno) -> Estorno:
    iguais = ("chave", "empresa", "cobranca", "valor")
    if any(getattr(lido, campo) != getattr(pedido, campo) for campo in iguais):
        raise LeituraDivergente("leitura de outro estorno")
    if linha.leitura is None:
        return lido
    anterior = Estorno.model_validate_json(
        decifrar(chave, bytes(linha.leitura), associado=_associado(linha.id))
    )
    return anterior.avancar(lido)


def _alertar(tx: Connection, linha: Any, motivo: str) -> None:
    if repo.marcar_alerta_do_estorno(tx, conta_da_transacao(tx), linha.id, motivo):
        registrar_alerta(tx, modulo=MODULO, motivo=motivo, referencia=linha.id)


def _cabe(valor: Money, politica: PoliticaDePagamento | None) -> bool:
    teto = None if politica is None else politica.teto_de_estorno
    return teto is not None and valor.moeda == teto.moeda and valor.centavos <= teto.centavos


def _valor(linha: Any) -> Money:
    return Money(centavos=linha.valor_centavos, moeda=Moeda(linha.moeda))


def _associado(id_: UUID) -> bytes:
    return b"\x1f".join((b"core.pagamentos_estorno", id_.bytes, b"leitura"))
