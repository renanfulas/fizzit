"""Transporte ChannelTransport para Chatwoot Inbox API."""

from __future__ import annotations

import base64
import hashlib
import hmac
import math
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, NamedTuple

from contracts.canal import (
    CODIGO_CONVERSA_DE_OUTRO_CONTATO,
    CODIGO_CONVERSA_INEXISTENTE,
    CODIGO_CONVERSA_MUDOU,
    CanalDivergente,
    ChannelTransport,
    ChaveDeIdempotenciaReutilizada,
    ConteudoNaoSuportado,
    ConversaNoCanal,
    DeliveryStatus,
    DescricaoDoCanal,
    Envio,
    ErroDeCanal,
    ForaDaJanela,
    ModoDeEnvio,
    Recibo,
    RecusadoPeloProvedor,
    ResultadoDesconhecido,
    Texto,
)
from contracts.leitura import AutorDaMensagem, FalhaDeLeitura
from contracts.reconciliacao import (
    ConsultaDeReconciliacao,
    ReconciliadorDeEnvio,
    ResultadoDaReconciliacao,
)
from contracts.status_de_entrega import ConsultaDeStatus, LeitorDeStatusDeEntrega, StatusLido

from .client import (
    CAMPO_DO_MARCADOR,
    ChatwootClient,
    ErroChatwoot,
    Prazo,
    id_legivel,
    tamanho_entregue,
)
from .mensagens import ler_pagina, sem_cadeia
from .status import ler_status_da_mensagem

MENSAGEM_DE_SAIDA = 1
"""``message_type`` de ``outgoing``, como a leitura do Chatwoot o devolve."""

MAX_RECIBOS = 10_000
"""Recibos lembrados por processo. Esquecer é seguro: a idempotência durável é da outbox."""

LIMITE_DO_TEXTO = 4096
"""Maior texto que a API de nuvem do WhatsApp entrega. Pelo Twilio são 1600."""

MAX_PAGINAS_DA_CONFERENCIA = 5
"""Páginas lidas à procura da última vista. Mais que isso só de bot e automática não é conversa."""


@dataclass(slots=True)
class _Vez:
    """Trava de um destinatário ou de uma chave, viva enquanto alguma chamada a usa."""

    lock: threading.Lock = field(default_factory=threading.Lock)
    usos: int = 0
    pode_ter_enviado: bool = False


class _Lida(NamedTuple):
    """O que a reconciliação guarda de cada mensagem lida."""

    id: int
    marcador: str | None
    saiu: bool


# Com um destes, a chamada terminou sem nada sair.
_NADA_SAIU = (
    RecusadoPeloProvedor,
    ConteudoNaoSuportado,
    ForaDaJanela,
    ChaveDeIdempotenciaReutilizada,
)


