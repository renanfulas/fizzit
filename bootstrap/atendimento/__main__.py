"""Comandos do atendimento (bootstrap/README.md). `preparar`, `servir`, `publicar-copiloto` e os de
catálogo leem a configuração do ambiente; `novo-id` mostra um id de conta novo para ela
(ADR-105)."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from bootstrap.atendimento import saida
from bootstrap.atendimento.configuracao import SegredoAusente
from bootstrap.atendimento.publicacao import MENSAGENS, PublicacaoRecusada
from bootstrap.atendimento.servir import (
    cadastrar,
    listar_lojas,
    preparar,
    publicar_configuracao_do_copiloto,
    servir,
    sincronizar_agora,
)
from controle.api import gerar_id_de_conta


def _argumentos(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m bootstrap.atendimento")
    comandos = parser.add_subparsers(dest="comando", required=True)
    for nome in ("preparar", "servir", "novo-id"):
        comandos.add_parser(nome)
    loja = comandos.add_parser("cadastrar-loja", help="cria empresa, marca e loja da conta")
    loja.add_argument("--conta", required=True)
    loja.add_argument("--empresa", required=True)
    loja.add_argument("--marca", required=True)
    loja.add_argument("--loja", required=True)
    loja.add_argument("--fuso", default="America/Sao_Paulo")
    loja.add_argument("--mais-uma", action="store_true")
    comandos.add_parser("lojas", help="ids de marca e loja da conta").add_argument(
        "--conta", required=True
    )
    catalogo = comandos.add_parser("sincronizar-catalogo", help="lê as planilhas uma vez")
    for filtro in ("--conta", "--marca", "--loja"):
        catalogo.add_argument(filtro)
    catalogo.add_argument(
        "--forcar", action="store_true", help="publica sem mudança; exige --conta e --loja"
    )
    copiloto = comandos.add_parser(
        "publicar-copiloto", help="verifica e publica a configuração do copiloto de uma loja"
    )
    copiloto.add_argument("--conta", required=True)
    copiloto.add_argument("--canal", help="só se a conta tem copiloto em mais de um canal")
    copiloto.add_argument("--configuracao", required=True, type=Path, help="arquivo JSON")
    copiloto.add_argument("--roteiro", required=True, type=Path, help="uma fala por linha")
    copiloto.add_argument("--autor", required=True, help="id opaco de quem aprova")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    argumentos = _argumentos(argv)
    saida.instalar()
    if argumentos.comando == "novo-id":
        saida.conta_nova(gerar_id_de_conta())
        return
    try:
        if argumentos.comando == "preparar":
            preparar(os.environ)
        elif argumentos.comando == "cadastrar-loja":
            cadastrar(
                os.environ,
                argumentos.conta,
                empresa=argumentos.empresa,
                marca=argumentos.marca,
                loja=argumentos.loja,
                fuso=argumentos.fuso,
                mais_uma=argumentos.mais_uma,
            )
        elif argumentos.comando == "publicar-copiloto":
            publicar_configuracao_do_copiloto(
                os.environ,
                conta=argumentos.conta,
                canal=argumentos.canal,
                arquivo=argumentos.configuracao,
                roteiro=argumentos.roteiro,
                autor=argumentos.autor,
            )
        elif argumentos.comando == "lojas":
            listar_lojas(os.environ, argumentos.conta)
        elif argumentos.comando == "sincronizar-catalogo":
            entrou = sincronizar_agora(
                os.environ,
                forcar=argumentos.forcar,
                conta=argumentos.conta,
                marca=argumentos.marca,
                loja=argumentos.loja,
            )
            if not entrou:
                raise SystemExit(1)
        else:
            servir(os.environ)
    except SegredoAusente as ausente:
        # Só o nome da referência: o operador precisa saber o que falta.
        raise SystemExit(f"segredo ausente ou inválido: {ausente.campo}") from None
    except PublicacaoRecusada as recusa:
        raise SystemExit(MENSAGENS[recusa.codigo]) from None


if __name__ == "__main__":
    main()
