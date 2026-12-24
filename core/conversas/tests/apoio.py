"""Apoio dos testes de aceite da C0.6 em `conversas`.

Um módulo só importa a `api` do outro, nem nos testes (`tests/test_core_modulos.py`); por isso
este apoio não usa o apoio do ingress de `core/entrada/tests` e alimenta a fila do turno como o
`bootstrap/` faria depois da admissão: `core.entrada.api.Envelopes(...).entregar(tx, evento)` com
um `EventoAdmitido` de rota fictícia, numa transação curta da conta.

Nada aqui importa a implementação nova no carregamento: `api()` busca o módulo em tempo de
execução, para que cada teste falhe sozinho enquanto a api não existe e o `mypy` passe antes e
depois.

Dados fictícios: conta `conta-aaaaaaaaaaaaaaaag`, "Cliente Teste" e WAMID sintético (menos de 24
caracteres depois de `wamid.`).
"""

from __future__ import annotations

import importlib
import os
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, text

from contracts.canal import CanalRef
from contracts.interpretacao import MensagemRecebida
from contracts.rotas import OrigemAutenticada, RotaResolvida
from core.entrada.api import EventoAdmitido

A = "conta-aaaaaaaaaaaaaaaag"
CANAL_A = CanalRef(tenant_id=A, id="canal-0001")
ORIGEM_A = OrigemAutenticada(namespace="chatwoot:instalacao-aaaa", conexao="inbox-0001")
ROTA_A = RotaResolvida(
    origem=ORIGEM_A,
    tenant_id=A,
    canal=CANAL_A,
    celula="celula-0001",
    vinculo="vinculo-0001",
    geracao=1,
)
INICIO = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)


def api(nome: str) -> Any:
    """O módulo da `api`, sem tipo estático: o nome que faltar levanta `AttributeError` no uso."""
    return importlib.import_module(nome)


@dataclass
class Relogio:
    """Relógio UTC controlado pelo teste; compartilhado entre threads."""

    agora: datetime = INICIO
    _trava: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __call__(self) -> datetime:
        with self._trava:
            return self.agora

    def avancar(self, delta: timedelta) -> None:
        with self._trava:
            self.agora += delta


class CofreFicticio:
    """Cofre em memória com o `CofreDeChaves` de `core.base.api` (compare-and-set)."""

    def __init__(self) -> None:
        self.guardadas: dict[str, bytes] = {}

    def ler(self, conta: str) -> bytes | None:
        return self.guardadas.get(conta)

    def gravar_se_ausente(self, conta: str, embrulhada: bytes) -> bool:
        if conta in self.guardadas:
            return False
        self.guardadas[conta] = embrulhada
        return True

    def apagar(self, conta: str) -> None:
        self.guardadas.pop(conta, None)


def chaves_ficticias(contas: Iterable[str] = (A,)) -> dict[str, Any]:
    from core.base.api import chave_da_conta, criar_chave_da_conta

    cofre = CofreFicticio()
    mestra = os.urandom(32)
    contas = tuple(contas)
    for conta in contas:
        criar_chave_da_conta(cofre, mestra, conta)
    return {conta: chave_da_conta(cofre, mestra, conta) for conta in contas}


def engine_curto(engine_app: Engine) -> Engine:
    """Engine da aplicação por `criar_engine`, pool de uma conexão e espera curta pelo pool."""
    from core.base.api import criar_engine

    url = engine_app.url.render_as_string(hide_password=False)
    return criar_engine(url, pool_size=1, max_overflow=0, pool_timeout=3)


def _tabelas(admin: Engine, filtro: str, parametro: str) -> list[str]:
    with admin.connect() as con:
        return [
            str(r[0])
            for r in con.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'core' "
                    f"AND tablename {filtro} ORDER BY 1"
                ),
                {"p": parametro},
            )
        ]


def limpar_core(admin: Engine) -> None:
    """Esvazia toda tabela de conta do schema `core` (menos as de `base`) antes do teste."""
    tabelas = _tabelas(admin, "NOT LIKE :p", "base\\_%")
    if tabelas:
        with admin.connect() as con:
            con.execute(text(f"TRUNCATE {', '.join(f'core.{t}' for t in tabelas)} CASCADE"))


