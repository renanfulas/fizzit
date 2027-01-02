"""O que vai na carga da outbox: a mensagem (C0.21; ADR-50, ADR-108, ADR-110) e a nota privada
(C1.10; ADR-125). Regra pura.

A carga guarda o `Envio` inteiro, menos a chave de idempotência, que só existe depois do registro.
Cada tentativa o reconstrói só daqui (`montar_envio`), nunca do estado atual: a última mensagem
vista é a que quem decidiu a resposta viu, em todas as tentativas. A carga tem dado pessoal e só é
gravada cifrada; nenhuma exceção de `montar_envio` ou das funções da nota mostra o que ela contém.
"""

from __future__ import annotations

import json
from datetime import datetime

from pydantic import ValidationError

from contracts.canal import Conteudo, ConversaNoCanal, Envio, IdentidadeNoCanal
from contracts.nota import PedidoDeNota
from contracts.privacidade import redigir_cartoes
from core.base.api import redigir_links

_SEM_CHAVE = "sem-chave"
_LIMITE_DA_NOTA = 4000  # o de `contracts.pack.TextoAoAtendente`


class CargaInvalida(ValueError):
    """A carga não é a de um envio ou de uma nota; a mensagem nunca traz o conteúdo."""


def carga_do_envio(
    *,
    para: IdentidadeNoCanal,
    conteudo: Conteudo,
    ultima_entrada_em: datetime | None = None,
    conversa: ConversaNoCanal | None = None,
    ultima_vista: str | None = None,
) -> bytes:
    """A carga a registrar. Valida como o `Envio`: levanta `ValidationError` fora do contrato.

    Resposta do bot usa `montar_resposta`, que decide a `ultima_vista`; o aviso transacional vai sem
    ela e por isso não é conferido (ADR-58)."""
    envio = Envio(
        destinatario=para,
        conteudo=conteudo,
        chave_idempotencia=_SEM_CHAVE,
        ultima_entrada_em=ultima_entrada_em,
        conversa=conversa,
        ultima_vista=ultima_vista,
    )
    return envio.model_dump_json(exclude={"chave_idempotencia"}).encode()


def montar_envio(carga: bytes, chave_idempotencia: str) -> Envio:
    """O `Envio` de uma tentativa, da carga registrada e da chave da operação."""
    try:
        campos = json.loads(carga)
        if type(campos) is dict and "chave_idempotencia" not in campos:
            campos["chave_idempotencia"] = chave_idempotencia
            return Envio.model_validate_json(json.dumps(campos))
    except (ValueError, ValidationError):
        pass
    raise CargaInvalida("a carga não é a de um envio")


def carga_da_nota(conversa: ConversaNoCanal, texto: str) -> bytes:
    """A carga da nota privada, sem cartão nem link de pagamento (ADR-95, ADR-136).

    Fora do contrato: `CargaInvalida`.
    """
    try:
        nota = PedidoDeNota(chave=_SEM_CHAVE, conversa=conversa, texto=texto)
        # O marcador pode ser maior que o número: corta para caber no limite do contrato.
        limpo = redigir_cartoes(redigir_links(nota.texto))[:_LIMITE_DA_NOTA]
        nota = nota.model_copy(update={"texto": limpo})
        return nota.model_dump_json(exclude={"chave"}).encode()
    except ValueError:
        pass
    # Fora do `except`: o erro original guarda o texto, que é dado pessoal.
    raise CargaInvalida("a nota não cabe no contrato")


def montar_nota(carga: bytes, chave_idempotencia: str) -> PedidoDeNota:
    """O `PedidoDeNota` de uma tentativa, da carga registrada e da chave da operação."""
    try:
        campos = json.loads(carga)
        if type(campos) is dict and "chave" not in campos:
            campos["chave"] = chave_idempotencia
            return PedidoDeNota.model_validate_json(json.dumps(campos))
    except ValueError:
        pass
    raise CargaInvalida("a carga não é a de uma nota")
