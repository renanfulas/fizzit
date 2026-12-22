"""Servidor de ensaio exclusivo do consumidor, sem superfícies administrativas."""

import json
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from secrets import token_hex
from threading import Lock
from time import monotonic
from typing import Any

from pydantic import ValidationError

from contracts.privacidade import redigir_cartoes
from evals.packs.gerente.inferencia import Gerar
from evals.packs.gerente.servidor import Transcrever

from .atendimento import AbrirCatalogo, Conversa, Entrada, RegistrarPedido, vitrine
from .leitura import Pergunta

PASTA = Path(__file__).parent
COMUM = PASTA.parent / "gerente"
PRAZO_SESSAO = 1800


def criar_servidor(
    *,
    gerar: Gerar | None = None,
    transcrever: Transcrever | None = None,
    exemplos: tuple[Path, ...] = (),
    porta: int = 0,
    abrir_catalogo: AbrirCatalogo | None = None,
    registrar_pedido: RegistrarPedido | None = None,
    consultar_pedido: Callable[[str], dict[str, object] | None] | None = None,
) -> ThreadingHTTPServer:
    arquivos = {
        "/": (PASTA / "index.html", "text/html"),
        "/novo": (PASTA / "index.html", "text/html"),
        "/vendas.css": (PASTA / "vendas.css", "text/css"),
        "/vendas.js": (PASTA / "vendas.js", "text/javascript"),
        "/voz.js": (COMUM / "voz.js", "text/javascript"),
        "/marca.svg": (COMUM / "marca.svg", "image/svg+xml"),
    }
    sons = []
    if transcrever:
        for i, caminho in enumerate(exemplos):
            extensao = caminho.suffix.lower()
            nome = f"/pedido-{i}{extensao}"
            arquivos[nome] = (caminho, "audio/wav" if extensao == ".wav" else "audio/ogg")
            sons.append(nome)
    sessoes: dict[str, Conversa] = {}
    trava = Lock()
    modelo = Lock()
    microfone = Lock()

    def cardapio() -> list[dict[str, object]]:
        if abrir_catalogo is None:
            return vitrine()
        with abrir_catalogo() as catalogo:
            return vitrine(catalogo)

    def ler(sistema: str, dados: str, esquema: dict[str, object]) -> str:
        if not gerar or not modelo.acquire(blocking=False):
            raise Pergunta("Tente de novo em instantes.")
        try:
            return gerar(sistema, dados, esquema)
        finally:
            modelo.release()

    class Local(BaseHTTPRequestHandler):
        server: ThreadingHTTPServer

        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(15)

        def log_message(self, format: str, *args: Any) -> None:
            pass

        def _permitido(self) -> bool:
            host = f"127.0.0.1:{self.server.server_port}"
            return self.headers.get("Host") == host and (
                self.command == "GET" or self.headers.get("Origin") == "http://" + host
            )

        def _resposta(self, codigo: int, mime: str, conteudo: bytes) -> None:
            self.send_response(codigo)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(conteudo)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
            )
            self.end_headers()
            self.wfile.write(conteudo)

        def _json(self, dados: dict[str, object], codigo: int = 200) -> None:
            self._resposta(codigo, "application/json", json.dumps(dados).encode())

        def do_GET(self) -> None:
            if not self._permitido():
                self._json({}, 403)
            elif self.path == "/cardapio":
                self._json({"cardapio": cardapio()})
            elif self.path == "/retomar":
                self._retomar()
            elif self.path == "/meu-pedido" and consultar_pedido is not None:
                self._pedido(consultar_pedido)
            elif self.path in arquivos:
                arq, tipo = arquivos[self.path]
                self._resposta(200, tipo, arq.read_bytes())
            else:
                self._json({}, 404)

        def do_POST(self) -> None:
            if not self._permitido() or self.path not in ("/iniciar", "/turno", "/audio"):
                self._json({}, 403)
                return
            audio = self.path == "/audio"
            mime = "application/octet-stream" if audio else "application/json"
            if self.headers.get_content_type() != mime or self.headers.get("Transfer-Encoding"):
                self._json({}, 415)
                return
            n = self.headers.get("Content-Length", "")
            if not n.isdecimal() or len(n) > 7 or not 0 < int(n) <= (960000 if audio else 4096):
                self._json({"erro": "Use até 30 segundos de áudio ou uma frase curta."}, 413)
                return
            corpo = self.rfile.read(int(n))
            if len(corpo) != int(n):
                self._json({}, 400)
                return
            if audio:
                self._audio(corpo)
                return
            with trava:
                agora = monotonic()
                for chave, c in tuple(sessoes.items()):
                    if agora - c.ultimo_acesso > PRAZO_SESSAO and not c.trava.locked():
                        del sessoes[chave]
                if self.path == "/iniciar" and corpo != b"{}":
                    self._json({}, 400)
                    return
                if self.path == "/iniciar":
                    if len(sessoes) >= 32:
                        self._json({"erro": "Limite de conversas do ensaio atingido."}, 429)
                        return
                    ident = token_hex(24)
                    sessoes[ident] = Conversa(
                        ler if gerar else None, abrir_catalogo=abrir_catalogo,
                        registrar_pedido=registrar_pedido,
                    )
                    self._json(
                        {
                            "sessao": ident,
                            "cardapio": cardapio(),
                            "livre": bool(gerar),
                            "voz": bool(transcrever),
                            "sons": sons,
                        }
                    )
                    return
                conversa = sessoes.get(self.headers.get("X-Sessao", ""))
            if conversa is None:
                self._json({"erro": "Sessão encerrada. Comece um novo pedido."}, 403)
                return
            try:
                entrada = Entrada.model_validate_json(corpo)
                resposta = conversa.responder(entrada)
            except ValidationError:
                self._json({"erro": "Revise a mensagem. Use somente produtos fictícios."}, 400)
            except ValueError:
                self._json({"erro": "Esta revisão mudou. Confira o pedido atual."}, 409)
            else:
                self._json(resposta)

        def _retomar(self) -> None:
            ident = self.headers.get("X-Sessao", "")
            with trava:
                conversa = sessoes.get(ident)
            try:
                estado = conversa.retomar(PRAZO_SESSAO) if conversa is not None else None
            except ValueError:
                self._json({"erro": "O pedido ainda está sendo conferido."}, 409)
                return
            if estado is None:
                self._json({"erro": "Sessão encerrada. Comece um novo pedido."}, 403)
                return
            self._json(
                {
                    "sessao": ident,
                    "cardapio": estado["cardapio"],
                    "livre": bool(gerar),
                    "voz": bool(transcrever),
                    "sons": sons,
                    "estado": estado,
                }
            )

        def _pedido(self, consultar: Callable[[str], dict[str, object] | None]) -> None:
            with trava:
                conversa = sessoes.get(self.headers.get("X-Sessao", ""))
            if conversa is None:
                self._json({}, 403)
                return
            with conversa.trava:
                ativo = monotonic() - conversa.ultimo_acesso <= PRAZO_SESSAO
                numero = conversa.pedido if ativo else None
            if numero is None:
                self._json({}, 404)
                return
            pedido = consultar(numero)
            self._json(pedido or {}, 200 if pedido else 404)

        def _audio(self, corpo: bytes) -> None:
            if not transcrever or len(corpo) < 8000 or len(corpo) % 2:
                self._json({"erro": "Grave uma frase curta ou escreva o pedido."}, 400)
                return
            if not microfone.acquire(blocking=False):
                self._json({"erro": "Já há um áudio em análise."}, 409)
                return
            try:
                texto = redigir_cartoes(transcrever(corpo).strip())
                if not texto or len(texto) > 360:
                    self._json({"erro": "Não ouvi bem. Pode repetir ou escrever?"}, 422)
                else:
                    self._json({"texto": texto})
            except Exception:
                self._json({"erro": "Não consegui transcrever. Tente por escrito."}, 422)
            finally:
                microfone.release()

    return ThreadingHTTPServer(("127.0.0.1", porta), Local)
