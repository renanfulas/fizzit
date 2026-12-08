"""Comando `fizzit`. Os subcomandos de tenant (new, validate, eval, deploy, kill, report) chegam
nas tarefas da F0 e da F1; por enquanto o comando só se identifica."""

from __future__ import annotations

import argparse
import sys
from importlib.metadata import PackageNotFoundError, version


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fizzit", description="Opera tenants do Fizzit.")
    parser.add_argument("--version", action="store_true", help="mostra a versão instalada")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.version:
        try:
            print(version("fizzit"))
        except PackageNotFoundError:
            print("fizzit (não instalado)")
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
