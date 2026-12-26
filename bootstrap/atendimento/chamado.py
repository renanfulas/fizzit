"""O que o atendente lê na conversa quando não há sugestão (ADR-133).

Texto fixo do servidor: nada vem do modelo nem repete a fala do cliente. Começa sempre igual, para
não ser confundido com uma resposta pronta para enviar.
"""

from __future__ import annotations

from typing import Final

from contracts.pack import Encaminhamento, RespostaDoPack
from contracts.proposta import MotivoDePessoa

COMECO: Final = "Responda você: "

_POR_MOTIVO: Final[dict[MotivoDePessoa, str]] = {
    MotivoDePessoa.SEGURANCA: (
        "o cliente falou de alergia, saúde ou risco. Confirme com a loja antes de responder."
    ),
    MotivoDePessoa.RECLAMACAO: "o cliente está reclamando de algo que já aconteceu.",
    MotivoDePessoa.PEDIU_PESSOA: "o cliente pediu para falar com uma pessoa.",
    MotivoDePessoa.SEM_INFORMACAO: "a loja não tem essa resposta cadastrada.",
    MotivoDePessoa.FORA_DO_ALCANCE: "não entendi a mensagem ou ela foge do que sei responder.",
}
SEM_TEXTO: Final = (
    COMECO + "a mensagem tem áudio, imagem ou outro conteúdo que ainda não consigo ler."
)
SEM_SUGESTAO: Final = COMECO + "não consegui montar uma sugestão agora."


def texto_do_chamado(resposta: RespostaDoPack | None) -> str:
    """Para um turno aplicado sem sugestão."""
    if isinstance(resposta, Encaminhamento):
        return COMECO + _POR_MOTIVO[resposta.motivo]
    return SEM_SUGESTAO
