"""Transporte ChannelTransport para Chatwoot Inbox API."""

from __future__ import annotations

import base64
import hashlib
import hmac
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from contracts.canal import (
    CODIGO_CONVERSA_DE_OUTRO_CONTATO,
    CODIGO_CONVERSA_INEXISTENTE,
    CanalDivergente,
    ChannelTransport,
    ChaveDeIdempotenciaReutilizada,
    ConteudoNaoSuportado,
    DeliveryStatus,
    DescricaoDoCanal,
    Envio,
    Recibo,
    RecusadoPeloProvedor,
    ResultadoDesconhecido,
    Texto,
)
from contracts.reconciliacao import (
    ConsultaDeReconciliacao,
    ReconciliadorDeEnvio,
    ResultadoDaReconciliacao,
)

from .client import CAMPO_DO_MARCADOR, ChatwootClient, ErroChatwoot


class TransporteChatwoot(ChannelTransport, ReconciliadorDeEnvio):
    """Transporte por inbox, sempre fixado à conversa gravada no Envio."""

    def __init__(
        self,
        client: ChatwootClient,
        descricao: DescricaoDoCanal,
        *,
        inbox_id: str,
        chave_marcador: bytes,
        marcador_verificado: bool = False,
        relogio: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.client = client
        self._descricao = descricao.model_copy(
            update={
                "capacidades": descricao.capacidades.model_copy(
                    update={
                        "max_botoes": 0,
                        "max_opcoes_lista": 0,
                        "tipos_de_midia": frozenset(),
                        "templates": False,
                        "status_informados": frozenset(),
                    }
                )
            }
        )
        self._inbox_id = inbox_id
        if len(chave_marcador) < 32:
            raise ValueError("chave de marcador deve ter pelo menos 32 bytes")
        self._hmac_key = bytes(chave_marcador)
        self._marcador_verificado = marcador_verificado
        self._relogio = relogio
        self._recibos: dict[str, tuple[str, Recibo]] = {}
        self._locks: dict[str, tuple[threading.Lock, int]] = {}
        self._locks_idempotencia: dict[str, tuple[threading.Lock, int]] = {}
        self._lock_guard = threading.Lock()

    def descrever(self) -> DescricaoDoCanal:
        return self._descricao

    @contextmanager
    def _lock_destinatario(self, ident: str) -> Iterator[None]:
        with self._lock_guard:
            entry = self._locks.get(ident)
            if entry is None:
                entry = (threading.Lock(), 0)
            lock, usos = entry
            self._locks[ident] = (lock, usos + 1)
        try:
            with lock:
                yield
        finally:
            with self._lock_guard:
                lock, usos = self._locks[ident]
                if usos == 1:
                    del self._locks[ident]
                else:
                    self._locks[ident] = (lock, usos - 1)

    @contextmanager
    def _lock_idempotencia(self, chave: str) -> Iterator[None]:
        with self._lock_guard:
            entry = self._locks_idempotencia.get(chave)
            if entry is None:
                entry = (threading.Lock(), 0)
            lock, usos = entry
            self._locks_idempotencia[chave] = (lock, usos + 1)
        try:
            with lock:
                yield
        finally:
            with self._lock_guard:
                lock, usos = self._locks_idempotencia[chave]
                if usos == 1:
                    del self._locks_idempotencia[chave]
                else:
                    self._locks_idempotencia[chave] = (lock, usos - 1)

    def _marcador(self, chave: str) -> str:
        """Marcador opaco da chave de idempotência; vai em ``content_attributes`` da mensagem."""
        digest = hmac.new(self._hmac_key, chave.encode(), hashlib.sha256).digest()
        return "fz-" + base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

    @staticmethod
    def _conteudo(envio: Envio) -> str:
        if not isinstance(envio.conteudo, Texto):
            raise ConteudoNaoSuportado("conteudo-nao-suportado")
        return envio.conteudo.corpo

    def _conferir_conversa(self, envio: Envio) -> None:
        conversa = envio.conversa
        if conversa is None:
            raise RecusadoPeloProvedor(CODIGO_CONVERSA_INEXISTENTE, definitivo=True)
        if (
            conversa.canal != self._descricao.canal
            or envio.destinatario.canal != self._descricao.canal
        ):
            raise CanalDivergente("conversa ou destinatário de outro canal")
        try:
            data = self.client.obter_conversa(conversa.id)
        except ErroChatwoot as exc:
            if exc.status == 404:
                raise RecusadoPeloProvedor(CODIGO_CONVERSA_INEXISTENTE, definitivo=True) from None
            raise RecusadoPeloProvedor("conferencia-indisponivel", definitivo=False) from None
        if not isinstance(data, dict):
            raise RecusadoPeloProvedor("conferencia-indeterminada", definitivo=False)
        raw_meta = data.get("meta")
        meta = raw_meta if isinstance(raw_meta, dict) else {}
        raw_sender = meta.get("sender")
        sender = raw_sender if isinstance(raw_sender, dict) else {}
        contact_id = str(sender.get("id", ""))
        inbox_id = str(data.get("inbox_id", ""))
        expected_inbox = self._inbox_id
        if not data or not contact_id or not inbox_id:
            raise RecusadoPeloProvedor("conferencia-indeterminada", definitivo=False)
        if contact_id != envio.destinatario.id_no_canal or inbox_id != expected_inbox:
            raise RecusadoPeloProvedor(CODIGO_CONVERSA_DE_OUTRO_CONTATO, definitivo=True)
    def enviar(self, envio: Envio) -> Recibo:
        if envio.destinatario.canal != self._descricao.canal:
            raise CanalDivergente("destinatário de outro canal")
        chave = str(envio.chave_idempotencia)
        impressao = self._impressao(envio)
        anterior = self._recibos.get(chave)
        if anterior:
            if anterior[0] != impressao:
                raise ChaveDeIdempotenciaReutilizada("chave reutilizada com outro envio")
            return anterior[1]
        with self._lock_idempotencia(chave):
            anterior = self._recibos.get(chave)
            if anterior:
                if anterior[0] != impressao:
                    raise ChaveDeIdempotenciaReutilizada("chave reutilizada com outro envio")
                return anterior[1]
            conteudo = self._conteudo(envio)
            self._descricao.capacidades.conferir_envio(envio, self._relogio())
            with self._lock_destinatario(envio.destinatario.id_no_canal):
                self._conferir_conversa(envio)
                conversa = envio.conversa
                if conversa is None:
                    raise RecusadoPeloProvedor(CODIGO_CONVERSA_INEXISTENTE, definitivo=True)
                try:
                    data = self.client.criar_mensagem(conversa.id, conteudo, self._marcador(chave))
                except ErroChatwoot:
                    # A documentação do POST lista alguns estados, mas não prova não admissão.
                    # Falhar fechado: só a conferência prévia pode recusar sem ambiguidade.
                    raise ResultadoDesconhecido("resultado do envio desconhecido") from None
                raw_id = data.get("id")
                if not isinstance(raw_id, (str, int)) or isinstance(raw_id, bool):
                    raise ResultadoDesconhecido("resposta de envio sem id confiável")
                id_externo = str(raw_id)
                if not id_externo.isascii() or not id_externo.isdigit() or len(id_externo) > 8:
                    raise ResultadoDesconhecido("id de recibo fora do formato opaco curto")
                recibo = Recibo(
                    chave_idempotencia=envio.chave_idempotencia,
                    canal=envio.destinatario.canal,
                    id_externo=id_externo,
                    status=DeliveryStatus.ENVIADA,
                    atualizado_em=self._relogio().astimezone(UTC),
                )
                self._recibos[chave] = (impressao, recibo)
                return recibo

    @staticmethod
    def _impressao(envio: Envio) -> str:
        serializado = envio.model_dump_json(exclude_none=False).encode()
        return hashlib.sha256(serializado).hexdigest()

    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        if (
            consulta.canal != self._descricao.canal
            or consulta.tenant_id != self._descricao.canal.tenant_id
        ):
            raise CanalDivergente("consulta de outra conta ou canal")
        if not self._marcador_verificado or consulta.conversa is None:
            return ResultadoDaReconciliacao.indeterminado()
        if consulta.conversa.canal != self._descricao.canal:
            return ResultadoDaReconciliacao.indeterminado()
        marcador = self._marcador(str(consulta.chave_idempotencia))
        try:
            if not self._conversa_na_inbox_configurada(consulta.conversa.id):
                return ResultadoDaReconciliacao.indeterminado()
            cursor: int | None = None
            seen: set[int] = set()
            found: list[str] = []
            pages: list[tuple[int | None, tuple[tuple[int, str | None], ...]]] = []
            for _ in range(100):
                page = self.client.listar_mensagens(consulta.conversa.id, before=cursor)
                parsed = self._parsear_pagina(page, cursor)
                if parsed is None:
                    return ResultadoDaReconciliacao.indeterminado()
                pages.append((cursor, parsed))
                found += [str(message_id) for message_id, lido in parsed if lido == marcador]
                if len(parsed) < 20:
                    break
                next_cursor = min(message_id for message_id, _ in parsed)
                if next_cursor in seen:
                    return ResultadoDaReconciliacao.indeterminado()
                seen.add(next_cursor)
                cursor = next_cursor
            else:
                return ResultadoDaReconciliacao.indeterminado()

            # Chatwoot não oferece snapshot de leitura. Releia cada página pelos mesmos IDs e
            # aceite somente se a sequência observada permanecer igual; qualquer movimento falha
            # fechado. Isto detecta mudanças observáveis, sem alegar consistência transacional.
            for page_cursor, original in pages:
                repeated = self.client.listar_mensagens(consulta.conversa.id, before=page_cursor)
                parsed = self._parsear_pagina(repeated, page_cursor)
                if parsed is None or parsed != original:
                    return ResultadoDaReconciliacao.indeterminado()
            if not self._conversa_na_inbox_configurada(consulta.conversa.id):
                return ResultadoDaReconciliacao.indeterminado()
            if len(found) != 1:
                return ResultadoDaReconciliacao.indeterminado()
            id_externo = found[0]
            if not id_externo.isascii() or not id_externo.isdigit() or len(id_externo) > 8:
                return ResultadoDaReconciliacao.indeterminado()
            return ResultadoDaReconciliacao.efetivado(found[0])
        except Exception:
            return ResultadoDaReconciliacao.indeterminado()

    def _conversa_na_inbox_configurada(self, conversation_id: str) -> bool:
        data = self.client.obter_conversa(conversation_id)
        return isinstance(data, dict) and str(data.get("inbox_id", "")) == self._inbox_id

    @staticmethod
    def _parsear_pagina(
        page: dict[str, Any], cursor: int | None
    ) -> tuple[tuple[int, str | None], ...] | None:
        """``(id, marcador)`` de cada mensagem, ou ``None`` se a página não é confiável.

        O ``source_id`` fica de fora: o Chatwoot grava ali o id do canal quando a entrega
        termina, e isso não é mudança na lista de mensagens.
        """
        payload = page.get("payload")
        if not isinstance(payload, list) or len(payload) > 20:
            return None
        lidas: list[tuple[int, str | None]] = []
        ids: set[int] = set()
        for item in payload:
            if not isinstance(item, dict):
                return None
            message_id = item.get("id")
            atributos = item.get("content_attributes")
            if atributos is None:
                atributos = {}
            if not isinstance(atributos, dict):
                return None
            marcador = atributos.get(CAMPO_DO_MARCADOR)
            if (
                type(message_id) is not int
                or message_id <= 0
                or (cursor is not None and message_id >= cursor)
                or message_id in ids
                or (marcador is not None and not isinstance(marcador, str))
            ):
                return None
            ids.add(message_id)
            lidas.append((message_id, marcador))
        return tuple(lidas)

