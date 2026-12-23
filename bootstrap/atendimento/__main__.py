"""`python -m bootstrap.atendimento preparar|servir`, com a configuração no ambiente."""

from __future__ import annotations

import argparse
import os

from bootstrap.atendimento import saida
from bootstrap.atendimento.configuracao import SegredoAusente
from bootstrap.atendimento.servir import preparar, servir


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m bootstrap.atendimento")
    parser.add_argument("comando", choices=("preparar", "servir"))
    comando = parser.parse_args(argv).comando
    saida.instalar()
    try:
        if comando == "preparar":
            preparar(os.environ)
        else:
            servir(os.environ)
    except SegredoAusente as ausente:
        # Só o nome da referência: o operador precisa saber o que falta.
        raise SystemExit(f"segredo ausente: {ausente.campo}") from None


if __name__ == "__main__":
    main()
