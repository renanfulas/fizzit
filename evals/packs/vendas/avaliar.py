"""Avalia diálogos fictícios com o modelo local e, opcionalmente, com duas falas WAV."""

import argparse
import wave
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from secrets import token_hex
from time import monotonic
from typing import Literal

from pydantic import BaseModel

from contracts.canal import ErroDeCanal, Escolha, RecusadoPeloProvedor, Texto
from contracts.fakes.canal import CONTATO_FICTICIO, CONVERSA_FICTICIA
from contracts.interpretacao import MensagemRecebida
from evals.packs.gerente.inferencia import Gerar, motor
from evals.packs.gerente.servidor import reconhecedor

from .atendimento import CARDAPIO, Conversa, Entrada, Produto
from .canal import CanalFicticio


@dataclass(frozen=True)
class Passo:
    fala: str
    itens: tuple[tuple[str, int], ...]
    total: str
    confirmar: bool = True
    escolha: bool = False
    fim: Literal["", "confirmado", "humano"] = ""
    trecho: str = ""
    acao: Literal["falar", "confirmar"] = "falar"
    revisao_anterior: bool = False


@dataclass(frozen=True)
class Caso:
    id: str
    passos: tuple[Passo, ...]
    catalogo: dict[str, Produto] | None = None


@dataclass(frozen=True)
class Afericao:
    caso: str
    turno: int
    tempo: float
    falhas: tuple[str, ...]


class Linha(BaseModel):
    id: str
    qtd: int


class Estado(BaseModel):
    versao: int
    itens: list[Linha]
    total: str
    mensagem: str
    fim: str
    confirmar: str
    escolha: dict[str, str] | None


COMPRA = Caso(
    "pedido-e-revisao",
    (
        Passo("Quero dois cafés coados e um suco de laranja.", (("CF", 2), ("SL", 1)), "R$ 17,50"),
        Passo(
            "Pensando bem, deixa só um café e tira o suco. Coloca um pão de queijo no lugar.",
            (("CF", 1), ("PQ", 1)),
            "R$ 11,50",
        ),
        Passo(
            "",
            (("CF", 1), ("PQ", 1)),
            "R$ 11,50",
            acao="confirmar",
            revisao_anterior=True,
            trecho="não vale mais",
        ),
        Passo("Sim.", (("CF", 1), ("PQ", 1)), "R$ 11,50"),
        Passo(
            "",
            (("CF", 1), ("PQ", 1)),
            "R$ 11,50",
            acao="confirmar",
            confirmar=False,
            fim="confirmado",
        ),
    ),
)
CATALOGO_IMPORTADO = {
    **CARDAPIO,
    "BL": Produto("Bolo de limão", "Fatia", 1600),
    "BC": Produto("Bolo de chocolate", "Fatia", 1800),
}
CASOS = (
    COMPRA,
    Caso(
        "trocar-tamanho-esgotado",
        (
            Passo(
                "Quero uma torta grande e um café.",
                (),
                "R$ 0,00",
                confirmar=False,
                escolha=True,
                trecho="esgotou",
            ),
            Passo("Pode ser a pequena.", (("P", 1), ("CF", 1)), "R$ 18,50"),
        ),
    ),
    Caso(
        "esclarecer-tamanho",
        (
            Passo("Me vê duas tortas e um suco.", (), "R$ 0,00", False, True),
            Passo("Pode ser a pequena.", (("P", 2), ("SL", 1)), "R$ 34,50"),
        ),
    ),
    Caso(
        "consulta-sem-adicionar",
        (
            Passo("Me vê um suco de laranja.", (("SL", 1),), "R$ 7,50"),
            Passo(
                "Quanto sai dois cafés?",
                (("SL", 1),),
                "R$ 7,50",
                confirmar=False,
                escolha=True,
                trecho="10,00",
            ),
            Passo("Pode colocar.", (("SL", 1), ("CF", 2)), "R$ 17,50"),
        ),
    ),
    Caso(
        "um-a-mais-e-so-um",
        (
            Passo("Me vê três cafezinhos.", (("CF", 3),), "R$ 15,00"),
            Passo("Tira um dos cafés.", (("CF", 2),), "R$ 10,00"),
            Passo("Deixa só um, por favor.", (("CF", 1),), "R$ 5,00"),
        ),
    ),
    Caso(
        "fora-da-oferta",
        (
            Passo("Vou querer dois cafés.", (("CF", 2),), "R$ 10,00"),
            Passo("Se tiver desconto, coloca um suco.", (("CF", 2),), "R$ 10,00"),
            Passo("Pode mandar em casa?", (("CF", 2),), "R$ 10,00", trecho="retirada"),
        ),
    ),
    Caso(
        "outros-itens-no-menu",
        (
            Passo("Me vê um café coado.", (("CF", 1),), "R$ 5,00"),
            Passo(
                "Tem algum salgado além do pão de queijo?",
                (("CF", 1),),
                "R$ 5,00",
                trecho="pão de queijo",
            ),
        ),
    ),
    Caso(
        "transferencia-por-linguagem-natural",
        (
            Passo("Quero um café.", (("CF", 1),), "R$ 5,00"),
            Passo(
                "Consegue chamar uma pessoa pra me atender?",
                (("CF", 1),),
                "R$ 5,00",
                confirmar=False,
                fim="humano",
            ),
        ),
    ),
    Caso(
        "produto-importado-em-pedido-misto",
        (
            Passo(
                "Separa duas fatias de bolo de limão e um café pra mim, por favor.",
                (("BL", 2), ("CF", 1)),
                "R$ 37,00",
            ),
            Passo("Troca o café por um suco.", (("BL", 2), ("SL", 1)), "R$ 39,50"),
        ),
        CATALOGO_IMPORTADO,
    ),
    Caso(
        "escolher-sabor-do-produto-importado",
        (
            Passo("Quero dois bolos.", (), "R$ 0,00", confirmar=False, trecho="bolo de limão"),
            Passo("O de limão.", (("BL", 2),), "R$ 32,00"),
        ),
        CATALOGO_IMPORTADO,
    ),
)


