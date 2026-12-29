"""Estado, revisões comerciais e recibos do pedido, na transação do chamador (ADR-82)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from contracts.conta import LojaRef
from contracts.pagador import Pagador
from contracts.pedido import (
    ESTADOS_ABERTOS,
    ErroDePedido,
    PedidoRef,
    ReciboDoComando,
    RevisaoDoPedido,
    SituacaoDoPedido,
)
from core.base.api import (
    ChaveDaConta,
    cifrar,
    conta_da_transacao,
    decifrar,
    exigir_chave_da_transacao,
)


class SituacaoMudou(ErroDePedido):
    """O estado gravado mudou enquanto a transição era calculada."""


@dataclass(frozen=True, slots=True)
class PedidoGravado:
    """A situação e o que o contrato dela não mostra."""

    situacao: SituacaoDoPedido
    cliente: str
    email_recusado: bool
    correcoes: int


def travar(tx: Connection, pedido: PedidoRef, chave: str) -> None:
    """Serializa a chave na conta e o pedido, inclusive antes da primeira revisão.

    Toda escrita toma as travas nesta ordem (chave, pedido e, ao confirmar, loja), antes de ler.
    """
    _exigir_conta(conta_da_transacao(tx), pedido)
    _travar(tx, "comando", pedido.tenant_id, chave)
    travar_pedido(tx, pedido)


def travar_pedido(tx: Connection, pedido: PedidoRef) -> None:
    _exigir_conta(conta_da_transacao(tx), pedido)
    _travar(tx, "pedido", pedido.tenant_id, pedido.id)


def contar_abertos(tx: Connection, loja: LojaRef, cliente: str) -> tuple[int, int]:
    """Pedidos confirmados e não pagos do cliente e de todos, nesta loja.

    Trava a contagem da loja até o fim da transação: quem confirma depois conta este também.
    """
    conta = conta_da_transacao(tx)
    if conta != loja.tenant_id:
        raise ValueError("loja de outra conta")
    _travar(tx, "abertos", conta, loja.id)
    # Outro comando: em READ COMMITTED, só ele vê o que a dona anterior da trava confirmou.
    linha = tx.execute(
        text(
            "SELECT count(*) FILTER (WHERE cliente_id = :cliente) AS do_cliente, "
            "count(*) AS da_loja FROM core.kernel_pedido WHERE tenant_id = :conta "
            "AND loja_id = :loja AND estado = ANY(CAST(:abertos AS text[]))"
        ),
        {
            "conta": conta,
            "loja": UUID(loja.id),
            "cliente": cliente,
            "abertos": [estado.value for estado in ESTADOS_ABERTOS],
        },
    ).one()
    return int(linha.do_cliente), int(linha.da_loja)


def _travar(tx: Connection, tipo: str, conta: str, id_: str) -> None:
    tx.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:escopo, 0))"),
        {"escopo": f"kernel:{tipo}:{conta}:{id_}"},
    )


def ler_pedido(tx: Connection, pedido: PedidoRef) -> PedidoGravado | None:
    if conta_da_transacao(tx) != pedido.tenant_id:
        return None
    linha = tx.execute(
        text(
            "SELECT loja_id, cliente_id, revisao, versao, estado, prazo, atualizado_em, "
            "email_recusado, correcoes_de_email "
            "FROM core.kernel_pedido WHERE tenant_id = :conta AND pedido_id = :pedido"
        ),
        {"conta": pedido.tenant_id, "pedido": pedido.id},
    ).one_or_none()
    if linha is None:
        return None
    return PedidoGravado(
        _situacao(pedido, linha),
        str(linha.cliente_id),
        bool(linha.email_recusado),
        int(linha.correcoes_de_email),
    )


def ler_vencidos_sem_aceite(
    tx: Connection, conta: str, agora: datetime, limite: int, apos: SituacaoDoPedido | None
) -> tuple[SituacaoDoPedido, ...]:
    depois = "" if apos is None else "AND (prazo, pedido_id) > (:prazo, :pedido) "
    linhas = tx.execute(
        text(
            "SELECT pedido_id, loja_id, revisao, versao, estado, prazo, atualizado_em "
            "FROM core.kernel_pedido WHERE tenant_id = :conta AND estado = 'aguardando_aceite' "
            f"AND prazo <= :agora {depois}ORDER BY prazo, pedido_id LIMIT :limite"
        ),
        {
            "conta": conta,
            "agora": agora,
            "limite": limite,
            **({} if apos is None else {"prazo": apos.prazo, "pedido": apos.pedido.id}),
        },
    )
    return tuple(
        _situacao(PedidoRef(tenant_id=conta, id=str(linha.pedido_id)), linha) for linha in linhas
    )


def _situacao(pedido: PedidoRef, linha: Any) -> SituacaoDoPedido:
    return SituacaoDoPedido(
        pedido=pedido,
        loja=LojaRef(tenant_id=pedido.tenant_id, id=str(linha.loja_id)),
        revisao=linha.revisao,
        versao=linha.versao,
        estado=linha.estado,
        prazo=linha.prazo,
        atualizado_em=linha.atualizado_em,
    )


def marcar_alerta(tx: Connection, pedido: PedidoRef, motivo: str) -> bool:
    """Marca o motivo na situação atual do pedido. `False`: já estava marcado ou não há pedido."""
    _exigir_conta(conta_da_transacao(tx), pedido)
    return (
        tx.execute(
            text(
                "UPDATE core.kernel_pedido SET alertas = array_append(alertas, :motivo) "
                "WHERE tenant_id = :conta AND pedido_id = :pedido "
                "AND NOT :motivo = ANY(alertas) RETURNING 1"
            ),
            {"conta": pedido.tenant_id, "pedido": pedido.id, "motivo": motivo},
        ).scalar_one_or_none()
        is not None
    )


def gravar_situacao(
    tx: Connection,
    atual: SituacaoDoPedido,
    anterior: SituacaoDoPedido | None,
    *,
    cliente: str,
    corrige_email: bool = False,
) -> None:
    """Insere ou faz CAS na conta, loja, pedido, versão, revisão e estado anteriores."""
    pedido = atual.pedido
    _exigir_conta(conta_da_transacao(tx), pedido)
    dados: dict[str, Any] = {
        "conta": pedido.tenant_id,
        "pedido": pedido.id,
        "loja": UUID(atual.loja.id),
        "revisao": atual.revisao,
        "versao": atual.versao,
        "estado": atual.estado.value,
        "prazo": atual.prazo,
        "agora": atual.atualizado_em,
        "cliente": cliente,
    }
    if anterior is None:
        if (atual.revisao, atual.versao) != (1, 1):
            raise ValueError("pedido novo começa na revisão e versão 1")
        sql = """
            INSERT INTO core.kernel_pedido
                (tenant_id, pedido_id, loja_id, cliente_id, revisao, versao, estado, prazo,
                 atualizado_em)
            VALUES (:conta, :pedido, :loja, :cliente, :revisao, :versao, :estado, :prazo, :agora)
            ON CONFLICT (tenant_id, pedido_id) DO NOTHING RETURNING 1
        """
    else:
        if anterior.pedido != pedido or anterior.loja != atual.loja:
            raise ValueError("transição para outro pedido ou loja")
        if atual.versao != anterior.versao + 1 or atual.revisao - anterior.revisao not in (0, 1):
            raise ValueError("transição não sucede a versão ou revisão anterior")
        dados.update(
            revisao_anterior=anterior.revisao,
            versao_anterior=anterior.versao,
            estado_anterior=anterior.estado.value,
            correcao=int(corrige_email),
        )
        sql = """
            UPDATE core.kernel_pedido
               SET revisao = :revisao, versao = :versao,
                   estado = :estado, prazo = :prazo, atualizado_em = :agora,
                   alertas = '{}', email_recusado = false,
                   correcoes_de_email = correcoes_de_email + :correcao
             WHERE tenant_id = :conta AND pedido_id = :pedido AND loja_id = :loja
               AND cliente_id = :cliente
               AND revisao = :revisao_anterior AND versao = :versao_anterior
               AND estado = :estado_anterior
            RETURNING 1
        """
    if tx.execute(text(sql), dados).scalar_one_or_none() is None:
        raise SituacaoMudou("a situação do pedido mudou")


def ler_revisao(
    tx: Connection, chave: ChaveDaConta, pedido: PedidoRef, revisao: int
) -> RevisaoDoPedido | None:
    conta = exigir_chave_da_transacao(tx, chave)
    if conta != pedido.tenant_id:
        return None
    conteudo = tx.execute(
        text(
            "SELECT conteudo FROM core.kernel_pedido_revisao "
            "WHERE tenant_id = :conta AND pedido_id = :pedido AND revisao = :revisao"
        ),
        {"conta": conta, "pedido": pedido.id, "revisao": revisao},
    ).scalar_one_or_none()
    if conteudo is None:
        return None
    return RevisaoDoPedido.model_validate_json(
        decifrar(chave, bytes(conteudo), associado=_associado(pedido, revisao))
    )


def gravar_revisao(tx: Connection, chave: ChaveDaConta, revisao: RevisaoDoPedido) -> None:
    conta = exigir_chave_da_transacao(tx, chave)
    pedido = revisao.pedido
    _exigir_conta(conta, pedido)
    sql = """
        INSERT INTO core.kernel_pedido_revisao (tenant_id, pedido_id, revisao, conteudo)
        SELECT tenant_id, pedido_id, revisao, :conteudo
          FROM core.kernel_pedido
         WHERE tenant_id = :conta AND pedido_id = :pedido AND loja_id = :loja
           AND revisao = :revisao AND versao = :versao AND estado = 'rascunho'
           AND prazo = :prazo
        RETURNING 1
    """
    conteudo = cifrar(
        chave, revisao.model_dump_json().encode(), associado=_associado(pedido, revisao.revisao)
    )
    nova = tx.execute(
        text(sql),
        {
            "conta": conta,
            "pedido": pedido.id,
            "loja": UUID(revisao.escopo.loja.id),
            "revisao": revisao.revisao,
            "versao": revisao.versao,
            "prazo": revisao.valida_ate,
            "conteudo": conteudo,
        },
    ).scalar_one_or_none()
    if nova is None:
        raise SituacaoMudou("a revisão não corresponde ao rascunho gravado")


def ler_recibo(
    tx: Connection, conta: str, chave: str
) -> tuple[dict[str, Any], int | ReciboDoComando] | None:
    """O que foi guardado para comparar e a revisão criada ou o recibo da transição."""
    if conta_da_transacao(tx) != conta:
        return None
    linha = tx.execute(
        text(
            "SELECT comparavel, revisao, transicao FROM core.kernel_pedido_recibo "
            "WHERE tenant_id = :conta AND chave = :chave"
        ),
        {"conta": conta, "chave": chave},
    ).one_or_none()
    if linha is None:
        return None
    recibo = (
        int(linha.revisao)
        if linha.transicao is None
        else ReciboDoComando.model_validate(linha.transicao)
    )
    return dict(linha.comparavel), recibo


def gravar_recibo(
    tx: Connection,
    pedido: PedidoRef,
    chave: str,
    comparavel: Mapping[str, Any],
    recibo: int | ReciboDoComando,
) -> None:
    _exigir_conta(conta_da_transacao(tx), pedido)
    if isinstance(recibo, ReciboDoComando):
        if recibo.pedido != pedido or recibo.chave != chave:
            raise ValueError("recibo de outro comando")
        revisao, transicao = recibo.revisao, recibo.model_dump_json()
    else:
        revisao, transicao = recibo, None
    tx.execute(
        text(
            "INSERT INTO core.kernel_pedido_recibo "
            "(tenant_id, chave, pedido_id, revisao, comparavel, transicao) "
            "VALUES (:conta, :chave, :pedido, :revisao, CAST(:comparavel AS jsonb), "
            "CAST(:transicao AS jsonb))"
        ),
        {
            "conta": pedido.tenant_id,
            "chave": chave,
            "pedido": pedido.id,
            "revisao": revisao,
            "comparavel": json.dumps(comparavel),
            "transicao": transicao,
        },
    )


def gravar_pagador(
    tx: Connection, chave: ChaveDaConta, pedido: PedidoRef, pagador: Pagador
) -> None:
    """Guarda cifrado o e-mail de quem paga, no lugar do anterior."""
    _exigir_conta(exigir_chave_da_transacao(tx, chave), pedido)
    tx.execute(
        text(
            "INSERT INTO core.kernel_pedido_pagador (tenant_id, pedido_id, email_cifrado) "
            "VALUES (:conta, :pedido, :email) ON CONFLICT (tenant_id, pedido_id) "
            "DO UPDATE SET email_cifrado = excluded.email_cifrado"
        ),
        {
            "conta": pedido.tenant_id,
            "pedido": pedido.id,
            "email": cifrar(chave, pagador.email.encode(), associado=_do_pagador(pedido)),
        },
    )


def ler_pagador(tx: Connection, chave: ChaveDaConta, pedido: PedidoRef) -> Pagador | None:
    _exigir_conta(exigir_chave_da_transacao(tx, chave), pedido)
    cifrado = tx.execute(
        text(
            "SELECT email_cifrado FROM core.kernel_pedido_pagador "
            "WHERE tenant_id = :conta AND pedido_id = :pedido"
        ),
        {"conta": pedido.tenant_id, "pedido": pedido.id},
    ).scalar_one_or_none()
    if cifrado is None:
        return None
    return Pagador(email=decifrar(chave, bytes(cifrado), associado=_do_pagador(pedido)).decode())


def apagar_pagador(tx: Connection, pedido: PedidoRef) -> None:
    _exigir_conta(conta_da_transacao(tx), pedido)
    tx.execute(
        text(
            "DELETE FROM core.kernel_pedido_pagador "
            "WHERE tenant_id = :conta AND pedido_id = :pedido"
        ),
        {"conta": pedido.tenant_id, "pedido": pedido.id},
    )


def marcar_email_recusado(tx: Connection, pedido: PedidoRef, revisao: int) -> bool:
    """`False`: o pedido não espera pagamento nesta revisão."""
    _exigir_conta(conta_da_transacao(tx), pedido)
    return (
        tx.execute(
            text(
                "UPDATE core.kernel_pedido SET email_recusado = true WHERE tenant_id = :conta "
                "AND pedido_id = :pedido AND revisao = :revisao AND estado = 'aceito' RETURNING 1"
            ),
            {"conta": pedido.tenant_id, "pedido": pedido.id, "revisao": revisao},
        ).scalar_one_or_none()
        is not None
    )


def gravar_envio_do_destino(
    tx: Connection, pedido: PedidoRef, revisao: int, operacao: UUID
) -> None:
    """Repetir o mesmo envio não muda nada; o de outra revisão levanta `ValueError`."""
    _exigir_conta(conta_da_transacao(tx), pedido)
    tx.execute(
        text(
            "INSERT INTO core.kernel_pedido_destino (tenant_id, operacao_id, pedido_id, revisao) "
            "VALUES (:conta, :operacao, :pedido, :revisao) ON CONFLICT DO NOTHING"
        ),
        {
            "conta": pedido.tenant_id,
            "operacao": operacao,
            "pedido": pedido.id,
            "revisao": revisao,
        },
    )
    if revisao_do_envio(tx, operacao) != (pedido, revisao):
        raise ValueError("o envio já mostra o destino de outra revisão")


def revisao_do_envio(tx: Connection, operacao: UUID) -> tuple[PedidoRef, int] | None:
    """De que pedido e revisão é o endereço que este envio mostra."""
    conta = conta_da_transacao(tx)
    linha = tx.execute(
        text(
            "SELECT pedido_id, revisao FROM core.kernel_pedido_destino "
            "WHERE tenant_id = :conta AND operacao_id = :operacao"
        ),
        {"conta": conta, "operacao": operacao},
    ).one_or_none()
    if linha is None:
        return None
    return PedidoRef(tenant_id=conta, id=str(linha.pedido_id)), int(linha.revisao)


def ler_envios_do_destino(tx: Connection, pedido: PedidoRef, revisao: int) -> tuple[UUID, ...]:
    _exigir_conta(conta_da_transacao(tx), pedido)
    return tuple(
        tx.execute(
            text(
                "SELECT operacao_id FROM core.kernel_pedido_destino WHERE tenant_id = :conta "
                "AND pedido_id = :pedido AND revisao = :revisao"
            ),
            {"conta": pedido.tenant_id, "pedido": pedido.id, "revisao": revisao},
        ).scalars()
    )


def _exigir_conta(conta: str, pedido: PedidoRef) -> None:
    if conta != pedido.tenant_id:
        raise ValueError("pedido de outra conta")


def _associado(pedido: PedidoRef, revisao: int) -> bytes:
    return b"\x1f".join(
        (b"core.kernel_pedido_revisao", pedido.id.encode(), str(revisao).encode(), b"conteudo")
    )


def _do_pagador(pedido: PedidoRef) -> bytes:
    return b"\x1f".join((b"core.kernel_pedido_pagador", pedido.id.encode(), b"email_cifrado"))
