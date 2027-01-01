"""``LeitorDeConversas`` de uma caixa do Chatwoot: só consulta (ADR-88, ADR-110)."""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from itertools import pairwise
from typing import Any, NamedTuple

from opentelemetry import trace
from pydantic import BaseModel, Field

from contracts.canal import CanalDivergente, CanalRef, ConversaNoCanal
from contracts.interpretacao import MensagemInvalida, MensagemRecebida
from contracts.leitura import (
    AutorDaMensagem,
    ConversaLida,
    Encerramento,
    FalhaDeLeitura,
    LeitorDeConversas,
    MensagemLida,
    PaginaDeConversas,
    PaginaDeMensagens,
)

from .client import ChatwootClient, ErroChatwoot, Prazo, id_legivel
from .mensagens import (
    PaginaLida,
    Registro,
    ilegivel,
    inexistente,
    instante,
    inteiro_positivo,
    ler_pagina,
    sem_cadeia,
)

ALTERADAS_PRIMEIRO = "last_activity_at_desc"
QUEM_ESPERA_PRIMEIRO = "waiting_since_asc"
"""Ordena por ``waiting_since`` crescente, com quem não espera (nulo) no fim."""

_RESOLVIDA_POR = (
    "Conversation was marked resolved by ",  # en
    "Conversa foi marcada como resolvida por ",  # pt_BR e pt
    "La conversación fue marcada por ",  # es
)
"""``conversations.activity.status.resolved`` sem o nome, que nesses idiomas vem no fim."""

_REGRA_DE_AUTOMACAO = frozenset({"Automation System", "Sistema de Automação"})
"""Nome que o Chatwoot escreve na mesma frase quando é uma regra que resolve."""

_SO_O_OPERADOR = frozenset({401, 403})
_MIDIAS = frozenset({"image", "audio", "video", "file"})
"""Anexos que são arquivo. Localização e contato não têm o que capturar."""

_TEXTO_DO_PROVEDOR = ("is_unsupported", "deleted", "whatsapp_flow_response")
"""Com um destes atributos, ``content`` é um aviso escrito pelo Chatwoot, não pelo cliente."""


class _NomeDaCaixa(BaseModel, hide_input_in_errors=True):
    name: str = Field(strict=True, pattern=r"\S", repr=False)


class _Cursor(NamedTuple):
    """Página pedida ao Chatwoot, conversas que as anteriores trouxeram e quantas ainda faltavam."""

    pagina: int = 1
    vistas: int = 0
    faltavam: int = 0

    @classmethod
    def ler(cls, texto: str | None) -> _Cursor:
        if texto is None:
            return cls()
        if not re.fullmatch(r"[1-9][0-9]{0,8}\.[1-9][0-9]{0,8}\.[0-9]{1,9}", texto):
            raise FalhaDeLeitura("cursor-invalido", definitiva=False)
        return cls(*map(int, texto.split(".")))


