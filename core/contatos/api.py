"""Interface pública do módulo `contatos`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Contato do consumidor com dado pessoal cifrado pela chave da conta e índice cego por conta
(ADR-11, ADR-37, ADR-95). Telefone e e-mail têm coluna cifrada e coluna de índice cego
(`contracts.privacidade.indice_cego` com `core.base.api.chave_do_indice`); nome e endereço ficam só
cifrados, depois de perder número de cartão (`redigir_cartoes`, ADR-95 e ADR-111). O índice é
calculado aqui e vai ao banco como parâmetro: nenhum valor em claro chega ao SQL. A redação tem
falso positivo, então `registrar_contato` diz de qual campo saiu um trecho. Toda função
recebe a transação da etapa e nunca confirma nem desfaz (ADR-82); chave de outra conta levanta
`ChaveDeOutraConta` antes de tocar nas tabelas do módulo. Nada aqui loga.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import Connection

from contracts.privacidade import (
    FinalidadeDoIndice,
    indice_cego,
    normalizar_email,
    normalizar_telefone,
    redigir_cartoes,
)
from core.base.api import (
    ChaveDaConta,
    chave_do_indice,
    cifrar,
    decifrar,
    exigir_chave_da_transacao,
    novo_id,
)
from core.contatos.infra import repositorio
from core.contatos.infra.repositorio import LinhaCifrada

__all__ = [
    "VERSAO_DO_INDICE",
    "CampoRedigido",
    "ContatoRegistrado",
    "DadosDoContato",
    "buscar_por_telefone",
    "ler_contato",
    "registrar_contato",
]

VERSAO_DO_INDICE = 1
"""Versão do índice cego gravada hoje; a rotação grava o índice da versão nova (ADR-95)."""


class CampoRedigido(StrEnum):
    """Campo de texto livre de onde saiu número de cartão."""

    NOME = "nome"
    ENDERECO = "endereco"


@dataclass(frozen=True)
class ContatoRegistrado:
    """O que `registrar_contato` fez. Só id e nomes de campo: nenhum dado do cliente.

    `criado`: `False` quando o telefone já era de um contato; nada desta chamada foi gravado.
    `campos_redigidos`: campos recebidos nesta chamada com trecho tirado por parecer número de
    cartão, tenham sido gravados ou não. A mesma entrada devolve a mesma resposta.
    """

    id: uuid.UUID
    criado: bool
    campos_redigidos: frozenset[CampoRedigido]


@dataclass(frozen=True, repr=False)
class DadosDoContato:
    """Dado decifrado do contato; `repr` e `str` não mostram nenhum campo."""

    telefone: str
    nome: str | None
    email: str | None
    endereco: str | None

    def __repr__(self) -> str:
        return "DadosDoContato(<dado pessoal oculto>)"

    __str__ = __repr__


def _contexto(contato_id: uuid.UUID, campo: str) -> bytes:
    """Dado associado da cifra: o cifrado de um campo ou de uma linha, copiado, não abre."""
    return f"contatos_contato/{contato_id}/{campo}".encode()


def _indice(chave: ChaveDaConta, finalidade: FinalidadeDoIndice, valor: str) -> str:
    return indice_cego(
        finalidade,
        valor,
        chave=chave_do_indice(chave, versao=VERSAO_DO_INDICE),
        versao=VERSAO_DO_INDICE,
    )


def registrar_contato(
    tx: Connection,
    chave: ChaveDaConta,
    *,
    telefone: str,
    nome: str | None = None,
    email: str | None = None,
    endereco: str | None = None,
) -> ContatoRegistrado:
    """Grava o contato da conta da transação e devolve o id (UUIDv7) e o que houve.

    O mesmo telefone, em qualquer grafia, devolve o id do contato que já existe, sem mudar os dados
    dele. Telefone ou e-mail fora do formato levantam `IdentificadorInvalido` (mensagem sem o
    valor) antes do banco. Número de cartão em `nome` ou `endereco` sai antes de cifrar, e o campo
    vem em `campos_redigidos`: a detecção tem falso positivo (ADR-111), quem chama confere com a
    pessoa.
    """
    telefone_normalizado = normalizar_telefone(telefone)
    email_normalizado = None if email is None else normalizar_email(email)
    conta = exigir_chave_da_transacao(tx, chave)
    ident = novo_id()

    def _cifrar(campo: str, valor: str | None) -> bytes | None:
        if valor is None:
            return None
        return cifrar(chave, valor.encode(), associado=_contexto(ident, campo))

    redigidos: set[CampoRedigido] = set()

    def _sem_cartao(campo: CampoRedigido, valor: str | None) -> str | None:
        if valor is None:
            return None
        limpo = redigir_cartoes(valor)
        if limpo != valor:
            redigidos.add(campo)
        return limpo

    linha = LinhaCifrada(
        telefone=cifrar(
            chave, telefone_normalizado.encode(), associado=_contexto(ident, "telefone")
        ),
        email=_cifrar("email", email_normalizado),
        nome=_cifrar("nome", _sem_cartao(CampoRedigido.NOME, nome)),
        endereco=_cifrar("endereco", _sem_cartao(CampoRedigido.ENDERECO, endereco)),
    )
    telefone_indice = _indice(chave, FinalidadeDoIndice.TELEFONE, telefone_normalizado)
    email_indice = (
        None
        if email_normalizado is None
        else _indice(chave, FinalidadeDoIndice.EMAIL, email_normalizado)
    )
    gravado = repositorio.inserir(tx, conta, ident, telefone_indice, email_indice, linha)
    if gravado is not None:
        return ContatoRegistrado(gravado, True, frozenset(redigidos))
    existente = repositorio.id_por_telefone(tx, conta, telefone_indice)
    if existente is None:
        raise RuntimeError("contato em conflito não encontrado na conta")
    return ContatoRegistrado(existente, False, frozenset(redigidos))


def buscar_por_telefone(tx: Connection, chave: ChaveDaConta, telefone: str) -> uuid.UUID | None:
    """Id do contato com este telefone na conta da transação, por igualdade do índice cego."""
    telefone_normalizado = normalizar_telefone(telefone)
    conta = exigir_chave_da_transacao(tx, chave)
    indice = _indice(chave, FinalidadeDoIndice.TELEFONE, telefone_normalizado)
    return repositorio.id_por_telefone(tx, conta, indice)


def ler_contato(
    tx: Connection, chave: ChaveDaConta, contato_id: uuid.UUID
) -> DadosDoContato | None:
    """Decifra o contato com a chave da conta; `None` se não existe na conta da transação."""
    conta = exigir_chave_da_transacao(tx, chave)
    linha = repositorio.ler(tx, conta, contato_id)
    if linha is None:
        return None

    def _abrir(campo: str, cifrado: bytes | None) -> str | None:
        if cifrado is None:
            return None
        return decifrar(chave, cifrado, associado=_contexto(contato_id, campo)).decode()

    return DadosDoContato(
        telefone=decifrar(
            chave, linha.telefone, associado=_contexto(contato_id, "telefone")
        ).decode(),
        nome=_abrir("nome", linha.nome),
        email=_abrir("email", linha.email),
        endereco=_abrir("endereco", linha.endereco),
    )
