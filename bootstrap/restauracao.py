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
   diário desta conta, desta restauração. Repetir `iniciar` invalida o recibo: reaplique de novo.

O que **não** está aqui, por depender da instância gerenciada da ADR-101 (ainda não
provisionada): a medição de RPO e RTO, o ensaio de PITR e o
adaptador real do diário (objetos em outra conta). Nada aqui loga nem recebe credencial.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Protocol
from uuid import UUID

from sqlalchemy import Engine

from bootstrap.atendimento.marcas import RegistroDaMarca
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


class ContasDaCelula(Protocol):
    """Quem sabe todas as contas da célula: o `Diretorio` do plano de controle restaurado."""

    def contas(self) -> list[str]: ...


def iniciar(
    engine: Engine,
    diretorio: ContasDaCelula,
    *,
    relogio: Callable[[], datetime],
    limites: LimitesDoDespacho,
) -> dict[str, int]:
    """Suspende os efeitos de **todas** as contas da célula e devolve quantos itens ficaram
    desconhecidos por conta.

    As contas vêm do diretório, não de quem chama: conta esquecida enviaria da outbox restaurada
    (#137, B1). Diretório sem conta nenhuma levanta `ValueError`.

    Uma transação por conta. A falha de uma conta não interrompe as outras: todas são tentadas, e
    todas as que falharam são tentadas de novo; se sobrar alguma, o erro da primeira sobe como veio.
    Repetir a chamada é seguro, e obrigatório depois de cada restore: marca de novo o que está em
    aberto e invalida o recibo anterior. **Nenhum worker sobe até ela voltar sem erro.** Conta com
    trava de outro motivo (um incidente) levanta `TravaDeOutroMotivo`, com a conta e o motivo: uma
    pessoa solta a trava de forma explícita (`liberar_efeitos`) e repete.
    """
    contas = diretorio.contas()
    if not contas:
        raise ValueError("o diretório não tem conta nesta célula: confira o banco e a célula")

    def suspender(conta: str) -> int:
        with transacao(engine, conta) as tx:
            return efeitos.iniciar_restauracao(tx, agora=relogio(), limites=limites)

    iniciadas: dict[str, int] = {}
    restantes = contas
    for _ in range(2):  # a passada e a repetição: todas as que sobraram são tentadas nas duas
        tentar, restantes = restantes, []
        for conta in tentar:
            try:
                iniciadas[conta] = suspender(conta)
            except Exception:  # noqa: BLE001 - as outras contas precisam ser suspensas
                restantes.append(conta)
    for conta in restantes:
        iniciadas[conta] = suspender(conta)  # sem captura: aqui o erro sobe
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

    `aplicadores` liga cada tipo de exclusão ao módulo dono do dado (a exclusão da conta inteira
    ainda não passa pelo diário, #134). A leitura do diário é rede e roda sem transação; cada
    entrada é aplicada numa transação curta própria, que o aplicador não confirma nem desfaz. Tipo
    sem aplicador levanta `TipoSemAplicador` e nada é liberado (ADR-52). O recibo vale para a
    restauração em curso; sem nenhuma, levanta `RestauracaoNaoIniciada` sem aplicar nada. Se outra
    pessoa repetiu o início e já fechou o diário, levanta `GeracaoEncerrada`: chame de novo.
    """
    if chave.conta != conta:
        raise ValueError("a chave é de outra conta")

    def em_curso() -> UUID:
        with transacao(engine, conta, somente_leitura=True) as tx:
            return efeitos.restauracao_em_curso(tx)

    def aplicar(entrada: EntradaDeExclusao) -> None:
        aplicador = aplicadores.get(entrada.tipo)
        if aplicador is None:
            raise TipoSemAplicador(f"nenhum aplicador para o tipo {entrada.tipo}")
        with transacao(engine, conta) as tx:
            aplicador.aplicar(tx, entrada)

    return efeitos.reaplicar_exclusoes(diario, chave, aplicar, restauracao=em_curso)


def liberar(
    engine: Engine, conta: str, *, recibo: ExclusoesReaplicadas, marcas: RegistroDaMarca
) -> RestauracaoConcluida:
    """Solta a trava da conta, ou levanta sem mudar nada: `RestauracaoNaoIniciada`,
    `ExclusoesNaoReaplicadas` ou `ReconciliacaoPendente`.

    Na mesma transação, a marca do banco alcança a guardada fora (#137, B2): é a liberação que
    declara o banco restaurado como o atual.
    """
    externa = marcas.ler(conta)
    with transacao(engine, conta) as tx:
        feita = efeitos.concluir_restauracao(tx, recibo)
        marca = efeitos.alinhar_marca(tx, externa or 0)
    marcas.avancar(conta, marca)
    return feita
