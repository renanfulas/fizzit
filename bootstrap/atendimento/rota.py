"""Rota HTTP do aviso do Chatwoot (C0.9; #46, ADR-110).

O aviso só diz qual conversa ler: nada dele vira mensagem. A rota corta o corpo no teto antes de
interpretar, confere a assinatura com o segredo do canal, consulta a rota na visão só de leitura do
diretório e responde sem esperar a leitura. Nada do corpo, do cabeçalho ou de uma exceção vai a log
nem a traceback: aqui só se registra o nome do tipo do erro.
"""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from collections.abc import Callable, Sequence

from aiohttp import web

from bootstrap.atendimento import saida
from bootstrap.atendimento.canais import CanalLigado, FilaDeAvisos
from connectors.chatwoot import MAX_AVISO_BYTES, AvisoRecusado
from contracts.canal import CanalRef
from contracts.rotas import (
    ContaDesconhecida,
    DiretorioDeRotas,
    OrigemAutenticada,
    RotaResolvida,
)

CAMINHO = "/avisos/chatwoot/{instalacao}/{canal}"
AVISOS_POR_MINUTO = 600
SEGUNDOS_PARA_O_CORPO = 10.0

_STATUS_DA_RECUSA = {"corpo-ilegivel": 400, "acima-do-limite": 413}


class _SoConsulta:
    """Visão do diretório que só consulta: a rota não cadastra vínculo (ADR-88)."""

    __slots__ = ("resolver",)

    def __init__(self, diretorio: DiretorioDeRotas) -> None:
        self.resolver: Callable[[OrigemAutenticada], RotaResolvida | ContaDesconhecida] = (
            diretorio.resolver
        )


class _Cota:
    """Janela fixa de um minuto por canal, em memória: segura rajada, não substitui o proxy."""

    def __init__(self, por_minuto: int, cronometro: Callable[[], float]) -> None:
        self._por_minuto = por_minuto
        self._cronometro = cronometro
        self._janelas: dict[CanalRef, tuple[float, int]] = {}

    def permite(self, canal: CanalRef) -> bool:
        agora = self._cronometro()
        inicio, usados = self._janelas.get(canal, (agora, 0))
        if agora - inicio >= 60:
            inicio, usados = agora, 0
        self._janelas[canal] = (inicio, usados + 1)
        return usados < self._por_minuto


class RotaDoAviso:
    """`contagem` guarda quantos avisos foram aceitos, ignorados e recusados, por motivo."""

    def __init__(
        self,
        canais: Sequence[CanalLigado],
        diretorio: DiretorioDeRotas,
        fila: FilaDeAvisos,
        *,
        avisos_por_minuto: int = AVISOS_POR_MINUTO,
        cronometro: Callable[[], float] = time.monotonic,
        segundos_para_o_corpo: float = SEGUNDOS_PARA_O_CORPO,
    ) -> None:
        self._segundos_para_o_corpo = segundos_para_o_corpo
        self._canais = {(c.instalacao, c.canal.id): c for c in canais}
        self.rotas = _SoConsulta(diretorio)
        self._fila = fila
        self._cota = _Cota(avisos_por_minuto, cronometro)
        self.contagem: Counter[str] = Counter()

    async def tratar(self, pedido: web.Request) -> web.Response:
        try:
            resultado, status = await self._tratar(pedido)
        except web.HTTPRequestEntityTooLarge:
            resultado, status = "acima-do-limite", 413
        except Exception as erro:  # noqa: BLE001 - o erro pode carregar corpo ou credencial
            conhecido = self._canais.get(
                (pedido.match_info["instalacao"], pedido.match_info["canal"])
            )
            conta = "?" if conhecido is None else conhecido.canal.tenant_id
            saida.falha("aviso do chatwoot", conta, type(erro).__name__)
            resultado, status = "erro", 500
        self.contagem[resultado] += 1
        return web.Response(status=status)

    async def _tratar(self, pedido: web.Request) -> tuple[str, int]:
        info = pedido.match_info
        canal = self._canais.get((info["instalacao"], info["canal"]))
        if canal is None:
            return "canal-desconhecido", 404
        if (pedido.content_length or 0) > MAX_AVISO_BYTES:
            return "acima-do-limite", 413
        try:
            async with asyncio.timeout(self._segundos_para_o_corpo):
                # o aiohttp para no teto do app, também sem Content-Length
                corpo = await pedido.read()
        except TimeoutError:
            return "corpo-lento", 408
        try:
            conversa = canal.chatwoot.avisos.conversa_a_ler(dict(pedido.headers), corpo)
        except AvisoRecusado as recusa:
            return recusa.codigo, _STATUS_DA_RECUSA.get(recusa.codigo, 401)
        # Só o aviso autenticado gasta a cota: quem não tem o segredo não cala quem tem.
        if not self._cota.permite(canal.canal):
            return "cota", 429
        if conversa is None:
            return "ignorado", 200
        rota = self.rotas.resolver(canal.origem)
        if not isinstance(rota, RotaResolvida) or rota.canal != conversa.canal:
            return "sem-rota", 503
        if not self._fila.pedir(conversa):
            return "fila-cheia", 200  # a varredura acha a conversa
        return "aceito", 200


def criar_app(rota: RotaDoAviso) -> web.Application:
    app = web.Application(client_max_size=MAX_AVISO_BYTES)
    app.router.add_post(CAMINHO, rota.tratar)
    return app
