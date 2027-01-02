"""As duas rotas da página pública: abrir o link e tocar no botão (C2.11, ADR-136).

Abrir só lê. O toque deixa um pedido de confirmação, que o atendimento confere e executa. Toda
resposta, também a de erro, sai com os mesmos cabeçalhos de segurança, e o link não aparece em
corpo, log nem trace.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import re
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from urllib.parse import parse_qsl, urlsplit

from aiohttp import web
from pydantic import ValidationError
from sqlalchemy import Engine

from bootstrap.atendimento import saida
from bootstrap.atendimento.alertas import Coletor
from bootstrap.pagina import tela
from bootstrap.pagina.configuracao import CAMINHO, ConfiguracaoDaPagina
from bootstrap.pagina.limites import (
    SEM_CONTA,
    Contagem,
    Serie,
    Vagas,
    e_proxy,
    ip_do_visitante,
    ler_ip,
)
from contracts.pagador import Pagador
from contracts.pedido import EstadoDoPedido
from core.base.api import SeloPublico, transacao
from core.kernel.api import (
    PaginaAberta,
    ReferenciasDoLink,
    RespostaDoToque,
    ler_pagina,
    pedir_confirmacao,
)
from core.observabilidade.api import iniciar_span

CONEXOES = 4
"""Threads de banco e tamanho do pool."""

FILA = 8 * CONEXOES
"""Pedidos ao banco na fila ou em curso. Acima disto a resposta é 429, sem esperar."""

FILA_POR_IP = 8
ACIMA_DO_LIMITE = 2
"""Quem passou do limite e está no banco ao mesmo tempo, um por link. Menos que `CONEXOES`."""

SEGUNDOS_COM_A_FILA_CHEIA = 2

_CAMPOS: Final = {"revisao", "versao"}
_NUMERO = re.compile(r"[1-9][0-9]{0,8}", re.ASCII)
_METODOS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
_T = RespostaDoToque

_CABECALHOS = {
    "Content-Security-Policy": tela.POLITICA_DE_SEGURANCA,
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000",
    "Server": "pagina",
}

_AVISOS = {
    _T.DESATUALIZADO: (409, "O pedido mudou enquanto esta página estava aberta. Confira de novo."),
    _T.NADA_A_CONFIRMAR: (409, "Este pedido já não espera confirmação. Veja abaixo como ele está."),
    _T.EMAIL_AUSENTE: (422, "Confira o e-mail: falta ele inteiro, como nome@site."),
}


class _Barrado(Exception):
    """Passou de um limite."""


class _Cheia(Exception):
    """Sem vaga no banco agora: passa em instantes."""


@dataclass(frozen=True, slots=True)
class _Campos:
    revisao: int
    versao: int
    email: str


class PaginaPublica:
    """Só recebe o segredo do link e a parte pública do selo: nunca a chave da conta."""

    def __init__(
        self,
        configuracao: ConfiguracaoDaPagina,
        engine: Engine,
        *,
        referencias: ReferenciasDoLink,
        selo: SeloPublico,
        coletor: Coletor,
        relogio: Callable[[], datetime],
    ) -> None:
        self.limites = limites = configuracao.limites
        self._site = urlsplit(configuracao.endereco_publico)
        self._proxies = configuracao.proxies
        self._engine, self._referencias, self._selo = engine, referencias, selo
        self._relogio = relogio
        self._por_ip = Contagem(limites.visitas_por_ip, limites.janela)
        self._por_link = Contagem(limites.visitas_por_link, limites.janela)
        self._toques = Contagem(limites.toques_por_link, limites.janela)
        self._bloqueios = Serie(
            "bloqueio_em_serie", limites.bloqueios_ate_alertar, limites.janela, coletor
        )
        self._falhas = Serie("pagina_falhando", 1, limites.janela, coletor)
        self._fila = Vagas(FILA, FILA_POR_IP)
        self._acima = Vagas(ACIMA_DO_LIMITE, 1)
        self._threads = ThreadPoolExecutor(CONEXOES, thread_name_prefix="pagina")
        # Em fila própria: um destino de alerta lento não prende quem abre a página.
        self._avisador = ThreadPoolExecutor(1, thread_name_prefix="pagina-alerta")

    # --- HTTP ------------------------------------------------------------------------------------

    @web.middleware
    async def envolver(
        self, request: web.Request, handler: Callable[[web.Request], Awaitable[web.StreamResponse]]
    ) -> web.StreamResponse:
        """Uma saída só para tudo: cabeçalhos, erro sem detalhe e o span com o modelo da rota.

        Os nomes dos parâmetros são os que o aiohttp usa. `handler` não é chamado: caminho e método
        errados também respondem daqui.
        """
        metodo = request.method if request.method in _METODOS else "_OTHER"
        atributos = {"http.request.method": metodo, "http.route": CAMINHO}
        with iniciar_span("pagina.atender", atributos, raiz=True) as span:
            try:
                resposta = await self._tratar(request)
            except _Barrado:
                self._alertar(self._bloqueios)
                resposta = _simples(429, "Muitas visitas seguidas", _MUITAS)
                resposta.headers["Retry-After"] = str(self.limites.segundos_da_janela)
            except _Cheia:
                self._alertar(self._bloqueios)
                if metodo == "POST":  # a recarga seria um GET e apagaria o aviso do toque perdido
                    resposta = _simples(429, *_CHEIA_NO_TOQUE)
                else:
                    segundos = SEGUNDOS_COM_A_FILA_CHEIA
                    resposta = _html(429, tela.simples(*_CHEIA, recarrega=segundos))
                resposta.headers["Retry-After"] = str(SEGUNDOS_COM_A_FILA_CHEIA)
            except web.HTTPException as erro:
                resposta = _erro(erro.status)
            except Exception as erro:  # noqa: BLE001 - o erro pode carregar o link ou o e-mail
                saida.falha("página de pagamento", SEM_CONTA, type(erro).__name__)
                self._alertar(self._falhas)
                resposta = _simples(503, "A página está com problema", _FORA)
            span.definir_atributo("http.response.status_code", resposta.status)
        resposta.headers.update(_CABECALHOS)
        return resposta

    async def _tratar(self, pedido: web.Request) -> web.Response:
        if not self._endereco_certo(pedido):
            return _erro(404)
        recurso = pedido.match_info.route.resource
        if recurso is None or recurso.canonical != CAMINHO:
            exc = pedido.match_info.http_exception
            return _erro(404 if exc is None else exc.status)
        link = pedido.match_info["link"]
        ip = ip_do_visitante(
            pedido.remote, pedido.headers.getall("X-Forwarded-For", []), self._proxies
        )
        barrado = not self._contar_visita(ip, link)  # antes do corpo: o ruim também conta
        if barrado and self._referencias.conta(link) is None:
            raise _Barrado  # sem assinatura nossa não há quem tenha confirmado
        campos = await self._ler_campos(pedido) if pedido.method == "POST" else None
        trabalho = functools.partial(self._no_banco, link, campos, barrado)
        chave = _chave(link) if barrado else ip
        aberta, resposta = await self._na_fila(
            trabalho, self._acima if barrado else self._fila, chave
        )
        if _ja_confirmou(aberta):
            # A página de quem espera se recarrega: não pode gastar o limite do vizinho de IP.
            self._por_ip.devolver(ip)
            self._por_link.devolver(_chave(link))
        if aberta is None:
            return _erro(404)
        if resposta in (_T.REGISTRADO, _T.JA_ESPERANDO):
            # O link já provou a assinatura: o destino é sempre este mesmo endereço.
            return web.Response(status=303, headers={"Location": CAMINHO.format(link=link)})
        status, aviso = (200, None) if resposta is None else _AVISOS[resposta]
        texto = tela.do_pedido(
            aberta,
            agora=self._relogio(),
            aviso=aviso,
            atualizar=self.limites.segundos_entre_atualizacoes if resposta is None else None,
        )
        return _html(status, texto)

    async def _na_fila(
        self,
        trabalho: Callable[[], tuple[PaginaAberta | None, RespostaDoToque | None]],
        vagas: Vagas,
        chave: str,
    ) -> tuple[PaginaAberta | None, RespostaDoToque | None]:
        """Só entra no banco quem cabe. Quem passou do limite tem vagas à parte."""
        if not vagas.entrar(chave):
            raise _Cheia
        futuro = self._threads.submit(trabalho)
        # Solta quando o trabalho acaba, mesmo que o visitante tenha desistido antes.
        futuro.add_done_callback(lambda _: vagas.sair(chave))
        return await asyncio.wrap_future(futuro)

    def _endereco_certo(self, pedido: web.Request) -> bool:
        """Só pelo endereço público, e por HTTPS se é o dele. Só um proxy nosso diz o protocolo."""
        protocolo = "http"
        if e_proxy(ler_ip(pedido.remote), self._proxies):
            protocolo = pedido.headers.get("X-Forwarded-Proto", "").strip().lower()
        certo = self._site.scheme == protocolo
        return certo and pedido.headers.get("Host", "").lower() == self._site.netloc

    async def _ler_campos(self, pedido: web.Request) -> _Campos:
        """O corpo inteiro, sem depender do link: a recusa daqui não diz se ele existe."""
        codificado = "Content-Encoding" in pedido.headers  # o formulário nunca manda
        if codificado or pedido.content_type != "application/x-www-form-urlencoded":
            raise web.HTTPUnsupportedMediaType
        try:
            async with asyncio.timeout(self.limites.segundos_para_o_corpo):
                corpo = await pedido.read()
        except TimeoutError:
            raise web.HTTPRequestTimeout from None
        except web.HTTPException:
            raise
        except Exception:  # noqa: BLE001 - torto ou cortado no meio: a falha é de quem manda
            raise web.HTTPBadRequest from None
        try:
            pares = parse_qsl(
                corpo.decode("ascii"),
                keep_blank_values=True,
                strict_parsing=True,
                errors="strict",
                max_num_fields=3,
            )
        except ValueError:
            raise web.HTTPBadRequest from None
        campos = dict(pares)
        if len(campos) != len(pares) or campos.keys() - {"email"} != _CAMPOS:
            raise web.HTTPBadRequest
        if not all(_NUMERO.fullmatch(campos[nome]) for nome in _CAMPOS):
            raise web.HTTPBadRequest
        return _Campos(
            int(campos["revisao"]), int(campos["versao"]), campos.get("email", "").strip()
        )

    def _alertar(self, serie: Serie) -> None:
        entrega = serie.registrar(self._relogio())
        if entrega is None:
            return

        def entregar() -> None:
            try:
                entrega()
            except Exception as erro:  # noqa: BLE001 - o alerta volta a sair na próxima vez
                saida.falha("alerta da página", SEM_CONTA, type(erro).__name__)

        self._avisador.submit(entregar)

    # --- Limites ---------------------------------------------------------------------------------

    def _contar_visita(self, ip: str, link: str) -> bool:
        """Conta o link como veio, exista ou não: o bloqueio não diz qual deles existe."""
        agora = self._relogio()
        return self._por_ip.usar(ip, agora) and self._por_link.usar(_chave(link), agora)

    # --- Banco -----------------------------------------------------------------------------------

    def _no_banco(
        self, link: str, campos: _Campos | None, barrado: bool
    ) -> tuple[PaginaAberta | None, RespostaDoToque | None]:
        """Lê a página e, com `campos`, deixa o toque. Uma transação curta, só na conta do link."""
        conta = self._referencias.conta(link)
        if conta is None:
            if barrado:
                raise _Barrado
            return None, None
        prazo = timedelta(seconds=self.limites.segundos_do_banco)
        agora = self._relogio()
        with transacao(
            self._engine, conta, somente_leitura=campos is None, tempo_limite=prazo
        ) as tx:
            aberta = ler_pagina(tx, self._referencias, link, agora=agora)
            if barrado and not _ja_confirmou(aberta):
                raise _Barrado
            if aberta is None or campos is None:
                return aberta, None
            if aberta.esperando:  # já há um toque: nada se grava, e o limite não se gasta
                return aberta, _T.JA_ESPERANDO
            pagador = None
            if tela.pede_email(aberta.pagina) and campos.email:
                try:
                    pagador = Pagador(email=campos.email)
                except ValidationError:
                    return aberta, _T.EMAIL_AUSENTE
            chave = _chave(link)
            if not self._toques.usar(chave, agora):
                self._toques.devolver(chave)
                raise _Barrado
            resposta = pedir_confirmacao(
                tx,
                self._referencias,
                self._selo,
                link,
                revisao=campos.revisao,
                versao=campos.versao,
                pagador=pagador,
                agora=agora,
            )
        if resposta is not _T.REGISTRADO:
            self._toques.devolver(chave)
        return (None, None) if resposta is _T.LINK_INVALIDO else (aberta, resposta)


def _ja_confirmou(aberta: PaginaAberta | None) -> bool:
    """Quem confirmou, ou acabou de tocar, sempre vê a resposta e o Pix."""
    return aberta is not None and (
        aberta.esperando or aberta.pagina.estado is not EstadoDoPedido.RASCUNHO
    )


def _chave(link: str) -> str:
    return hashlib.sha256(link.encode("utf-8", "surrogatepass")).hexdigest()


_NADA = (
    "Confira se abriu o link inteiro ou peça outro à loja, na conversa. Não pague nada por aqui."
)
_MUITAS = "Espere alguns minutos e abra o link de novo."
_CHEIA = ("Só um instante", "A página recarrega sozinha.")
_CHEIA_NO_TOQUE = (
    "Seu toque não foi registrado",
    "Espere alguns segundos, abra o link de novo e toque outra vez.",
)
_FORA = (
    "Tente de novo em instantes. Se você já confirmou ou pagou, não repita: abra o link de novo "
    "ou escreva para a loja na conversa."
)


def _erro(status: int) -> web.Response:
    if status == 404:
        return _simples(404, "Este link não abre nenhum pedido", _NADA)
    return _simples(status, "Não deu para continuar", "Abra de novo o link da conversa.")


def _simples(status: int, titulo: str, texto: str) -> web.Response:
    return _html(status, tela.simples(titulo, texto))


def _html(status: int, texto: str) -> web.Response:
    return web.Response(status=status, text=texto, content_type="text/html", charset="utf-8")


def criar_app(pagina: PaginaPublica) -> web.Application:
    app = web.Application(
        client_max_size=pagina.limites.bytes_do_corpo, middlewares=[pagina.envolver]
    )

    async def nunca(pedido: web.Request) -> web.StreamResponse:
        raise AssertionError("quem responde é `envolver`")

    app.router.add_get(CAMINHO, nunca)
    app.router.add_post(CAMINHO, nunca)
    return app
