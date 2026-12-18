"""Transporte ChannelTransport para Chatwoot Inbox API."""

from __future__ import annotations

import hashlib
import hmac
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, cast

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
from contracts.fakes.canal import casos_de_contrato as casos_canal
from contracts.fakes.reconciliacao import casos_de_contrato as casos_reconciliacao
from contracts.reconciliacao import (
    ConsultaDeReconciliacao,
    ReconciliadorDeEnvio,
    ResultadoDaReconciliacao,
)

from .client import ChatwootClient, ErroChatwoot


class TransporteChatwoot(ChannelTransport, ReconciliadorDeEnvio):
    """Transporte por inbox, sempre fixado à conversa gravada no Envio."""

    def __init__(
        self,
        client: ChatwootClient,
        descricao: DescricaoDoCanal,
        *,
        inbox_id: str,
        chave_marcador: bytes,
        cache_positivo_segundos: int = 120,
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
        self._cache_segundos = cache_positivo_segundos
        self._marcador_verificado = marcador_verificado
        self._relogio = relogio
        self._cache: dict[tuple[str, str], tuple[float, bool, str]] = {}
        self._recibos: dict[str, tuple[str | None, Recibo]] = {}
        self._desconhecidos: dict[str, str] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._lock_guard = threading.Lock()

    def descrever(self) -> DescricaoDoCanal:
        return self._descricao

    def invalidar_cache(self) -> None:
        """Descarta conferências positivas e negativas, por exemplo após restaurar o Chatwoot."""
        with self._lock_guard:
            self._cache.clear()

    def _lock_destinatario(self, ident: str) -> threading.Lock:
        with self._lock_guard:
            return self._locks.setdefault(ident, threading.Lock())

    def _source_id(self, envio: Envio) -> str:
        digest = hmac.new(
            self._hmac_key, str(envio.chave_idempotencia).encode(), hashlib.sha256
        ).hexdigest()
        return "fz-" + digest[:40]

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
        key = (conversa.id, envio.destinatario.id_no_canal)
        now = datetime.now(UTC).timestamp()
        with self._lock_guard:
            cached = self._cache.get(key)
        if cached and now - cached[0] < self._cache_segundos:
            if not cached[2]:
                raise RecusadoPeloProvedor(CODIGO_CONVERSA_INEXISTENTE, definitivo=True)
            return
        try:
            data = self.client.obter_conversa(conversa.id)
        except ErroChatwoot as exc:
            if exc.status == 404:
                with self._lock_guard:
                    self._cache[key] = (now, False, "")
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
        with self._lock_guard:
            self._cache[key] = (now, True, contact_id)

    def enviar(self, envio: Envio) -> Recibo:
        if envio.destinatario.canal != self._descricao.canal:
            raise CanalDivergente("destinatário de outro canal")
        conteudo = self._conteudo(envio)
        self._descricao.capacidades.conferir_envio(envio, self._relogio())
        chave = str(envio.chave_idempotencia)
        impressao = self._impressao(envio)
        anterior = self._recibos.get(chave)
        if anterior:
            if anterior[0] is not None and anterior[0] != impressao:
                raise ChaveDeIdempotenciaReutilizada("chave reutilizada com outro envio")
            return anterior[1]
        with self._lock_destinatario(envio.destinatario.id_no_canal):
            anterior = self._recibos.get(chave)
            if anterior:
                if anterior[0] is not None and anterior[0] != impressao:
                    raise ChaveDeIdempotenciaReutilizada("chave reutilizada com outro envio")
                return anterior[1]
            desconhecido = self._desconhecidos.get(chave)
            if desconhecido is not None:
                if desconhecido != impressao:
                    raise ChaveDeIdempotenciaReutilizada("chave reutilizada com outro envio")
                raise ResultadoDesconhecido("envio anterior ainda exige reconciliação")
            self._conferir_conversa(envio)
            conversa = envio.conversa
            if conversa is None:
                raise RecusadoPeloProvedor(CODIGO_CONVERSA_INEXISTENTE, definitivo=True)
            try:
                data = self.client.criar_mensagem(conversa.id, conteudo, self._source_id(envio))
            except ErroChatwoot as exc:
                if exc.definitiva:
                    raise RecusadoPeloProvedor("chatwoot-recusa", definitivo=True) from None
                if exc.status == 429:
                    raise RecusadoPeloProvedor(
                        "chatwoot-limite-temporario", definitivo=False
                    ) from None
                self._desconhecidos[chave] = impressao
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
                payload, fingerprint = parsed
                pages.append((cursor, fingerprint))
                for item in payload:
                    if item.get("source_id") == self._source_id_from_key(consulta):
                        found.append(str(item["id"]))
                if not payload or len(payload) < 20:
                    break
                next_cursor = min(item["id"] for item in payload)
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
                if parsed is None or parsed[1] != original:
                    return ResultadoDaReconciliacao.indeterminado()
            if not self._conversa_na_inbox_configurada(consulta.conversa.id):
                return ResultadoDaReconciliacao.indeterminado()
            if len(found) != 1:
                return ResultadoDaReconciliacao.indeterminado()
            id_externo = found[0]
            if not id_externo.isascii() or not id_externo.isdigit() or len(id_externo) > 8:
                return ResultadoDaReconciliacao.indeterminado()
            chave = str(consulta.chave_idempotencia)
            recibo = Recibo(
                chave_idempotencia=consulta.chave_idempotencia,
                canal=consulta.canal,
                id_externo=id_externo,
                status=DeliveryStatus.ENVIADA,
                atualizado_em=self._relogio().astimezone(UTC),
            )
            self._recibos[chave] = (self._desconhecidos.get(chave), recibo)
            self._desconhecidos.pop(chave, None)
            return ResultadoDaReconciliacao.efetivado(found[0])
        except Exception:
            return ResultadoDaReconciliacao.indeterminado()

    def _conversa_na_inbox_configurada(self, conversation_id: str) -> bool:
        data = self.client.obter_conversa(conversation_id)
        return isinstance(data, dict) and str(data.get("inbox_id", "")) == self._inbox_id

    @staticmethod
    def _parsear_pagina(
        page: dict[str, Any], cursor: int | None
    ) -> tuple[list[dict[str, Any]], tuple[tuple[int, str | None], ...]] | None:
        payload = page.get("payload")
        if not isinstance(payload, list) or len(payload) > 20:
            return None
        fingerprint: list[tuple[int, str | None]] = []
        ids: set[int] = set()
        for item in payload:
            if not isinstance(item, dict):
                return None
            message_id = item.get("id")
            source_id = item.get("source_id")
            if (
                type(message_id) is not int
                or message_id <= 0
                or (cursor is not None and message_id >= cursor)
                or message_id in ids
                or (source_id is not None and not isinstance(source_id, str))
            ):
                return None
            ids.add(message_id)
            fingerprint.append((message_id, source_id))
        return payload, tuple(fingerprint)

    def _source_id_from_key(self, consulta: ConsultaDeReconciliacao) -> str:
        digest = hmac.new(
            self._hmac_key, str(consulta.chave_idempotencia).encode(), hashlib.sha256
        ).hexdigest()
        return "fz-" + digest[:40]

    def casos_de_contrato(self) -> list[Any]:
        def duplicar_mensagem(impl: Any, envio: Envio) -> None:
            conversa = envio.conversa
            if conversa is None:
                raise ValueError("caso de contrato exige Envio.conversa")
            cast(Any, impl.client).duplicar_mensagem(conversa.id, impl._source_id(envio))

        return casos_canal(
            relogio=self._relogio,
            conversa="conversa-ficticia-0001",
            outra_conversa="conversa-ficticia-0002",
            conversas_alheias=("conversa-alheia-0001", "conversa-ficticia-0003"),
            provocar_recusa_transitoria=lambda impl: setattr(
                impl.client, "post_error", ErroChatwoot(429)
            ),
        ) + casos_reconciliacao(
            conversa="conversa-ficticia-0001",
            relogio=self._relogio,
            provocar_falha_de_leitura=lambda impl: cast(
                Any, impl.client
            ).programar_falha_de_leitura(),
            provocar_duplicata=duplicar_mensagem,
            provocar_marcador_sobrescrito=lambda impl, id_externo: cast(
                Any, impl.client
            ).sobrescrever_marcador(str(id_externo)),
            provocar_nova_conversa=lambda impl: cast(Any, impl.client).abrir_conversa(),
            conversas_de_outra_inbox=("conversa-alheia-0001",),
        )
