"""Aviso fixo para o cliente que manda número de cartão no chat (ADR-103, ADR-24). Sem banco."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Final

from contracts.privacidade import MARCADOR_CARTAO, contem_cartao

if TYPE_CHECKING:  # só tipos: o domínio não carrega a api da entrada (que fala com o banco)
    from core.entrada.api import Envelope

AVISO_DE_CARTAO: Final = (
    "Para sua segurança, não envie dados de cartão por aqui. "
    "Se você enviou, apague a mensagem. O pagamento é feito por Pix."
)
"""Só muda com aprovação de quem orienta o projeto. Não pede o cartão de novo nem ensina formato."""


def aviso_de_cartao(envelopes: Iterable[Envelope]) -> str | None:
    """O aviso, se alguma mensagem do turno trazia número com forma de cartão; senão, `None`.

    A entrada troca o número por `MARCADOR_CARTAO` antes de gravar, mensagem a mensagem. O cartão
    dividido em mensagens seguidas só aparece no texto junto do turno, e é procurado aqui. Quem
    digita o marcador recebe o aviso, sem outro efeito.
    """
    texto = "\n".join(envelope.texto or "" for envelope in envelopes)
    if MARCADOR_CARTAO in texto or contem_cartao(texto):
        return AVISO_DE_CARTAO
    return None
