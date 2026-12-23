"""Quem atende a conversa, pelo que a leitura do canal vê (C0.24; ADR-115).

`ControlePeloCanal` é a porta `core.entrada.api.ControleDaConversa`: o atendente que escreve no
canal assume a conversa, e o que encerra o atendimento a devolve ao bot. Só traduz a conversa do
canal para a do core; o controle e a versão dele são de `core.envio` (ADR-54). Recebe a transação da
gravação e nunca a confirma (ADR-82).
"""

from __future__ import annotations

import uuid

from sqlalchemy import Connection

from core.base.api import conta_da_transacao, novo_id
from core.conversas.infra import repositorio
from core.entrada.api import RefConversa
from core.envio import api as envio

__all__ = ["ControlePeloCanal"]


class ControlePeloCanal:
    def __repr__(self) -> str:
        return "ControlePeloCanal()"

    def assumir(self, tx: Connection, conversa: RefConversa) -> None:
        envio.assumir(tx, _conversa_do_core(tx, conversa))

    def devolver_ao_bot(self, tx: Connection, conversa: RefConversa) -> None:
        envio.encerrar_atendimento(tx, _conversa_do_core(tx, conversa))


def _conversa_do_core(tx: Connection, conversa: RefConversa) -> uuid.UUID:
    """O id da conversa no core, criada se o atendente chegou antes do primeiro turno."""
    conta = conta_da_transacao(tx)
    if conversa.canal.tenant_id != conta:
        raise ValueError("conversa de outra conta")
    canal_id = conversa.canal.id
    ident = repositorio.id_da_conversa(tx, conta, canal_id, conversa.conversa)
    if ident is None:
        repositorio.garantir_conversa(tx, conta, novo_id(), canal_id, conversa.conversa)
        ident = repositorio.id_da_conversa(tx, conta, canal_id, conversa.conversa)
    if ident is None:
        raise RuntimeError("a conversa não foi criada")
    return ident