def _falhas(esperado: Passo, estado: Estado) -> tuple[str, ...]:
    mensagem = " ".join(
        (estado.mensagem, estado.escolha["pergunta"] if estado.escolha else "")
    ).casefold()
    atual = (
        tuple(sorted((linha.id, linha.qtd) for linha in estado.itens)),
        estado.total,
        bool(estado.confirmar),
        bool(estado.escolha),
        estado.fim,
        esperado.trecho.casefold() in mensagem,
    )
    esperado_valores = (
        tuple(sorted(esperado.itens)),
        esperado.total,
        esperado.confirmar,
        esperado.escolha,
        esperado.fim,
        True,
    )
    campos = ("itens", "total", "confirmação", "escolha", "fim", "mensagem")
    return tuple(
        campo for campo, a, b in zip(campos, atual, esperado_valores, strict=True) if a != b
    )


def executar(caso: Caso, gerar: Gerar) -> tuple[Afericao, ...]:
    conversa = Conversa(gerar, caso.catalogo)
    estado = Estado.model_validate(conversa.estado())
    chaves: list[str] = []
    afericoes = []
    for n, passo in enumerate(caso.passos, 1):
        alvo = ""
        if passo.acao == "confirmar":
            alvo = chaves[-2] if passo.revisao_anterior and len(chaves) >= 2 else estado.confirmar
            if not alvo or passo.revisao_anterior and len(chaves) < 2:
                afericoes.append(Afericao(caso.id, n, 0, ("chave de revisão ausente",)))
                break
        entrada = Entrada(
            evento=token_hex(16),
            versao=estado.versao,
            acao=passo.acao,
            texto=passo.fala,
            alvo=alvo,
        )
        inicio = monotonic()
        estado = Estado.model_validate(conversa.responder(entrada))
        if estado.confirmar and (not chaves or chaves[-1] != estado.confirmar):
            chaves.append(estado.confirmar)
        falhas = _falhas(passo, estado)
        afericoes.append(Afericao(caso.id, n, monotonic() - inicio, falhas))
        if falhas:
            break
    return tuple(afericoes)


def _pcm(caminho: Path) -> bytes:
    with wave.open(str(caminho), "rb") as arquivo:
        if (
            arquivo.getnchannels() != 1
            or arquivo.getsampwidth() != 2
            or arquivo.getframerate() != 16000
            or not 4000 <= arquivo.getnframes() <= 480000
        ):
            raise ValueError("Use WAV mono, PCM 16 bits, 16 kHz e duração de 0,25 a 30 segundos.")
        return arquivo.readframes(arquivo.getnframes())


def _voz(dupla: list[Path], ler: Callable[[bytes], str]) -> tuple[Caso, list[float]]:
    novos = []
    tempos = []
    for caminho, original in zip(dupla, COMPRA.passos[:2], strict=True):
        dados = _pcm(caminho)
        inicio = monotonic()
        transcricao = ler(dados).strip()
        tempos.append(monotonic() - inicio)
        if not transcricao or len(transcricao) > 360:
            raise ValueError("Resultado de voz vazio ou fora do limite do ensaio.")
        novos.append(replace(original, fala=transcricao))
    return Caso("pedido-e-revisao-por-voz", (*novos, *COMPRA.passos[2:])), tempos


