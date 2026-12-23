"""Destino dos alertas, fora do WhatsApp (ADR-84; critério 6).

Um `Coletor` recebe `AlertaExterno`: só conta, códigos e ids opacos. Levantar exceção deixa o
alerta pendente, para sair de novo; o `id` é a chave de idempotência de quem recebe.
"""

from __future__ import annotations

import json
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from bootstrap.atendimento import saida
from bootstrap.observabilidade import validar_endpoint

MODULO = "atendimento"
"""Módulo dos alertas da própria ligação em `core.efeitos_alerta`."""

VARIAVEL_DO_DESTINO = "FIZZIT_ALERTA_DESTINO"
_TEMPO_LIMITE = 5.0


class MotivoDoAtendimento(StrEnum):
    SEM_CONTATO = "sem_contato"  # a mensagem veio sem contato: não há a quem responder
    RESPOSTA_NAO_MONTADA = "resposta_nao_montada"
    ETAPAS_FALHANDO = "etapas_falhando"  # a vigia não completa: em geral, o banco caiu


@dataclass(frozen=True)
class AlertaExterno:
    id: uuid.UUID
    conta: str
    modulo: str
    motivo: str
    referencia: uuid.UUID | None


Coletor = Callable[[AlertaExterno], None]


def coletor_de_log(alerta: AlertaExterno) -> None:
    saida.alerta(alerta.modulo, alerta.motivo, alerta.conta, alerta.referencia, alerta.id)


FALHAS_ANTES_DO_ALERTA = 3


@dataclass
class VigiaDasFalhas:
    """Sem banco não há alerta durável. Depois de `FALHAS_ANTES_DO_ALERTA` vigias seguidas que não
    completam, o alerta vai direto ao coletor, e de novo a cada `repetir` enquanto durar."""

    coletor: Coletor
    relogio: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    repetir: timedelta = timedelta(hours=1)
    _seguidas: dict[str, int] = field(default_factory=dict)
    _avisado: dict[str, datetime] = field(default_factory=dict)

    def registrar(self, conta: str, completou: bool) -> None:
        if completou:
            self._seguidas.pop(conta, None)
            self._avisado.pop(conta, None)
            return
        self._seguidas[conta] = self._seguidas.get(conta, 0) + 1
        agora = self.relogio()
        anterior = self._avisado.get(conta)
        if self._seguidas[conta] < FALHAS_ANTES_DO_ALERTA:
            return
        if anterior is not None and agora - anterior < self.repetir:
            return
        motivo = MotivoDoAtendimento.ETAPAS_FALHANDO.value
        self.coletor(AlertaExterno(uuid.uuid4(), conta, MODULO, motivo, None))
        self._avisado[conta] = agora  # só depois de entregue: se o coletor levantar, tenta de novo


class _SemRedirecionamento(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # o redirecionamento viraria GET e o alerta se perderia com um 200


def coletor_por_http(url: str) -> Coletor:
    """Manda cada alerta por POST a um endereço do operador (`https`, ou `http` só local), além do
    log. Resposta fora de 2xx levanta, e o alerta segue pendente."""
    validar_endpoint(VARIAVEL_DO_DESTINO, url)
    abridor = urllib.request.build_opener(_SemRedirecionamento)

    def entregar(alerta: AlertaExterno) -> None:
        coletor_de_log(alerta)
        corpo = json.dumps(
            {
                "id": str(alerta.id),
                "conta": alerta.conta,
                "modulo": alerta.modulo,
                "motivo": alerta.motivo,
                "referencia": None if alerta.referencia is None else str(alerta.referencia),
            }
        ).encode()
        pedido = urllib.request.Request(
            url,
            data=corpo,
            method="POST",
            headers={"Content-Type": "application/json", "Idempotency-Key": str(alerta.id)},
        )
        with abridor.open(pedido, timeout=_TEMPO_LIMITE) as resposta:
            if not 200 <= resposta.status < 300:
                raise RuntimeError("o destino do alerta recusou")

    return entregar


def coletor_do_destino(destino: str) -> Coletor:
    """`log` ou um endereço. Sem destino escolhido não se sobe: alerta sem ninguém é silêncio."""
    if destino == "log":
        return coletor_de_log
    if not destino:
        raise ValueError(f"{VARIAVEL_DO_DESTINO} precisa ser 'log' ou um endereço https")
    return coletor_por_http(destino)
