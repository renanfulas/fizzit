"""Comando `fizzit`. Os subcomandos de tenant (new, validate, eval, deploy, kill, report) chegam
nas tarefas da F0 e da F1; por enquanto o comando só se identifica."""

from __future__ import annotations

import argparse
import os
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

CONTA_DE_DEMONSTRACAO = "conta-000000000000dem03"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fizzit", description="Opera tenants do Fizzit.")
    parser.add_argument("--version", action="store_true", help="mostra a versão instalada")
    sub = parser.add_subparsers(dest="comando")
    demo = sub.add_parser("demo", help="gera uma conta de demonstração com dados fictícios")
    demo.add_argument(
        "--conta", default=CONTA_DE_DEMONSTRACAO, help="id da conta (padrão: a de demonstração)"
    )
    demo.add_argument("--semente", type=int, default=1, help="semente determinística")
    demo.add_argument("--contatos", type=int, default=5, help="quantidade de contatos")
    demo.add_argument("--url", default=os.environ.get("FIZZIT_DATABASE_URL"), help="URL do banco")
    demo.add_argument("--cofre", default=".fizzit-demo/cofre.json", help="cofre local da demo")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.version:
        try:
            print(version("fizzit"))
        except PackageNotFoundError:
            print("fizzit (não instalado)")
        return 0
    if args.comando == "demo":
        return _demo(args)
    parser.print_help()
    return 0


def _demo(args: argparse.Namespace) -> int:
    if not args.url:
        print("informe --url ou FIZZIT_DATABASE_URL (papel da aplicação)", file=sys.stderr)
        return 2
    from sqlalchemy.engine import make_url

    from bootstrap.demonstracao import CofreEmArquivo, gerar
    from core.base.api import criar_engine

    url = make_url(args.url).set(drivername="postgresql+psycopg")
    engine = criar_engine(url.render_as_string(hide_password=False))
    try:
        r = gerar(
            engine,
            args.conta,
            args.semente,
            CofreEmArquivo(Path(args.cofre)),
            contatos_quantidade=args.contatos,
        )
    finally:
        engine.dispose()
    if r.criada:
        print(
            f"conta {r.conta}: {r.empresas} empresas, {r.marcas} marcas, {r.lojas} lojas, "
            f"{r.locais_estoque} locais de estoque, {r.contatos} contatos"
        )
    else:
        print(f"conta {r.conta}: semente {r.semente} já gerada, nada mudou")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
