"""Status de entrega de uma mensagem do Chatwoot, relido pelo id (ADR-116, #204).

O Chatwoot responde 200 ao criar a mensagem e só depois a entrega. A recusa aparece no ``status``
da mensagem (``failed``), com o erro do provedor em ``content_attributes.external_error``: desse
texto só o código sai daqui.
"""

from __future__ import annotations

import re

from contracts.canal import DeliveryStatus
from contracts.status_de_entrega import StatusLido

from .client import ChatwootClient, Prazo, id_legivel
from .mensagens import SAIDA

_ID_DE_MENSAGEM = re.compile(r"[1-9][0-9]{0,8}")

# Os dois formatos com código no código público do Chatwoot e da Meta: o do aviso de status
# (``131047: Re-engagement message``) e o da recusa no envio (``(#131030) Recipient...``).
_CODIGO = re.compile(r"([0-9]{1,6}): |\(#([0-9]{1,6})\)")


def _codigo_do_erro(erro: object) -> str | None:
    achado = _CODIGO.match(erro) if isinstance(erro, str) else None
    return None if achado is None else achado[1] or achado[2]


def ler_status_da_mensagem(
    client: ChatwootClient, conversa: str, inbox_id: str, id_externo: str, prazo: Prazo
) -> StatusLido:
    """O status de uma mensagem de saída desta caixa, numa consulta só.

    ``delivered`` e ``read`` saem como ``enviada``: o canal só declara ``falhou`` até o ensaio com
    WhatsApp (P0.2). Erro do cliente HTTP sobe; quem chama o transforma em indeterminado.
    """
    if not _ID_DE_MENSAGEM.fullmatch(id_externo):
        return StatusLido.indeterminado()
    alvo = int(id_externo)
    # ``before`` corta por id: a página pedida termina na própria mensagem.
    corpo = client.listar_mensagens(conversa, before=alvo + 1, prazo=prazo.resta())
    payload = corpo.get("payload")
    achadas = [
        dados
        for dados in (payload if isinstance(payload, list) else [])
        if isinstance(dados, dict) and type(dados.get("id")) is int and dados["id"] == alvo
    ]
    if len(achadas) != 1:
        return StatusLido.indeterminado()
    dados = achadas[0]
    atributos = dados.get("content_attributes") or {}
    if (
        id_legivel(dados.get("inbox_id")) != inbox_id
        or id_legivel(dados.get("conversation_id")) != conversa
        or dados.get("message_type") != SAIDA
        or dados.get("private") is not False
        or not isinstance(atributos, dict)
    ):
        return StatusLido.indeterminado()
    status = dados.get("status")
    # Vem antes do apagada: apagar no painel não desfaz a recusa, e ela ainda precisa do alerta.
    if status == "failed":
        return StatusLido.falhou(_codigo_do_erro(atributos.get("external_error")))
    if atributos.get("deleted") or status not in ("sent", "delivered", "read"):
        return StatusLido.indeterminado()
    return StatusLido(status=DeliveryStatus.ENVIADA)
