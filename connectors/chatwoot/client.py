"""Cliente síncrono da API Inbox do Chatwoot, sem logs de payload/identificadores."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol, cast
from urllib.parse import urlsplit


class RespostaHTTP(Protocol):
    status: int

    def read(self) -> bytes: ...


class AbrirURL(Protocol):
    def __call__(self, request: urllib.request.Request, timeout: float) -> RespostaHTTP: ...


@dataclass(frozen=True, slots=True)
class ErroChatwoot(Exception):
    status: int | None
    definitiva: bool = False


class ChatwootClient:
    def __init__(
        self,
        base_url: str,
        account_id: str,
        token: str,
        *,
        timeout: float = 5.0,
        abrir: AbrirURL | None = None,
    ) -> None:
        parsed = urlsplit(base_url)
        if parsed.scheme != "https" and not (
            parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        ):
            raise ValueError("Chatwoot exige HTTPS fora de loopback")
        if not parsed.netloc or parsed.username or parsed.password or not token:
            raise ValueError("configuração inválida do cliente Chatwoot")
        self._base = base_url.rstrip("/")
        self._account = urllib.parse.quote(account_id, safe="")
        self._token = token
        self._timeout = timeout
        self._abrir = abrir or self._abrir_url

    @staticmethod
    def _abrir_url(request: urllib.request.Request, timeout: float) -> RespostaHTTP:
        class SemRedirecionamento(urllib.request.HTTPRedirectHandler):
            def redirect_request(
                self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
            ) -> None:
                return None

        opener = urllib.request.build_opener(SemRedirecionamento())
        return cast(RespostaHTTP, opener.open(request, timeout=timeout))

    def _request(self, method: str, path: str, payload: dict[str, object] | None = None) -> Any:
        body = None if payload is None else json.dumps(payload, separators=(",", ":")).encode()
        request = urllib.request.Request(
            f"{self._base}{path}",
            data=body,
            method=method,
            headers={
                "api_access_token": self._token,
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        try:
            response = self._abrir(request, self._timeout)
            try:
                raw = response.read()
                status = response.status
            finally:
                close = getattr(response, "close", None)
                if callable(close):
                    close()
        except urllib.error.HTTPError as error:
            status = error.code
            try:
                error.close()
            finally:
                if status in {400, 401, 403, 404, 422}:
                    raise ErroChatwoot(status, definitiva=True) from None
                raise ErroChatwoot(status) from None
        except (TimeoutError, OSError, urllib.error.URLError):
            raise ErroChatwoot(None) from None
        if status < 200 or status >= 300:
            raise ErroChatwoot(status, definitiva=status in {400, 401, 403, 404, 422})
        try:
            parsed_body = json.loads(raw) if raw else {}
        except (ValueError, UnicodeDecodeError):
            raise ErroChatwoot(status) from None
        if not isinstance(parsed_body, dict):
            raise ErroChatwoot(status) from None
        return parsed_body

    def obter_conversa(self, conversation_id: str) -> dict[str, Any]:
        cid = urllib.parse.quote(conversation_id, safe="")
        data = self._request("GET", f"/api/v1/accounts/{self._account}/conversations/{cid}")
        return data if isinstance(data, dict) else {}

    def criar_mensagem(self, conversation_id: str, content: str, source_id: str) -> dict[str, Any]:
        cid = urllib.parse.quote(conversation_id, safe="")
        data = self._request(
            "POST",
            f"/api/v1/accounts/{self._account}/conversations/{cid}/messages",
            {
                "content": content,
                "message_type": "outgoing",
                "private": False,
                "source_id": source_id,
            },
        )
        return data if isinstance(data, dict) else {}

    def listar_mensagens(
        self, conversation_id: str, *, before: int | None = None
    ) -> dict[str, Any]:
        if before is not None and (type(before) is not int or before <= 0):
            raise ValueError("cursor Chatwoot deve ser um ID inteiro positivo")
        cid = urllib.parse.quote(conversation_id, safe="")
        query = "" if before is None else f"?before={before}"
        data = self._request(
            "GET", f"/api/v1/accounts/{self._account}/conversations/{cid}/messages{query}"
        )
        return data if isinstance(data, dict) else {}
