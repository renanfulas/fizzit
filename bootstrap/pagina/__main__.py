"""`python -m bootstrap.pagina preparar|servir` (bootstrap/README.md)."""

from __future__ import annotations

import argparse
import os

from bootstrap.atendimento import saida
from bootstrap.atendimento.configuracao import SegredoAusente
from bootstrap.pagina.servir import preparar, servir


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m bootstrap.pagina")
    parser.add_argument("comando", choices=("preparar", "servir"))
    comando = parser.parse_args(argv).comando
    saida.instalar()
    try:
        (preparar if comando == "preparar" else servir)(os.environ)
    except SegredoAusente as ausente:
        raise SystemExit(f"segredo ausente ou inválido: {ausente.campo}") from None


if __name__ == "__main__":
    main()
