"""Apoio dos testes da entrada por leitura (C0.20; ADR-110).

- `Provedor`: a caixa de um canal num provedor falso, sobre o `LeitorFalso` do contrato. O teste
  escreve como cliente, humano ou bot e escolhe a hora, a posição e se a conversa "mudou".
- `ControleAnotado`: quem atende a conversa, no lugar de `core.conversas` (camada de cima).
- `varrer` e `avisar`: o papel do `bootstrap/`, com transação curta e rede alternadas.

Só dados fictícios.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, Engine, text

from contracts.canal import CanalRef, ConversaNoCanal
from contracts.fakes.leitura import LeitorFalso
from contracts.interpretacao import MensagemRecebida
from contracts.leitura import AutorDaMensagem, ConversaLida, MensagemLida
from core.entrada.api import (
    MODULO_DO_ALERTA,
    LeituraDoCanal,
    LeituraFeita,
    LimitesDaLeitura,
    RefConversa,
    ResultadoDaLeitura,
)
from core.entrada.tests.apoio_ingress import CANAL_A, Relogio

CONVERSA = "conversa-0001"
CLIENTE, HUMANO, BOT = AutorDaMensagem.CLIENTE, AutorDaMensagem.HUMANO, AutorDaMensagem.BOT
MINUTO = timedelta(minutes=1)


def mensagem(
    id_mensagem: str,
    escrita_em: datetime,
    autor: AutorDaMensagem = CLIENTE,
    *,
    conversa: str = CONVERSA,
    texto: str | None = None,
    contato: str | None = "contato-0001",
    remetente: str = "remetente-0001",
    midias: tuple[str, ...] = (),
) -> MensagemLida:
    recebida = MensagemRecebida(
        conversa=conversa,
        remetente=remetente,
        id_mensagem=f"wamid.{id_mensagem}",
        texto=f"Cliente Teste: {id_mensagem}" if texto is None else texto,
        midias=midias,
        contato=contato,
    )
    return MensagemLida(
        id=id_mensagem,
        autor=autor,
        escrita_em=escrita_em,
        recebida=recebida if autor is CLIENTE else None,
    )


def sumir_com_encerramentos(leitor: LeitorFalso, conversa: str = CONVERSA) -> None:
    """O leitor deixa de informar os encerramentos já feitos: quem resolveu foi removido ou
    renomeado no provedor, e sem prova de que foi uma pessoa ele não conta. Ficam guardados à parte:
    o fake conta os encerramentos para dar o id, e um id de provedor não se repete."""
    sumidos = leitor._encerrados.pop(conversa, [])
    leitor._encerrados.setdefault("sumidos", []).extend(sumidos)


@dataclass
class Provedor:
    """A caixa do canal. As mensagens ficam da mais nova para a mais antiga, como no contrato."""

    relogio: Relogio
    canal: CanalRef = CANAL_A
    leitor: LeitorFalso = field(init=False)

    def __post_init__(self) -> None:
        self.leitor = LeitorFalso(canal=self.canal, conversas=[], mensagens={}, alheias=[])

    def ref(self, conversa: str = CONVERSA) -> ConversaNoCanal:
        return ConversaNoCanal(canal=self.canal, id=conversa)

    def escrever(
        self,
        id_mensagem: str,
        autor: AutorDaMensagem = CLIENTE,
        *,
        conversa: str = CONVERSA,
        ha: timedelta = timedelta(0),
        posicao: int = 0,
        altera: bool = True,
        **campos: Any,
    ) -> MensagemLida:
        """`ha`: quanto tempo atrás foi escrita. `posicao`: quantas mais novas ficam na frente.
        `altera=False`: a listagem de alteradas não mostra a mudança."""
        agora = self.relogio()
        nova = mensagem(id_mensagem, agora - ha, autor, conversa=conversa, **campos)
        self.leitor.mensagens.setdefault(conversa, []).insert(posicao, nova)
        anterior = next((c for c in self.leitor.conversas if c.conversa.id == conversa), None)
        espera = None if anterior is None else anterior.esperando_desde
        if autor is CLIENTE:
            espera = nova.escrita_em if espera is None else espera
        elif autor in (HUMANO, BOT):
            espera = None
        if not altera:
            alterada = nova.escrita_em if anterior is None else anterior.alterada_em
        else:
            alterada = agora
        self.definir(conversa, alterada, espera)
        return nova

    def sumir_com_encerramentos(self, conversa: str = CONVERSA) -> None:
        sumir_com_encerramentos(self.leitor, conversa)

    def apagar(self, id_mensagem: str, conversa: str = CONVERSA) -> None:
        """A mensagem some do provedor."""
        mensagens = self.leitor.mensagens[conversa]
        mensagens[:] = [m for m in mensagens if m.id != id_mensagem]

    def definir(self, conversa: str, alterada_em: datetime, espera: datetime | None) -> None:
        self.leitor.conversas = [c for c in self.leitor.conversas if c.conversa.id != conversa]
        self.leitor.conversas.append(
            ConversaLida(
                conversa=self.ref(conversa), alterada_em=alterada_em, esperando_desde=espera
            )
        )


@dataclass
class ControleAnotado:
    """`ControleDaConversa` que só anota. `falha`: a próxima troca levanta, uma vez."""

    trocas: list[tuple[str, str]] = field(default_factory=list)
    falha: bool = False

    def assumir(self, tx: Connection, conversa: RefConversa) -> None:
        self._anotar("humano", conversa)

    def devolver_ao_bot(self, tx: Connection, conversa: RefConversa) -> None:
        self._anotar("bot", conversa)

    def _anotar(self, quem: str, conversa: RefConversa) -> None:
        if self.falha:
            self.falha = False
            raise RuntimeError("falha provocada na troca de controle")
        self.trocas.append((conversa.conversa, quem))


def montar_leitura(
    chaves: Mapping[str, Any],
    relogio: Relogio,
    *,
    versoes: Any | None = None,
    controle: Any | None = None,
    **ajustes: Any,
) -> LeituraDoCanal:
    return LeituraDoCanal(
        chaves=lambda conta: chaves[conta],
        controle=ControleAnotado() if controle is None else controle,
        relogio=relogio,
        limites=LimitesDaLeitura(**ajustes),
        versoes_do_indice=versoes,
    )


def ler_varredura(engine: Engine, leitura: LeituraDoCanal, provedor: Provedor) -> LeituraFeita:
    """A varredura até antes de gravar."""
    from core.base.api import transacao

    conta = provedor.canal.tenant_id
    with transacao(engine, conta) as tx:
        varredura = leitura.iniciar(tx, provedor.canal)
    listagem = leitura.listar(provedor.leitor, varredura)
    with transacao(engine, conta) as tx:
        plano = leitura.planejar(tx, listagem)
    return leitura.ler(provedor.leitor, plano)


def ler_aviso(
    engine: Engine, leitura: LeituraDoCanal, provedor: Provedor, conversa: str = CONVERSA
) -> LeituraFeita:
    """A leitura acordada por um aviso até antes de gravar."""
    from core.base.api import transacao

    with transacao(engine, provedor.canal.tenant_id) as tx:
        plano = leitura.planejar_aviso(tx, provedor.ref(conversa))
    return leitura.ler(provedor.leitor, plano)


def gravar(engine: Engine, leitura: LeituraDoCanal, feita: LeituraFeita) -> ResultadoDaLeitura:
    from core.base.api import transacao

    with transacao(engine, feita.plano.canal.tenant_id) as tx:
        return leitura.gravar(tx, feita)


def varrer(engine: Engine, leitura: LeituraDoCanal, provedor: Provedor) -> ResultadoDaLeitura:
    return gravar(engine, leitura, ler_varredura(engine, leitura, provedor))


def avisar(
    engine: Engine, leitura: LeituraDoCanal, provedor: Provedor, conversa: str = CONVERSA
) -> ResultadoDaLeitura:
    return gravar(engine, leitura, ler_aviso(engine, leitura, provedor, conversa))


def vigiar(engine: Engine, leitura: LeituraDoCanal, canal: CanalRef = CANAL_A) -> bool:
    from core.base.api import transacao

    with transacao(engine, canal.tenant_id) as tx:
        return leitura.vigiar(tx, canal)


def alertas(engine: Engine, conta: str = CANAL_A.tenant_id) -> list[str]:
    """Motivos dos alertas duráveis da entrada que esperam entrega na conta."""
    from core.base.api import transacao
    from core.efeitos.api import listar_alertas_pendentes

    with transacao(engine, conta, somente_leitura=True) as tx:
        return [a.motivo for a in listar_alertas_pendentes(tx, modulo=MODULO_DO_ALERTA)]


def marca(admin: Engine, canal: CanalRef = CANAL_A) -> datetime:
    with admin.connect() as con:
        valor = con.execute(
            text("SELECT marca FROM core.entrada_varredura WHERE tenant_id = :t AND canal_id = :c"),
            {"t": canal.tenant_id, "c": canal.id},
        ).scalar_one()
    assert isinstance(valor, datetime)
    return valor.astimezone(UTC)
