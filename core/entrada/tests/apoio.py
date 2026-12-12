"""Portas falsas dos testes de borda de `entrada` (dados e segredos fictícios)."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import os
import threading
from collections.abc import Mapping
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


class ChavesSobDemanda:
    """`chaves(conta)` da `Entrada`: devolve a chave dada em `base` ou cria uma na hora, num cofre
    em memória com mestra sorteada (inclusive a da pseudo-conta da quarentena).

    Só para testes: junta na chamada o provisionamento (criar a chave) e a consulta, que no
    `bootstrap/` ficam separados (README da pasta). Seguro entre threads: a primeira chamada de uma
    conta pode vir ao mesmo tempo de dois `gravar` concorrentes. Quem perde a corrida da criação
    (`ChaveJaExiste`) relê a chave vencedora do cofre e segue, sem erro para o chamador; nunca
    sobrescreve. A gravação no cofre em memória é atômica (compare-and-set, como exige o
    `CofreDeChaves`).
    """

    def __init__(self, base: Mapping[str, Any] | None = None) -> None:
        self._base = dict(base or {})
        self._guardadas: dict[str, bytes] = {}
        self._mestra = os.urandom(32)
        self._criadas: dict[str, Any] = {}
        self._trava = threading.Lock()

    # O próprio objeto faz o papel do `CofreDeChaves` em memória.
    def ler(self, conta: str) -> bytes | None:
        with self._trava:
            return self._guardadas.get(conta)

    def gravar_se_ausente(self, conta: str, embrulhada: bytes) -> bool:
        with self._trava:
            if conta in self._guardadas:
                return False
            self._guardadas[conta] = embrulhada
            return True

    def apagar(self, conta: str) -> None:
        with self._trava:
            self._guardadas.pop(conta, None)

    def __call__(self, conta: str) -> Any:
        from core.base.api import ChaveJaExiste, chave_da_conta, criar_chave_da_conta

        if conta in self._base:
            return self._base[conta]
        with self._trava:
            pronta = self._criadas.get(conta)
        if pronta is not None:
            return pronta
        # Outra thread criou primeiro: vale a chave dela, relida abaixo.
        with contextlib.suppress(ChaveJaExiste):
            criar_chave_da_conta(self, self._mestra, conta)
        chave = chave_da_conta(self, self._mestra, conta)
        with self._trava:
            return self._criadas.setdefault(conta, chave)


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


def cena(
    diretorio: DiretorioFalso | None = None,
    *,
    chaves: ChavesSobDemanda | None = None,
    **ajustes: Any,
) -> Cena:
    diretorio = diretorio or DiretorioFalso()
    autenticador = AutenticadorFalso()
    relogio = Relogio()
    entregas = Entregas()
    entrada = Entrada(
        celula=CELULA,
        diretorio=SoResolver(diretorio),
        autenticador=autenticador,
        cifra=CifraFalsa(),
        chaves=chaves if chaves is not None else ChavesSobDemanda(),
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
