"""Autentica o aviso (webhook) e diz qual cobrança consultar."""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Mapping, Sequence

from pydantic import SecretStr

from contracts.pagamento import AvisoDePagamento, LeitorDeAvisoDePagamento
from contracts.provedor import AvisoNaoAutenticado

_ASSINATURA = re.compile(r"ts=([0-9]{1,20}),\s*v1=([0-9a-f]{64})")
_PAGAMENTO = re.compile(r"[0-9]{1,64}")


class AvisosMercadoPago(LeitorDeAvisoDePagamento):
    """A assinatura cobre ``data.id`` da query, ``x-request-id`` e a hora; o corpo fica fora.

    Por isso o corpo e o tipo do aviso são ignorados: o id de outro assunto só leva a uma consulta
    que não acha cobrança nossa. Dois segredos valem ao mesmo tempo só durante a troca.
    """

    def __init__(self, segredos: Sequence[SecretStr]) -> None:
        self._segredos = tuple(segredos)

    def ler(
        self, cabecalhos: Mapping[str, str], corpo: bytes, consulta: Mapping[str, str]
    ) -> AvisoDePagamento | None:
        recebidos = {nome.lower(): valor for nome, valor in cabecalhos.items()}
        partes = _ASSINATURA.fullmatch(recebidos.get("x-signature", "").strip())
        if partes is None:
            raise AvisoNaoAutenticado("assinatura ausente ou ilegível")
        hora, assinatura = partes.groups()
        cobranca = consulta.get("data.id", "").lower()
        pedido = recebidos.get("x-request-id", "")
        texto = "".join(
            f"{nome}:{valor};"
            for nome, valor in (("id", cobranca), ("request-id", pedido), ("ts", hora))
            if valor
        ).encode(errors="replace")
        confere = False
        for segredo in self._segredos:
            certa = hmac.new(segredo.get_secret_value().encode(), texto, hashlib.sha256).hexdigest()
            confere |= hmac.compare_digest(certa, assinatura)
        if not confere:
            raise AvisoNaoAutenticado("assinatura não confere")
        return AvisoDePagamento(cobranca=cobranca) if _PAGAMENTO.fullmatch(cobranca) else None
