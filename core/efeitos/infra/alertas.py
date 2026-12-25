"""Alertas duráveis: gravados na transação da transição, entregues depois do commit (issue #63).

Três passos, como o despacho (ADR-89):

1. `registrar_alerta(tx, ...)` grava o alerta na transação de quem muda o estado. Se ela é
   desfeita, o alerta some junto; confirmada, o alerta sobrevive ao coletor fora do ar.
2. Depois do commit, `reservar_alertas(tx, ...)` numa transação curta marca até `limite` alertas
   ainda não entregues com uma reserva (`entrega_ate`) e os devolve; quem chama confirma.
   `entregar_alertas(alertas, coletor)` chama o coletor **sem transação nem conexão**; exceção
   dele abre o disjuntor: o alerta que falhou é adiado e os restantes voltam à fila sem contar
   tentativa. `confirmar_alertas(tx, entrega, ...)` noutra transação curta grava `entregue_em`
   dos entregues, adia os que falharam e devolve os não tentados.
3. Entrega pelo menos uma vez: quem cai entre a chamada e a confirmação deixa o alerta reservado
   até `entrega_ate`; vencida a reserva, ele é reentregue com o mesmo `id`, que é a chave de
   idempotência do coletor. Confirmar duas vezes não muda nada.

Recebe a transação da etapa e nunca confirma, desfaz nem abre outra (ADR-82); a conta sai da
transação. Nada aqui loga, e o alerta só leva códigos e ids opacos (ADR-85, ADR-97).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from core.base.api import conta_da_transacao, novo_id
from core.efeitos.dominio.modelos import (
    ACAO,
    CODIGO,
    MODULO,
    AlertaGravado,
    ClasseDoEfeito,
    EntregaDeAlertas,
    MotivoDoAlerta,
)

TABELA_ALERTA = "core.efeitos_alerta"
MODULO_DE_EFEITOS = "efeitos"
_MOTIVOS_DE_EFEITOS = frozenset(m.value for m in MotivoDoAlerta)
MAXIMO_DO_LOTE = 1000

_COLUNAS = (
    "id, tenant_id, modulo, motivo, referencia, acao, classe, tentativas_de_entrega, entregue_em"
)


def _utc(valor: object, nome: str) -> datetime:
    if not isinstance(valor, datetime) or valor.utcoffset() != timedelta(0):
        raise ValueError(f"{nome} precisa ser data em UTC")
    return valor


def _intervalo(valor: object, nome: str) -> timedelta:
    if not isinstance(valor, timedelta) or valor <= timedelta(0):
        raise ValueError(f"{nome} precisa ser intervalo positivo")
    return valor


def _modulo(valor: object) -> str:
    if type(valor) is not str or not MODULO.fullmatch(valor):
        raise ValueError("modulo fora do formato [a-z_]")
    return valor


def alerta_da_linha(linha: Any) -> AlertaGravado:
    return AlertaGravado(
        id=linha.id,
        conta=linha.tenant_id,
        modulo=linha.modulo,
        motivo=linha.motivo,
        referencia=linha.referencia,
        acao=linha.acao,
        classe=None if linha.classe is None else ClasseDoEfeito(linha.classe),
        tentativas_de_entrega=int(linha.tentativas_de_entrega),
        entregue=linha.entregue_em is not None,
    )


def registrar_alerta(
    tx: Connection,
    *,
    modulo: str,
    motivo: str,
    referencia: UUID | None = None,
    acao: str | None = None,
    classe: ClasseDoEfeito | None = None,
    agora: datetime | None = None,
    silencio: timedelta | None = None,
    enquanto_pendente: bool = False,
) -> UUID:
    """Grava o alerta na transação recebida e devolve o id dele.

    `motivo` é código de catálogo do módulo, nunca texto livre. No módulo `efeitos`, só os
    valores de `MotivoDoAlerta`: o despachante converte a linha de volta nesse catálogo.

    Alerta da conta inteira (sem `referencia`) não se repete enquanto o anterior com o mesmo
    módulo e motivo não for entregue: devolve o id do que já espera. Com `silencio` (e `agora`),
    também não se repete se um igual foi entregue há menos de `silencio`: devolve o id dele.

    Com `referencia` o padrão é gravar sempre. `enquanto_pendente=True` devolve o id do alerta de
    mesmo módulo, motivo e referência que ainda espera entrega, sem gravar outro; quem chama
    precisa serializar as gravações dessa referência (trava), porque não há índice único.
    """
    _modulo(modulo)
    if type(motivo) is not str or not CODIGO.fullmatch(motivo):
        raise ValueError("motivo fora do formato [a-z_]")
    if modulo == MODULO_DE_EFEITOS and motivo not in _MOTIVOS_DE_EFEITOS:
        raise ValueError("motivo fora do catalogo de efeitos")
    if referencia is not None and not isinstance(referencia, UUID):
        raise ValueError("referencia precisa ser id opaco (UUID)")
    if acao is not None and (type(acao) is not str or not ACAO.fullmatch(acao)):
        raise ValueError("acao fora do formato [a-z_]")
    if classe is not None and not isinstance(classe, ClasseDoEfeito):
        raise ValueError("classe desconhecida")
    if silencio is not None:
        silencio = _intervalo(silencio, "silencio")
        agora = _utc(agora, "agora")
    parametros = {
        "c": conta_da_transacao(tx),
        "id": novo_id(),
        "mod": modulo,
        "mot": motivo,
        "ref": referencia,
        "acao": acao,
        "classe": None if classe is None else classe.value,
    }
    inserir = (
        f"INSERT INTO {TABELA_ALERTA} (tenant_id, id, modulo, motivo, referencia, acao, classe) "
        "VALUES (:c, :id, :mod, :mot, :ref, :acao, :classe)"
    )
    if referencia is not None:
        if enquanto_pendente:
            pendente = tx.execute(
                text(
                    f"SELECT id FROM {TABELA_ALERTA} WHERE modulo = :mod AND motivo = :mot "
                    "AND referencia = :ref AND entregue_em IS NULL LIMIT 1"
                ),
                parametros,
            ).scalar_one_or_none()
            if pendente is not None:
                return UUID(str(pendente))
        tx.execute(text(inserir), parametros)
        return UUID(str(parametros["id"]))
    if silencio is not None and agora is not None:
        recente = tx.execute(
            text(
                f"SELECT id FROM {TABELA_ALERTA} WHERE modulo = :mod AND motivo = :mot "
                "AND referencia IS NULL AND entregue_em > :desde "
                "ORDER BY entregue_em DESC LIMIT 1"
            ),
            {**parametros, "desde": agora - silencio},
        ).scalar_one_or_none()
        if recente is not None:
            return UUID(str(recente))
    while True:
        # O que espera pode ser entregue entre o INSERT recusado e o SELECT: tenta de novo.
        gravado = tx.execute(
            text(
                f"{inserir} ON CONFLICT (tenant_id, modulo, motivo) "
                "WHERE referencia IS NULL AND entregue_em IS NULL DO NOTHING RETURNING id"
            ),
            parametros,
        ).scalar_one_or_none()
        if gravado is not None:
            return UUID(str(gravado))
        existente = tx.execute(
            text(
                f"SELECT id FROM {TABELA_ALERTA} WHERE modulo = :mod AND motivo = :mot "
                "AND referencia IS NULL AND entregue_em IS NULL"
            ),
            parametros,
        ).scalar_one_or_none()
        if existente is not None:
            return UUID(str(existente))


def reservar_alertas(
    tx: Connection,
    *,
    modulo: str,
    agora: datetime,
    reserva: timedelta,
    limite: int,
) -> list[AlertaGravado]:
    """Reserva até `limite` alertas não entregues do módulo, sem reserva vigente, por `reserva`.

    Linhas reservadas por outra transação aberta são puladas (`SKIP LOCKED`). Quem chama confirma
    a transação antes de chamar o coletor.
    """
    _modulo(modulo)
    agora = _utc(agora, "agora")
    reserva = _intervalo(reserva, "reserva")
    if type(limite) is not int or not 1 <= limite <= MAXIMO_DO_LOTE:
        raise ValueError("limite precisa ser inteiro entre 1 e 1000")
    linhas = tx.execute(
        text(
            "WITH livres AS ("
            f"  SELECT id FROM {TABELA_ALERTA} WHERE modulo = :mod AND entregue_em IS NULL "
            "   AND (entrega_ate IS NULL OR entrega_ate <= :agora) "
            "   ORDER BY id LIMIT :lim FOR UPDATE SKIP LOCKED"
            f") UPDATE {TABELA_ALERTA} a SET entrega_ate = :ate, "
            "tentativas_de_entrega = a.tentativas_de_entrega + 1 "
            f"FROM livres WHERE a.id = livres.id RETURNING {_qualificar('a')}"
        ),
        {"mod": modulo, "agora": agora, "ate": agora + reserva, "lim": limite},
    ).all()
    return sorted((alerta_da_linha(linha) for linha in linhas), key=lambda a: a.id)


def _qualificar(apelido: str) -> str:
    return ", ".join(f"{apelido}.{coluna.strip()}" for coluna in _COLUNAS.split(","))


def entregar_alertas[T](
    alertas: Iterable[T], coletor: Callable[[T], None], *, id_de: Callable[[T], UUID]
) -> EntregaDeAlertas:
    """Chama o coletor para cada alerta, **fora de transação**, com disjuntor.

    Na primeira exceção da rodada o disjuntor abre: o alerta que falhou é adiado e os restantes
    não são tentados (coletor fora do ar não é martelado uma vez por alerta); `confirmar_alertas`
    os devolve à fila sem contar tentativa. Só o tipo do erro importa e ele é descartado: a
    mensagem do coletor não vai a lugar nenhum.
    """
    entregues: list[UUID] = []
    falhos: list[UUID] = []
    nao_tentados: list[UUID] = []
    for alerta in alertas:
        ident = id_de(alerta)  # antes do coletor: alerta sem id durável não é entregue
        if falhos:
            nao_tentados.append(ident)
            continue
        try:
            coletor(alerta)
        except Exception:  # noqa: BLE001 - o coletor não decide nada; o alerta segue pendente
            falhos.append(ident)
        else:
            entregues.append(ident)
    return EntregaDeAlertas(
        entregues=tuple(entregues), falhos=tuple(falhos), nao_tentados=tuple(nao_tentados)
    )


def _ids(valores: object) -> list[str]:
    if not isinstance(valores, tuple) or not all(isinstance(v, UUID) for v in valores):
        raise ValueError("ids da entrega precisam ser tupla de UUID")
    return [str(v) for v in valores]


def confirmar_alertas(
    tx: Connection,
    entrega: EntregaDeAlertas,
    *,
    modulo: str,
    agora: datetime,
    espera: timedelta,
) -> None:
    """Grava a entrega (idempotente), adia por `espera` os que falharam e devolve à fila, sem
    contar tentativa, os que o disjuntor deixou de tentar. Só toca alertas do `modulo`."""
    if not isinstance(entrega, EntregaDeAlertas):
        raise TypeError("entrega precisa ser EntregaDeAlertas")
    _modulo(modulo)
    agora = _utc(agora, "agora")
    espera = _intervalo(espera, "espera")
    entregues = _ids(entrega.entregues)
    falhos = _ids(entrega.falhos)
    nao_tentados = _ids(entrega.nao_tentados)
    if entregues:
        tx.execute(
            text(
                f"UPDATE {TABELA_ALERTA} SET entregue_em = :agora, entrega_ate = NULL "
                "WHERE id = ANY(CAST(:ids AS uuid[])) AND modulo = :mod AND entregue_em IS NULL"
            ),
            {"agora": agora, "ids": entregues, "mod": modulo},
        )
    if falhos:
        tx.execute(
            text(
                f"UPDATE {TABELA_ALERTA} SET entrega_ate = :ate "
                "WHERE id = ANY(CAST(:ids AS uuid[])) AND modulo = :mod AND entregue_em IS NULL"
            ),
            {"ate": agora + espera, "ids": falhos, "mod": modulo},
        )
    if nao_tentados:
        tx.execute(
            text(
                f"UPDATE {TABELA_ALERTA} SET entrega_ate = NULL, "
                "tentativas_de_entrega = greatest(tentativas_de_entrega - 1, 0) "
                "WHERE id = ANY(CAST(:ids AS uuid[])) AND modulo = :mod AND entregue_em IS NULL"
            ),
            {"ids": nao_tentados, "mod": modulo},
        )


def listar_alertas_pendentes(tx: Connection, modulo: str | None = None) -> list[AlertaGravado]:
    """Alertas gravados e ainda não entregues da conta da transação, do mais antigo ao novo."""
    filtro = ""
    parametros: dict[str, Any] = {}
    if modulo is not None:
        filtro = " AND modulo = :mod"
        parametros["mod"] = _modulo(modulo)
    linhas = tx.execute(
        text(
            f"SELECT {_COLUNAS} FROM {TABELA_ALERTA} WHERE entregue_em IS NULL{filtro} ORDER BY id"
        ),
        parametros,
    ).all()
    return [alerta_da_linha(linha) for linha in linhas]
