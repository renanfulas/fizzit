"""Cobrança que só o provedor conhece: um banco restaurado a perdeu, ou ela é uma segunda.

Uma pessoa resolve o que viu. A cobrança continua sendo lida, porque ainda pode receber ou ser
devolvida, e cada fato novo de dinheiro reabre o caso com alerta.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import Connection

from contracts.pagamento import (
    COBRANCA_CONTESTADA,
    Cobranca,
    CobrancaIlegivel,
)
from contracts.provedor import ConsultaIndisponivel
from core.base.api import conta_da_transacao, novo_id
from core.pagamentos.dominio.modelos import (
    Conexao,
    DestinoDaCobranca,
    MotivoDaExcecao,
    PoliticaDePagamento,
    ainda_vale,
    fato_da_cobranca,
)
from core.pagamentos.infra import repositorio as repo
from core.pagamentos.servicos.comum import (
    LerPolitica,
    abrir_excecao,
    atualizar_fato,
    destino_de,
    utc,
)

_SEM_LEITURA = "sem_leitura"
_SUMIU = "sumiu"


@dataclass(frozen=True, slots=True)
class LeituraDeEsquecida:
    """`externo`: o que ler. A leitura não tem efeito; `versao` diz se ela ficou velha."""

    id: UUID
    destino: DestinoDaCobranca
    externo: str
    versao: int


def guardar(
    tx: Connection,
    destino: DestinoDaCobranca,
    motivo: MotivoDaExcecao,
    item: Cobranca | CobrancaIlegivel,
    *,
    agora: datetime,
) -> None:
    """Só segue lendo. O caso abre, com `motivo`, quando uma leitura mostrar o que tratar."""
    if item.id_externo is None:
        return
    lida = item if isinstance(item, Cobranca) else None
    repo.guardar_esquecida(
        tx,
        {
            "tenant_id": conta_da_transacao(tx),
            "id": novo_id(),
            "provedor": destino.provedor,
            "recebedor": destino.recebedor,
            "empresa_id": UUID(destino.empresa.id),
            "id_externo": item.id_externo,
            "chave": item.chave,
            "motivo": motivo.value,
            "vale": lida is None or ainda_vale(lida),
            "vista_em": agora,
            "proxima_em": agora,
            "expira_em": None if lida is None else lida.expira_em,
        },
    )


def registrar(
    tx: Connection,
    destino: DestinoDaCobranca,
    motivo: MotivoDaExcecao,
    item: Cobranca | CobrancaIlegivel,
    *,
    politica: PoliticaDePagamento | None,
    agora: datetime,
    cobranca: UUID | None = None,
    restauracao: UUID | None = None,
) -> None:
    """Guarda a cobrança para seguir lendo e abre o caso, se o fato é novo."""
    fato = fato_da_cobranca(item)
    guardar(tx, destino, motivo, item, agora=agora)
    abrir_excecao(
        tx,
        destino,
        motivo,
        # Sem id nem chave, os itens iguais do mesmo código são um caso só.
        item.id_externo or item.chave or f"sem-id:{fato}",
        agora=agora,
        politica=politica,
        cobranca=cobranca,
        externo=item.id_externo,
        restauracao=restauracao,
        fato=fato,
    )


def preparar_leitura(
    tx: Connection, id_: UUID, *, ler_politica: LerPolitica, agora: datetime
) -> LeituraDeEsquecida | None:
    """`None`: ainda não é hora, ou a cobrança já voltou a ser de um pedido daqui."""
    conta, agora = conta_da_transacao(tx), utc(agora)
    linha = repo.ler_esquecida(tx, conta, id_)
    if linha is None or not linha.acompanhar or linha.proxima_em > agora:
        return None
    versao = linha.versao + 1
    nossa = repo.achar_no_provedor(
        tx, conta, (linha.provedor, linha.recebedor), externo=linha.id_externo, chave=None
    )
    if nossa is not None:
        repo.mudar_esquecida(tx, conta, id_, versao=versao, acompanhar=False, vale=False)
        return None
    destino = destino_de(conta, linha)
    politica = ler_politica(tx, destino.empresa)
    proxima = linha.proxima_em if politica is None else agora + politica.intervalo_de_releitura
    repo.mudar_esquecida(tx, conta, id_, versao=versao, proxima_em=proxima)
    return LeituraDeEsquecida(id_, destino, linha.id_externo, versao)


def ler(leitura: LeituraDeEsquecida, conexao: Conexao) -> Cobranca | str:
    """Fora de transação. Nunca levanta; o texto é o fato de quem não se conseguiu ler."""
    try:
        return conexao.consulta.consultar(leitura.externo) or _SUMIU
    except ConsultaIndisponivel as erro:
        if erro.codigo == COBRANCA_CONTESTADA:
            return COBRANCA_CONTESTADA
        return _SEM_LEITURA
    except Exception:  # noqa: BLE001 - o core não confia no conector; a mensagem é descartada
        return _SEM_LEITURA


def concluir_leitura(
    tx: Connection,
    leitura: LeituraDeEsquecida,
    lida: Cobranca | str,
    *,
    ler_politica: LerPolitica,
    agora: datetime,
) -> None:
    """Grava só se nada mudou desde `preparar_leitura`.

    Um aviso, a conferência ou outra leitura no meio podem saber de dinheiro que esta não viu. Quem
    mudou a linha já deixou a próxima leitura marcada.
    """
    conta, agora = conta_da_transacao(tx), utc(agora)
    linha = repo.ler_esquecida(tx, conta, leitura.id)
    if linha is None or linha.versao != leitura.versao:
        return
    politica = ler_politica(tx, leitura.destino.empresa)
    mudancas: dict[str, object] = {}
    if isinstance(lida, Cobranca):
        fato = fato_da_cobranca(lida)
        mudancas = {
            "vale": ainda_vale(lida),
            "sem_leitura_desde": None,
            "expira_em": lida.expira_em,
        }
        fim = max(linha.vista_em, lida.expira_em)
        if (
            politica is not None
            and not ainda_vale(lida)
            and agora >= fim + politica.janela_do_pagamento_tardio
        ):
            mudancas["acompanhar"] = False
    elif lida == _SEM_LEITURA:
        desde = linha.sem_leitura_desde or agora
        mudancas = {"sem_leitura_desde": desde}
        if politica is not None and agora < desde + politica.prazo_sem_solucao:
            repo.mudar_esquecida(tx, conta, linha.id, **mudancas)
            return
        fato = _SEM_LEITURA
    else:
        # Em disputa, ou o provedor deixou de mostrar: segue valendo até alguém provar que não.
        fato = lida
    if mudancas:
        repo.mudar_esquecida(tx, conta, linha.id, **mudancas)
    if isinstance(lida, Cobranca) and lida.valor_pago is None and not ainda_vale(lida):
        # Fechada sem receber: nada a tratar. Só atualiza o caso que já está aberto.
        atualizar_fato(tx, leitura.destino, MotivoDaExcecao(linha.motivo), linha.id_externo, fato)
        return
    abrir_excecao(
        tx,
        leitura.destino,
        MotivoDaExcecao(linha.motivo),
        linha.id_externo,
        agora=agora,
        politica=politica,
        externo=linha.id_externo,
        fato=fato,
    )
