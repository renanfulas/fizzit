"""Gera uma prévia HTML portátil da campanha fictícia."""

import argparse
from pathlib import Path

from .amostra_resultado import exemplo_resultado
from .cenario import exemplo
from .tela import pagina, pagina_resultado


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--saida", type=Path, required=True, help="Caminho do arquivo HTML.")
    parser.add_argument("--resultado", type=Path, help="Caminho da apuração de exemplo em HTML.")
    args = parser.parse_args()
    arquivo: Path = args.saida
    relatorio: Path | None = args.resultado
    if relatorio and relatorio.resolve() == arquivo.resolve():
        parser.error("Escolha caminhos diferentes para a prévia e o resultado.")
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    cenarios = exemplo()
    arquivo.write_text(pagina(*cenarios), encoding="utf-8")
    print(arquivo.absolute())
    if relatorio:
        relatorio.parent.mkdir(parents=True, exist_ok=True)
        relatorio.write_text(pagina_resultado(*exemplo_resultado(cenarios[0])), encoding="utf-8")
        print(relatorio.absolute())


if __name__ == "__main__":
    main()
