"""Registro, leitura, uso e trava das operações de efeito (ADR-15, ADR-50, ADR-53, ADR-79).

Recebe a transação da etapa e nunca confirma, desfaz nem abre outra (ADR-82). A conta sai sempre
da transação (`conta_da_transacao`), nunca de parâmetro. A carga só entra cifrada com a chave da
conta, com tabela, linha e campo no dado associado. Nada aqui loga.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from core.base.api import (
    ChaveDaConta,
    cifrar,
    conta_da_transacao,
    decifrar,
    exigir_chave_da_transacao,
    novo_id,
)
from core.efeitos.dominio.modelos import (
    CODIGO,
    ClasseDoEfeito,
    ConflitoDeOrigem,
    EstadoDaOperacao,
    OperacaoRegistrada,
    PedidoDeOperacao,
    PedidoInvalido,
    Precondicao,
    RefAgregado,
    SituacaoDaOperacao,
    Uso,
    assinatura_das_precondicoes,
    id_externo_valido,
)
from core.efeitos.dominio.restauracao import MOTIVO_DA_RESTAURACAO, RestauracaoEmCurso
from core.observabilidade.api import contexto_atual, id_correlacao_atual, iniciar_span

TABELA = "core.efeitos_operacao"


def associado_da_carga(operacao_id: UUID) -> bytes:
    """Dado associado da carga: amarra o cifrado à tabela, à linha e ao campo."""
    return f"{TABELA}:{operacao_id}:carga".encode()


def chave_de_idempotencia(operacao_id: UUID) -> str:
    """Fixa para sempre e distinta entre operações: derivada do id UUIDv7 da operação."""
    return f"fz-{operacao_id.hex}"


def _trava_da_origem(tx: Connection, conta: str, origem: str) -> None:
    # Serializa registros da mesma origem na conta: o segundo espera o primeiro confirmar e então
    # enxerga a operação gravada (READ COMMITTED), sem violar a unicidade nem gastar sequência.
    tx.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"fizzit:efeitos:origem:{conta}:{origem}"},
    )


_COLUNAS = (
    "id, acao, classe, agregado_tipo, agregado_id, revisao, versao, precondicoes, "
    "versao_controle, destinatario, sequencia, chave_idempotencia, estado, id_externo, motivo, "
    "prazo_de_reconciliacao, status_de_entrega, codigo_da_falha, "
    # Alertas desta operação gravados e ainda não entregues (issue #63).
    "(SELECT count(*) FROM core.efeitos_alerta a WHERE a.modulo = 'efeitos' "
    "AND a.referencia = efeitos_operacao.id AND a.entregue_em IS NULL) AS alertas_pendentes"
)


def _precondicoes(valor: Any) -> MappingProxyType[str, Precondicao]:
    bruto = json.loads(valor) if isinstance(valor, str) else valor
    return MappingProxyType(dict(bruto))


def situacao_da_linha(linha: Any) -> SituacaoDaOperacao:
    return SituacaoDaOperacao(
        operacao_id=linha.id,
        acao=linha.acao,
        classe=ClasseDoEfeito(linha.classe),
        agregado=RefAgregado(tipo=linha.agregado_tipo, id=linha.agregado_id),
        revisao=int(linha.revisao),
        versao=int(linha.versao),
        precondicoes=_precondicoes(linha.precondicoes),
        versao_controle=None if linha.versao_controle is None else int(linha.versao_controle),
        destinatario=linha.destinatario,
        sequencia=None if linha.sequencia is None else int(linha.sequencia),
        chave_idempotencia=linha.chave_idempotencia,
        estado=EstadoDaOperacao(linha.estado),
        # Linha gravada antes da recusa do WAMID (issue #67) não o devolve na leitura.
        id_externo=id_externo_valido(linha.id_externo),
        motivo=linha.motivo,
        prazo_de_reconciliacao=linha.prazo_de_reconciliacao,
        alertas_pendentes=int(linha.alertas_pendentes),
        status_de_entrega=linha.status_de_entrega,
        codigo_da_falha=linha.codigo_da_falha,
    )


def _mesmo_pedido(
    tx: Connection, chave: ChaveDaConta, linha: Any, pedido: PedidoDeOperacao
) -> bool:
    if (
        linha.acao != pedido.acao
        or linha.classe != pedido.classe.value
        or linha.agregado_tipo != pedido.agregado.tipo
        or linha.agregado_id != pedido.agregado.id
        or int(linha.revisao) != pedido.revisao
        or int(linha.versao) != pedido.versao
        or linha.versao_controle != pedido.versao_controle
        or linha.destinatario != pedido.destinatario
    ):
        return False
    if assinatura_das_precondicoes(_precondicoes(linha.precondicoes)) != (
        assinatura_das_precondicoes(pedido.precondicoes)
    ):
        return False
    usos = tx.execute(
        text(
            "SELECT medida, quantidade FROM core.efeitos_uso WHERE operacao_id = :o "
            "ORDER BY posicao"
        ),
        {"o": linha.id},
    ).all()
    if tuple(Uso(medida=u.medida, quantidade=int(u.quantidade)) for u in usos) != pedido.uso:
        return False
    if linha.carga_cifrada is None:
        return True  # apagada pelo prazo (ADR-130): o resto confere, e o efeito não se repete
    gravada = decifrar(chave, bytes(linha.carga_cifrada), associado=associado_da_carga(linha.id))
    return gravada == pedido.carga


def registrar_operacao(
    tx: Connection, chave: ChaveDaConta, pedido: PedidoDeOperacao
) -> OperacaoRegistrada:
    """Grava a intenção, a chave, a sequência e o uso na transação de quem muda o estado."""
    conta = exigir_chave_da_transacao(tx, chave)
    if not isinstance(pedido, PedidoDeOperacao):
        raise PedidoInvalido("pedido precisa ser PedidoDeOperacao")
    with iniciar_span(
        "efeitos.registrar",
        {"fizzit.modulo": "efeitos", "fizzit.etapa": "outbox", "fizzit.tenant": conta},
    ):
        return _registrar(tx, chave, conta, pedido)


def _registrar(
    tx: Connection, chave: ChaveDaConta, conta: str, pedido: PedidoDeOperacao
) -> OperacaoRegistrada:
    # Revalida: um pedido montado por `object.__setattr__` não passa sem conferência.
    PedidoDeOperacao.__post_init__(pedido)
    _trava_da_origem(tx, conta, pedido.origem)
    existente = tx.execute(
        text(f"SELECT {_COLUNAS}, carga_cifrada FROM {TABELA} WHERE origem = :o"),
        {"o": pedido.origem},
    ).first()
    if existente is not None:
        if not _mesmo_pedido(tx, chave, existente, pedido):
            raise ConflitoDeOrigem("a origem ja registrou outro pedido")
        return OperacaoRegistrada(
            operacao_id=existente.id, nova=False, estado=EstadoDaOperacao(existente.estado)
        )

    operacao_id = novo_id()
    sequencia: int | None = None
    if pedido.destinatario is not None:
        # A linha do contador fica travada até o fim da transação: registros do mesmo destinatário
        # se enfileiram e o desfeito devolve o número (ADR-79).
        sequencia = int(
            tx.execute(
                text(
                    "INSERT INTO core.efeitos_sequencia (tenant_id, destinatario, ultima) "
                    "VALUES (:c, :d, 1) ON CONFLICT (tenant_id, destinatario) "
                    "DO UPDATE SET ultima = core.efeitos_sequencia.ultima + 1 RETURNING ultima"
                ),
                {"c": conta, "d": pedido.destinatario},
            ).scalar_one()
        )
    correlacao = id_correlacao_atual()
    tx.execute(
        text(
            f"INSERT INTO {TABELA} (tenant_id, id, origem, acao, classe, agregado_tipo, "
            "agregado_id, revisao, versao, precondicoes, versao_controle, destinatario, "
            "sequencia, chave_idempotencia, carga_cifrada, correlacao, traceparent, estado) VALUES "
            "(:c, :id, :origem, :acao, :classe, :atipo, :aid, :rev, :ver, "
            "CAST(:pre AS jsonb), :vc, :dest, :seq, :chave, :carga, :corr, :tp, 'pendente')"
        ),
        {
            "c": conta,
            "id": operacao_id,
            "origem": pedido.origem,
            "acao": pedido.acao,
            "classe": pedido.classe.value,
            "atipo": pedido.agregado.tipo,
            "aid": pedido.agregado.id,
            "rev": pedido.revisao,
            "ver": pedido.versao,
            "pre": json.dumps(dict(pedido.precondicoes), sort_keys=True),
            "vc": pedido.versao_controle,
            "dest": pedido.destinatario,
            "seq": sequencia,
            "chave": chave_de_idempotencia(operacao_id),
            "carga": cifrar(chave, pedido.carga, associado=associado_da_carga(operacao_id)),
            "corr": correlacao,
            "tp": contexto_atual(),
        },
    )
    for posicao, item in enumerate(pedido.uso):
        tx.execute(
            text(
                "INSERT INTO core.efeitos_uso (tenant_id, id, operacao_id, origem, posicao, "
                "medida, quantidade) VALUES (:c, :id, :o, :origem, :p, :m, :q)"
            ),
            {
                "c": conta,
                "id": novo_id(),
                "o": operacao_id,
                "origem": pedido.origem,
                "p": posicao,
                "m": item.medida,
                "q": item.quantidade,
            },
        )
    return OperacaoRegistrada(operacao_id=operacao_id, nova=True, estado=EstadoDaOperacao.PENDENTE)


def situacao(tx: Connection, operacao_id: UUID) -> SituacaoDaOperacao | None:
    if not isinstance(operacao_id, UUID):
        return None
    linha = tx.execute(
        text(f"SELECT {_COLUNAS} FROM {TABELA} WHERE id = :i"), {"i": operacao_id}
    ).first()
    return None if linha is None else situacao_da_linha(linha)


def agregados_em_aberto(
    tx: Connection,
    *,
    tipo: str,
    precondicao: str,
    agregado_id: UUID | None = None,
    limite: int = 1000,
) -> list[UUID]:
    """Agregados do `tipo` com operação ainda não terminada que registrou `precondicao` verdadeira,
    na conta da transação. Com `agregado_id`, só ele."""
    filtro = "" if agregado_id is None else "AND agregado_id = :a "
    linhas = tx.execute(
        text(
            f"SELECT DISTINCT agregado_id FROM {TABELA} WHERE agregado_tipo = :t "
            "AND estado IN ('pendente', 'em_voo', 'desconhecida') "
            f"AND precondicoes ->> CAST(:p AS text) = 'true' {filtro}LIMIT :l"
        ),
        {"t": tipo, "p": precondicao, "l": limite}
        | ({} if agregado_id is None else {"a": agregado_id}),
    ).all()
    return [linha.agregado_id for linha in linhas]


def listar_pendencias(tx: Connection) -> list[SituacaoDaOperacao]:
    """Operações com resultado desconhecido ou escaladas na conta da transação (ADR-68)."""
    linhas = tx.execute(
        text(
            f"SELECT {_COLUNAS} FROM {TABELA} "
            "WHERE estado IN ('desconhecida', 'escalada') ORDER BY id"
        )
    ).all()
    return [situacao_da_linha(linha) for linha in linhas]


def listar_falhas(tx: Connection) -> list[SituacaoDaOperacao]:
    """Operações que terminaram sem efeito (`falhou` e `bloqueada`) na conta da transação."""
    linhas = tx.execute(
        text(f"SELECT {_COLUNAS} FROM {TABELA} WHERE estado IN ('falhou', 'bloqueada') ORDER BY id")
    ).all()
    return [situacao_da_linha(linha) for linha in linhas]


def total_de_uso(tx: Connection, medida: str) -> int:
    if type(medida) is not str or not CODIGO.fullmatch(medida):
        raise ValueError("medida fora do formato [a-z_]")
    valor = tx.execute(
        text("SELECT coalesce(sum(quantidade), 0) FROM core.efeitos_uso WHERE medida = :m"),
        {"m": medida},
    ).scalar_one()
    return int(valor)


def travar_efeitos(tx: Connection, motivo: str) -> None:
    """Trava os envios da conta da transação; idempotente (mantém o primeiro motivo).

    O motivo `restauracao` é reservado: a trava dele nasce só em `iniciar_restauracao`, que também
    marca os itens da outbox, e sai só em `concluir_restauracao`. Com a restauração em curso levanta
    `RestauracaoEmCurso`: a conta tem uma trava só, e o motivo novo sumiria quando a restauração
    fosse concluída, soltando os efeitos com o problema aberto. Quem chama repete depois.
    """
    if type(motivo) is not str or not CODIGO.fullmatch(motivo):
        raise ValueError("motivo fora do formato [a-z_]")
    if motivo == MOTIVO_DA_RESTAURACAO:
        raise ValueError("motivo reservado à restauração: use iniciar_restauracao")
    # O `DO UPDATE` sem mudança devolve o motivo vigente e trava a linha até o fim da transação:
    # ler depois de um `DO NOTHING` deixaria a restauração apagar a trava entre as duas instruções.
    vigente = tx.execute(
        text(
            "INSERT INTO core.efeitos_trava (tenant_id, motivo) VALUES (:c, :m) "
            "ON CONFLICT (tenant_id) DO UPDATE SET motivo = efeitos_trava.motivo "
            "RETURNING motivo"
        ),
        {"c": conta_da_transacao(tx), "m": motivo},
    ).scalar_one()
    if vigente == MOTIVO_DA_RESTAURACAO:
        raise RestauracaoEmCurso("restauração em curso: trave de novo depois de concluí-la")


def liberar_efeitos(tx: Connection) -> None:
    """Solta a trava da conta, salvo a da restauração (`RestauracaoEmCurso`): ela só sai por
    `concluir_restauracao`, depois de reconciliar e de reaplicar o diário de exclusões.

    Um único `DELETE` condicional (nunca ler e depois apagar): em `READ COMMITTED`, uma restauração
    iniciada por outra conexão entre a leitura e a exclusão teria a trava apagada por quem só quis
    soltar uma trava comum.
    """
    solta = tx.execute(
        text("DELETE FROM core.efeitos_trava WHERE tenant_id = :c AND motivo <> :m RETURNING 1"),
        {"c": conta_da_transacao(tx), "m": MOTIVO_DA_RESTAURACAO},
    ).first()
    if solta is None:
        motivo = tx.execute(text("SELECT motivo FROM core.efeitos_trava")).scalar()
        if motivo == MOTIVO_DA_RESTAURACAO:
            raise RestauracaoEmCurso("a trava é de uma restauração: use concluir_restauracao")


def serializar_restauracao(tx: Connection) -> None:
    """Espera quem estiver iniciando ou concluindo a restauração da conta, ou devolvendo à fila uma
    operação escalada, até o fim da transação."""
    tx.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"fizzit:efeitos:restauracao:{conta_da_transacao(tx)}"},
    )


def efeitos_travados(tx: Connection) -> bool:
    return bool(tx.execute(text("SELECT EXISTS (SELECT 1 FROM core.efeitos_trava)")).scalar_one())


def marca_do_banco(tx: Connection) -> int:
    """A marca da conta no banco: 0 se nenhum envio foi admitido (#137, B2)."""
    return int(
        tx.execute(text("SELECT coalesce(max(marca), 0) FROM core.efeitos_marca")).scalar_one()
    )


def avancar_marca(tx: Connection) -> int:
    """Soma um à marca da conta e devolve a nova."""
    return int(
        tx.execute(
            text(
                "INSERT INTO core.efeitos_marca (tenant_id, marca) VALUES (:c, 1) "
                "ON CONFLICT (tenant_id) DO UPDATE SET marca = core.efeitos_marca.marca + 1 "
                "RETURNING marca"
            ),
            {"c": conta_da_transacao(tx)},
        ).scalar_one()
    )


def alinhar_marca(tx: Connection, marca: int) -> int:
    """Leva a marca da conta pelo menos até `marca` e devolve a que ficou. Só a liberação de uma
    restauração chama: é ela que declara o banco restaurado como o atual."""
    if type(marca) is not int or marca < 0:
        raise ValueError("marca precisa ser um inteiro a partir de 0")
    return int(
        tx.execute(
            text(
                "INSERT INTO core.efeitos_marca (tenant_id, marca) VALUES (:c, :m) "
                "ON CONFLICT (tenant_id) DO UPDATE "
                "SET marca = greatest(core.efeitos_marca.marca, excluded.marca) RETURNING marca"
            ),
            {"c": conta_da_transacao(tx), "m": marca},
        ).scalar_one()
    )


def precondicoes_da_linha(linha: Any) -> Mapping[str, Precondicao]:
    return _precondicoes(linha.precondicoes)
