"""Nota privada do copiloto numa caixa do Chatwoot (X1.3, ADR-125). Contrato: ``contracts.nota`` v1.

A privacidade vem do campo ``private`` que o Chatwoot devolve ao criar e ao ler a mensagem, nunca
do que foi pedido. O Chatwoot não tem chave de idempotência nem busca por marcador: a chave vai em
``content_attributes``, a consulta lê a conversa inteira, e não achar nunca prova que a nota não
saiu. As fontes ficam no ``README.md``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import math
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from contracts.canal import CanalDivergente, CanalRef, ConversaNoCanal
from contracts.nota import (
    ConsultaDeNota,
    NotaExposta,
    NotaPublicada,
    PedidoDeNota,
    PublicadorDeNota,
)
from contracts.provedor import (
    ChaveDeOperacaoReutilizada,
    ConsultaIndisponivel,
    NaoLocalizado,
    OperacaoDesconhecida,
    OperacaoRecusada,
)

from .client import CAMPO_DO_MARCADOR, ChatwootClient, ErroChatwoot, Prazo, id_legivel
from .mensagens import POR_PAGINA, SOBREPOSICAO

CAMPO_DO_TEXTO = "fizzit_texto"
"""Impressão com segredo do texto pedido. O ``content`` lido não serve para comparar: vai com a
marcação protegida, e o Chatwoot o passa pelo Liquid."""

MAX_PAGINAS = 100
"""Páginas lidas à procura da chave: 2000 mensagens, se o prazo deixar."""

CONVERSA_INEXISTENTE = "conversa_inexistente"
CONVERSA_DE_OUTRA_CAIXA = "conversa_de_outra_caixa"
_DEFINITIVOS = frozenset({CONVERSA_INEXISTENTE, CONVERSA_DE_OUTRA_CAIXA})


class NotasDoChatwoot(PublicadorDeNota, ConsultaDeNota):
    """Publica e consulta notas de uma caixa. Não tem como enviar ao cliente.

    ``tempo_limite`` vale para ``publicar`` inteiro, e a leitura anterior usa no máximo metade dele:
    POST sem tempo vira resultado desconhecido. ``tempo_limite_da_leitura`` vale para a consulta.
    """

    def __init__(
        self,
        client: ChatwootClient,
        canal: CanalRef,
        *,
        inbox_id: str,
        chave_marcador: bytes,
        tempo_limite: float = 5.0,
        tempo_limite_da_leitura: float = 15.0,
        cronometro: Callable[[], float] = time.monotonic,
    ) -> None:
        for limite in (tempo_limite, tempo_limite_da_leitura):
            if not math.isfinite(limite) or limite <= 0:
                raise ValueError("tempo-limite da nota Chatwoot inválido")
        if len(chave_marcador) < 32:
            raise ValueError("chave de marcador deve ter pelo menos 32 bytes")
        self._client = client
        self._canal = canal
        self._inbox_id = inbox_id
        self._hmac_key = bytes(chave_marcador)
        self._tempo_limite = tempo_limite
        self._tempo_limite_da_leitura = tempo_limite_da_leitura
        self._cronometro = cronometro
        self._em_curso: set[str] = set()
        self._guarda = threading.Lock()

    def publicar(self, pedido: PedidoDeNota) -> NotaPublicada:
        self._conferir_canal(pedido.conversa)
        if not pedido.texto.strip():
            raise OperacaoRecusada("texto_em_branco", definitiva=True)
        with self._guarda:
            repetida = pedido.chave in self._em_curso
            self._em_curso.add(pedido.chave)
        if repetida:  # a outra chamada pode criar a nota a qualquer momento
            raise OperacaoDesconhecida
        try:
            return self._publicar(pedido)
        finally:
            with self._guarda:
                self._em_curso.discard(pedido.chave)

    def consultar_por_chave(
        self, conversa: ConversaNoCanal, chave: str
    ) -> NotaPublicada | NaoLocalizado:
        self._conferir_canal(conversa)
        achada = self._achar(
            conversa, chave, Prazo(self._tempo_limite_da_leitura, self._cronometro)
        )
        if achada is None:
            # O Chatwoot não diz até quando um POST perdido ainda pode criar a mensagem.
            return NaoLocalizado(conclusiva=False)
        return self._recibo(conversa, chave, achada)

    def _conferir_canal(self, conversa: ConversaNoCanal) -> None:
        if conversa.canal != self._canal:
            raise CanalDivergente("conversa de outro canal")

    def _assinar(self, uso: str, valor: str) -> str:
        # ``uso`` e o NUL separam este marcador do marcador de envio, que assina só a chave.
        digest = hmac.new(self._hmac_key, f"{uso}\0{valor}".encode(), hashlib.sha256).digest()
        return "fz-" + base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

    @staticmethod
    def _recibo(conversa: ConversaNoCanal, chave: str, dados: dict[str, Any]) -> NotaPublicada:
        return NotaPublicada(chave=chave, conversa=conversa, id_externo=str(dados["id"]))

    def _publicar(self, pedido: PedidoDeNota) -> NotaPublicada:
        prazo = Prazo(self._tempo_limite, self._cronometro)
        leitura = Prazo(self._tempo_limite / 2, self._cronometro)
        achada: dict[str, Any] | None = None
        falha: str | None = None
        try:
            achada = self._achar(pedido.conversa, pedido.chave, leitura)
        except ConsultaIndisponivel as erro:
            falha = erro.codigo
        if falha in ("privacidade_ilegivel", "nota_duplicada"):
            # Já há nota com a chave, talvez exposta: "nada aconteceu" liberaria criar outra.
            raise OperacaoDesconhecida
        if falha is not None:
            raise OperacaoRecusada(falha, definitiva=falha in _DEFINITIVOS)
        impressao = self._assinar("texto", pedido.texto)
        if achada is not None:
            if achada["content_attributes"].get(CAMPO_DO_TEXTO) != impressao:
                raise ChaveDeOperacaoReutilizada("chave já usada com outra nota")
            return self._recibo(pedido.conversa, pedido.chave, achada)

        if (resta := prazo.resta()) <= 0:
            raise OperacaoRecusada("prazo_esgotado", definitiva=False)
        marcador = self._assinar("nota", pedido.chave)
        criada: dict[str, Any] | None = None
        # Nem o 422 prova que nada foi criado: o Chatwoot também o devolve se algo falha depois de a
        # mensagem ser gravada.
        with suppress(ErroChatwoot):
            criada = self._client.criar_nota(
                pedido.conversa.id,
                pedido.texto,
                {CAMPO_DO_MARCADOR: marcador, CAMPO_DO_TEXTO: impressao},
                prazo=resta,
            )
        if criada is None:
            raise OperacaoDesconhecida
        if criada.get("private") is False:
            raise NotaExposta
        atributos = criada.get("content_attributes")
        if (
            criada.get("private") is not True
            or not _id_valido(criada.get("id"))
            or not self._desta_conversa(criada, pedido.conversa.id)
            or not isinstance(atributos, dict)
            or atributos.get(CAMPO_DO_MARCADOR) != marcador
        ):
            raise OperacaoDesconhecida
        return self._recibo(pedido.conversa, pedido.chave, criada)

    def _desta_conversa(self, dados: dict[str, Any], conversa: str) -> bool:
        return (
            id_legivel(dados.get("inbox_id")) == self._inbox_id
            and id_legivel(dados.get("conversation_id")) == conversa
        )

    def _achar(self, conversa: ConversaNoCanal, chave: str, prazo: Prazo) -> dict[str, Any] | None:
        """A nota privada com a chave, ou ``None`` depois de ler a conversa inteira.

        ``NotaExposta`` sai assim que a mensagem pública aparece, mesmo que o resto não se leia.
        """
        self._conferir_conversa(conversa.id, prazo)
        marcador = self._assinar("nota", chave)
        achadas: dict[int, dict[str, Any]] = {}
        corte: int | None = None
        for _ in range(MAX_PAGINAS):
            pagina = self._ler_pagina(conversa.id, corte, prazo)
            for dados in pagina:
                if (dados.get("content_attributes") or {}).get(CAMPO_DO_MARCADOR) == marcador:
                    if dados.get("private") is False:
                        raise NotaExposta
                    achadas[dados["id"]] = dados
            if len(pagina) < POR_PAGINA:
                break
            # A mais antiga vem primeiro. Repete as últimas, como a leitura (``SOBREPOSICAO``).
            corte = pagina[SOBREPOSICAO - 1]["id"]
        else:
            raise ConsultaIndisponivel("leitura_incompleta")
        if len(achadas) > 1:
            raise ConsultaIndisponivel("nota_duplicada")
        for dados in achadas.values():
            if dados.get("private") is not True:
                raise ConsultaIndisponivel("privacidade_ilegivel")
            return dados
        return None

    def _conferir_conversa(self, conversa: str, prazo: Prazo) -> None:
        dados: dict[str, Any] | None = None
        status: int | None = None
        try:
            dados = self._client.obter_conversa(conversa, prazo=prazo.resta())
        except ErroChatwoot as erro:
            status = erro.status
        if dados is None:
            # O 404 pode ser de um proxy na frente do Chatwoot: só vale se a caixa responde.
            if status == 404 and self._caixa_responde(prazo):
                raise ConsultaIndisponivel(CONVERSA_INEXISTENTE)
            raise ConsultaIndisponivel(_codigo(status))
        caixa = id_legivel(dados.get("inbox_id"))
        if caixa is None:
            raise ConsultaIndisponivel("resposta_ilegivel")
        if caixa != self._inbox_id:
            raise ConsultaIndisponivel(CONVERSA_DE_OUTRA_CAIXA)

    def _caixa_responde(self, prazo: Prazo) -> bool:
        try:
            caixa = self._client.obter_caixa(self._inbox_id, prazo=prazo.resta())
        except ErroChatwoot:
            return False
        return id_legivel(caixa.get("id")) == self._inbox_id

    def _ler_pagina(self, conversa: str, corte: int | None, prazo: Prazo) -> list[dict[str, Any]]:
        corpo: dict[str, Any] | None = None
        status: int | None = None
        try:
            corpo = self._client.listar_mensagens(conversa, before=corte, prazo=prazo.resta())
        except ErroChatwoot as erro:
            status = erro.status
        if corpo is None:
            raise ConsultaIndisponivel(_codigo(status))
        pagina = corpo.get("payload")
        if (
            not isinstance(pagina, list)
            or len(pagina) > POR_PAGINA
            or not all(self._mensagem_legivel(dados, conversa, corte) for dados in pagina)
            or len({dados["id"] for dados in pagina}) != len(pagina)
        ):
            raise ConsultaIndisponivel("resposta_ilegivel")
        return pagina

    def _mensagem_legivel(self, dados: object, conversa: str, corte: int | None) -> bool:
        return (
            isinstance(dados, dict)
            and _id_valido(dados.get("id"))
            and (corte is None or dados["id"] < corte)
            and isinstance(dados.get("content_attributes") or {}, dict)
            and self._desta_conversa(dados, conversa)
        )


def _id_valido(valor: object) -> bool:
    return type(valor) is int and valor > 0


def _codigo(status: int | None) -> str:
    if status is None:
        return "sem_resposta"
    return "resposta_ilegivel" if 200 <= status < 300 else f"http_{status}"
