"""Adaptador HTTP efêmero e exclusivo do ensaio, limitado ao computador local."""

import json
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
from pathlib import Path
from threading import Lock
from typing import Any

from pydantic import ValidationError

from contracts.privacidade import redigir_cartoes

from .inferencia import Gerar
from .livre import Duvida, Indisponivel, interpretar_livre
from .loja import Ensaio, Pedido

PASTA = Path(__file__).parent
ARQUIVOS = {
    "/marca.svg": (PASTA / "marca.svg", "image/svg+xml"),
    "/": (PASTA / "index.html", "text/html"),
    "/app.js": (PASTA / "app.js", "text/javascript"),
    "/voz.js": (PASTA / "voz.js", "text/javascript"),
    "/estilos.css": (PASTA / "estilos.css", "text/css"),
    "/revisao.js": (PASTA.parent / "revisao_cardapio" / "revisao.js", "text/javascript"),
}
type Transcrever = Callable[[bytes], str]


def reconhecedor(pasta: Path) -> Transcrever:
    """Carregamento opcional. Sem baixar modelos e sem mandar áudio para fora."""
    np = import_module("numpy")
    modelo = import_module("faster_whisper").WhisperModel(
        str(pasta.resolve(strict=True)),
        device="cpu",
        compute_type="int8",
        cpu_threads=4,
        local_files_only=True,
    )

    def ler(pcm: bytes) -> str:
        sinal = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
        if float(np.max(np.abs(sinal))) < 0.01:
            return ""
        segmentos, _ = modelo.transcribe(
            sinal,
            language="pt",
            beam_size=3,
            initial_prompt="Cardápio. Torta pequena, torta grande, café coado, "
            "suco de laranja, pão de queijo.",
        )
        return " ".join(s.text.strip() for s in segmentos if s.no_speech_prob < 0.65)

    return ler


def criar_servidor(
    loja: Ensaio,
    *,
    porta: int = 0,
    gerar: Gerar | None = None,
    transcrever: Transcrever | None = None,
    exemplos: tuple[Path, ...] = (),
) -> ThreadingHTTPServer:
    trava = Lock()
    voz = Lock()
    modelo = Lock()
    sons = {f"/exemplo-{i}.wav": p for i, p in enumerate(exemplos)} if transcrever else {}

    def fotografia() -> dict[str, object]:
        return {
            **loja.estado(),
            "voz": bool(transcrever),
            "sons": list(sons),
            "livre": bool(gerar and loja.papel == "gerente"),
        }

    def processar(pedido: Pedido) -> dict[str, object]:
        # O modelo nunca recebe o objeto da loja nem impede outra aba de decidir.
        with trava:
            if not gerar or pedido.acao != "revisar" or pedido.simples or loja.papel != "gerente":
                return {**loja.executar(pedido), "estado": fotografia()}
            versao, itens = loja.versao, loja.itens
        if not modelo.acquire(blocking=False):
            raise Duvida("Há outra fala em análise. Aguarde um instante.")
        try:
            novos = interpretar_livre(pedido.texto, itens, gerar)
        finally:
            modelo.release()
        with trava:
            if loja.versao != versao:
                raise ValueError("O cardápio mudou durante a leitura. Confira e tente novamente.")
            return {**loja.executar(pedido, interpretados=novos), "estado": fotografia()}

    class Local(BaseHTTPRequestHandler):
        server: ThreadingHTTPServer

        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(15)

        def log_message(self, format: str, *args: Any) -> None:
            # Caminho, erros de entrada e transcrição não entram no terminal.
            pass

        def _responder(self, estado: int, tipo: str, dados: bytes) -> None:
            self.send_response(estado)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(dados)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
            )
            self.end_headers()
            self.wfile.write(dados)

        def _json(self, dados: dict[str, object], estado: int = 200) -> None:
            self._responder(estado, "application/json", json.dumps(dados).encode())

        def _permitido(self) -> bool:
            host = f"127.0.0.1:{self.server.server_port}"
            return self.headers.get("Host") == host and (
                self.command == "GET" or self.headers.get("Origin") == "http://" + host
            )

        def do_GET(self) -> None:
            if not self._permitido():
                self._json({}, 403)
            elif self.path == "/estado":
                with trava:
                    dados = fotografia()
                self._json(dados)
            elif self.path in ARQUIVOS:
                arquivo, tipo = ARQUIVOS[self.path]
                self._responder(200, tipo + "; charset=utf-8", arquivo.read_bytes())
            elif self.path in sons:
                self._responder(200, "audio/wav", sons[self.path].read_bytes())
            else:
                self._json({}, 404)

        def do_POST(self) -> None:
            if not self._permitido() or self.path not in ("/acao", "/audio"):
                self._json({}, 403)
                return
            audio = self.path == "/audio"
            tipo = "application/octet-stream" if audio else "application/json"
            if self.headers.get_content_type() != tipo or self.headers.get("Transfer-Encoding"):
                self._json({}, 415)
                return
            tamanho = self.headers.get("Content-Length", "")
            if (
                not tamanho.isdecimal()
                or len(tamanho) > 7
                or not 0 < int(tamanho) <= (960000 if audio else 4096)
            ):
                self._json({"erro": "Use uma fala de até 30 segundos."}, 413)
                return
            corpo = self.rfile.read(int(tamanho))
            if len(corpo) != int(tamanho):
                self._json({}, 400)
            elif audio:
                self._audio(corpo)
            else:
                try:
                    pedido = Pedido.model_validate_json(corpo)
                    dados = processar(pedido)
                except Duvida as duvida:
                    self._json(duvida.dados, 422)
                except Indisponivel:
                    self._json(
                        {"erro": "Leitura livre indisponível. Tente o modo simples."},
                        503,
                    )
                except ValidationError:
                    self._json({"erro": "Confira os campos da proposta."}, 400)
                except ValueError as erro:
                    self._json({"erro": str(erro)}, 409)
                else:
                    self._json(dados)

        def _audio(self, corpo: bytes) -> None:
            if not transcrever or loja.papel != "gerente":
                self._json({"erro": "Use a entrada de texto nesta sessão."}, 403)
                return
            if len(corpo) < 8000 or len(corpo) % 2:
                self._json({"erro": "Áudio muito curto ou incompleto."}, 400)
                return
            if not voz.acquire(blocking=False):
                self._json({"erro": "Já há um áudio em análise."}, 409)
                return
            try:
                texto = redigir_cartoes(transcrever(corpo).strip())
                if not texto or len(texto) > 360:
                    self._json({"erro": "Tente uma frase curta ou escreva a mudança."}, 422)
                else:
                    self._json({"texto": texto})
            except Exception:
                self._json({"erro": "A transcrição falhou. Você pode digitar a mudança."}, 422)
            finally:
                voz.release()

    return ThreadingHTTPServer(("127.0.0.1", porta), Local)
