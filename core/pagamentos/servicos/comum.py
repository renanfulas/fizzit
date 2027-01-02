"""Portas que o ponto de entrada liga, exceções, alertas e a permissão de mover dinheiro."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection

from contracts.conta import EmpresaRef, LojaRef
from contracts.pagador import Pagador
from contracts.pedido import (
    ComandoAplicado,
    ComandoDoPedido,
    ComandoNegado,
    PedidoRef,
    SituacaoDoPedido,
)
from core.base.api import conta_da_transacao, novo_id
from core.efeitos import api as efeitos
from core.pagamentos.dominio.modelos import (
    AssuntoDoAviso,
    AvisoDaCobranca,
    DestinoDaCobranca,
    MotivoDaExcecao,
    PoliticaDePagamento,
    PublicoDoAviso,
)
from core.pagamentos.infra import repositorio as repo

MODULO = "pagamentos"

type LerDestino = Callable[[Connection, LojaRef], DestinoDaCobranca | None]
"""Provedor e recebedor que a empresa da loja publicou para o Pix; `None` se não publicou."""

type LerPolitica = Callable[[Connection, EmpresaRef], PoliticaDePagamento | None]


@dataclass(frozen=True, slots=True)
class PortasDaCobranca:
    """O que o ponto de entrada liga ao módulo. Todas usam a transação recebida, sem rede.

    - `travar_pedido`: trava e relê o pedido; o texto é a chave de comando da mesma transação.
    - `executar_comando`: o kernel, com o relógio da etapa. Só recebe `registrar_pagamento` e
      `expirar`, da rotina.
    - `ler_email`, `apagar_email` e `recusar_email`: o e-mail do pagador, guardado pelo kernel.
    - `ler_inicio`: quando a primeira revisão do pedido foi criada. `None` conta como antigo.
    - `avisar`: põe na outbox o aviso ao cliente ou ao titular; repetir a chave não manda de novo.
    - `ao_mudar`: chamada com o pedido travado, depois de gravar o que a cobrança passou a mostrar a
      quem paga. Refaz a página do link.
    """

    travar_pedido: Callable[[Connection, LojaRef, PedidoRef, str], SituacaoDoPedido | None]
    executar_comando: Callable[
        [Connection, ComandoDoPedido, datetime], ComandoAplicado | ComandoNegado
    ]
    ler_email: Callable[[Connection, PedidoRef], Pagador | None]
    apagar_email: Callable[[Connection, PedidoRef], None]
    recusar_email: Callable[[Connection, PedidoRef, int], bool]
    ler_inicio: Callable[[Connection, LojaRef, PedidoRef], datetime | None]
    ler_politica: LerPolitica
    avisar: Callable[[Connection, AvisoDaCobranca], None]
    ao_mudar: Callable[[Connection, PedidoRef, datetime], None]


def utc(instante: datetime) -> datetime:
    if instante.utcoffset() is None:
        raise ValueError("data sem fuso")
    return instante.astimezone(UTC)


def empresa_de(conta: str, linha: Any) -> EmpresaRef:
    return EmpresaRef(tenant_id=conta, id=str(linha.empresa_id))


def destino_de(conta: str, linha: Any) -> DestinoDaCobranca:
    """Onde a cobrança nasceu, nunca o que a empresa usa hoje."""
    return DestinoDaCobranca(linha.provedor, linha.recebedor, empresa_de(conta, linha))


def efeitos_liberados(tx: Connection) -> bool:
    """Se dá para cobrar, cancelar ou devolver nesta conta.

    Não basta a trava da conta estar solta: sem a conferência deste módulo na última restauração,
    o banco pode ter esquecido uma cobrança, e nada sai (ADR-53).
    """
    if efeitos.efeitos_travados(tx):
        return False
    ultima = efeitos.geracao_do_diario(tx)
    return ultima is None or repo.restauracao_concluida(tx, conta_da_transacao(tx), ultima)


def restauracao_atual(tx: Connection) -> UUID | None:
    """A restauração em curso ou, sem ela, a última que este módulo ainda não conferiu."""
    try:
        return efeitos.restauracao_em_curso(tx)
    except efeitos.RestauracaoNaoIniciada:
        ultima = efeitos.geracao_do_diario(tx)
    if ultima is None or repo.restauracao_concluida(tx, conta_da_transacao(tx), ultima):
        return None
    return ultima


def alertar(tx: Connection, id_: UUID, motivo: str) -> bool:
    """Um alerta por cobrança e motivo, mesmo depois de entregue: a varredura repete a etapa."""
    if not repo.marcar_alerta(tx, conta_da_transacao(tx), id_, motivo):
        return False
    efeitos.registrar_alerta(tx, modulo=MODULO, motivo=motivo, referencia=id_)
    return True


def atualizar_fato(
    tx: Connection, destino: DestinoDaCobranca, motivo: MotivoDaExcecao, objeto: str, fato: str
) -> bool:
    """O caso aberto alerta de novo se o fato dele mudou. `False`: não há aberto, ou não mudou."""
    lugar = (destino.provedor, destino.recebedor)
    mudou = repo.mudar_fato(tx, conta_da_transacao(tx), motivo.value, lugar, objeto, fato)
    if mudou is not None:
        efeitos.registrar_alerta(tx, modulo=MODULO, motivo=motivo.value, referencia=mudou)
    return mudou is not None


def abrir_excecao(
    tx: Connection,
    destino: DestinoDaCobranca,
    motivo: MotivoDaExcecao,
    objeto: str,
    *,
    agora: datetime,
    politica: PoliticaDePagamento | None,
    cobranca: UUID | None = None,
    externo: str | None = None,
    restauracao: UUID | None = None,
    fato: str | None = None,
) -> bool:
    """Põe o caso na mão de uma pessoa e alerta, na mesma transação.

    `False`: já está aberto e nada mudou. Com `fato`, o caso que uma pessoa resolveu só volta se o
    fato for outro, e o que está aberto alerta de novo quando o fato muda.
    """
    conta = conta_da_transacao(tx)
    lugar = (destino.provedor, destino.recebedor)
    if fato is not None:
        mudou = atualizar_fato(tx, destino, motivo, objeto, fato)
        if not mudou and repo.fato_ja_resolvido(tx, conta, motivo.value, lugar, objeto, fato):
            return False
    id_ = novo_id()
    nova = repo.inserir_excecao(
        tx,
        {
            "tenant_id": conta,
            "id": id_,
            "motivo": motivo.value,
            "objeto": objeto,
            "cobranca_id": cobranca,
            "provedor": destino.provedor,
            "recebedor": destino.recebedor,
            "id_externo": externo,
            "visto": fato,
            "aberta_em": agora,
            "prazo": None if politica is None else agora + politica.prazo_da_excecao,
            "restauracao_id": restauracao,
        },
    )
    if not nova:
        if restauracao is not None:
            repo.prender_a_restauracao(tx, conta, motivo.value, lugar, objeto, restauracao)
        return False
    efeitos.registrar_alerta(tx, modulo=MODULO, motivo=motivo.value, referencia=id_)
    return True


def excecao_da_cobranca(
    tx: Connection,
    linha: Any,
    motivo: MotivoDaExcecao,
    *,
    agora: datetime,
    politica: PoliticaDePagamento | None,
    restauracao: UUID | None = None,
) -> bool:
    return abrir_excecao(
        tx,
        destino_de(conta_da_transacao(tx), linha),
        motivo,
        str(linha.id),
        agora=agora,
        politica=politica,
        cobranca=linha.id,
        externo=linha.id_externo,
        restauracao=restauracao,
    )


def avisar(
    tx: Connection,
    portas: PortasDaCobranca,
    linha: Any,
    assunto: AssuntoDoAviso,
    publico: PublicoDoAviso = PublicoDoAviso.CLIENTE,
) -> None:
    portas.avisar(
        tx,
        AvisoDaCobranca(
            publico=publico,
            assunto=assunto,
            pedido=PedidoRef(tenant_id=conta_da_transacao(tx), id=linha.pedido_id),
            chave=f"pagamentos:{assunto.value}:{publico.value}:{linha.id}",
        ),
    )


def inicio_do_pedido(
    tx: Connection, portas: PortasDaCobranca, loja: UUID, pedido: PedidoRef
) -> datetime:
    """Desde quando o provedor pode ter algo dele, para comparar com as restaurações."""
    lido = portas.ler_inicio(tx, LojaRef(tenant_id=pedido.tenant_id, id=str(loja)), pedido)
    return datetime.min.replace(tzinfo=UTC) if lido is None else utc(lido)
