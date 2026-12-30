"""Fakes do áudio do cliente e casos de contrato. Contrato: transcrição v1.

``casos_do_baixador`` e ``casos_do_transcritor`` são as verificações para o conector real, com
respostas sintéticas do provedor (ADR-112): ele monta o cenário e roda a lista inteira.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from contracts.canal import CanalRef, ConversaNoCanal
from contracts.examples import transcricao as exemplos
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.conta import outra_conta_ficticia
from contracts.fakes.provedor_de_modelo import RoteiroEsgotado
from contracts.interpretacao import IdDaMidia
from contracts.transcricao import (
    ArquivoDeAudio,
    BaixadorDeAudio,
    CodigoDaFalhaDeMidia,
    CodigoDaFalhaDeTranscricao,
    FalhaDeMidia,
    FalhaDeTranscricao,
    Transcricao,
    Transcritor,
)

CONVERSA_FICTICIA = ConversaNoCanal.model_validate(exemplos.CONVERSA)
AUDIO_FICTICIO = ArquivoDeAudio.model_validate(exemplos.AUDIO)
TRANSCRICAO_FICTICIA = Transcricao.model_validate(exemplos.TRANSCRICAO)
PRAZO_DO_CASO = 5.0

_ALERTAM_O_OPERADOR = frozenset(
    {CodigoDaFalhaDeTranscricao.CREDENCIAL_RECUSADA, CodigoDaFalhaDeTranscricao.PEDIDO_RECUSADO}
)


class BaixadorFalso:
    """``BaixadorDeAudio`` de um canal, em memória. Contrato: transcrição v1.

    ``anexos`` diz o que cada anexo da ``conversa`` devolve: o áudio, ``None`` (não é áudio) ou o
    código da falha. Anexo ou conversa fora dali é ``inexistente``. ``pedidos`` guarda conversa,
    mídia e prazo de cada chamada.
    """

    def __init__(
        self,
        anexos: Mapping[str, ArquivoDeAudio | CodigoDaFalhaDeMidia | None],
        *,
        conversa: ConversaNoCanal = CONVERSA_FICTICIA,
    ) -> None:
        self._anexos = dict(anexos)
        self._conversa = conversa
        self.pedidos: list[tuple[ConversaNoCanal, str, float]] = []

    def baixar(
        self, conversa: ConversaNoCanal, midia: IdDaMidia, *, prazo_em_segundos: float
    ) -> ArquivoDeAudio | None:
        self.pedidos.append((conversa, midia, prazo_em_segundos))
        achado: ArquivoDeAudio | CodigoDaFalhaDeMidia | None
        if conversa.canal != self._conversa.canal:
            achado = CodigoDaFalhaDeMidia.RECUSADA
        elif conversa != self._conversa:
            achado = CodigoDaFalhaDeMidia.INEXISTENTE
        else:
            achado = self._anexos.get(midia, CodigoDaFalhaDeMidia.INEXISTENTE)
        if isinstance(achado, CodigoDaFalhaDeMidia):
            raise FalhaDeMidia(achado, definitiva=achado is not CodigoDaFalhaDeMidia.INDISPONIVEL)
        return achado


class TranscritorFalso:
    """``Transcritor`` com roteiro, na ordem. Contrato: transcrição v1.

    Cada passo é o texto que o provedor devolve ou o código da falha; texto em branco é
    ``sem_fala`` e texto acima do teto, ``resposta_ilegivel``. ``pedidos`` guarda áudio e prazo.
    """

    def __init__(self, *roteiro: str | CodigoDaFalhaDeTranscricao) -> None:
        self._roteiro = list(roteiro)
        self.pedidos: list[tuple[ArquivoDeAudio, float]] = []

    def transcrever(self, audio: ArquivoDeAudio, *, prazo_em_segundos: float) -> Transcricao:
        self.pedidos.append((audio, prazo_em_segundos))
        if not self._roteiro:
            raise RoteiroEsgotado("transcrição além do roteiro")
        passo = self._roteiro.pop(0)
        if isinstance(passo, CodigoDaFalhaDeTranscricao):
            raise FalhaDeTranscricao(passo)
        if not passo.strip():
            raise FalhaDeTranscricao(CodigoDaFalhaDeTranscricao.SEM_FALA)
        try:
            return Transcricao(texto=passo)
        except ValueError:
            pass
        raise FalhaDeTranscricao(CodigoDaFalhaDeTranscricao.RESPOSTA_ILEGIVEL)


@dataclass(frozen=True, slots=True)
class CenarioDoBaixador:
    """Conectores preparados com resposta sintética do canal, um por situação.

    - Em ``com_audio``, o anexo ``midia`` de ``conversa`` é ``audio``; em ``sem_audio``, é uma
      imagem ou um documento.
    - ``falhas`` tem um conector para cada ``CodigoDaFalhaDeMidia``.
    - ``outra_conversa`` é do mesmo canal, existe no provedor de teste e não tem o anexo.
    """

    com_audio: BaixadorDeAudio
    sem_audio: BaixadorDeAudio
    falhas: Mapping[CodigoDaFalhaDeMidia, BaixadorDeAudio]
    outra_conversa: ConversaNoCanal
    conversa: ConversaNoCanal = CONVERSA_FICTICIA
    midia: str = exemplos.MIDIA
    audio: ArquivoDeAudio = AUDIO_FICTICIO


@dataclass(frozen=True, slots=True)
class CenarioDoTranscritor:
    """Conectores preparados com resposta sintética do provedor, um por situação.

    - ``com_fala`` responde o texto de ``TRANSCRICAO_FICTICIA``.
    - ``falhas`` tem um conector para cada ``CodigoDaFalhaDeTranscricao``. O de ``sem_fala``
      recebe do provedor uma resposta de sucesso com texto vazio; o de ``arquivo_invalido``, a
      recusa que aponta o arquivo como causa; o de ``pedido_recusado``, a recusa com outra causa
      identificada (modelo inexistente).
    - ``recusa_ambigua`` recebe a recusa do pedido sem causa identificada, com o mesmo status HTTP
      de ``arquivo_invalido``: o esperado é ``pedido_recusado``, que alerta o operador.
    """

    com_fala: Transcritor
    falhas: Mapping[CodigoDaFalhaDeTranscricao, Transcritor]
    recusa_ambigua: Transcritor


def cenario_do_baixador_falso() -> CenarioDoBaixador:
    """Cenário montado com ``BaixadorFalso``; modelo para o conector real."""
    return CenarioDoBaixador(
        com_audio=BaixadorFalso({exemplos.MIDIA: AUDIO_FICTICIO}),
        sem_audio=BaixadorFalso({exemplos.MIDIA: None}),
        falhas={c: BaixadorFalso({exemplos.MIDIA: c}) for c in CodigoDaFalhaDeMidia},
        outra_conversa=CONVERSA_FICTICIA.model_copy(update={"id": "43"}),
    )


def cenario_do_transcritor_falso() -> CenarioDoTranscritor:
    """Cenário montado com ``TranscritorFalso``; modelo para o conector real."""
    return CenarioDoTranscritor(
        com_fala=TranscritorFalso(TRANSCRICAO_FICTICIA.texto),
        falhas={
            c: TranscritorFalso("" if c is CodigoDaFalhaDeTranscricao.SEM_FALA else c)
            for c in CodigoDaFalhaDeTranscricao
        },
        recusa_ambigua=TranscritorFalso(CodigoDaFalhaDeTranscricao.PEDIDO_RECUSADO),
    )


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise AssertionError(mensagem)


def _exigir_falha(
    saida: Any,
    tipo: type[FalhaDeMidia] | type[FalhaDeTranscricao],
    codigo: CodigoDaFalhaDeMidia | CodigoDaFalhaDeTranscricao,
) -> None:
    _exigir(isinstance(saida, tipo), f"falha virou resposta: {type(saida).__name__}")
    _exigir(saida.codigo is codigo, f"código errado: {saida.codigo}")
    _exigir(saida.__cause__ is None and saida.__context__ is None, "erro com a cadeia original")


def casos_do_baixador() -> list[CasoDeContrato]:
    """Verificações de ``BaixadorDeAudio`` v1. Cada caso recebe um ``CenarioDoBaixador`` novo."""

    def baixar(
        baixador: BaixadorDeAudio, conversa: ConversaNoCanal, cenario: CenarioDoBaixador
    ) -> Any:
        try:
            return baixador.baixar(conversa, cenario.midia, prazo_em_segundos=PRAZO_DO_CASO)
        except FalhaDeMidia as erro:
            return erro

    def verificar_audio(saida: Any) -> None:
        obtido, esperado = saida
        # Sem mostrar o conteúdo: o teste do conector pode rodar com log ligado.
        _exigir(obtido == esperado, "áudio ou formato diferente do anexo")

    def verificar_sem_audio(saida: Any) -> None:
        _exigir(saida is None, "anexo que não é áudio tem de ser None")

    def falhar(codigo: CodigoDaFalhaDeMidia) -> CasoDeContrato:
        def executar(cenario: CenarioDoBaixador) -> Any:
            _exigir(codigo in cenario.falhas, f"cenário sem a falha {codigo}")
            return baixar(cenario.falhas[codigo], cenario.conversa, cenario)

        def verificar(saida: Any) -> None:
            _exigir_falha(saida, FalhaDeMidia, codigo)
            if codigo is not CodigoDaFalhaDeMidia.INDISPONIVEL:
                _exigir(saida.definitiva, "pedir de novo não resolve esta falha")

        return CasoDeContrato(f"falha tipada: {codigo}", executar, verificar)

    def alheia(mudanca: Callable[[CanalRef], CanalRef]) -> Callable[[CenarioDoBaixador], Any]:
        def executar(cenario: CenarioDoBaixador) -> Any:
            conversa = cenario.conversa.model_copy(
                update={"canal": mudanca(cenario.conversa.canal)}
            )
            return baixar(cenario.com_audio, conversa, cenario)

        return executar

    def verificar_recusada(saida: Any) -> None:
        _exigir_falha(saida, FalhaDeMidia, CodigoDaFalhaDeMidia.RECUSADA)
        _exigir(saida.definitiva, "pedir de novo não resolve esta falha")

    return [
        CasoDeContrato(
            "baixa o áudio com o formato",
            lambda c: (baixar(c.com_audio, c.conversa, c), c.audio),
            verificar_audio,
        ),
        CasoDeContrato(
            "anexo que não é áudio é None",
            lambda c: baixar(c.sem_audio, c.conversa, c),
            verificar_sem_audio,
        ),
        CasoDeContrato(
            "anexo de outra conversa é inexistente",
            lambda c: baixar(c.com_audio, c.outra_conversa, c),
            lambda s: _exigir_falha(s, FalhaDeMidia, CodigoDaFalhaDeMidia.INEXISTENTE),
        ),
        CasoDeContrato(
            "conversa de outro canal é recusada",
            alheia(lambda canal: canal.model_copy(update={"id": f"{canal.id}-x"})),
            verificar_recusada,
        ),
        CasoDeContrato(
            "conversa de outra conta é recusada",
            alheia(
                lambda canal: canal.model_copy(
                    update={"tenant_id": outra_conta_ficticia(canal.tenant_id)}
                )
            ),
            verificar_recusada,
        ),
        *(falhar(codigo) for codigo in CodigoDaFalhaDeMidia),
    ]


def casos_do_transcritor() -> list[CasoDeContrato]:
    """Verificações de ``Transcritor`` v1. Cada caso recebe um ``CenarioDoTranscritor`` novo."""

    def transcrever(transcritor: Transcritor) -> Any:
        try:
            return transcritor.transcrever(AUDIO_FICTICIO, prazo_em_segundos=PRAZO_DO_CASO)
        except FalhaDeTranscricao as erro:
            return erro

    def verificar_texto(saida: Any) -> None:
        _exigir(saida == TRANSCRICAO_FICTICIA, "texto diferente do que o provedor devolveu")

    def verificar_falha(saida: Any, codigo: CodigoDaFalhaDeTranscricao) -> None:
        _exigir_falha(saida, FalhaDeTranscricao, codigo)
        _exigir(
            saida.precisa_do_operador is (codigo in _ALERTAM_O_OPERADOR),
            f"alerta ao operador errado: {codigo}",
        )

    def falhar(codigo: CodigoDaFalhaDeTranscricao) -> CasoDeContrato:
        def executar(cenario: CenarioDoTranscritor) -> Any:
            _exigir(codigo in cenario.falhas, f"cenário sem a falha {codigo}")
            return transcrever(cenario.falhas[codigo])

        return CasoDeContrato(
            f"falha tipada: {codigo}",
            executar,
            lambda saida: verificar_falha(saida, codigo),
        )

    return [
        CasoDeContrato("devolve o texto", lambda c: transcrever(c.com_fala), verificar_texto),
        *(falhar(codigo) for codigo in CodigoDaFalhaDeTranscricao),
        CasoDeContrato(
            "recusa ambígua é pedido recusado",
            lambda c: transcrever(c.recusa_ambigua),
            lambda s: verificar_falha(s, CodigoDaFalhaDeTranscricao.PEDIDO_RECUSADO),
        ),
    ]
