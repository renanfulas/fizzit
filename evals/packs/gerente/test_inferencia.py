import secrets
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from . import inferencia

DISPOSITIVOS = {
    "CUDA_VISIBLE_DEVICES": "0",
    "HIP_VISIBLE_DEVICES": "1",
    "ROCR_VISIBLE_DEVICES": "2",
    "GGML_VK_VISIBLE_DEVICES": "3",
}
SISTEMA = {"SYSTEMROOT": "sistema", "TEMP": "temp", "TMP": "tmp", "TMPDIR": "tmpdir"}


@pytest.mark.parametrize(
    "permitidas",
    [{}, {**SISTEMA, **DISPOSITIVOS}, dict.fromkeys(DISPOSITIVOS, "")],
    ids=["sem-ambiente", "com-restricoes", "restricoes-vazias"],
)
def test_motor_limita_o_ambiente_do_filho(
    monkeypatch: pytest.MonkeyPatch, permitidas: dict[str, str]
) -> None:
    pai = permitidas.copy()
    if pai:
        pai.update(
            VARIAVEL_FICTICIA="privada",
            LLAMA_ARG_HOST="host-ficticio",
            LLAMA_ARG_PORT="1234",
            LLAMA_API_KEY="chave-anterior-ficticia",
        )
    original = pai.copy()
    chave = "chave-efemera-ficticia"
    abrir = Mock(side_effect=OSError("partida simulada"))
    monkeypatch.setattr(inferencia, "os", SimpleNamespace(environ=pai))
    monkeypatch.setattr(inferencia, "_porta", lambda: 12345)
    monkeypatch.setattr(secrets, "token_urlsafe", lambda _: chave)
    monkeypatch.setattr(subprocess, "Popen", abrir)

    with (
        pytest.raises(OSError, match="partida simulada"),
        inferencia.motor(Path(__file__), Path(__file__)),
    ):
        pytest.fail("O motor não deve iniciar.")

    assert pai == original
    assert abrir.call_args.kwargs["env"] == {**permitidas, "LLAMA_API_KEY": chave}
    argumentos = abrir.call_args.args[0]
    assert all(chave not in arg and "chave-anterior-ficticia" not in arg for arg in argumentos)
