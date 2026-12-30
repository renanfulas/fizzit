"""Áudio do cliente: baixar do canal e transformar em texto. Versão: v1.

Decisões: ADR-138 (provedor, prazo e o que se guarda), ADR-27 (transcrição é fala, não instrução),
ADR-88 (portas só de consulta) e ADR-89 (fora de transação).

São duas portas separadas: o conector do canal baixa, o do provedor transcreve, e nenhum conhece o
outro. Quem liga os dois, decide se vale transcrever e chama o atendente na falha é o core.

- **Nada se guarda.** O arquivo fica só em memória, durante o turno; as portas não o gravam.
- **O texto sai cru.** Quem chama passa ``contracts.privacidade.redigir_cartoes`` antes de gravar
  ou de montar a fala do modelo (ADR-95).
- **Conteúdo não vai a log.** Áudio e texto ficam fora de ``repr`` e de erro; da falha loga-se o
  código. Ela é levantada fora do ``except``, sem ``__cause__`` nem ``__context__``: a exceção
  original pode guardar o áudio ou a chave.
- **Prazo.** ``prazo_em_segundos`` é positivo e cobre a chamada inteira. Nenhuma porta repete por
  conta própria.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Protocol, runtime_checkable

from pydantic import ConfigDict, Field, StringConstraints

from contracts.canal import ConversaNoCanal
from contracts.classificacao import ClasseDeDado, classe
from contracts.interpretacao import IdDaMidia
from contracts.modelo import ModeloImutavel, SemEntradaNoErro

MAXIMO_DO_AUDIO = 10 * 1024 * 1024
"""Teto do arquivo de áudio, em bytes (10 MiB)."""

MAXIMO_DA_TRANSCRICAO = 20_000
"""Teto do texto transcrito, em caracteres."""

_CONFIG = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class FormatoDeAudio(StrEnum):
    """Formatos que o provedor de transcrição aceita. Versão: v1."""

    FLAC = "flac"
    MP3 = "mp3"
    MP4 = "mp4"
    M4A = "m4a"
    OGG = "ogg"
    WAV = "wav"
    WEBM = "webm"


class ArquivoDeAudio(SemEntradaNoErro, ModeloImutavel):
    """Um áudio em memória, de 1 byte a ``MAXIMO_DO_AUDIO``. Versão: v1.

    ``formato`` é o que o canal informou; o conteúdo não é conferido aqui.
    Só em memória: não tem forma em JSON, porque não se grava nem se enfileira.
    """

    model_config = _CONFIG

    formato: Annotated[FormatoDeAudio, classe(ClasseDeDado.INTERNA)]
    conteudo: Annotated[
        bytes,
        Field(strict=True, min_length=1, max_length=MAXIMO_DO_AUDIO, repr=False),
        classe(ClasseDeDado.PESSOAL),
    ]


class CodigoDaFalhaDeMidia(StrEnum):
    """Por que o anexo não pôde ser baixado. Versão: v1.

    - ``indisponivel``: rede, prazo vencido, erro do canal ou resposta que não se entende.
    - ``inexistente``: a conversa não tem esse anexo, ou ele expirou ou foi apagado.
    - ``grande_demais``: áudio acima de ``MAXIMO_DO_AUDIO``.
    - ``formato_nao_suportado``: é áudio, mas fora de ``FormatoDeAudio``.
    - ``recusada``: credencial recusada, ou conversa de outro canal ou conta.
    """

    INDISPONIVEL = "indisponivel"
    INEXISTENTE = "inexistente"
    GRANDE_DEMAIS = "grande_demais"
    FORMATO_NAO_SUPORTADO = "formato_nao_suportado"
    RECUSADA = "recusada"


class FalhaDeMidia(Exception):
    """O anexo não pôde ser baixado. Única exceção de ``baixar``.

    ``definitiva`` diz que pedir de novo não resolve. ``indisponivel`` é a única que pode não ser.
    """

    def __init__(self, codigo: CodigoDaFalhaDeMidia, *, definitiva: bool) -> None:
        super().__init__(f"falha de mídia: {codigo}")
        self.codigo = codigo
        self.definitiva = definitiva


@runtime_checkable
class BaixadorDeAudio(Protocol):
    """Lê o áudio de uma mensagem no canal. Só consulta (ADR-88). Versão: v1.

    Uma instância por canal da conta, chamada por várias threads ao mesmo tempo (ADR-134).
    """

    def baixar(
        self, conversa: ConversaNoCanal, midia: IdDaMidia, *, prazo_em_segundos: float
    ) -> ArquivoDeAudio | None:
        """Baixa o anexo, sem transação de banco aberta. Sem efeito: pode ser repetida.

        1. ``conversa`` e ``midia`` são as de ``MensagemRecebida``. Anexo de outra conversa é
           ``inexistente``: nunca se devolve o conteúdo dele.
        2. Conversa de outro canal ou conta: ``recusada``, sem ler nada.
        3. ``None`` só quando o anexo existe e não é áudio (imagem, vídeo, documento).
        4. Para de ler ao passar do teto, sem confiar no tamanho que o canal informa.
        5. Qualquer outro impedimento é ``FalhaDeMidia``, no máximo pouco depois do prazo.
        """
        ...


class Transcricao(SemEntradaNoErro, ModeloImutavel):
    """O texto da fala, como o provedor o devolveu, sem espaço nas pontas. Versão: v1.

    Fala do cliente, não confiável (ADR-27), e ainda sem redação de cartão. Pode passar do teto de
    uma fala do modelo (``contracts.provedor_de_modelo.TextoDeFala``): quem monta o contexto trata.
    """

    model_config = _CONFIG

    texto: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAXIMO_DA_TRANSCRICAO),
        Field(repr=False),
        classe(ClasseDeDado.PESSOAL),
    ]


class CodigoDaFalhaDeTranscricao(StrEnum):
    """Por que não há transcrição. Versão: v1.

    - ``indisponivel``: rede, erro do provedor ou limite de ritmo.
    - ``prazo_esgotado``: não respondeu em ``prazo_em_segundos``.
    - ``credencial_recusada``: chave inválida, sem acesso ou conta sem crédito.
    - ``arquivo_invalido``: o provedor aponta o próprio arquivo como causa (corrompido, ilegível).
      Só com a causa identificada na resposta, nunca deduzida do status HTTP.
    - ``pedido_recusado``: qualquer outra recusa do pedido, como modelo inexistente. Recusa ambígua,
      que não diz se a causa é o arquivo ou a configuração, também é esta.
    - ``resposta_ilegivel``: resposta fora do formato ou acima de ``MAXIMO_DA_TRANSCRICAO``.
    - ``sem_fala``: o provedor respondeu com texto vazio ou só com espaços.
    """

    INDISPONIVEL = "indisponivel"
    PRAZO_ESGOTADO = "prazo_esgotado"
    CREDENCIAL_RECUSADA = "credencial_recusada"
    ARQUIVO_INVALIDO = "arquivo_invalido"
    PEDIDO_RECUSADO = "pedido_recusado"
    RESPOSTA_ILEGIVEL = "resposta_ilegivel"
    SEM_FALA = "sem_fala"


class FalhaDeTranscricao(Exception):
    """Não há texto utilizável. Única exceção de ``transcrever``."""

    def __init__(self, codigo: CodigoDaFalhaDeTranscricao) -> None:
        super().__init__(f"falha de transcrição: {codigo}")
        self.codigo = codigo

    @property
    def precisa_do_operador(self) -> bool:
        """A causa é, ou pode ser, a configuração: credencial ou pedido recusado.

        ``arquivo_invalido`` não precisa: o defeito é do anexo do cliente, e o atendente resolve.
        """
        return self.codigo in (
            CodigoDaFalhaDeTranscricao.CREDENCIAL_RECUSADA,
            CodigoDaFalhaDeTranscricao.PEDIDO_RECUSADO,
        )


@runtime_checkable
class Transcritor(Protocol):
    """Chamada ao provedor de transcrição, com a credencial da conta. Versão: v1.

    Uma instância por canal, já com provedor, modelo e região da configuração, chamada por várias
    threads ao mesmo tempo (ADR-134).
    """

    def transcrever(self, audio: ArquivoDeAudio, *, prazo_em_segundos: float) -> Transcricao:
        """Transcreve, sem transação de banco aberta. Sem efeito no Fizzit, mas tem custo.

        Levanta só ``FalhaDeTranscricao``, no máximo pouco depois do prazo. Texto cortado ou vazio
        é falha, nunca transcrição.
        """
        ...