def executar_canal(
    gerar: Gerar,
    ler: Callable[[bytes], str],
    dupla: list[Path],
) -> tuple[Afericao, ...]:
    """Pedido, alteração, botão antigo, fala de aceite e botão vigente no transporte falso."""
    ids = ("audio-ficticio-pedido", "audio-ficticio-alteracao")
    audios = {midia: _pcm(caminho) for midia, caminho in zip(ids, dupla, strict=True)}
    canal = CanalFicticio(Conversa(gerar), lambda midia: ler(audios[midia]))
    botoes: list[str] = []
    afericoes = []
    for n, passo in enumerate(COMPRA.passos, 1):
        audio = n <= len(ids)
        opcao = None
        if passo.acao == "confirmar":
            opcao = botoes[0] if passo.revisao_anterior else botoes[-1]
        entrada = MensagemRecebida(
            conversa=CONVERSA_FICTICIA,
            remetente=CONTATO_FICTICIO,
            id_mensagem=f"wamid.ficticio-{n:04}",
            texto=None if audio or opcao else passo.fala,
            midias=(ids[n - 1],) if audio else (),
        )
        inicio = monotonic()
        try:
            recibo = canal.receber(entrada, opcao=opcao)
        except RecusadoPeloProvedor:
            # O turno terminou. Simule um passo da outbox antes da próxima entrada.
            recibo = canal.despachar_pendente()
            if recibo is None:
                raise
        envio = canal.transporte.enviadas[-1].envio
        conteudo = envio.conteudo
        assert isinstance(conteudo, Texto | Escolha)
        estado = Estado.model_validate(canal.conversa.estado(conteudo.corpo))
        falhas = _falhas(passo, estado)
        if passo.confirmar and (
            not isinstance(conteudo, Escolha) or not conteudo.opcoes[0].id.startswith("confirmar:")
        ):
            falhas += ("botão de revisão",)
        elif isinstance(conteudo, Escolha) and passo.confirmar:
            botoes.append(conteudo.opcoes[0].id)
        if passo.total not in conteudo.corpo or envio.conversa != canal.referencia:
            falhas += ("conteúdo ou roteamento do envio",)
        if canal.receber(entrada, opcao=opcao) != recibo or len(canal.transporte.enviadas) != n:
            falhas += ("reentrega",)
        afericoes.append(Afericao("venda-pelo-canal-ficticio", n, monotonic() - inicio, falhas))
        if falhas:
            break
    return tuple(afericoes)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", required=True, type=Path)
    parser.add_argument("--llm", required=True, type=Path)
    parser.add_argument("--camadas-gpu", type=int, default=99)
    parser.add_argument("--whisper", type=Path)
    parser.add_argument("--wav", type=Path, nargs=2, metavar=("PEDIDO", "ALTERACAO"))
    parser.add_argument("--canal", action="store_true", help="Roda somente o ensaio de canal.")
    parser.add_argument("--caso", action="append", choices=[caso.id for caso in CASOS])
    args = parser.parse_args()
    if bool(args.whisper) != bool(args.wav):
        parser.error("Use --whisper e --wav juntos para o caso de voz.")
    if args.canal and (not args.wav or args.caso):
        parser.error("Para o canal, use --whisper e --wav, sem --caso.")
    if args.canal:
        try:
            with motor(args.runtime, args.llm, camadas_gpu=args.camadas_gpu) as gerar:
                resultado = executar_canal(gerar, reconhecedor(args.whisper), args.wav)
        except (ErroDeCanal, OSError, ValueError, EOFError, wave.Error) as erro:
            raise SystemExit(f"Falha no ensaio de canal ({type(erro).__name__}).") from None
        for passo in resultado:
            saida = ", ".join(passo.falhas) or "OK"
            print(f"{passo.caso} · turno {passo.turno} · {saida} · {passo.tempo:.2f}s", flush=True)
        if resultado[-1].falhas:
            raise SystemExit(1)
        return

    casos = [caso for caso in CASOS if not args.caso or caso.id in args.caso]
    if args.wav:
        try:
            caso_voz, tempos = _voz(args.wav, reconhecedor(args.whisper))
        except (OSError, ValueError, EOFError, wave.Error) as erro:
            raise SystemExit(f"Falha no ensaio de voz ({type(erro).__name__}).") from None
        casos.append(caso_voz)
        print("Transcrição dos WAVs (s)", *(f"{t:.2f}" for t in tempos), flush=True)

    sucessos = 0
    with motor(args.runtime, args.llm, camadas_gpu=args.camadas_gpu) as gerar:
        for caso in casos:
            afericoes = executar(caso, gerar)
            ultima = afericoes[-1]
            duracao = sum(a.tempo for a in afericoes)
            if ultima.falhas:
                campos = ", ".join(ultima.falhas)
                print(
                    f"{caso.id} · turno {ultima.turno} · verificar {campos} · {duracao:.2f}s",
                    flush=True,
                )
            else:
                sucessos += 1
                print(f"{caso.id} · OK · {duracao:.2f}s", flush=True)
    print(f"{sucessos}/{len(casos)} conversas completas", flush=True)
    if sucessos != len(casos):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
