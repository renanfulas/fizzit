"""Runtime opcional do ensaio. Um subprocesso local por sessão, sem cliente de nuvem."""

import json
import os
import secrets
import socket
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from pathlib import Path

from pydantic import BaseModel, ConfigDict

type Gerar = Callable[[str, str, dict[str, object]], str]

# Preserve inclusive restrições vazias de GPU. Outras variáveis do terminal podem
# conter credenciais ou mudar a configuração do servidor local.
_AMBIENTE_DO_MOTOR = (
    "SYSTEMROOT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "CUDA_VISIBLE_DEVICES",
    "HIP_VISIBLE_DEVICES",
    "ROCR_VISIBLE_DEVICES",
    "GGML_VK_VISIBLE_DEVICES",
)


class _Resposta(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    content: str
    truncated: bool
    stop_type: str


def _porta() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextmanager
def motor(executavel: Path, pesos: Path, *, camadas_gpu: int = 99) -> Iterator[Gerar]:
    porta = _porta()
    chave = secrets.token_urlsafe(32)
    ambiente = {nome: os.environ[nome] for nome in _AMBIENTE_DO_MOTOR if nome in os.environ}
    # Apenas o processo filho recebe o segredo efêmero. Ele não vai à linha de comando.
    ambiente["LLAMA_API_KEY"] = chave
    args = [
        str(executavel.resolve(strict=True)),
        "--model",
        str(pesos.resolve(strict=True)),
        "--offline",
        "--host",
        "127.0.0.1",
        "--port",
        str(porta),
        "--no-webui",
        "--no-slots",
        "--log-disable",
        "--parallel",
        "1",
        "--ctx-size",
        "4096",
        "--n-gpu-layers",
        str(camadas_gpu),
    ]
    processo = subprocess.Popen(
        args,
        env=ambiente,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
    )

    def requisicao(dados: bytes | None = None) -> bytes:
        if processo.poll() is not None:
            raise OSError("Motor local indisponível.")
        cliente = HTTPConnection("127.0.0.1", porta, timeout=30 if dados else 1)
        try:
            cliente.request(
                "POST" if dados else "GET",
                "/completion" if dados else "/v1/models",
                body=dados,
                headers={"Authorization": "Bearer " + chave, "Content-Type": "application/json"},
            )
            resposta = cliente.getresponse()
            if resposta.status != 200:
                raise OSError("Modelo indisponível.")
            return resposta.read(65536)
        finally:
            cliente.close()

    def gerar(sistema: str, entrada: str, esquema: dict[str, object]) -> str:
        # Formato do Qwen3 Instruct 2507. A entrada é JSON sem marcadores de papel.
        prompt = (
            "<|im_start|>system\n"
            + sistema
            + "<|im_end|>\n<|im_start|>user\n"
            + entrada.replace("<", r"\u003c")
            + "<|im_end|>\n<|im_start|>assistant\n"
        )
        corpo = json.dumps(
            {
                "prompt": prompt,
                "json_schema": esquema,
                "temperature": 0,
                "n_predict": 360,
                "cache_prompt": True,
                "stream": False,
            }
        ).encode()
        resposta = _Resposta.model_validate_json(requisicao(corpo))
        if resposta.truncated or resposta.stop_type not in ("eos", "word"):
            raise ValueError("Resposta incompleta.")
        return resposta.content

    try:
        limite = time.monotonic() + 60
        while time.monotonic() < limite and processo.poll() is None:
            try:
                requisicao()
                break
            except (OSError, HTTPException):
                time.sleep(0.2)
        else:
            raise RuntimeError("Não foi possível iniciar o modelo local.")
        yield gerar
    finally:
        if processo.poll() is None:
            processo.terminate()
            try:
                processo.wait(timeout=5)
            except subprocess.TimeoutExpired:
                processo.kill()
                processo.wait()
