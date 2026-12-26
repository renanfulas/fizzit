"""Gera três prévias HTML locais do resumo de segunda-feira."""

import argparse
from pathlib import Path

from .cenario import AGORA, ESTORNOS, INICIO, LOJA, VENDAS
from .resumo import montar
from .visualizacao import renderizar


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--saida", type=Path, required=True, help="Pasta para gravar as prévias.")
    args = parser.parse_args()
    pasta: Path = args.saida
    pasta.mkdir(parents=True, exist_ok=True)
    parcial = LOJA.model_copy(update={"dias_conciliados": LOJA.dias_conciliados - {INICIO}})
    for perfil, loja, valores in (
        ("gerencia", LOJA, True),
        ("equipe", LOJA, False),
        ("parcial", parcial, True),
    ):
        resumo = montar(loja, VENDAS, ESTORNOS, inicio=INICIO, agora=AGORA, mostrar_valores=valores)
        arquivo = pasta / f"resumo-{perfil}.html"
        arquivo.write_text(renderizar(resumo), encoding="utf-8")
        print(arquivo.absolute())


if __name__ == "__main__":
    main()