class LeitorChatwoot(LeitorDeConversas):
    """Lê uma caixa do Chatwoot. ``tempo_limite`` vale para cada chamada inteira."""

    def __init__(
        self,
        client: ChatwootClient,
        canal: CanalRef,
        *,
        inbox_id: str,
        tempo_limite: float = 5.0,
        cronometro: Callable[[], float] = time.monotonic,
    ) -> None:
        if not math.isfinite(tempo_limite) or tempo_limite <= 0:
            raise ValueError("tempo-limite da leitura do Chatwoot inválido")
        self._client = client
        self._canal = canal
        self._inbox_id = inbox_id
        self._tempo_limite = tempo_limite
        self._cronometro = cronometro

    def nome_da_caixa(self) -> str:
        """Consulta o nome atual da caixa configurada, preservando a grafia do Chatwoot."""
        prazo = Prazo(self._tempo_limite, self._cronometro)

        def consultar() -> str:
            caixa = self._conferir_acesso_a_caixa(prazo)
            return _NomeDaCaixa.model_validate(caixa).name

        with trace.get_tracer(__name__).start_as_current_span(
            "chatwoot.nome_da_caixa", record_exception=False
        ):
            return sem_cadeia(consultar, definitivas=_SO_O_OPERADOR | {404})

    # Conversas -------------------------------------------------------------------------------

    def listar_alteradas(self, desde: datetime, cursor: str | None = None) -> PaginaDeConversas:
        if desde.utcoffset() is None:
            raise ValueError("desde precisa de fuso")
        # O Chatwoot informa a hora em segundos: a fração de ``desde`` excluiria quem está nele.
        inicio = desde.astimezone(UTC).replace(microsecond=0)

        def ainda_vale(conversa: ConversaLida) -> bool:
            return conversa.alterada_em >= inicio

        return self._listar(ALTERADAS_PRIMEIRO, cursor, _alteracao_decrescente, ainda_vale)

    def listar_em_espera(self, cursor: str | None = None) -> PaginaDeConversas:
        def ainda_vale(conversa: ConversaLida) -> bool:
            return conversa.esperando_desde is not None

        return self._listar(QUEM_ESPERA_PRIMEIRO, cursor, _espera_crescente, ainda_vale)

    def _listar(
        self,
        ordem: str,
        cursor: str | None,
        em_ordem: Callable[[ConversaLida, ConversaLida], bool],
        ainda_vale: Callable[[ConversaLida], bool],
    ) -> PaginaDeConversas:
        prazo = Prazo(self._tempo_limite, self._cronometro)

        def consultar() -> PaginaDeConversas:
            pagina, vistas, faltavam = _Cursor.ler(cursor)
            corpo = self._client.listar_conversas(
                self._inbox_id, ordem=ordem, pagina=pagina, prazo=prazo.resta()
            )
            dados = corpo["data"]
            recebidas, total = dados["payload"], dados["meta"]["all_count"]
            if not isinstance(recebidas, list) or type(total) is not int:
                raise ilegivel()
            if not recebidas:
                # O fim é a página vazia, nunca a curta: o tamanho dela é configurável no Chatwoot.
                # Vazia quando ele mesmo disse que havia mais não é fim.
                if (faltavam if vistas else total) > 0:
                    raise ilegivel()
                if vistas == 0:
                    self._conferir_acesso_a_caixa(prazo)
                return PaginaDeConversas(itens=())
            conversas = [self._conversa(item) for item in recebidas]
            if not all(em_ordem(a, b) for a, b in pairwise(conversas)):
                raise ilegivel()
            valem = tuple(conversa for conversa in conversas if ainda_vale(conversa))
            if len(valem) < len(conversas):  # em ordem: daqui para a frente nenhuma vale
                return PaginaDeConversas(itens=valem)
            vistas += len(conversas)
            proxima = f"{pagina + 1}.{vistas}.{max(total - vistas, 0)}"
            return PaginaDeConversas(itens=valem, proxima=proxima)

        return sem_cadeia(consultar, definitivas=_SO_O_OPERADOR | {404})

    def _conferir_acesso_a_caixa(self, prazo: Prazo) -> dict[str, Any]:
        """Falha se o usuário do token não vê a caixa: a lista dele vem vazia, sem erro nenhum."""
        caixa = self._client.obter_caixa(self._inbox_id, prazo=prazo.resta())
        if id_legivel(caixa.get("id")) != self._inbox_id:
            raise ilegivel()
        return caixa

    def _conversa(self, dados: Any) -> ConversaLida:
        # Conversa de outra caixa aqui é o filtro do Chatwoot sem efeito: a página não vale.
        if id_legivel(dados["inbox_id"]) != self._inbox_id:
            raise ilegivel()
        espera = dados["waiting_since"]
        if type(espera) is not int:
            raise ilegivel()
        return ConversaLida(
            conversa=ConversaNoCanal(canal=self._canal, id=str(inteiro_positivo(dados["id"]))),
            alterada_em=instante(dados["last_activity_at"]),
            esperando_desde=None if espera == 0 else instante(espera),
        )

    # Mensagens -------------------------------------------------------------------------------

    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        if conversa.canal != self._canal:
            raise CanalDivergente("conversa de outro canal ou conta")
        prazo = Prazo(self._tempo_limite, self._cronometro)

        def consultar() -> PaginaDeMensagens:
            try:
                pagina = ler_pagina(self._client, conversa.id, self._inbox_id, cursor, prazo)
                if pagina.vazia and cursor is None:
                    self._conferir_caixa_da_conversa(conversa.id, prazo)
            except ErroChatwoot as erro:
                if erro.status != 404:
                    raise
                # O 404 também pode ser de um proxy na frente do Chatwoot: a caixa tira a dúvida.
                self._conferir_acesso_a_caixa(prazo)
                raise inexistente() from None
            return PaginaDeMensagens(
                itens=tuple(_mensagem(conversa.id, registro) for registro in pagina.registros),
                proxima=pagina.proxima,
                encerramentos=self._encerramentos(pagina, prazo),
            )

        return sem_cadeia(consultar, definitivas=_SO_O_OPERADOR)

    def _encerramentos(self, pagina: PaginaLida, prazo: Prazo) -> tuple[Encerramento, ...]:
        """Os registros de "resolvida por" uma pessoa da conta (ADR-115).

        Sem prova não há encerramento: o bot segue calado, e o prazo de espera alerta. As
        consultas só são feitas quando a página tem um registro de resolução, dentro do mesmo
        prazo. A falha de uma delas é falha da leitura: devolver a página sem o encerramento faria
        o core ver de novo, como último sinal, a mensagem antiga do atendente.
        """
        if not pagina.resolucoes:
            return ()
        nomes = self._nomes_de_pessoa(prazo)
        return tuple(
            Encerramento(id=str(registro.id), mais_novas=mais_novas)
            for mais_novas, registro in pagina.resolucoes
            if _resolvida_por(registro.dados.get("content"), nomes)
        )

    def _nomes_de_pessoa(self, prazo: Prazo) -> frozenset[str]:
        """Nomes que só uma pessoa da conta pode ter deixado num registro."""
        perfil = self._client.obter_perfil(prazo=prazo.resta())
        pessoas = self._client.listar_pessoas(prazo=prazo.resta())
        robos = self._client.listar_robos(prazo=prazo.resta())
        nosso_id, nosso_nome = id_legivel(perfil.get("id")), perfil.get("name")
        if nosso_id is None or not isinstance(nosso_nome, str):
            raise ilegivel()  # sem saber quem é o Fizzit, não há como deixá-lo de fora
        outros = [p for p in pessoas if not _e_o_de_id(p, nosso_id)]
        vedados = _nomes(_com_nome(robos)) | _REGRA_DE_AUTOMACAO | {nosso_nome.strip()}
        return _nomes(outros) - vedados

    def _conferir_caixa_da_conversa(self, conversa: str, prazo: Prazo) -> None:
        """Conversa sem mensagem não diz na página de que caixa é."""
        dados = self._client.obter_conversa(conversa, prazo=prazo.resta())
        caixa = id_legivel(dados.get("inbox_id"))
        if caixa is None:
            raise ilegivel()
        if caixa != self._inbox_id:
            raise inexistente()


