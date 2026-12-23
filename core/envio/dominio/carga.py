"""A mensagem que vai na carga da outbox (C0.21; ADR-50, ADR-108, ADR-110). Regra pura.

A carga guarda o `Envio` inteiro, menos a chave de idempotência, que só existe depois do registro.
Cada tentativa o reconstrói só daqui (`montar_envio`), nunca do estado atual: a última mensagem
vista é a que quem decidiu a resposta viu, em todas as tentativas. A carga tem dado pessoal e só é
gravada cifrada; nenhuma exceção de `montar_envio` mostra o que ela contém.
"""

from __future__ import annotations

import json
from datetime import datetime

from pydantic import ValidationError

from contracts.canal import Conteudo, ConversaNoCanal, Envio, IdentidadeNoCanal

_SEM_CHAVE = "sem-chave"


class CargaInvalida(ValueError):
    """A carga não é a de um envio; a mensagem nunca traz o conteúdo."""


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