def linhas(admin: Engine, prefixo: str) -> list[str]:
    """Toda linha de toda tabela `core.<prefixo>*` como texto (bytea sai em hexadecimal)."""
    saida: list[str] = []
    with admin.connect() as con:
        for tabela in _tabelas(admin, "LIKE :p", prefixo.replace("_", "\\_") + "%"):
            saida.extend(
                str(r[0]) for r in con.execute(text(f'SELECT t::text FROM core."{tabela}" t'))
            )
    return saida


def conferir_catalogo(admin: Engine, prefixo: str) -> None:
    """Toda tabela `core.<prefixo>*`: RLS ligada e forçada, só a política padrão, `tenant_id`
    primeiro na chave primária e classe de dado em toda coluna (ADR-37, ADR-42, ADR-94)."""
    from core.base.api import EXPRESSAO_DA_POLITICA, colunas_sem_classe

    achadas = _tabelas(admin, "LIKE :p", prefixo.replace("_", "\\_") + "%")
    assert achadas, f"nenhuma tabela core.{prefixo}*"
    with admin.connect() as con:
        for tabela in achadas:
            ligada, forcada = con.execute(
                text(
                    "SELECT c.relrowsecurity, c.relforcerowsecurity FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'core' AND c.relname = :t"
                ),
                {"t": tabela},
            ).one()
            assert ligada and forcada, f"core.{tabela} sem RLS forçada"
            politicas = con.execute(
                text(
                    "SELECT qual, with_check FROM pg_policies "
                    "WHERE schemaname = 'core' AND tablename = :t"
                ),
                {"t": tabela},
            ).all()
            assert politicas == [(EXPRESSAO_DA_POLITICA, EXPRESSAO_DA_POLITICA)], tabela
            primeira = con.execute(
                text(
                    "SELECT a.attname FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = i.indkey[0] "
                    "WHERE n.nspname = 'core' AND c.relname = :t AND i.indisprimary"
                ),
                {"t": tabela},
            ).scalar_one_or_none()
            assert primeira == "tenant_id", f"core.{tabela}: chave primária sem tenant_id primeiro"
        sem_classe = [c for c in colunas_sem_classe(con) if c.startswith(f"core.{prefixo}")]
    assert sem_classe == []


def wamid_sintetico(sufixo: str) -> str:
    assert len(sufixo) < 24
    return "wamid." + sufixo


class InterpretadorFalso:
    """O conector interpretando o corpo: aqui o corpo é `conversa|id_mensagem|texto`; devolve a
    `MensagemRecebida` do contrato `contracts.interpretacao` (v1)."""

    def interpretar(self, origem: OrigemAutenticada, corpo: bytes) -> MensagemRecebida:
        conversa, id_mensagem, texto = corpo.decode().split("|", 2)
        return MensagemRecebida(
            conversa=conversa,
            remetente="remetente-0001",
            id_mensagem=id_mensagem,
            texto=texto,
        )


@dataclass
class Fila:
    """A admissão já feita pela `Entrada`: entrega envelopes na fila do turno da conta A."""

    chaves: Mapping[str, Any]
    relogio: Relogio
    envelopes: Any = None

    def __post_init__(self) -> None:
        self.envelopes = api("core.entrada.api").Envelopes(
            chaves=lambda conta: self.chaves[conta], interpretador=InterpretadorFalso()
        )

    def mensagem(
        self, engine: Engine, numero: int, conversa: str, texto: str | None = None
    ) -> None:
        from core.base.api import transacao

        evento = EventoAdmitido(
            rota=ROTA_A,
            id_evento=f"evento-{numero:04d}",
            corpo=(
                f"{conversa}|{wamid_sintetico(f'mensagem-{numero:04d}')}|"
                f"{texto or f'Cliente Teste MARCADOR-{numero:04d}'}"
            ).encode(),
            recebido_em=self.relogio(),
            atrasado=False,
        )
        with transacao(engine, A) as tx:
            self.envelopes.entregar(tx, evento)
