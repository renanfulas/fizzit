"""Abre cliente e gerente em portas locais distintas, com o mesmo catálogo fictício."""

import argparse
import contextlib
import webbrowser
from pathlib import Path
from threading import Event

from evals.packs.gerente.inferencia import motor
from evals.packs.gerente.pausa import APLICATIVOS, ler_aplicativos
from evals.packs.gerente.servidor import reconhecedor

from .ambiente import servir


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--abrir", action="store_true")
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--llm", type=Path)
    parser.add_argument("--camadas-gpu", type=int, default=99)
    parser.add_argument("--whisper", type=Path)
    parser.add_argument("--exemplo-gerente", type=Path, action="append", default=[])
    parser.add_argument("--exemplo-cliente", type=Path, action="append", default=[])
    parser.add_argument("--apps", type=Path, help="JSON local com id, nome e link dos aplicativos")
    args = parser.parse_args()
    try:
        apps = ler_aplicativos(args.apps) if args.apps else APLICATIVOS
    except (OSError, ValueError):
        parser.error("Confira o arquivo de --apps: lista com id, nome e link https.")
    if bool(args.runtime) != bool(args.llm):
        parser.error("Informe --runtime e --llm juntos.")
    gerente: tuple[Path, ...] = tuple(args.exemplo_gerente)
    cliente: tuple[Path, ...] = tuple(args.exemplo_cliente)
    if (
        len(cliente) > 2
        or len(gerente) > 2
        or any(not p.is_file() or p.stat().st_size > 6000000 for p in gerente + cliente)
        or any(p.suffix.lower() not in (".wav", ".opus", ".ogg") for p in gerente + cliente)
        or (gerente + cliente and not args.whisper)
    ):
        parser.error("Use até dois áudios fictícios de até 6 MB por tela e informe --whisper.")

    voz = reconhecedor(args.whisper) if args.whisper else None
    with contextlib.ExitStack() as pilha:
        gerar = None
        if args.runtime:
            gerar = pilha.enter_context(motor(args.runtime, args.llm, camadas_gpu=args.camadas_gpu))
        urls = pilha.enter_context(
            servir(
                gerar=gerar,
                transcrever=voz,
                exemplos_gerente=gerente,
                exemplos_cliente=cliente,
                apps=apps,
            )
        )
        print("Início do ensaio", urls.roteiro, flush=True)
        print("Gerente", urls.gerente, flush=True)
        print("Pedidos", urls.pedidos, flush=True)
        print("Cliente", urls.cliente, flush=True)
        if args.abrir:
            webbrowser.open(urls.roteiro)
        with contextlib.suppress(KeyboardInterrupt):
            Event().wait()


if __name__ == "__main__":
    main()
