"""Apoio dos testes de aceite da C0.6 em `envio`.

Um módulo só importa a `api` do outro, nem nos testes (`tests/test_core_modulos.py`): este apoio
repete, em versão mínima, o cofre, o provedor falso e o ciclo do worker do apoio da C0.4d
(`core/efeitos/tests/apoio.py`), e fala com `efeitos` só pela `core.efeitos.api`.

Nada aqui importa a implementação nova no carregamento: `api()` busca o módulo em tempo de
execução, para que cada teste falhe sozinho enquanto a api não existe e o `mypy` passe antes e
depois.
"""

from __future__ import annotations

import importlib
import os
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

A = "conta-aaaaaaaaaaaaaaaag"
INICIO = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)
ESPERA = timedelta(seconds=10)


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


@dataclass
class Relogio:
    """Relógio UTC controlado pelo teste."""

    agora: datetime = INICIO
    _trava: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __call__(self) -> datetime:
        with self._trava:
            return self.agora

    def avancar(self, delta: timedelta) -> None:
        with self._trava:
            self.agora += delta


class ProvedorFalso:
    """`ProvedorDeEfeito` que aceita tudo e anota a ordem das operações executadas."""

    def __init__(self) -> None:
        self._trava = threading.Lock()
        self.executadas: list[UUID] = []
        self.chaves: dict[str, str] = {}

    def executar(self, efeito: Any) -> str:
        with self._trava:
            self.executadas.append(efeito.operacao_id)
            id_externo = f"externo-{len(self.executadas):04d}"
            self.chaves.setdefault(efeito.chave_idempotencia, id_externo)
            return id_externo

    def reconciliar(self, efeito: Any) -> Any:
        efeitos = api("core.efeitos.api")
        with self._trava:
            saida = self.chaves.get(efeito.chave_idempotencia)
        if saida is None:
            return efeitos.Reconciliado(situacao=efeitos.Reconciliacao.NAO_EFETIVADO)
        return efeitos.Reconciliado(situacao=efeitos.Reconciliacao.EFETIVADO, id_externo=saida)


def ciclos(despachante: Any, engine: Engine, relogio: Relogio, conta: str, voltas: int) -> None:
    """Voltas do worker de efeitos: admissão curta, rede sem transação, conclusão curta."""
    from core.base.api import transacao

    for _ in range(voltas):
        with transacao(engine, conta) as tx:
            tentativas = list(despachante.admitir(tx))
        for tentativa in tentativas:
            desfecho = despachante.executar(tentativa)
            with transacao(engine, conta) as tx:
                despachante.concluir(tx, tentativa, desfecho)
        relogio.avancar(ESPERA)


def situacao(engine: Engine, conta: str, operacao_id: UUID) -> Any:
    from core.base.api import transacao

    with transacao(engine, conta, somente_leitura=True) as tx:
        return api("core.efeitos.api").situacao(tx, operacao_id)


def aviso_transacional(destinatario: UUID, marcador: str) -> Any:
    """Aviso de operação confirmada (pedido confirmado), como o kernel o registra (ADR-58)."""
    efeitos = api("core.efeitos.api")
    return efeitos.PedidoDeOperacao(
        origem=f"kernel:confirmacao:{uuid4()}",
        acao="enviar_mensagem",
        classe=efeitos.ClasseDoEfeito.TRANSACIONAL,
        agregado=efeitos.RefAgregado(tipo="rascunho", id=uuid4()),
        revisao=1,
        versao=1,
        precondicoes={},
        versao_controle=None,
        destinatario=destinatario,
        carga=('{"para": "Cliente Teste", "texto": "' + marcador + '"}').encode(),
    )


def despachante(chaves: Mapping[str, Any], provedor: ProvedorFalso, relogio: Relogio) -> Any:
    """O worker de efeitos do `bootstrap/` com o conferente do controle para conversa."""
    efeitos = api("core.efeitos.api")
    return efeitos.Despachante(
        provedor=provedor,
        conferente=ConferenteComposto(),
        chaves=lambda conta: chaves[conta],
        alertar=lambda alerta: None,
        relogio=relogio,
        limites=efeitos.LimitesDoDespacho(
            em_voo=timedelta(seconds=60),
            espera=ESPERA,
            prazo_de_reconciliacao=timedelta(minutes=30),
            lote=50,
        ),
    )


class ConferenteComposto:
    """O que o `bootstrap/` registra: o controle do `envio` para toda operação conversacional
    **ou** de agregado conversa, roteado pela classe e não só pelo tipo do agregado (achado A3 do
    #69); o resto aceita. O registro em `core.efeitos` já recusa conversacional de outro agregado,
    e o `ConferenteDoControle` bloqueia o que não for conversacional da conversa."""

    def __init__(self) -> None:
        self.controle = api("core.envio.api").ConferenteDoControle()

    def conferir(self, tx: Any, conferencia: Any) -> str | None:
        efeitos = api("core.efeitos.api")
        if (
            conferencia.classe is efeitos.ClasseDoEfeito.CONVERSACIONAL
            or conferencia.agregado.tipo == api("core.envio.api").AGREGADO_CONVERSA
        ):
            resultado: str | None = self.controle.conferir(tx, conferencia)
            return resultado
        return None


def api(nome: str) -> Any:
    """O módulo da `api`, sem tipo estático: o nome que faltar levanta `AttributeError` no uso."""
    return importlib.import_module(nome)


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
