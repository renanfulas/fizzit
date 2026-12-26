"""Os fatos do copiloto, gravados pela porta `RegistroDeFatos` (C1.9; ADR-76).

Só depois de a transação do core confirmar. Falha aqui nunca derruba o turno nem o envio: fato que
falta é "não medido". A sugestão exibida só é contada com a nota confirmada como privada, e o que
liga a nota ao turno vive em memória: processo reiniciado entre os dois não conta a exibição. Turno
e envio rodam em threads diferentes, e a exibição pode ser gravada antes do turno dela.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from bootstrap.atendimento import saida
from contracts.conta import TenantContext
from contracts.medicao import (
    ConversaAtribuida,
    FatoDeMedicao,
    RegistroDeFatos,
    SugestaoElegivel,
    SugestaoExibida,
)
from core.conversas import api as conversas

_NOTAS_LEMBRADAS = 1000


@dataclass(frozen=True)
class Momento:
    """Um turno em que caberia sugerir."""

    conta: str
    conversa: uuid.UUID
    turno: uuid.UUID
    observacao: conversas.ObservacaoDaConversa


class Medidor:
    def __init__(self, registro: RegistroDeFatos | None, relogio: Callable[[], datetime]) -> None:
        self._registro = registro
        self._relogio = relogio
        self._trava = threading.Lock()
        self._notas: dict[uuid.UUID, Momento] = {}

    def atribuida(
        self, conta: str, conversa: uuid.UUID, observacao: conversas.ObservacaoDaConversa
    ) -> None:
        """Logo depois da etapa que sorteou o grupo, nos dois: o que vier depois não tira a
        conversa da coorte."""
        self._registrar(
            conta,
            lambda: ConversaAtribuida(
                tenant_id=conta,
                origem=str(conversa),
                conversa=str(conversa),
                grupo=observacao.grupo,
                versoes=observacao.versoes,
                ocorrido_em=observacao.atribuida_em,
            ),
        )

    def turno(self, momento: Momento) -> None:
        observacao = momento.observacao
        self._registrar(
            momento.conta,
            lambda: SugestaoElegivel(
                tenant_id=momento.conta,
                origem=str(momento.turno),
                sugestao=str(momento.turno),
                conversa=str(momento.conversa),
                grupo=observacao.grupo,
                versoes=observacao.versoes,
                ocorrido_em=self._relogio(),
            ),
        )

    def nota_na_fila(self, operacao_id: uuid.UUID, momento: Momento) -> None:
        with self._trava:
            self._notas[operacao_id] = momento
            while len(self._notas) > _NOTAS_LEMBRADAS:  # nota que nunca saiu não se acumula
                self._notas.pop(next(iter(self._notas)))

    def nota_publicada(self, operacao_id: uuid.UUID) -> None:
        with self._trava:
            momento = self._notas.pop(operacao_id, None)
        if momento is None:
            return
        self._registrar(
            momento.conta,
            lambda: SugestaoExibida(
                tenant_id=momento.conta,
                origem=str(momento.turno),
                sugestao=str(momento.turno),
                conversa=str(momento.conversa),
                grupo=momento.observacao.grupo,
                versoes=momento.observacao.versoes,
                ocorrido_em=self._relogio(),
            ),
        )

    def _registrar(self, conta: str, montar: Callable[[], FatoDeMedicao]) -> None:
        if self._registro is None:
            return
        try:
            # O registro só usa a conta; os instantes já vão em UTC.
            self._registro.registrar(TenantContext(tenant_id=conta, fuso_horario="UTC"), montar())
        except Exception as erro:  # noqa: BLE001 - medir não pode calar nem repetir o turno
            saida.falha("medicao", conta, type(erro).__name__)
