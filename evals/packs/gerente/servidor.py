"""Adaptador HTTP efêmero e exclusivo do ensaio, limitado ao computador local."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
from pathlib import Path
from threading import Lock
from typing import Any

from pydantic import ValidationError

from contracts.privacidade import redigir_cartoes

from .conversa import Conversa, Fala
from .fala import Item, interpretar
from .inferencia import Gerar
from .livre import Duvida, Indisponivel, interpretar_livre
from .loja import Ensaio, Pedido
from .pausa import Marcacao, interpretar_ingrediente
from .planilha import LIMITE_CSV, Colunas, colunas_csv, ler_csv

PASTA = Path(__file__).parent
ARQUIVOS = {
    "/conversa": (PASTA / "conversa.html", "text/html"),
    "/conversa.js": (PASTA / "conversa.js", "text/javascript"),
    "/conversa.css": (PASTA / "conversa.css", "text/css"),
    "/marca.svg": (PASTA / "marca.svg", "image/svg+xml"),
    "/": (PASTA / "index.html", "text/html"),
    "/app.js": (PASTA / "app.js", "text/javascript"),
    "/pausa.js": (PASTA / "pausa.js", "text/javascript"),
    "/voz.js": (PASTA / "voz.js", "text/javascript"),
    "/estilos.css": (PASTA / "estilos.css", "text/css"),
    "/revisao.js": (PASTA.parent / "revisao_cardapio" / "revisao.js", "text/javascript"),
}
type Transcrever = Callable[[bytes], str]
type PaginaLocal = tuple[str, str | Callable[[], str]]


@dataclass(frozen=True)
class PainelPedidos:
    pasta: Path
    estado: Callable[[], dict[str, object]]
    decidir: Callable[[bytes], dict[str, object]]


class _Servidor(ThreadingHTTPServer):
    # No Windows, reusar o endereço deixa um segundo servidor tomar a mesma porta.
    allow_reuse_address = sys.platform != "win32"


def reconhecedor(pasta: Path, *, contexto: str | None = None) -> Transcrever:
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
            initial_prompt=contexto
            or (
                "Cardápio. Torta pequena, torta grande, café coado, suco de laranja, pão de queijo."
            ),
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
    trava_loja: Lock | None = None,
    pedidos: PainelPedidos | None = None,
    paginas: Mapping[str, PaginaLocal] | None = None,
) -> ThreadingHTTPServer:
    trava = trava_loja if trava_loja is not None else Lock()
    voz = Lock()
    modelo = Lock()
    sons = (
        {f"/exemplo-{i}{p.suffix.lower()}": p for i, p in enumerate(exemplos)}
        if transcrever
        else {}
    )
    arquivos = dict(ARQUIVOS)
    if loja.papel == "gerente":
        lotes = PASTA.parent / "estoque_validade"
        arquivos.update(
            {
                "/planilha": (PASTA / "planilha.html", "text/html"),
                "/planilha.js": (PASTA / "planilha.js", "text/javascript"),
                "/planilha.css": (PASTA / "planilha.css", "text/css"),
                "/modelo-cardapio.csv": (PASTA / "modelo-cardapio.csv", "text/csv"),
                "/lotes": (lotes / "index.html", "text/html"),
                "/estilos-lotes.css": (lotes / "estilos-lotes.css", "text/css"),
                "/gerente/voz.js": (PASTA / "voz.js", "text/javascript"),
                "/validade.js": (lotes / "validade.js", "text/javascript"),
                "/compras.js": (lotes / "compras.js", "text/javascript"),
                "/campanha.js": (lotes / "campanha.js", "text/javascript"),
                "/fala.js": (lotes / "fala.js", "text/javascript"),
                "/tela.js": (lotes / "tela.js", "text/javascript"),
                "/voz-estoque.js": (lotes / "voz-estoque.js", "text/javascript"),
            }
        )
    if pedidos is not None and loja.papel == "gerente":
        arquivos.update(
            {
                "/pedidos": (pedidos.pasta / "pedidos.html", "text/html"),
                "/pedidos.js": (pedidos.pasta / "pedidos.js", "text/javascript"),
                "/pedidos.css": (pedidos.pasta / "pedidos.css", "text/css"),
            }
        )

    def fotografia() -> dict[str, object]:
        return {
            **loja.estado(),
            "voz": bool(transcrever),
            "sons": list(sons),
            "livre": bool(gerar and loja.papel == "gerente"),
        }

    def ler(texto: str, itens: tuple[Item, ...]) -> tuple[Item, ...]:
        com_ingrediente = interpretar_ingrediente(texto, itens)
        if com_ingrediente:
            return com_ingrediente
        if not gerar:
            return interpretar(texto, itens)
        if not modelo.acquire(blocking=False):
            raise Duvida("Há outra fala em análise. Aguarde um instante.")
        try:
            return interpretar_livre(texto, itens, gerar)
        finally:
            modelo.release()

    conversa = Conversa(loja, trava, ler)

    def processar(pedido: Pedido) -> dict[str, object]:
        # O modelo nunca recebe o objeto da loja nem impede outra aba de decidir.
        with trava:
            if not gerar or pedido.acao != "revisar" or pedido.simples or loja.papel != "gerente":
                return {**loja.executar(pedido), "estado": fotografia()}
            versao, itens = loja.versao, loja.itens
        novos = ler(pedido.texto, itens)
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
            elif self.path == "/conversa/atual":
                atual = conversa.atual()
                self._json(
                    {
                        "gerente": loja.papel == "gerente",
                        "voz": bool(transcrever and loja.papel == "gerente"),
                        "sons": list(sons) if loja.papel == "gerente" else [],
                        "livre": bool(gerar and loja.papel == "gerente"),
                        "pedidos": bool(pedidos and loja.papel == "gerente"),
                        "menu": atual.model_dump(exclude_none=True) if atual else None,
                    }
                )
            elif self.path == "/pausas" and loja.papel == "gerente":
                with trava:
                    dados = loja.pausas.estado()
                self._json(dados)
            elif self.path == "/pedidos/estado" and pedidos and loja.papel == "gerente":
                self._json(pedidos.estado())
            elif self.path in arquivos:
                arquivo, tipo = arquivos[self.path]
                self._responder(200, tipo + "; charset=utf-8", arquivo.read_bytes())
            elif paginas and self.path in paginas and loja.papel == "gerente":
                tipo, conteudo = paginas[self.path]
                texto = conteudo() if callable(conteudo) else conteudo
                self._responder(200, tipo + "; charset=utf-8", texto.encode("utf-8"))
            elif self.path in sons:
                mime = "audio/wav" if self.path.endswith(".wav") else "audio/ogg"
                self._responder(200, mime, sons[self.path].read_bytes())
            else:
                self._json({}, 404)

        def do_POST(self) -> None:
            if not self._permitido() or self.path not in (
                "/acao",
                "/audio",
                "/conversa",
                "/pedidos/decisao",
                "/planilha/revisar",
                "/planilha/colunas",
                "/pausas",
            ):
                self._json({}, 403)
                return
            audio = self.path == "/audio"
            planilha = self.path in {"/planilha/colunas", "/planilha/revisar"}
            if planilha and loja.papel != "gerente":
                self._json({}, 403)
                return
            tipo = "text/csv" if planilha else "application/json"
            if audio:
                tipo = "application/octet-stream"
            if self.headers.get_content_type() != tipo or self.headers.get("Transfer-Encoding"):
                self._json({}, 415)
                return
            tamanho = self.headers.get("Content-Length", "")
            if (
                not tamanho.isdecimal()
                or len(tamanho) > 7
                or not 0 < int(tamanho) <= (960000 if audio else LIMITE_CSV if planilha else 4096)
            ):
                erro = (
                    "Use uma planilha de até 64 KB."
                    if planilha
                    else "Confira o tamanho da mensagem."
                )
                self._json({"erro": erro}, 413)
                return
            corpo = self.rfile.read(int(tamanho))
            if len(corpo) != int(tamanho):
                self._json({}, 400)
            elif audio:
                self._audio(corpo)
            elif planilha:
                self._planilha(corpo)
            elif self.path == "/pedidos/decisao":
                if pedidos is None or loja.papel != "gerente":
                    self._json({}, 403)
                    return
                try:
                    resposta_pedido = pedidos.decidir(corpo)
                except ValidationError:
                    self._json({"erro": "Confira a decisão do pedido."}, 400)
                except ValueError as erro:
                    self._json({"erro": str(erro)}, 409)
                else:
                    self._json(resposta_pedido)
            elif self.path == "/pausas":
                if loja.papel != "gerente":
                    self._json({}, 403)
                    return
                try:
                    marcacao = Marcacao.model_validate_json(corpo)
                    with trava:
                        loja.pausas.marcar(marcacao)
                        listas = loja.pausas.estado()
                except ValidationError:
                    self._json({"erro": "Confira a marcação."}, 400)
                except ValueError as erro:
                    self._json({"erro": str(erro)}, 409)
                else:
                    self._json(listas)
            elif self.path == "/conversa":
                if loja.papel != "gerente":
                    self._json({}, 403)
                    return
                try:
                    entrada = Fala.model_validate_json(corpo)
                    resposta = conversa.responder(entrada)
                except ValidationError:
                    self._json({"erro": "Confira a mensagem. Use somente dados fictícios."}, 400)
                except ValueError:
                    self._json({"erro": "Confira a conversa e tente novamente."}, 409)
                else:
                    self._json(resposta.model_dump(exclude_none=True))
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

        def _planilha(self, corpo: bytes) -> None:
            try:
                if self.path == "/planilha/colunas":
                    self._json(colunas_csv(corpo))
                    return
                mapeamento = self.headers.get("X-Colunas", "")
                if len(mapeamento) > 300:
                    raise ValueError("Confira as colunas selecionadas.")
                colunas = Colunas.model_validate_json(mapeamento) if mapeamento else None
                itens = ler_csv(corpo, colunas)
                with trava:
                    dados = {**loja.importar_planilha(itens), "estado": fotografia()}
            except ValidationError:
                self._json({"erro": "Selecione uma coluna diferente para cada campo."}, 422)
            except ValueError as erro:
                self._json({"erro": str(erro)}, 422)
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

    return _Servidor(("127.0.0.1", porta), Local)
