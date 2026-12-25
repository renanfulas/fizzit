"""`python -m bootstrap.atendimento preparar|servir|novo-id`. `preparar` e `servir` leem a
configuração do ambiente; `novo-id` mostra um id de conta novo para ela (ADR-105)."""

from __future__ import annotations

import argparse
import os

from bootstrap.atendimento import saida
from bootstrap.atendimento.configuracao import SegredoAusente
from bootstrap.atendimento.servir import preparar, servir
from controle.api import gerar_id_de_conta


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m bootstrap.atendimento")
    parser.add_argument("comando", choices=("preparar", "servir", "novo-id"))
    comando = parser.parse_args(argv).comando
    saida.instalar()
    if comando == "novo-id":
        saida.conta_nova(gerar_id_de_conta())
        return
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
