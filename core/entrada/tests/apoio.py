"""Portas falsas dos testes de borda de `entrada` (dados e segredos fictícios)."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection

from contracts.fakes.rotas import DiretorioFalso
from contracts.rotas import ContaDesconhecida, OrigemAutenticada, RotaResolvida
from core.entrada.api import (
    Entrada,
    EventoAdmitido,
    EventoAutenticado,
    LimitesDaEntrada,
    RequisicaoDeEntrada,
)

CELULA = "celula-0001"
NS = "chatwoot:instalacao-0001"
INICIO = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)
SEGREDOS = {NS: b"segredo-" + b"de-borda-0001"}


class CifraFalsa:
    """XOR com fluxo SHA-256 de chave fixa e prefixo; só para teste."""

    PREFIXO = b"cifra-falsa-borda:"

    @staticmethod
    def _fluxo(tamanho: int) -> bytes:
        return b"".join(
            hashlib.sha256(b"chave-de-borda" + i.to_bytes(8, "big")).digest()
            for i in range(tamanho // 32 + 1)
        )[:tamanho]

    def cifrar(self, dado: bytes) -> bytes:
        return self.PREFIXO + bytes(
            a ^ b for a, b in zip(dado, self._fluxo(len(dado)), strict=True)
        )

    def decifrar(self, dado: bytes) -> bytes:
        assert dado.startswith(self.PREFIXO)
        corpo = dado[len(self.PREFIXO) :]
        return bytes(a ^ b for a, b in zip(corpo, self._fluxo(len(corpo)), strict=True))


@dataclass
class AutenticadorFalso:
    chamadas: int = 0

    def autenticar(self, requisicao: RequisicaoDeEntrada) -> EventoAutenticado | None:
        """Segredo fixo por namespace: cobre a requisição inteira, inclusive o id alegado."""
        self.chamadas += 1
        segredo = SEGREDOS.get(requisicao.namespace)
        if segredo is None or not hmac.compare_digest(requisicao.credencial, segredo):
            return None
        return EventoAutenticado(
            origem=OrigemAutenticada(namespace=requisicao.namespace, conexao=requisicao.conexao),
            id_evento=requisicao.id_evento,
        )


class SoResolver:
    __slots__ = ("_resolver",)

    def __init__(self, diretorio: DiretorioFalso) -> None:
        self._resolver = diretorio.resolver

    def resolver(self, origem: OrigemAutenticada) -> RotaResolvida | ContaDesconhecida:
        return self._resolver(origem)


@dataclass
class Relogio:
    agora: datetime = INICIO

    def __call__(self) -> datetime:
        return self.agora

    def avancar(self, **delta: float) -> None:
        self.agora += timedelta(**delta)


@dataclass
class Entregas:
    feitas: list[tuple[str, EventoAdmitido]] = field(default_factory=list)

    def __call__(self, tx: Connection, evento: EventoAdmitido) -> None:
        from core.base.api import conta_da_transacao

        self.feitas.append((conta_da_transacao(tx), evento))


def limites(**ajustes: Any) -> LimitesDaEntrada:
    valores: dict[str, Any] = {
        "tamanho_maximo": 4096,
        "taxa_por_origem": 1000,
        "taxa_por_celula": 1000,
        "janela": timedelta(minutes=1),
        "backlog_por_origem": 1000,
        "backlog_por_celula": 1000,
        "retencao": timedelta(hours=24),
        "frescor": timedelta(minutes=10),
    }
    valores.update(ajustes)
    return LimitesDaEntrada(**valores)


@dataclass
class Cena:
    entrada: Entrada
    diretorio: DiretorioFalso
    autenticador: AutenticadorFalso
    relogio: Relogio
    entregas: Entregas


def cena(diretorio: DiretorioFalso | None = None, **ajustes: Any) -> Cena:
    diretorio = diretorio or DiretorioFalso()
    autenticador = AutenticadorFalso()
    relogio = Relogio()
    entregas = Entregas()
    entrada = Entrada(
        celula=CELULA,
        diretorio=SoResolver(diretorio),
        autenticador=autenticador,
        cifra=CifraFalsa(),
        limites=limites(**ajustes),
        relogio=relogio,
        entregar=entregas,
    )
    return Cena(entrada, diretorio, autenticador, relogio, entregas)


def requisicao(
    id_evento: str,
    *,
    conexao: str = "inbox-0001",
    namespace: str = NS,
    corpo: bytes | None = None,
    credencial: bytes | None = None,
) -> RequisicaoDeEntrada:
    return RequisicaoDeEntrada(
        namespace=namespace,
        conexao=conexao,
        id_evento=id_evento,
        corpo=corpo if corpo is not None else b'{"content": "Cliente Teste"}',
        credencial=credencial if credencial is not None else SEGREDOS.get(namespace, b"x"),
    )
