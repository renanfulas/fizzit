"""O único arquivo do atendimento que escreve na saída do processo (ADR-112; C0.9).

Quem monta o processo cuida do que a trava de log não vê: o log das bibliotecas, os avisos do Python
e a exceção que ninguém captura. De tudo isso sai só de onde veio e o tipo do erro, nunca a
mensagem, que pode trazer o que o cliente escreveu, o corpo de um pedido ou um cabeçalho.

As linhas do próprio Fizzit são montadas aqui, com ids e vocabulário fechado.
"""

from __future__ import annotations

import logging
import sys
import threading
import uuid
from collections.abc import Mapping
from pathlib import Path
from types import TracebackType
from typing import TextIO

_RAIZ_PROPRIA = "fizzit."
_processo = logging.getLogger("fizzit.atendimento")
_alerta = logging.getLogger("fizzit.alerta")


def alerta(
    modulo: str, motivo: str, conta: str, referencia: uuid.UUID | None, id: uuid.UUID
) -> None:
    _alerta.error(
        "alerta modulo=%s motivo=%s conta=%s referencia=%s id=%s",
        modulo,
        motivo,
        conta,
        referencia,
        id,
    )


def falha(etapa: str, conta: str, tipo: str) -> None:
    _processo.error("%s da conta %s falhou: %s", etapa, conta, tipo)


def conta_nova(conta: str) -> None:
    """O id que o comando `novo-id` gerou, para quem opera copiar na configuração (ADR-105)."""
    _processo.info("id de conta novo: %s", conta)


def avisos(contagem: Mapping[str, int]) -> None:
    _processo.info("avisos desde a partida: %s", dict(contagem))


class _SemTextoDeFora(logging.Filter):
    """Registro que não é do Fizzit perde a mensagem, os argumentos e o traceback."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not record.name.startswith(_RAIZ_PROPRIA):
            tipo = record.exc_info[0] if record.exc_info else None
            record.msg = "a biblioteca registrou um evento (erro=%s)"
            record.args = ("nenhum" if tipo is None else tipo.__name__,)
            record.exc_info, record.exc_text, record.stack_info = None, None, None
        return True


def manipulador(fluxo: TextIO | None = None) -> logging.Handler:
    saida = logging.StreamHandler(fluxo)
    saida.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    saida.addFilter(_SemTextoDeFora())
    return saida


def _onde(rastro: TracebackType | None) -> str:
    """Arquivo e linha do ponto que levantou: é código, não dado."""
    while rastro is not None and rastro.tb_next is not None:
        rastro = rastro.tb_next
    if rastro is None:
        return "?"
    return f"{Path(rastro.tb_frame.f_code.co_filename).name}:{rastro.tb_lineno}"


def _solta(nome_do_tipo: str, rastro: TracebackType | None) -> None:
    _processo.error("exceção não tratada: %s em %s", nome_do_tipo, _onde(rastro))


def instalar(fluxo: TextIO | None = None) -> None:
    """Deixa este manipulador como único destino do log e cobre as exceções soltas."""
    raiz = logging.getLogger()
    raiz.handlers[:] = [manipulador(fluxo)]
    raiz.setLevel(logging.INFO)
    logging.captureWarnings(True)
    sys.excepthook = lambda tipo, valor, rastro: _solta(tipo.__name__, rastro)
    threading.excepthook = lambda dados: _solta(dados.exc_type.__name__, dados.exc_traceback)
    sys.unraisablehook = lambda dados: _solta(dados.exc_type.__name__, dados.exc_traceback)
