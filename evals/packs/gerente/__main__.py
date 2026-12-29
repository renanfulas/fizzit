"""Executa o ensaio local em uma porta livre."""

import argparse
import contextlib
import webbrowser
from pathlib import Path

from .inferencia import motor
from .loja import Ensaio
from .pausa import APLICATIVOS, ler_aplicativos
from .servidor import criar_servidor, reconhecedor

CONTEXTO_LOTES = (
    "Recebimento de água com gás. Referência da entrega, caixas, lote, validade e custo."
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modelo", type=Path, help="Pasta local de um modelo faster-whisper")
    parser.add_argument("--exemplo", action="append", type=Path, default=[], help="Áudio fictício")
    tela = parser.add_mutually_exclusive_group()
    tela.add_argument("--conversa", action="store_true", help="Iniciar pelo ensaio de conversa")
    tela.add_argument("--lotes", action="store_true", help="Iniciar pela conferência por lote")
    parser.add_argument("--abrir", action="store_true")
    parser.add_argument("--porta", type=int, default=0)
    parser.add_argument("--consulta", action="store_true")
    parser.add_argument("--llm", type=Path, help="Pesos GGUF do Qwen3 Instruct 2507")
    parser.add_argument("--runtime", type=Path, help="Executável local do llama-server")
    parser.add_argument(
        "--camadas-gpu", type=int, default=99, help="Limite de camadas do modelo na GPU"
    )
    parser.add_argument("--apps", type=Path, help="JSON local com id, nome e link dos aplicativos")
    args = parser.parse_args()
    try:
        apps = ler_aplicativos(args.apps) if args.apps else APLICATIVOS
    except (OSError, ValueError):
        parser.error("Confira o arquivo de --apps: lista com id, nome e link https.")
    if bool(args.llm) != bool(args.runtime):
        parser.error("Informe --llm e --runtime juntos.")
    loja = Ensaio("equipe" if args.consulta else "gerente", apps)
    leitor = (
        reconhecedor(args.modelo, contexto=CONTEXTO_LOTES if args.lotes else None)
        if args.modelo and not args.consulta
        else None
    )
    if any(
        p.suffix.lower() not in (".wav", ".ogg", ".opus")
        or not p.is_file()
        or p.stat().st_size > 6000000
        for p in args.exemplo
    ):
        parser.error("Use apenas exemplos WAV ou OGG/Opus fictícios de até 6 MB.")
    with contextlib.ExitStack() as pilha:
        gerar = None
        if args.llm and not args.consulta:
            gerar = pilha.enter_context(motor(args.runtime, args.llm, camadas_gpu=args.camadas_gpu))
        servidor = pilha.enter_context(
            criar_servidor(
                loja,
                porta=args.porta,
                gerar=gerar,
                transcrever=leitor,
                exemplos=tuple(args.exemplo),
            )
        )
        url = f"http://127.0.0.1:{servidor.server_port}/"
        if args.conversa:
            url += "conversa"
        elif args.lotes:
            url += "lotes"
        print(url, flush=True)
        if args.abrir:
            webbrowser.open(url)
        with contextlib.suppress(KeyboardInterrupt):
            servidor.serve_forever()


if __name__ == "__main__":
    main()
