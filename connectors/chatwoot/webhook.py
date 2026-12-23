"""Aviso do Chatwoot: autentica e diz qual conversa ler, mais nada (ADR-110).

O aviso só acorda a leitura; a mensagem que vale é a lida pela API. Por isso nada do corpo sai
daqui além do id da conversa. Assinatura do Chatwoot (igual na v4.17.1 e na v4.20.3):
``X-Chatwoot-Signature`` é ``sha256=`` mais o HMAC-SHA256 de ``<X-Chatwoot-Timestamp>.<corpo>``
com o segredo do webhook (https://github.com/chatwoot/chatwoot/blob/v4.20.3/lib/webhooks/trigger.rb).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any

from contracts.canal import CanalRef, ConversaNoCanal

from .client import id_legivel

CABECALHO_DA_ASSINATURA = "x-chatwoot-signature"
CABECALHO_DA_HORA = "x-chatwoot-timestamp"

MAX_AVISO_BYTES = 1_048_576
"""Maior corpo aceito. A rota corta a leitura do pedido neste valor."""

TOLERANCIA = timedelta(minutes=5)
"""Diferença aceita entre a hora assinada e o relógio daqui. Repetir um aviso só relê a conversa."""

MENSAGEM_CRIADA = "message_created"

_ASSINATURA = re.compile(r"sha256=([0-9a-f]{64})")
_HORA = re.compile(r"[0-9]{1,11}")
_MENOR_SEGREDO = 16


class AvisoRecusado(Exception):
    """O aviso não vale. ``codigo`` diz por quê, sem nada do cabeçalho nem do corpo."""

    def __init__(self, codigo: str) -> None:
        super().__init__(f"aviso recusado: {codigo}")
        self.codigo = codigo


class AvisosDoChatwoot:
    """Confere os avisos de uma caixa.

    ``segredos`` tem mais de um item só durante a troca do segredo no Chatwoot.
    """

    def __init__(
        self,
        canal: CanalRef,
        *,
        inbox_id: str,
        segredos: Sequence[str],
        relogio: Callable[[], datetime] = lambda: datetime.now(UTC),
        tolerancia: timedelta = TOLERANCIA,
    ) -> None:
        if isinstance(segredos, str) or not segredos:
            raise ValueError("o aviso do Chatwoot exige uma lista com ao menos um segredo")
        if any(len(segredo) < _MENOR_SEGREDO for segredo in segredos):
            raise ValueError(f"segredo do aviso com menos de {_MENOR_SEGREDO} caracteres")
        if tolerancia <= timedelta(0):
            raise ValueError("tolerância do aviso inválida")
        self._canal = canal
        self._inbox_id = inbox_id
        self._segredos = tuple(segredo.encode() for segredo in segredos)
        self._relogio = relogio
        self._tolerancia = tolerancia

    def conversa_a_ler(self, cabecalhos: Mapping[str, str], corpo: bytes) -> ConversaNoCanal | None:
        """A conversa que o aviso manda ler; ``None`` se ele é autêntico e não pede leitura.

        Levanta ``AvisoRecusado`` sem interpretar o corpo quando a assinatura falta, é antiga ou
        não confere. Autêntico e ilegível também é recusa: a varredura acha a conversa.
        """
        self._autenticar(cabecalhos, corpo)
        dados: Any = None
        # A exceção guarda o corpo: a recusa sai fora do ``suppress``, sem cadeia.
        with suppress(ValueError, RecursionError):
            dados = json.loads(corpo)
        if not isinstance(dados, dict):
            raise AvisoRecusado("corpo-ilegivel")
        if dados.get("event") != MENSAGEM_CRIADA:
            return None
        conversa = dados.get("conversation")
        campos = conversa if isinstance(conversa, dict) else {}
        caixa, ident = id_legivel(campos.get("inbox_id")), campos.get("id")
        if caixa is not None and caixa != self._inbox_id:
            return None  # o webhook do Chatwoot é da conta inteira, com todas as caixas
        achada: ConversaNoCanal | None = None
        if caixa is not None and type(ident) is int and 0 < ident < 2**63:
            with suppress(ValueError):  # o contrato recusa id com forma de telefone
                achada = ConversaNoCanal(canal=self._canal, id=str(ident))
        if achada is None:
            raise AvisoRecusado("corpo-ilegivel")
        return achada

    def _autenticar(self, cabecalhos: Mapping[str, str], corpo: bytes) -> None:
        recebidos = {nome.lower(): valor for nome, valor in cabecalhos.items()}
        assinatura = _ASSINATURA.fullmatch(recebidos.get(CABECALHO_DA_ASSINATURA, ""))
        hora = _HORA.fullmatch(recebidos.get(CABECALHO_DA_HORA, ""))
        if assinatura is None or hora is None:
            raise AvisoRecusado("sem-assinatura")
        if abs(self._relogio().timestamp() - int(hora[0])) > self._tolerancia.total_seconds():
            raise AvisoRecusado("fora-do-prazo")
        if len(corpo) > MAX_AVISO_BYTES:
            raise AvisoRecusado("acima-do-limite")
        assinado = hora[0].encode() + b"." + corpo
        confere = False
        for segredo in self._segredos:  # compara com todos: o tempo não diz qual segredo vale
            esperada = hmac.new(segredo, assinado, hashlib.sha256).hexdigest()
            confere |= hmac.compare_digest(esperada, assinatura[1])
        if not confere:
            raise AvisoRecusado("assinatura-invalida")
