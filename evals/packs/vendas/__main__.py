"""Inicia o ensaio local de vendas, sem acesso externo."""

import argparse
import contextlib
import webbrowser
from pathlib import Path

from evals.packs.gerente.inferencia import motor
from evals.packs.gerente.servidor import reconhecedor

from .servidor import criar_servidor


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--abrir", action="store_true")
    parser.add_argument("--modelo", type=Path)
    parser.add_argument("--exemplo", type=Path, action="append", default=[])
    parser.add_argument("--llm", type=Path)
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--camadas-gpu", type=int, default=99)
    args = parser.parse_args()
    if bool(args.llm) != bool(args.runtime):
        parser.error("Informe o servidor local e seus pesos juntos.")
    if len(args.exemplo) > 2 or any(
        p.suffix != ".opus" or not p.is_file() or p.stat().st_size > 6000000 for p in args.exemplo
    ):
        parser.error("Use até dois exemplos .opus de até 6 MB.")
    voz = reconhecedor(args.modelo) if args.modelo else None
    with contextlib.ExitStack() as pilha:
        gerar = None
        if args.llm:
            gerar = pilha.enter_context(motor(args.runtime, args.llm, camadas_gpu=args.camadas_gpu))
        servidor = pilha.enter_context(
            criar_servidor(transcrever=voz, gerar=gerar, exemplos=tuple(args.exemplo))
        )
        url = f"http://127.0.0.1:{servidor.server_port}/"
        print(url, flush=True)
        if args.abrir:
            webbrowser.open(url)
        with contextlib.suppress(KeyboardInterrupt):
            servidor.serve_forever()


if __name__ == "__main__":
    main()
