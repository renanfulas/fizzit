"""Contagens em memória da página: visitas, toques e séries que alertam.

Reiniciar o processo zera tudo, e dois processos contam em separado. O limite bruto é do proxy.
"""

from __future__ import annotations

import ipaddress
import threading
import uuid
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta

from bootstrap.atendimento.alertas import AlertaExterno, Coletor

MODULO = "pagina"
SEM_CONTA = "?"
MAXIMO_DE_CHAVES = 100_000
"""Teto de memória. Cheio, sai a que não aparece há mais tempo."""

Rede = ipaddress.IPv4Network | ipaddress.IPv6Network


class Contagem:
    """Quantas vezes cada chave apareceu numa janela fixa. Serve a várias threads."""

    def __init__(self, limite: int, janela: timedelta, *, maximo: int = MAXIMO_DE_CHAVES) -> None:
        self._limite, self._janela, self._maximo = limite, janela, maximo
        self._vistas: dict[str, tuple[datetime, int]] = {}
        self._trava = threading.Lock()

    def usar(self, chave: str, agora: datetime) -> bool:
        """Conta uma vez. `False`: passou do limite."""
        with self._trava:
            inicio, usadas = self._vistas.pop(chave, (agora, 0))
            if abs(agora - inicio) >= self._janela:
                inicio, usadas = agora, 0
            if len(self._vistas) >= self._maximo:
                del self._vistas[next(iter(self._vistas))]
            self._vistas[chave] = (inicio, usadas + 1)
            return usadas < self._limite

    def devolver(self, chave: str) -> None:
        """Desfaz um `usar` que não devia contar."""
        with self._trava:
            if chave in self._vistas:
                inicio, usadas = self._vistas[chave]
                self._vistas[chave] = (inicio, max(0, usadas - 1))


class Vagas:
    """Quantos pedidos ao banco podem estar na fila ou em curso, no total e por chave.

    Quem não cabe é recusado na hora: a fila não cresce.
    """

    def __init__(self, total: int, por_chave: int) -> None:
        self._total, self._por_chave = total, por_chave
        self._ocupadas: dict[str, int] = {}
        self._trava = threading.Lock()

    def entrar(self, chave: str) -> bool:
        with self._trava:
            suas = self._ocupadas.get(chave, 0)
            if suas >= self._por_chave or sum(self._ocupadas.values()) >= self._total:
                return False
            self._ocupadas[chave] = suas + 1
            return True

    def sair(self, chave: str) -> None:
        with self._trava:
            suas = self._ocupadas.pop(chave, 0)
            if suas > 1:
                self._ocupadas[chave] = suas - 1


class Serie:
    """Alerta quando um mesmo motivo se repete `ate` vezes na janela, uma vez em cada uma."""

    def __init__(self, motivo: str, ate: int, janela: timedelta, coletor: Coletor) -> None:
        self._motivo, self._ate, self._janela, self._coletor = motivo, ate, janela, coletor
        self._inicio: datetime | None = None
        self._vezes = 0
        self._avisado = False
        self._trava = threading.Lock()

    def registrar(self, agora: datetime) -> Callable[[], None] | None:
        """O alerta a entregar, se chegou a hora. A entrega faz rede: chame fora da resposta."""
        with self._trava:
            if self._inicio is None or abs(agora - self._inicio) >= self._janela:
                self._inicio, self._vezes, self._avisado = agora, 0, False
            self._vezes += 1
            if self._avisado or self._vezes < self._ate:
                return None
            self._avisado = True
        return self._entregar

    def _entregar(self) -> None:
        try:
            self._coletor(AlertaExterno(uuid.uuid4(), SEM_CONTA, MODULO, self._motivo, None))
        except Exception:
            with self._trava:
                self._avisado = False  # não chegou a ninguém: a próxima vez tenta de novo
            raise


def ip_do_visitante(direto: str | None, encaminhado: Iterable[str], proxies: Iterable[Rede]) -> str:
    """De quem é a visita, para o limite. Uma rede IPv6 /64 é de uma pessoa só.

    `encaminhado` se lê do fim para o começo, só enquanto quem o escreveu é um proxy nosso: o resto
    da lista é o que o visitante quis dizer.
    """
    redes = tuple(proxies)
    atual = ler_ip(direto)
    for anterior in reversed([p for valor in encaminhado for p in valor.split(",")]):
        lido = ler_ip(anterior)
        if not e_proxy(atual, redes) or lido is None:
            break
        atual = lido
    if atual is None:
        return "?"
    if isinstance(atual, ipaddress.IPv6Address):
        return str(ipaddress.ip_network((atual, 64), strict=False))
    return str(atual)


def e_proxy(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None, redes: Iterable[Rede]
) -> bool:
    return ip is not None and any(ip in rede for rede in redes)


def ler_ip(valor: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        lido = ipaddress.ip_address((valor or "").strip())
    except ValueError:
        return None
    mapeado = lido.ipv4_mapped if isinstance(lido, ipaddress.IPv6Address) else None
    return mapeado or lido
