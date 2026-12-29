"""Referência assinada para comandos sobre pedido no canal da equipe (ADR-91)."""

from __future__ import annotations

import hmac
import re
from base64 import b64decode, urlsafe_b64encode
from binascii import Error as Base64Invalido
from datetime import datetime

from pydantic import ValidationError

from contracts.pedido import AcaoDoPedido, ComandoDoPedido, TipoDeAtor

_VERSAO = "v1"
_FINALIDADE = b"fizzit/canal-da-equipe/comando\x00"
_LIMITE = 2048
_FORMATO = re.compile(rf"{_VERSAO}\.([A-Za-z0-9_-]+)\.([A-Za-z0-9_-]{{43}})")


def _codificar(dados: bytes) -> str:
    return urlsafe_b64encode(dados).rstrip(b"=").decode("ascii")


class ReferenciasDaEquipe:
    """Assina e resolve referências com segredo dedicado da instalação.

    O conteúdo usa IDs internos e pode ser lido por quem recebe a referência. O formato
    assinado não é um formato de botão de provedor e a referência não deve aparecer em logs.
    """

    def __init__(self, segredo: bytes) -> None:
        if len(segredo) < 32:
            raise ValueError("chave de assinatura precisa ter ao menos 32 bytes")
        self._segredo = segredo

    def emitir(self, comando: ComandoDoPedido) -> str:
        """Fixa a ação, os dados que a pessoa viu e a identidade interna do destinatário."""
        if comando.ator.tipo is not TipoDeAtor.EQUIPE:
            raise ValueError("a referência exige um comando da equipe")
        corpo = _codificar(comando.model_dump_json(exclude_none=True).encode("utf-8"))
        mensagem = f"{_VERSAO}.{corpo}"
        return f"{mensagem}.{self._assinar(mensagem)}"

    def resolver(
        self,
        referencia: str,
        *,
        origem_autenticada: bool,
        identidade_autenticada: str | None,
        acao_esperada: AcaoDoPedido,
        agora: datetime,
    ) -> ComandoDoPedido | None:
        """Retorna os dados assinados somente para a ação e a identidade autenticadas.

        Origem, vínculo da identidade interna com o remetente e ação da rota são verificados
        por quem chama, fora da transação. Nenhum campo solto do callback decide a conta.
        Se houver comando, o ponto de entrada abre a transação em `comando.pedido.tenant_id`
        e o kernel exige crachá e escopo atuais antes de ler ou agir. A referência resolvida
        por si só não autoriza o comando.
        """
        if not origem_autenticada or identidade_autenticada is None or len(referencia) > _LIMITE:
            return None
        partes = _FORMATO.fullmatch(referencia)
        if partes is None:
            return None
        corpo, assinatura = partes.groups()
        if not hmac.compare_digest(self._assinar(f"{_VERSAO}.{corpo}"), assinatura):
            return None
        try:
            json = b64decode(corpo + "=" * (-len(corpo) % 4), altchars=b"-_", validate=True)
            comando = ComandoDoPedido.model_validate_json(json)
        except (Base64Invalido, ValidationError):
            return None
        if agora.utcoffset() is None:
            raise ValueError("o relógio do servidor precisa ter fuso")
        if (
            comando.ator.tipo is not TipoDeAtor.EQUIPE
            or comando.ator.id != identidade_autenticada
            or comando.acao is not acao_esperada
            or comando.valida_ate <= agora
        ):
            return None
        return comando

    def _assinar(self, mensagem: str) -> str:
        return _codificar(
            hmac.digest(self._segredo, _FINALIDADE + mensagem.encode("ascii"), "sha256")
        )
