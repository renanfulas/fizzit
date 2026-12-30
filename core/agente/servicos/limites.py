"""Disjuntor e prazo para o que o core não controla: provedor de modelo, tool e pack (ADR-06)."""

from __future__ import annotations

import contextvars
import queue
import threading
from collections.abc import Callable


class Disjuntor:
    """Abre depois de `falhas` seguidas. Passada a pausa, deixa uma chamada ensaiar a volta."""

    def __init__(self, falhas: int, pausa: float, relogio: Callable[[], float]) -> None:
        self._limite = falhas
        self._pausa = pausa
        self._relogio = relogio
        self._trava = threading.Lock()
        self._seguidas = 0
        self._fechado_ate = 0.0

    def permite(self) -> bool:
        with self._trava:
            if self._seguidas < self._limite:
                return True
            agora = self._relogio()
            if agora < self._fechado_ate:
                return False
            self._fechado_ate = agora + self._pausa  # os outros esperam o resultado deste ensaio
            return True

    def em_pausa(self) -> bool:
        """Está aberto e não é hora de ensaiar. Só consulta: não gasta o ensaio."""
        with self._trava:
            return self._seguidas >= self._limite and self._relogio() < self._fechado_ate

    def registrar(self, *, ok: bool) -> None:
        with self._trava:
            if ok:
                self._seguidas = 0
                return
            self._seguidas += 1
            if self._seguidas >= self._limite:
                self._fechado_ate = self._relogio() + self._pausa


def com_prazo[T](acao: Callable[[], T], segundos: float) -> T:
    """Roda `acao` numa thread e levanta `TimeoutError` se ela passar do prazo.

    A thread abandonada segue até a ação terminar: o disjuntor de quem chama limita quantas são.
    """
    saida: queue.Queue[tuple[T, None] | tuple[None, Exception]] = queue.Queue(1)
    contexto = contextvars.copy_context()  # o span de dentro continua filho do de fora

    def rodar() -> None:
        try:
            saida.put((contexto.run(acao), None))
        except Exception as erro:  # noqa: BLE001 - entregue a quem chamou
            saida.put((None, erro))

    threading.Thread(target=rodar, name="agente-com-prazo", daemon=True).start()
    try:
        valor, erro = saida.get(timeout=segundos)
    except queue.Empty:
        raise TimeoutError from None
    if erro is not None:
        raise erro
    return valor  # type: ignore[return-value]