def _resolvida_por(texto: object, nomes: frozenset[str]) -> bool:
    """O texto é a frase de "resolvida por" seguida de um dos ``nomes``, e nada mais.

    Procurar o nome no meio do texto aceitaria o motivo livre do Captain, o nome de um robô que o
    contém e o "pelo sistema" da resolução por tempo. A frase do contato é outra em cada idioma.
    """
    if not isinstance(texto, str):
        return False
    return any(
        texto.removeprefix(frase).strip() in nomes
        for frase in _RESOLVIDA_POR
        if texto.startswith(frase)
    )


def _e_o_de_id(registro: object, ident: str) -> bool:
    return isinstance(registro, dict) and id_legivel(registro.get("id")) == ident


def _com_nome(robos: list[Any]) -> list[Any]:
    """O Chatwoot aceita robô sem nome, e esse não deixa nome na frase."""
    return [robo for robo in robos if not (isinstance(robo, dict) and robo.get("name") is None)]


def _nomes(registros: list[Any]) -> frozenset[str]:
    """Os nomes de uma lista do Chatwoot; item que não se entende é falha da leitura."""
    nomes: set[str] = set()
    for registro in registros:
        if not isinstance(registro, dict) or id_legivel(registro.get("id")) is None:
            raise ilegivel()
        nome = registro.get("name")
        if not isinstance(nome, str):
            raise ilegivel()
        nomes.add(nome.strip())
    return frozenset(nomes - {""})


def _alteracao_decrescente(nova: ConversaLida, antiga: ConversaLida) -> bool:
    return nova.alterada_em >= antiga.alterada_em


def _espera_crescente(primeira: ConversaLida, seguinte: ConversaLida) -> bool:
    if seguinte.esperando_desde is None:
        return True
    return (
        primeira.esperando_desde is not None
        and primeira.esperando_desde <= seguinte.esperando_desde
    )


def _mensagem(conversa: str, registro: Registro) -> MensagemLida:
    ident = str(registro.id)
    if registro.autor is None:  # ``ler_pagina`` não as devolve
        raise ilegivel()
    recebida = None
    if registro.autor is AutorDaMensagem.CLIENTE:
        try:
            recebida = _recebida(conversa, ident, registro.dados, registro.dados.get("source_id"))
        except MensagemInvalida as erro:
            if erro.campo != "id_mensagem":
                raise
            # Id de origem fora do formato vale como ausente: a mensagem não some por causa dele.
            recebida = _recebida(conversa, ident, registro.dados, None)
    return MensagemLida(
        id=ident, autor=registro.autor, escrita_em=registro.escrita_em, recebida=recebida
    )


def _recebida(
    conversa: str, ident: str, dados: dict[str, Any], id_de_origem: Any
) -> MensagemRecebida:
    contato = dados["sender"]
    # O id do contato no Chatwoot é para quem se responde; o telefone é quem ele é no canal.
    id_do_contato = id_legivel(contato["id"])
    if id_do_contato is None or contato.get("type", "contact") != "contact":
        raise ilegivel()
    atributos = dados.get("content_attributes") or {}
    texto = dados.get("content")
    if dados.get("content_type") == "voice_call" or any(map(atributos.get, _TEXTO_DO_PROVEDOR)):
        texto = None
    return MensagemRecebida(
        conversa=conversa,
        remetente=contato.get("phone_number") or contato.get("identifier") or id_do_contato,
        id_mensagem=id_de_origem or ident,
        texto=texto or None,
        midias=tuple(
            f"{ident}-{inteiro_positivo(anexo['id'])}"
            for anexo in dados.get("attachments") or ()
            if anexo["file_type"] in _MIDIAS
        ),
        contato=id_do_contato,
    )
