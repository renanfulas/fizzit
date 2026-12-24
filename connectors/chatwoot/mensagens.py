"""Como o conector lê as mensagens de uma conversa do Chatwoot: ordem, autor e página.

É o mesmo código para a leitura (``leitura.py``) e para a conferência antes do envio
(``transport.py``, ADR-110): se as duas discordassem da ordem ou do autor, o envio recusaria para
sempre o que a leitura diz que não mudou. Regras tiradas do código público do Chatwoot, iguais na
v4.17.1 e na v4.20.3 salvo onde está dito; as fontes ficam no ``README.md``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import pairwise
from typing import Any

from contracts.canal import CODIGO_CONVERSA_INEXISTENTE
from contracts.leitura import AutorDaMensagem, FalhaDeLeitura

from .client import CAMPO_DO_MARCADOR, ChatwootClient, ErroChatwoot, Prazo, id_legivel

POR_PAGINA = 20
"""Mensagens por página, fixo no ``MessageFinder`` do Chatwoot."""

SOBREPOSICAO = 3
"""Mensagens relidas na página seguinte.

O Chatwoot ordena por hora de registro e corta por id. Duas mensagens criadas ao mesmo tempo podem
ter as duas ordens trocadas, e cortar no menor id da página pularia a que ficou do outro lado."""

ENTRADA, SAIDA, ATIVIDADE, AUTOMATICA = range(4)
"""``message_type``: ``incoming``, ``outgoing``, ``activity`` e ``template``."""

MARCADOR = re.compile(r"fz-[A-Za-z0-9_-]{43}")

RESPOSTA_ILEGIVEL = "resposta-ilegivel"


@dataclass(frozen=True, slots=True)
class Registro:
    """Uma mensagem como o Chatwoot a devolve. O ``repr`` não mostra id nem conteúdo."""

    id: int = field(repr=False)
    autor: AutorDaMensagem | None  # None: nota interna ou atividade, que não são da conversa
    escrita_em: datetime
    dados: dict[str, Any] = field(repr=False)


@dataclass(frozen=True, slots=True)
class PaginaLida:
    """Mensagens da conversa, da mais nova para a mais antiga. ``vazia``: nada no Chatwoot.

    ``resolucoes``: os registros de "resolvida" desta página, cada um com quantos ``registros``
    são mais novos que ele; só ``leitura.py`` os usa. ``contato``: nome do contato da conversa,
    ``None`` se a resposta não o informa.
    """

    registros: tuple[Registro, ...]
    proxima: str | None = field(repr=False)
    vazia: bool
    resolucoes: tuple[tuple[int, Registro], ...] = field(default=(), repr=False)
    contato: str | None = field(default=None, repr=False)


def sem_cadeia[T](consultar: Callable[[], T], *, definitivas: frozenset[int]) -> T:
    """O resultado de ``consultar``; qualquer falha vira ``FalhaDeLeitura`` nova, sem cadeia.

    A exceção original (de JSON, do Pydantic, de um campo inesperado) guarda o corpo recebido, e
    ``from None`` não o tira de ``__context__``. ``definitivas``: status que só o operador resolve.
    """
    codigo, definitiva = RESPOSTA_ILEGIVEL, False
    try:
        return consultar()
    except FalhaDeLeitura as falha:
        codigo, definitiva = falha.codigo, falha.definitiva
    except ErroChatwoot as erro:
        if erro.status is None:
            codigo = "sem-resposta"
        elif not 200 <= erro.status < 300:
            codigo, definitiva = f"http-{erro.status}", erro.status in definitivas
    except Exception:
        pass
    raise FalhaDeLeitura(codigo, definitiva=definitiva)


def ilegivel() -> FalhaDeLeitura:
    return FalhaDeLeitura(RESPOSTA_ILEGIVEL, definitiva=False)


def inexistente() -> FalhaDeLeitura:
    """O Chatwoot não tem a conversa, ou ela é de outra caixa."""
    return FalhaDeLeitura(CODIGO_CONVERSA_INEXISTENTE, definitiva=False)


def inteiro_positivo(valor: object) -> int:
    if type(valor) is not int or valor <= 0:
        raise ilegivel()
    return valor


def instante(valor: object) -> datetime:
    """Hora do Chatwoot: segundos desde 1970."""
    return datetime.fromtimestamp(inteiro_positivo(valor), UTC)


def autor_da_mensagem(dados: dict[str, Any], atributos: dict[str, Any]) -> AutorDaMensagem | None:
    """Quem escreveu. Saída sem prova de ser do bot ou automática é de humano."""
    tipo, privada = dados.get("message_type"), dados.get("private")
    if type(tipo) is not int or tipo not in range(4) or not isinstance(privada, bool):
        raise ilegivel()
    if privada or tipo == ATIVIDADE:
        return None
    if tipo == ENTRADA:
        return AutorDaMensagem.CLIENTE
    marcador = atributos.get(CAMPO_DO_MARCADOR)
    if tipo == SAIDA and isinstance(marcador, str) and MARCADOR.fullmatch(marcador):
        return AutorDaMensagem.BOT
    # Saudação, fora do horário e pesquisa são ``template``; regra de automação deixa o id dela.
    # Nenhuma tem remetente. Resposta pelo celular também não, e não traz nenhuma das duas marcas.
    if dados.get("sender") is None and (tipo == AUTOMATICA or atributos.get("automation_rule_id")):
        return AutorDaMensagem.AUTOMATICA
    return AutorDaMensagem.HUMANO


def _e_resolucao(dados: dict[str, Any]) -> bool:
    """Registro de atividade de "resolvida". O Chatwoot o grava igual quando resolve uma pessoa,
    o contato, uma regra ou o tempo: quem foi, só o texto diz."""
    atributos = dados.get("content_attributes")
    atividade = atributos.get("activity") if isinstance(atributos, dict) else None
    return (
        dados.get("message_type") == ATIVIDADE
        and isinstance(atividade, dict)
        and atividade.get("type") == "conversation_status_changed"
        and atividade.get("status") == "resolved"
    )


def _nome_do_contato(corpo: dict[str, Any]) -> str | None:
    meta = corpo.get("meta")
    contato = meta.get("contact") if isinstance(meta, dict) else None
    if not isinstance(contato, dict):
        return None
    nome = contato.get("name")
    if nome is None:
        return ""
    return nome if isinstance(nome, str) else None


def _escrita_em(registrada_em: datetime, atributos: dict[str, Any]) -> datetime:
    """A hora informada pela origem, quando o Chatwoot a tem; senão, a do registro.

    Ninguém escreve depois de o Chatwoot registrar: hora posterior não vale.
    """
    informada = atributos.get("external_created_at")
    escrita: datetime | None = None
    try:
        if isinstance(informada, str) and not informada.isdecimal():
            escrita = datetime.fromisoformat(informada)
        elif isinstance(informada, (int, float, str)) and not isinstance(informada, bool):
            escrita = datetime.fromtimestamp(float(informada), UTC)
    except (ValueError, OverflowError, OSError):
        return registrada_em
    if escrita is None or escrita.utcoffset() is None or escrita > registrada_em:
        return registrada_em
    return escrita.astimezone(UTC)


def _registro(dados: Any, conversa: str, inbox_id: str) -> Registro:
    if not isinstance(dados, dict):
        raise ilegivel()
    atributos = dados.get("content_attributes")
    if atributos is None:
        atributos = {}
    caixa = id_legivel(dados.get("inbox_id"))
    if not isinstance(atributos, dict) or caixa is None:
        raise ilegivel()
    if caixa != inbox_id:
        raise inexistente()
    if id_legivel(dados.get("conversation_id")) != conversa:
        raise ilegivel()
    return Registro(
        id=inteiro_positivo(dados.get("id")),
        autor=autor_da_mensagem(dados, atributos),
        escrita_em=_escrita_em(instante(dados.get("created_at")), atributos),
        dados=dados,
    )


def _corte(cursor: str | None) -> tuple[int | None, frozenset[int]]:
    """O cursor é o id do corte e, depois dele, os da página anterior que vão voltar."""
    if cursor is None:
        return None, frozenset()
    if not re.fullmatch(r"[1-9][0-9]{0,18}(?:\.[1-9][0-9]{0,18}){0,19}", cursor):
        raise FalhaDeLeitura("cursor-invalido", definitiva=False)
    corte, *repetidas = map(int, cursor.split("."))
    return corte, frozenset(repetidas)


def ler_pagina(
    client: ChatwootClient, conversa: str, inbox_id: str, cursor: str | None, prazo: Prazo
) -> PaginaLida:
    """Uma página da conversa, ou ``FalhaDeLeitura``/``ErroChatwoot``; nunca página mais curta."""
    corte, repetidas = _corte(cursor)
    corpo = client.listar_mensagens(conversa, before=corte, prazo=prazo.resta())
    payload = corpo.get("payload")
    if not isinstance(payload, list) or len(payload) > POR_PAGINA:
        raise ilegivel()
    # O Chatwoot manda a mais antiga primeiro, na ordem em que registrou.
    lidas = [_registro(dados, conversa, inbox_id) for dados in reversed(payload)]
    ids = [lida.id for lida in lidas]
    if (
        len(set(ids)) != len(ids)
        or (corte is not None and any(id_lido >= corte for id_lido in ids))
        or any(
            nova.dados["created_at"] < antiga.dados["created_at"]
            for nova, antiga in pairwise(lidas)
        )
    ):
        raise ilegivel()
    proxima = None
    if len(ids) == POR_PAGINA:
        novo_corte = ids[-SOBREPOSICAO]
        proxima = ".".join(map(str, [novo_corte, *(i for i in ids if i < novo_corte)]))
    mensagens: list[Registro] = []
    resolucoes: list[tuple[int, Registro]] = []
    for lida in lidas:
        if lida.id in repetidas:
            continue
        if lida.autor is not None:
            mensagens.append(lida)
        elif _e_resolucao(lida.dados):
            resolucoes.append((len(mensagens), lida))
    return PaginaLida(
        registros=tuple(mensagens),
        proxima=proxima,
        vazia=not payload,
        resolucoes=tuple(resolucoes),
        contato=_nome_do_contato(corpo),
    )
