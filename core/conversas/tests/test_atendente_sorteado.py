"""Histórias sorteadas de quem atende a conversa (C0.24; ADR-115), com leituras fora de ordem e o
turno e o envio no meio.

O sorteio tem semente fixa: a mesma história sempre. Um modelo de uma linha diz de quem é a conversa
e o que o bot ainda pode responder; o resto é a loja inteira contra Postgres.

Limite aceito, que o modelo tolera: encerrar não gera aviso, então a resposta que sai antes da
leitura seguinte ainda pode ser a de uma mensagem recém-encerrada (`encerradas_sem_ler`).
"""

from __future__ import annotations

import random
from collections import Counter
from datetime import timedelta

import pytest
from sqlalchemy import Engine

from core.base.api import transacao
from core.conversas.api import Reivindicacao
from core.conversas.infra import repositorio
from core.conversas.tests.apoio import A, Relogio, chaves_ficticias, engine_curto, limpar_core
from core.conversas.tests.apoio_refeitas import HUMANO, REF, Loja
from core.entrada import api as entrada
from core.envio import api as envio

pytestmark = pytest.mark.banco

HISTORIAS = 8
PASSOS = 16
SEGUNDO = timedelta(seconds=1)
ACOES = (
    *("cliente",) * 3,
    "atendente",
    "encerra",
    *("le",) * 2,
    "le e guarda",
    "grava a guardada",
    "reivindica",
    "conclui",
    "turno",
    *("envia",) * 2,
    "rele",
    "espera",
)


class Historia:
    def __init__(self, engine: Engine, sorteio: random.Random) -> None:
        self.loja = Loja(engine, chaves_ficticias(), Relogio())
        self.sorteio = sorteio
        self.dono, self.abertas = envio.Controle.BOT, list[str]()
        self.encerradas_sem_ler: list[str] = []
        self.passos: list[str] = []
        self.guardadas: list[entrada.LeituraFeita] = []
        self.turno: Reivindicacao | None = None
        self.ler()
        self.loja.relogio.avancar(SEGUNDO)

    def ler(self) -> None:
        self.gravar(self.loja.ler_da_rede())
        self.encerradas_sem_ler = []

    def gravar(self, feita: entrada.LeituraFeita) -> None:
        """A leitura velha pode ser recusada: a conversa é lida de novo depois."""
        with transacao(self.loja.engine, A) as tx:
            self.loja.leitura.gravar(tx, feita)

    def envia(self) -> None:
        ja = len(self.loja.canal.enviadas)
        self.loja.despachar()
        for fala in self.loja.canal.enviadas[ja:]:
            assert self.dono is envio.Controle.BOT, ("falou por cima do atendente", self.passos)
            podia = {*self.abertas, *self.encerradas_sem_ler}
            assert set(_textos(fala)) <= podia, ("respondeu o fechado", self.passos)

    def passo(self, acao: str) -> None:
        self.passos.append(acao)
        loja = self.loja
        if acao == "cliente":
            texto = f"m{len(self.passos)}"
            loja.canal.escrever(texto)
            self.abertas.append(texto)
        elif acao == "atendente":
            loja.canal.escrever("Aqui é o atendente", HUMANO)
            self.dono, self.abertas = envio.Controle.HUMANO, []
        elif acao == "encerra":
            loja.canal.encerrar()
            self.encerradas_sem_ler += self.abertas
            self.dono, self.abertas = envio.Controle.BOT, []
        elif acao == "le":
            self.ler()
        elif acao == "le e guarda":
            self.guardadas.append(loja.ler_da_rede())
        elif acao == "grava a guardada" and self.guardadas:
            self.gravar(self.guardadas.pop(self.sorteio.randrange(len(self.guardadas))))
        elif acao == "reivindica" and self.turno is None:
            self.turno = loja.reivindicar()
        elif acao == "conclui":
            self.concluir()
        elif acao == "turno" and self.turno is None:
            loja.responder()
        elif acao == "envia":
            self.envia()
        elif acao == "rele":
            with transacao(loja.engine, A) as tx:
                devidas = entrada.conversas_a_reler(tx, limite=10)
            if devidas:
                self.ler()
        loja.relogio.avancar(timedelta(minutes=2) if acao == "espera" else SEGUNDO)

    def concluir(self) -> None:
        if self.turno is not None:
            self.loja.concluir(self.turno)
        self.turno = None

    def terminar(self) -> None:
        self.concluir()
        for feita in self.guardadas:
            self.gravar(feita)
        for _ in range(8):
            self.ler()
            self.loja.responder()
            self.envia()
            self.loja.relogio.avancar(timedelta(minutes=2))

    def controle(self) -> envio.Controle:
        with transacao(self.loja.engine, A) as tx:
            ident = repositorio.id_da_conversa(tx, A, REF.canal.id, REF.conversa)
            if ident is None:
                return envio.Controle.BOT
            return envio.estado_do_controle(tx, ident).controle


def _textos(fala: str) -> list[str]:
    return fala.removeprefix("R: ").split(" + ")


@pytest.mark.parametrize("semente", range(6))
def test_nenhuma_historia_sorteada_quebra_a_regra(
    engine_admin: Engine, engine_app: Engine, semente: int
) -> None:
    sorteio = random.Random(semente)
    engine = engine_curto(engine_app)
    try:
        for _ in range(HISTORIAS):
            limpar_core(engine_admin)
            historia = Historia(engine, sorteio)
            for _ in range(PASSOS):
                historia.passo(sorteio.choice(ACOES))
            historia.terminar()
            assert historia.controle() is historia.dono, ("dono errado", historia.passos)
            ditas = Counter(t for f in historia.loja.canal.enviadas for t in _textos(f))
            assert max(ditas.values(), default=1) == 1, ("respondeu duas vezes", historia.passos)
            if historia.dono is envio.Controle.BOT:
                assert set(historia.abertas) <= set(ditas), ("sem resposta", historia.passos)
    finally:
        engine.dispose()
