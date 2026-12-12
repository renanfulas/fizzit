"""Cifra e índice cego do id do evento da entrada (issue #54; ADR-95, ADR-97, ADR-98).

O id do evento pode ser o WAMID, que embute o telefone (ADR-98): nas tabelas da entrada ele fica
só cifrado com a chave da conta (na quarentena, a da pseudo-conta da célula) e a deduplicação usa
o índice cego. Nada aqui vai ao SQL em claro, nem loga.

**Índice provisório:** `contracts.privacidade.FinalidadeDoIndice` ainda não tem a finalidade do
id de evento (pedido de contrato registrado no `core/entrada/README.md`). Até lá o índice é
calculado aqui com o mesmo formato de `contracts.privacidade.indice_cego` (HMAC-SHA256 com a chave
de índice da conta, derivada por `core.base.api.chave_do_indice`; prefixo, finalidade `id_evento`
e versão na mensagem; resultado `v<n>:<64 hex>`) e normalização identidade (o id é exato). Quando
a finalidade sair no contrato com normalização identidade, o valor é o mesmo e a troca não exige
reindexar.

Versões vivas (ADR-98): `VersoesDoIndice` tem a versão de escrita primeiro e todas as que ainda
existem no banco. A deduplicação consulta todas, sob trava consultiva derivada da menor versão
viva, para que uma reentrega com índice `v1` depois da troca para `v2` não entre duas vezes.
Rotação em dois passos: primeiro todos os processos com `(1, 2)` (escreve `v1`, consulta as duas),
depois `(2, 1)`; a `v1` só sai da lista quando nenhuma linha a usa.
"""

from __future__ import annotations

import hashlib
import hmac
import uuid
from dataclasses import dataclass

from core.base.api import ChaveDaConta, chave_do_indice, cifrar, decifrar
from core.entrada.dominio.modelos import VersoesDoIndice

_PREFIXO_DA_MENSAGEM = b"fizzit/indice-cego/v1"
_FINALIDADE = b"id_evento"
_SEPARADOR = b"\x1f"
_CAMPO = b"id_evento"


def indice(chave: ChaveDaConta, id_evento: str, versao: int) -> str:
    """Índice cego `v<versao>:<64 hex>` do id do evento com a chave de índice da conta."""
    mensagem = _SEPARADOR.join(
        (_PREFIXO_DA_MENSAGEM, _FINALIDADE, versao.to_bytes(2, "big"), id_evento.encode())
    )
    return (
        f"v{versao}:"
        + hmac.new(chave_do_indice(chave, versao=versao), mensagem, hashlib.sha256).hexdigest()
    )


@dataclass(frozen=True, repr=False)
class IdDoEvento:
    """Os índices do id do evento: o de escrita, os vivos e a chave da trava. `repr` sem índice
    (o índice cego também é dado pessoal, ADR-95)."""

    escrita: str
    vivos: tuple[str, ...]
    trava: int

    def __repr__(self) -> str:
        return "IdDoEvento(<oculto>)"

    __str__ = __repr__


def indices(
    chave: ChaveDaConta, namespace: str, id_evento: str, versoes: VersoesDoIndice
) -> IdDoEvento:
    """Índice de escrita, índices de todas as versões vivas e a chave da trava consultiva.

    A trava vem do índice da menor versão viva, a mesma em processos com listas diferentes durante
    a rotação; colisão entre eventos só serializa, nunca mistura.
    """
    vivos = tuple(indice(chave, id_evento, versao) for versao in versoes.versoes)
    base = indice(chave, id_evento, min(versoes.versoes))
    resumo = hashlib.sha256(
        _SEPARADOR.join((b"entrada/trava-do-evento", namespace.encode(), base.encode()))
    ).digest()
    return IdDoEvento(
        escrita=vivos[0], vivos=vivos, trava=int.from_bytes(resumo[:8], "big", signed=True)
    )


def _associado(tabela: bytes, linha: uuid.UUID) -> bytes:
    return _SEPARADOR.join((tabela, linha.bytes, _CAMPO))


def cifrar_id(chave: ChaveDaConta, id_evento: str, *, tabela: bytes, linha: uuid.UUID) -> bytes:
    """Cifra o id do evento para a linha `linha` de `tabela` (dado associado: tabela, linha e
    campo)."""
    return cifrar(chave, id_evento.encode(), associado=_associado(tabela, linha))


def decifrar_id(chave: ChaveDaConta, cifrado: bytes, *, tabela: bytes, linha: uuid.UUID) -> str:
    """Abre o id do evento da linha; `CifraIlegivel` se não abre com esta chave e esta linha."""
    return decifrar(chave, cifrado, associado=_associado(tabela, linha)).decode()
