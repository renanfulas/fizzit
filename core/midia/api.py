"""Interface pública do módulo `midia`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

`transcrever` baixa os anexos de um turno e os transforma em fala do cliente, pelas portas de
`contracts.transcricao` que o `bootstrap/` injeta (C1.8, ADR-138). É chamada sem transação aberta
(ADR-89), não grava nada, não repete e nunca levanta: ou devolve todas as falas, ou o motivo de não
haver texto. Quem chama decide para onde o turno vai.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from pydantic import ValidationError

from contracts.canal import ConversaNoCanal
from contracts.privacidade import (
    MARCADOR_CARTAO,
    contem_cartao,
    parece_numero_de_cartao,
    redigir_cartoes,
)
from contracts.provedor_de_modelo import FalaDoCliente
from contracts.transcricao import (
    ArquivoDeAudio,
    BaixadorDeAudio,
    CodigoDaFalhaDeMidia,
    CodigoDaFalhaDeTranscricao,
    FalhaDeMidia,
    FalhaDeTranscricao,
    Transcritor,
)
from core.observabilidade.api import iniciar_span

MAXIMO_POR_TURNO: Final = 2 * 1_048_576
"""Teto da soma dos áudios de um turno, em bytes. São uns 15 minutos de voz do WhatsApp: acima
disso o cliente pagaria à loja mais transcrição do que um pedido pede, e o prazo não bastaria."""

_LETRA: Final = r"[^\W\d_ºª]"
SEPARADOR_DE_DITADO: Final = rf"(?:[\W_ºª]|(?<!{_LETRA})[eéxEÉX](?!{_LETRA}))"
"""O que não separa um ditado, para expressão regular: a pontuação e o espaço que o provedor
escolher, o ordinal (`º`, `ª`) e o "e", "é" ou "x" sozinhos ("1 e 1", "4 x 1"). Outra letra e
palavra separam. Vale igual de trás para a frente: `core/conversas` casa a ponta invertida."""
_NUMEROS_SEGUIDOS: Final = re.compile(rf"(?<!\d)\d+(?:{SEPARADOR_DE_DITADO}+\d+)+")
_COLADOS_NO_DITADO: Final = (0, 3, 4, 7, 8)
"""Algarismos que podem vir colados depois do cartão, no mesmo grupo: nada, CVV, validade ou os
dois."""


class MotivoSemTexto(StrEnum):
    NAO_E_AUDIO = "nao_e_audio"  # imagem, vídeo ou documento
    DOWNLOAD_FALHOU = "download_falhou"
    TRANSCRICAO_FALHOU = "transcricao_falhou"
    PRAZO_VENCIDO = "prazo_vencido"
    AUDIO_LONGO = "audio_longo"  # a soma passa de `MAXIMO_POR_TURNO`
    TEXTO_LONGO = "texto_longo"  # não cabe numa fala do modelo


_DO_PROVEDOR: Final = frozenset(
    {
        CodigoDaFalhaDeTranscricao.INDISPONIVEL,
        CodigoDaFalhaDeTranscricao.PRAZO_ESGOTADO,
        CodigoDaFalhaDeTranscricao.CREDENCIAL_RECUSADA,
    }
)


@dataclass(frozen=True, slots=True)
class SemTexto:
    """Por que não há texto. `codigo` é o da porta que falhou; nenhum campo tem conteúdo."""

    motivo: MotivoSemTexto
    codigo: CodigoDaFalhaDeMidia | CodigoDaFalhaDeTranscricao | None = None
    precisa_do_operador: bool = False

    @property
    def falha_do_provedor(self) -> bool:
        """O provedor de transcrição não respondeu ou não aceita a conta: conta no disjuntor. O
        prazo vencido também, porque a porta abandonada deixa uma thread presa."""
        if self.motivo is MotivoSemTexto.PRAZO_VENCIDO:
            return True
        # Pelo motivo primeiro: os códigos do download e da transcrição têm valores iguais.
        return self.motivo is MotivoSemTexto.TRANSCRICAO_FALHOU and self.codigo in _DO_PROVEDOR

    @property
    def provedor_respondeu(self) -> bool:
        """O provedor atendeu, mesmo sem dar texto: zera a contagem do disjuntor."""
        return self.motivo is MotivoSemTexto.TEXTO_LONGO or (
            self.motivo is MotivoSemTexto.TRANSCRICAO_FALHOU and self.codigo not in _DO_PROVEDOR
        )

    def __str__(self) -> str:
        return self.motivo.value if self.codigo is None else f"{self.motivo}:{self.codigo}"


def transcrever(
    baixador: BaixadorDeAudio,
    transcritor: Transcritor,
    conversa: ConversaNoCanal,
    midias: Sequence[str],
    *,
    prazo_em_segundos: float,
    relogio: Callable[[], float] = time.monotonic,
) -> tuple[FalaDoCliente, ...] | SemTexto:
    """Uma fala por anexo de `midias`, na ordem, já sem número de cartão e com `transcrita=True`.

    `prazo_em_segundos` cobre todos os anexos. Baixa todos antes de transcrever o primeiro: se um
    não é áudio, o turno vai a uma pessoa e nada é cobrado pelo provedor. Um só que falhe deixa o
    turno sem texto, porque sugerir sem dizer o que faltou enganaria o atendente.
    """
    with iniciar_span(
        "midia.transcricao",
        {
            "fizzit.modulo": "midia",
            "fizzit.etapa": "transcricao",
            "fizzit.tenant": conversa.canal.tenant_id,
        },
    ) as span:
        ate = relogio() + prazo_em_segundos
        saida = _ouvir(baixador, transcritor, conversa, midias, lambda: ate - relogio())
        span.definir_atributo("fizzit.resultado", _resultado(saida))
        return saida


def _ouvir(
    baixador: BaixadorDeAudio,
    transcritor: Transcritor,
    conversa: ConversaNoCanal,
    midias: Sequence[str],
    restante: Callable[[], float],
) -> tuple[FalaDoCliente, ...] | SemTexto:
    audios: list[ArquivoDeAudio] = []
    for midia in midias:
        audio = _baixar(baixador, conversa, midia, restante())
        if isinstance(audio, SemTexto):
            return audio
        audios.append(audio)
        if sum(len(baixado.conteudo) for baixado in audios) > MAXIMO_POR_TURNO:
            return SemTexto(MotivoSemTexto.AUDIO_LONGO)
    falas: list[FalaDoCliente] = []
    for audio in audios:
        fala = _transcrever(transcritor, audio, restante())
        if isinstance(fala, SemTexto):
            return fala
        falas.append(fala)
    return tuple(falas)


def _baixar(
    baixador: BaixadorDeAudio, conversa: ConversaNoCanal, midia: str, prazo: float
) -> ArquivoDeAudio | SemTexto:
    if prazo <= 0:
        return SemTexto(MotivoSemTexto.PRAZO_VENCIDO)
    try:
        audio = baixador.baixar(conversa, midia, prazo_em_segundos=prazo)
        if audio is None:
            return SemTexto(MotivoSemTexto.NAO_E_AUDIO)
        if not isinstance(audio, ArquivoDeAudio):
            raise TypeError
        return audio
    except FalhaDeMidia as erro:
        codigo = erro.codigo
    except Exception:  # noqa: BLE001 - a porta só pode levantar `FalhaDeMidia`
        codigo = CodigoDaFalhaDeMidia.INDISPONIVEL
    do_operador = codigo is CodigoDaFalhaDeMidia.RECUSADA
    return SemTexto(MotivoSemTexto.DOWNLOAD_FALHOU, codigo, do_operador)


def _transcrever(
    transcritor: Transcritor, audio: ArquivoDeAudio, prazo: float
) -> FalaDoCliente | SemTexto:
    if prazo <= 0:
        return SemTexto(MotivoSemTexto.PRAZO_VENCIDO)
    try:
        texto = transcritor.transcrever(audio, prazo_em_segundos=prazo).texto
        return FalaDoCliente(texto=_redigir_falado(texto), transcrita=True)
    except FalhaDeTranscricao as erro:
        codigo = erro.codigo
    except ValidationError:  # a transcrição pode ser maior que uma fala
        return SemTexto(MotivoSemTexto.TEXTO_LONGO)
    except Exception:  # noqa: BLE001 - a porta só pode levantar `FalhaDeTranscricao`
        codigo = CodigoDaFalhaDeTranscricao.INDISPONIVEL
    # Quem sabe o que só o operador resolve é o contrato.
    do_operador = FalhaDeTranscricao(codigo).precisa_do_operador
    return SemTexto(MotivoSemTexto.TRANSCRICAO_FALHOU, codigo, do_operador)


def termina_em_cartao(numero: str, antes: int) -> bool:
    """`numero` são grupos de um ditado em sequência, e `antes`, quantos algarismos há antes do
    último. Há cartão que começa no começo e termina dentro do último grupo: no fim dele, ou antes
    do CVV ou da validade colados. Só algarismos ASCII."""
    return any(
        len(numero) - colados > antes and parece_numero_de_cartao(numero[: len(numero) - colados])
        for colados in _COLADOS_NO_DITADO
    )


def _redigir_falado(texto: str) -> str:
    """Além da redação de texto digitado, acha o cartão ditado dígito a dígito (ADR-95): o provedor
    o escreve como "4, 1, 1, 1", que em texto digitado é deixado passar."""
    return _NUMEROS_SEGUIDOS.sub(lambda achado: _redigir_grupos(achado[0]), redigir_cartoes(texto))


def _redigir_grupos(trecho: str) -> str:
    """Troca cada sequência de grupos inteiros que forma um cartão. Sem recursão e com custo linear:
    o texto do provedor pode trazer milhares."""
    grupos = list(re.finditer(r"\d+", trecho))
    partes: list[str] = []
    copiado = posicao = 0
    while posicao < len(grupos):
        numero, ultimo = "", None
        for indice in range(posicao, len(grupos)):
            antes = len(numero)
            numero += grupos[indice][0]
            curto = 13 <= len(numero) <= 19
            if termina_em_cartao(numero, antes) or (curto and contem_cartao(numero)):
                ultimo = indice
            if len(numero) >= 19:
                break
        if ultimo is None:
            posicao += 1
            continue
        partes += (trecho[copiado : grupos[posicao].start()], MARCADOR_CARTAO)
        copiado = grupos[ultimo].end()
        posicao = ultimo + 1
    return "".join(partes) + trecho[copiado:]


def _resultado(saida: tuple[FalaDoCliente, ...] | SemTexto) -> str:
    if not isinstance(saida, SemTexto):
        return "ok"
    if saida.motivo is MotivoSemTexto.NAO_E_AUDIO:
        return "ignorado"
    esgotou = (
        saida.motivo is MotivoSemTexto.PRAZO_VENCIDO
        or saida.codigo is CodigoDaFalhaDeTranscricao.PRAZO_ESGOTADO
    )
    return "tempo_esgotado" if esgotou else "erro"


__all__ = [
    "MAXIMO_POR_TURNO",
    "SEPARADOR_DE_DITADO",
    "MotivoSemTexto",
    "SemTexto",
    "termina_em_cartao",
    "transcrever",
]
