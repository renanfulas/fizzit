"""Ponto de entrada da restauração das contas depois de um restore do banco (C0.8, parcial;
ADR-53, ADR-60, ADR-75, ADR-82, ADR-89).

Só este módulo abre e confirma transação aqui; as funções de `core.efeitos.api` recebem a da
etapa. Ordem do runbook (`deploy/restauracao/README.md`), sempre **antes** de subir o ingress ou
qualquer worker de efeito da conta restaurada:

1. `iniciar(...)`: por conta, uma transação curta que trava os efeitos e põe todo item da outbox
   ainda não terminado em resultado desconhecido (nunca reenviado sozinho).
2. O worker do despachante sobe e só lê no provedor enquanto a conta está travada; `situacao(...)`
   mostra quanto falta (`a_reconciliar`) e quantos itens uma pessoa decide (`escaladas`).
3. `reaplicar_exclusoes(...)`: lê o diário externo (rede, **sem** transação) e reaplica cada
   exclusão numa transação curta da conta, pelo aplicador do tipo; tipo sem aplicador não é
   pulado, e a conta não é liberada.
4. `liberar(...)`: solta a trava se, e só se, não há mais nada a reconciliar e há o recibo do
   diário desta conta.

O que **não** está aqui, por depender da instância gerenciada da ADR-101 (ainda não provisionada)
e do worker do despachante (ainda não ligado): a medição de RPO e RTO, o ensaio de PITR e o
adaptador real do diário (objetos em outra conta). Nada aqui loga nem recebe credencial.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime

from sqlalchemy import Engine

from core.base.api import ChaveDaConta, transacao
from core.efeitos import api as efeitos
from core.efeitos.api import (
    AplicadorDeExclusoes,
    DiarioDeExclusoes,
    EntradaDeExclusao,
    ExclusoesReaplicadas,
    LimitesDoDespacho,
    RestauracaoConcluida,
    SituacaoDaRestauracao,
    TipoSemAplicador,
)


def iniciar(
    engine: Engine,
    contas: Sequence[str],
    *,
    relogio: Callable[[], datetime],
    limites: LimitesDoDespacho,
) -> dict[str, int]:
    """Suspende os efeitos de cada conta e devolve quantos itens ficaram desconhecidos por conta.

    Uma transação por conta. Se falhar no meio, as contas já iniciadas seguem suspensas e as
    outras não: repetir a chamada é seguro (conta já iniciada devolve 0) e **nenhum worker sobe
    até a chamada voltar sem erro para todas as contas**. Conta com trava de outro motivo (um
    incidente) levanta `TravaDeOutroMotivo`, com a conta e o motivo: uma pessoa solta a trava de
    forma explícita (`liberar_efeitos`) e repete a chamada.
    """
    iniciadas: dict[str, int] = {}
    for conta in dict.fromkeys(contas):
        with transacao(engine, conta) as tx:
            iniciadas[conta] = efeitos.iniciar_restauracao(tx, agora=relogio(), limites=limites)
    return iniciadas


def situacao(engine: Engine, conta: str) -> SituacaoDaRestauracao:
    """Onde a restauração da conta está (transação curta, só de leitura)."""
    with transacao(engine, conta, somente_leitura=True) as tx:
        return efeitos.situacao_da_restauracao(tx)


def reaplicar_exclusoes(
    engine: Engine,
    conta: str,
    *,
    chave: ChaveDaConta,
    diario: DiarioDeExclusoes,
    aplicadores: Mapping[str, AplicadorDeExclusoes],
) -> ExclusoesReaplicadas:
    """Reaplica o diário de exclusões da conta e devolve o recibo que `liberar` exige.

    `aplicadores` liga cada tipo de exclusão ao módulo dono do dado (inclusive `conta`, para a
    exclusão da conta inteira). A leitura do diário é rede e roda sem transação; cada entrada é
    aplicada numa transação curta própria, que o aplicador não confirma nem desfaz. Tipo sem
    aplicador levanta `TipoSemAplicador` e nada é liberado (ADR-52).
    """
    if chave.conta != conta:
        raise ValueError("a chave é de outra conta")

    def aplicar(entrada: EntradaDeExclusao) -> None:
        aplicador = aplicadores.get(entrada.tipo)
        if aplicador is None:
            raise TipoSemAplicador(f"nenhum aplicador para o tipo {entrada.tipo}")
        with transacao(engine, conta) as tx:
            aplicador.aplicar(tx, entrada)

    return efeitos.reaplicar_exclusoes(diario, chave, aplicar)


def liberar(engine: Engine, conta: str, *, recibo: ExclusoesReaplicadas) -> RestauracaoConcluida:
    """Solta a trava da conta, ou levanta sem mudar nada: `RestauracaoNaoIniciada`,
    `ExclusoesNaoReaplicadas` ou `ReconciliacaoPendente`."""
    with transacao(engine, conta) as tx:
        return efeitos.concluir_restauracao(tx, recibo)