class TransporteChatwoot(ChannelTransport, ReconciliadorDeEnvio, LeitorDeStatusDeEntrega):
    """Transporte por inbox, sempre fixado à conversa gravada no Envio.

    ``tempo_limite_do_envio`` vale para ``enviar`` inteiro. Esperar a vez, conferir a conversa e
    ver se ela mudou usam no máximo metade dele, para o POST sempre ter a outra metade: POST sem
    tempo vira resultado desconhecido, que custa uma reconciliação. ``tempo_limite_da_leitura``
    vale para ``reconciliar`` inteiro e para ``ler_status``.
    """

    def __init__(
        self,
        client: ChatwootClient,
        descricao: DescricaoDoCanal,
        *,
        inbox_id: str,
        chave_marcador: bytes,
        marcador_verificado: bool = False,
        limite_do_texto: int = LIMITE_DO_TEXTO,
        relogio: Callable[[], datetime] = lambda: datetime.now(UTC),
        tempo_limite_do_envio: float = 5.0,
        tempo_limite_da_leitura: float = 15.0,
        cronometro: Callable[[], float] = time.monotonic,
    ) -> None:
        for limite in (tempo_limite_do_envio, tempo_limite_da_leitura):
            if not math.isfinite(limite) or limite <= 0:
                raise ValueError("tempo-limite do transporte Chatwoot inválido")
        if limite_do_texto <= 0:
            raise ValueError("limite do texto do transporte Chatwoot inválido")
        self.client = client
        self._limite_do_texto = limite_do_texto
        self._descricao = descricao.model_copy(
            update={
                "capacidades": descricao.capacidades.model_copy(
                    update={
                        "max_botoes": 0,
                        "max_opcoes_lista": 0,
                        "tipos_de_midia": frozenset(),
                        "templates": False,
                        "status_informados": frozenset({DeliveryStatus.FALHOU}),
                        "confere_antes_de_enviar": True,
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
        self._tempo_limite_do_envio = tempo_limite_do_envio
        self._tempo_limite_da_leitura = tempo_limite_da_leitura
        self._cronometro = cronometro
        self._recibos: dict[str, tuple[str, Recibo]] = {}
        self._locks: dict[str, _Vez] = {}
        self._locks_idempotencia: dict[str, _Vez] = {}
        self._lock_guard = threading.Lock()

    def descrever(self) -> DescricaoDoCanal:
        return self._descricao

    @contextmanager
    def _exclusivo(
        self,
        locks: dict[str, _Vez],
        ident: str,
        prazo: Prazo,
        ao_vencer: ErroDeCanal,
    ) -> Iterator[_Vez]:
        """Uma chamada por vez para ``ident``; sem a vez dentro do prazo, levanta ``ao_vencer``."""
        with self._lock_guard:
            vez = locks.setdefault(ident, _Vez())
            vez.usos += 1
        obtido = False
        try:
            obtido = vez.lock.acquire(timeout=prazo.resta())
            if not obtido:
                raise ao_vencer
            yield vez
        finally:
            if obtido:
                vez.lock.release()
            with self._lock_guard:
                vez.usos -= 1
                if vez.usos == 0:
                    del locks[ident]

    def _marcador(self, chave: str) -> str:
        """Marcador opaco da chave de idempotência; vai em ``content_attributes`` da mensagem."""
        digest = hmac.new(self._hmac_key, chave.encode(), hashlib.sha256).digest()
        return "fz-" + base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

    def _conteudo(self, envio: Envio) -> str:
        """O texto a enviar. O Chatwoot responde 200 ao que o WhatsApp vai recusar depois."""
        if not isinstance(envio.conteudo, Texto):
            raise ConteudoNaoSuportado("conteudo-nao-suportado")
        if not envio.conteudo.corpo.strip():
            raise ConteudoNaoSuportado("texto-em-branco")
        if tamanho_entregue(envio.conteudo.corpo) > self._limite_do_texto:
            raise RecusadoPeloProvedor("texto-acima-do-limite", definitivo=True)
        return envio.conteudo.corpo

    def _conferir_conversa(self, envio: Envio, prazo: Prazo) -> ConversaNoCanal:
        """A conversa do envio, conferida no Chatwoot; toda recusa daqui é antes de algo sair."""
        conversa = envio.conversa
        if conversa is None:
            raise RecusadoPeloProvedor(CODIGO_CONVERSA_INEXISTENTE, definitivo=True)
        try:
            data = self.client.obter_conversa(conversa.id, prazo=prazo.resta())
        except ErroChatwoot as exc:
            if exc.status == 404 and self._chatwoot_responde(prazo):
                raise RecusadoPeloProvedor(CODIGO_CONVERSA_INEXISTENTE, definitivo=True) from None
            raise RecusadoPeloProvedor("conferencia-indisponivel", definitivo=False) from None
        raw_meta = data.get("meta")
        meta = raw_meta if isinstance(raw_meta, dict) else {}
        raw_sender = meta.get("sender")
        sender = raw_sender if isinstance(raw_sender, dict) else {}
        contact_id = id_legivel(sender.get("id"))
        inbox_id = id_legivel(data.get("inbox_id"))
        # Um id que veio e não bate já prova a conversa trocada, mesmo que falte o outro.
        if contact_id not in (None, envio.destinatario.id_no_canal) or inbox_id not in (
            None,
            self._inbox_id,
        ):
            raise RecusadoPeloProvedor(CODIGO_CONVERSA_DE_OUTRO_CONTATO, definitivo=True)
        if contact_id is None or inbox_id is None:
            raise RecusadoPeloProvedor("conferencia-indeterminada", definitivo=False)
        if data.get("can_reply") is False:  # ele aceitaria o texto, e o WhatsApp recusaria depois
            raise ForaDaJanela(ModoDeEnvio.SO_TEMPLATE)
        return conversa

    def _chatwoot_responde(self, prazo: Prazo) -> bool:
        """Se o 404 é mesmo do Chatwoot, e não de um proxy na frente dele, a caixa responde."""
        with suppress(ErroChatwoot):
            caixa = self.client.obter_caixa(self._inbox_id, prazo=prazo.resta())
            return id_legivel(caixa.get("id")) == self._inbox_id
        return False

    def _conferir_ultima_vista(self, envio: Envio, conversa: str, prazo: Prazo) -> None:
        """Recusa se cliente ou humano escreveu depois da última vista (ADR-110).

        Lê sempre a página, sem o atalho da última mensagem que vem na consulta da conversa: a
        ordem e o autor saem do mesmo código da leitura, e a conferência fica junto do POST.
        """
        vista = envio.ultima_vista
        if vista is None:
            return
        mudou: bool | None = None
        with suppress(FalhaDeLeitura):  # não saber não é "não mudou"
            mudou = sem_cadeia(
                lambda: self._mudou_depois_de(vista, conversa, prazo), definitivas=frozenset()
            )
        if mudou is None:
            raise RecusadoPeloProvedor("conferencia-indisponivel", definitivo=False)
        if mudou:
            raise RecusadoPeloProvedor(CODIGO_CONVERSA_MUDOU, definitivo=True)

    def _mudou_depois_de(self, vista: str, conversa: str, prazo: Prazo) -> bool | None:
        """``None`` se não deu para saber. Sem a última vista na conversa, ela mudou."""
        cursor: str | None = None
        for _ in range(MAX_PAGINAS_DA_CONFERENCIA):
            pagina = ler_pagina(self.client, conversa, self._inbox_id, cursor, prazo)
            for mensagem in pagina.registros:
                if str(mensagem.id) == vista:
                    return False
                if mensagem.autor in (AutorDaMensagem.CLIENTE, AutorDaMensagem.HUMANO):
                    return True
            if pagina.proxima is None:
                return True
            cursor = pagina.proxima
        return None

    def _recibo_anterior(self, chave: str, impressao: str) -> Recibo | None:
        anterior = self._recibos.get(chave)
        if anterior is None:
            return None
        if anterior[0] != impressao:
            raise ChaveDeIdempotenciaReutilizada("chave reutilizada com outro envio")
        return anterior[1]

    def _lembrar(self, chave: str, impressao: str, recibo: Recibo) -> None:
        with self._lock_guard:
            self._recibos[chave] = (impressao, recibo)
            if len(self._recibos) > MAX_RECIBOS:
                del self._recibos[next(iter(self._recibos))]

    def enviar(self, envio: Envio) -> Recibo:
        prazo = Prazo(self._tempo_limite_do_envio, self._cronometro)
        preparo = Prazo(self._tempo_limite_do_envio / 2, self._cronometro)
        # ``Envio`` só existe com a conversa no canal do destinatário.
        if envio.destinatario.canal != self._descricao.canal:
            raise CanalDivergente("destinatário de outro canal")
        chave = str(envio.chave_idempotencia)
        impressao = self._impressao(envio)
        if (anterior := self._recibo_anterior(chave, impressao)) is not None:
            return anterior
        # Outra chamada com a mesma chave ainda corre, ou acabou sem saber se enviou: para esta,
        # o resultado também é desconhecido, não recusa nem novo POST.
        mesma_chave = ResultadoDesconhecido("outra tentativa da mesma chave pode ter enviado")
        with self._exclusivo(self._locks_idempotencia, chave, preparo, mesma_chave) as vez:
            if (anterior := self._recibo_anterior(chave, impressao)) is not None:
                return anterior
            if vez.pode_ter_enviado:
                raise mesma_chave
            try:
                return self._enviar_uma_vez(envio, chave, impressao, prazo, preparo)
            except _NADA_SAIU:
                raise
            except BaseException:
                vez.pode_ter_enviado = True
                raise

    def _enviar_uma_vez(
        self, envio: Envio, chave: str, impressao: str, prazo: Prazo, preparo: Prazo
    ) -> Recibo:
        conteudo = self._conteudo(envio)
        self._descricao.capacidades.conferir_envio(envio, self._relogio())
        ocupado = RecusadoPeloProvedor("destinatario-ocupado", definitivo=False)
        destinatario = envio.destinatario.id_no_canal
        with self._exclusivo(self._locks, destinatario, preparo, ocupado):
            conversa = self._conferir_conversa(envio, preparo)
            self._conferir_ultima_vista(envio, conversa.id, preparo)
            if (resta := prazo.resta()) <= 0:
                raise RecusadoPeloProvedor("prazo-esgotado", definitivo=False)
            try:
                data = self.client.criar_mensagem(
                    conversa.id, conteudo, self._marcador(chave), prazo=resta
                )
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
            self._lembrar(chave, impressao, recibo)
            return recibo

    def _impressao(self, envio: Envio) -> str:
        """Com segredo: sem ele, o texto curto de um cliente sairia da impressão por tentativa."""
        serializado = envio.model_dump_json(exclude_none=False).encode()
        return hmac.new(self._hmac_key, serializado, hashlib.sha256).hexdigest()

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
        prazo = Prazo(self._tempo_limite_da_leitura, self._cronometro)
        try:
            if not self._conversa_na_inbox_configurada(consulta.conversa.id, prazo):
                return ResultadoDaReconciliacao.indeterminado()
            cursor: int | None = None
            seen: set[int] = set()
            found: list[_Lida] = []
            pages: list[tuple[int | None, tuple[_Lida, ...]]] = []
            for _ in range(100):
                page = self.client.listar_mensagens(
                    consulta.conversa.id, before=cursor, prazo=prazo.resta()
                )
                parsed = self._parsear_pagina(page, cursor)
                if parsed is None:
                    return ResultadoDaReconciliacao.indeterminado()
                pages.append((cursor, parsed))
                found += [lida for lida in parsed if lida.marcador == marcador]
                if len(parsed) < 20:
                    break
                next_cursor = min(lida.id for lida in parsed)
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
                repeated = self.client.listar_mensagens(
                    consulta.conversa.id, before=page_cursor, prazo=prazo.resta()
                )
                parsed = self._parsear_pagina(repeated, page_cursor)
                if parsed is None or parsed != original:
                    return ResultadoDaReconciliacao.indeterminado()
            if not self._conversa_na_inbox_configurada(consulta.conversa.id, prazo):
                return ResultadoDaReconciliacao.indeterminado()
            # O registro existir não basta: com falha ou em nota privada, o cliente não recebeu.
            if len(found) != 1 or not found[0].saiu:
                return ResultadoDaReconciliacao.indeterminado()
            id_externo = str(found[0].id)
            if not id_externo.isascii() or not id_externo.isdigit() or len(id_externo) > 8:
                return ResultadoDaReconciliacao.indeterminado()
            return ResultadoDaReconciliacao.efetivado(id_externo)
        except Exception:
            return ResultadoDaReconciliacao.indeterminado()

    def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido:
        canal = self._descricao.canal
        if consulta.canal != canal or consulta.tenant_id != canal.tenant_id:
            raise CanalDivergente("consulta de outra conta ou canal")
        if consulta.conversa is None or consulta.conversa.canal != canal:
            return StatusLido.indeterminado()
        prazo = Prazo(self._tempo_limite_da_leitura, self._cronometro)
        with suppress(Exception):  # nada do Chatwoot sai daqui: nem corpo, nem URL, nem id
            return ler_status_da_mensagem(
                self.client, consulta.conversa.id, self._inbox_id, consulta.id_externo, prazo
            )
        return StatusLido.indeterminado()

    def _conversa_na_inbox_configurada(self, conversation_id: str, prazo: Prazo) -> bool:
        data = self.client.obter_conversa(conversation_id, prazo=prazo.resta())
        return id_legivel(data.get("inbox_id")) == self._inbox_id

    @staticmethod
    def _parsear_pagina(page: dict[str, Any], cursor: int | None) -> tuple[_Lida, ...] | None:
        """O que interessa de cada mensagem, ou ``None`` se a página não é confiável.

        O ``source_id`` fica de fora: o Chatwoot grava ali o id do canal quando a entrega
        termina, e isso não é mudança na lista de mensagens.
        """
        payload = page.get("payload")
        if not isinstance(payload, list) or len(payload) > 20:
            return None
        lidas: list[_Lida] = []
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
            # Só o que decide: ``status`` passa de ``sent`` a ``read`` sozinho, e isso não é
            # mudança na lista de mensagens.
            saiu = (
                item.get("message_type") == MENSAGEM_DE_SAIDA
                and item.get("private") is False
                and item.get("status") in {"sent", "delivered", "read"}
            )
            lidas.append(_Lida(message_id, marcador, saiu))
        return tuple(lidas)
