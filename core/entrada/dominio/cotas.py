"""Cotas de taxa por origem e por célula, e alertas agregados (ADR-71). Regra pura, em memória.

Cota em janela fixa alinhada à época UTC: a contagem zera quando a janela muda. Só o evento aceito
consome cota; a recusa não consome, para que uma origem saturada não esgote a célula. A memória é
limitada: numa janela, o dicionário por origem tem no máximo `por_celula` chaves, e o de alertas
tem no máximo `MAXIMO_DE_CHAVES` chaves (o excedente agrega sem origem).
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from typing import Literal

from contracts.rotas import OrigemAutenticada
from core.entrada.dominio.modelos import MOTIVOS_DE_CELULA, AlertaAgregado, MotivoDeAlerta

_EPOCA = datetime(1970, 1, 1, tzinfo=UTC)

MAXIMO_DE_CHAVES = 1024
"""Chaves `(motivo, origem)` distintas guardadas entre duas drenagens de alerta."""


def indice_da_janela(agora: datetime, janela: timedelta) -> int:
    """Número da janela fixa que contém `agora` (UTC)."""
    return (agora - _EPOCA) // janela


class Cotas:
    """Contagem de eventos aceitos por origem e por célula na janela corrente."""

    def __init__(self, *, por_origem: int, por_celula: int, janela: timedelta) -> None:
        self._por_origem = por_origem
        self._por_celula = por_celula
        self._janela = janela
        self._trava = threading.Lock()
        self._atual: int | None = None
        self._origens: dict[OrigemAutenticada, int] = {}
        self._celula = 0

    def _virar(self, indice: int) -> None:
        if indice != self._atual:
            self._atual = indice
            self._origens = {}
            self._celula = 0

    def consumir(self, origem: OrigemAutenticada, agora: datetime) -> tuple[str | None, int]:
        """Consome uma unidade das duas cotas, ou nenhuma.

        Devolve `(motivo, janela)`: `motivo` é `"taxa_origem"`, `"taxa_celula"` ou `None` (aceito).
        """
        indice = indice_da_janela(agora, self._janela)
        with self._trava:
            self._virar(indice)
            if self._origens.get(origem, 0) >= self._por_origem:
                return "taxa_origem", indice
            if self._celula >= self._por_celula:
                return "taxa_celula", indice
            self._origens[origem] = self._origens.get(origem, 0) + 1
            self._celula += 1
            return None, indice

    def devolver(self, origem: OrigemAutenticada, indice: int) -> None:
        """Devolve a unidade consumida, se a janela ainda é a mesma (o backlog recusou)."""
        with self._trava:
            if indice != self._atual:
                return
            usados = self._origens.get(origem, 0)
            if usados > 0:
                if usados == 1:
                    del self._origens[origem]
                else:
                    self._origens[origem] = usados - 1
                self._celula = max(0, self._celula - 1)


class Alertas:
    """Agrega ocorrências por `(motivo, origem)` até a próxima drenagem."""

    def __init__(self, celula: str) -> None:
        self._celula = celula
        self._trava = threading.Lock()
        self._contagem: dict[tuple[MotivoDeAlerta, OrigemAutenticada | None], int] = {}

    def anotar(self, motivo: MotivoDeAlerta, origem: OrigemAutenticada | None = None) -> None:
        chave = (motivo, None if motivo in MOTIVOS_DE_CELULA else origem)
        with self._trava:
            if chave not in self._contagem and len(self._contagem) >= MAXIMO_DE_CHAVES:
                chave = (motivo, None)
            self._contagem[chave] = self._contagem.get(chave, 0) + 1

    def drenar(self) -> list[AlertaAgregado]:
        with self._trava:
            contagem, self._contagem = self._contagem, {}
        return [
            AlertaAgregado(motivo=motivo, celula=self._celula, origem=origem, quantidade=n)
            for (motivo, origem), n in contagem.items()
        ]


class CotasDaConta:
    """Taxa de itens da quarentena de interpretação por conta e por namespace (ADR-100).

    Separada das cotas da borda (origem e célula): uma conta que recebe muita mensagem venenosa
    esgota a própria taxa, não a das outras. Os limites vêm da conta
    (`LimitesDaQuarentenaDaConta`); a janela é a da entrada. Em memória por processo, como as
    outras cotas. A memória é limitada pela cota da célula: só evento que passou por ela chega
    aqui, então numa janela há no máximo `taxa_por_celula` chaves.
    """

    def __init__(self, *, janela: timedelta) -> None:
        self._janela = janela
        self._trava = threading.Lock()
        self._atual: int | None = None
        self._contas: dict[str, int] = {}
        self._namespaces: dict[tuple[str, str], int] = {}

    def _virar(self, indice: int) -> None:
        if indice != self._atual:
            self._atual = indice
            self._contas = {}
            self._namespaces = {}

    def consumir(
        self,
        conta: str,
        namespace: str,
        agora: datetime,
        *,
        por_conta: int,
        por_namespace: int,
    ) -> tuple[Literal["taxa_namespace", "taxa_conta"] | None, int]:
        """Consome uma unidade das duas cotas, ou nenhuma.

        Devolve `(motivo, janela)`: `"taxa_namespace"`, `"taxa_conta"` ou `None` (aceito).
        """
        indice = indice_da_janela(agora, self._janela)
        chave = (conta, namespace)
        with self._trava:
            self._virar(indice)
            if self._namespaces.get(chave, 0) >= por_namespace:
                return "taxa_namespace", indice
            if self._contas.get(conta, 0) >= por_conta:
                return "taxa_conta", indice
            self._namespaces[chave] = self._namespaces.get(chave, 0) + 1
            self._contas[conta] = self._contas.get(conta, 0) + 1
            return None, indice

    def devolver(self, conta: str, namespace: str, indice: int) -> None:
        """Devolve a unidade consumida, se a janela ainda é a mesma (a cópia não persistiu)."""
        chave = (conta, namespace)
        with self._trava:
            if indice != self._atual:
                return
            _descontar(self._namespaces, chave)
            _descontar(self._contas, conta)


def _descontar[K](tabela: dict[K, int], alvo: K) -> None:
    usados = tabela.get(alvo, 0)
    if usados > 1:
        tabela[alvo] = usados - 1
    elif usados == 1:
        del tabela[alvo]
