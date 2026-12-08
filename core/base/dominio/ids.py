"""Identificadores UUIDv7 (RFC 9562), ordenáveis pelo tempo de criação (ADR-18).

O Python 3.12 ainda não tem `uuid.uuid7`. Os 48 bits mais altos são o instante em milissegundos
UTC; os 12 bits seguintes (`rand_a`) funcionam como contador dentro do mesmo milissegundo, para
que ids do mesmo processo saiam em ordem crescente; os 62 bits finais são aleatórios.
"""

from __future__ import annotations

import os
import threading
import time
import uuid

_TRAVA = threading.Lock()
_ultimo_ms = -1
_contador = 0
_CONTADOR_MAX = 0xFFF


def novo_id() -> uuid.UUID:
    """Devolve um UUIDv7 novo, crescente dentro do processo."""
    global _ultimo_ms, _contador
    with _TRAVA:
        agora_ms = time.time_ns() // 1_000_000
        if agora_ms > _ultimo_ms:
            _ultimo_ms = agora_ms
            _contador = int.from_bytes(os.urandom(2)) & 0x7FF  # metade baixa: sobra espaço
        elif _contador < _CONTADOR_MAX:
            _contador += 1
        else:
            # Contador esgotado no mesmo milissegundo: avança o relógio lógico.
            _ultimo_ms += 1
            _contador = 0
        ms, contador = _ultimo_ms, _contador
    aleatorio = int.from_bytes(os.urandom(8)) & ((1 << 62) - 1)
    valor = (ms & ((1 << 48) - 1)) << 80
    valor |= 0x7 << 76  # versão 7
    valor |= contador << 64
    valor |= 0b10 << 62  # variante RFC 9562
    valor |= aleatorio
    return uuid.UUID(int=valor)
