"""Limpeza da entrada de uma conta (issue #230; ADR-39, ADR-49, ADR-129).

Cada item de `etapas` apaga um lote de uma tabela, na transação curta da conta, e diz se encheu o
lote: quem chama (o `bootstrap/`) repete até nenhuma encher. `atrasada` olha os próprios dados, não
a memória do processo: limpeza que não roda, ou que falha sempre, aparece mesmo depois de reiniciar.

Só dados da conta: a quarentena sem conta fica com `Entrada.descartar_vencidas`, que precisa da
chave da célula.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import Connection

from core.base.api import ChaveDaConta, conta_da_transacao, exigir_chave_da_transacao
from core.entrada.dominio.cotas import Alertas
from core.entrada.dominio.retencao import LimitesDaRetencao
from core.entrada.infra import retencao as repositorio
from core.entrada.servicos.quarentena_da_conta import descartar_vencidas

Etapa = Callable[[Connection], bool]


class RetencaoDaEntrada:
    """`chaves(conta)` devolve a chave da conta sem I/O. `limites(conta)`, os prazos dela: conta com
    prazo curto não muda o das outras (ADR-49)."""

    def __init__(
        self,
        *,
        chaves: Callable[[str], ChaveDaConta],
        relogio: Callable[[], datetime],
        limites: Callable[[str], LimitesDaRetencao],
    ) -> None:
        self._chaves = chaves
        self._relogio = relogio
        self._limites = limites

    def __repr__(self) -> str:
        return "RetencaoDaEntrada()"

    @property
    def etapas(self) -> tuple[Etapa, ...]:
        return (self._quarentena, self._envelopes, self._eventos, self._descartes)

    def _da_conta(self, tx: Connection) -> tuple[str, LimitesDaRetencao, datetime]:
        conta = conta_da_transacao(tx)
        return conta, self._limites(conta), self._relogio().astimezone(UTC)

    def _quarentena(self, tx: Connection) -> bool:
        conta, limites, agora = self._da_conta(tx)
        chave = self._chaves(conta)
        exigir_chave_da_transacao(tx, chave)
        # Os avisos em memória não têm quem os leia aqui: o descarte já grava o alerta durável.
        apagados = descartar_vencidas(
            tx, chave, agora=agora, lote=limites.lote, alertas=Alertas("retencao")
        )
        return len(apagados) >= limites.lote

    def _envelopes(self, tx: Connection) -> bool:
        conta, limites, agora = self._da_conta(tx)
        corte, prazo = agora - limites.envelope, limites.envelope
        return repositorio.apagar_envelopes(tx, conta, corte, prazo, limites.lote) >= limites.lote

    def _eventos(self, tx: Connection) -> bool:
        conta, limites, agora = self._da_conta(tx)
        corte = agora - limites.evento
        return repositorio.apagar_eventos(tx, conta, corte, limites.lote) >= limites.lote

    def _descartes(self, tx: Connection) -> bool:
        conta, limites, agora = self._da_conta(tx)
        corte = agora - limites.descarte
        return repositorio.apagar_descartes(tx, conta, corte, limites.lote) >= limites.lote

    def atrasada(self, tx: Connection) -> bool:
        """`True` se algo da conta passou do prazo há mais que `tolerancia` e ainda está lá."""
        conta, limites, agora = self._da_conta(tx)
        limite = agora - limites.tolerancia
        return repositorio.ha_vencido(
            tx,
            conta,
            quarentena=limite,
            envelope=limite - limites.envelope,
            evento=limite - limites.evento,
            descarte=limite - limites.descarte,
        )
