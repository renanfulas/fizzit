"""Ensaia uma linha do tempo em JSON sem emitir mensagens."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from .agenda import Lembrete, Loja, calcular_agenda


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arquivo", type=Path, help="lista de históricos fictícios em JSON")
    parser.add_argument("--em", required=True, help="instante ISO 8601 com fuso")
    parser.add_argument("--vencidos", action="store_true", help="só avisos já devidos")
    args = parser.parse_args()
    try:
        corte = datetime.fromisoformat(args.em)
        lojas = TypeAdapter(list[Loja]).validate_json(args.arquivo.read_bytes())
        avisos = calcular_agenda(lojas, ate=corte)
    except (OSError, ValidationError, ValueError, OverflowError):
        parser.error("Confira o arquivo, os eventos e o instante com fuso.")
    if args.vencidos:
        avisos = [a for a in avisos if a.previsto_em <= corte.astimezone(UTC)]
    print(TypeAdapter(list[Lembrete]).dump_json(avisos, indent=2).decode())


if __name__ == "__main__":
    main()
