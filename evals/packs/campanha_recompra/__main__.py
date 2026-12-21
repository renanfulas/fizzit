"""Gera uma prévia HTML portátil da campanha fictícia."""

import argparse
from pathlib import Path

from .cenario import exemplo
from .tela import pagina


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--saida", type=Path, required=True, help="Caminho do arquivo HTML.")
    args = parser.parse_args()
    arquivo: Path = args.saida
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(pagina(*exemplo()), encoding="utf-8")
    print(arquivo.absolute())


if __name__ == "__main__":
    main()
