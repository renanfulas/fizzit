"""Apoio dos testes de aceite da C0.6: o ingress durável, montado como o `bootstrap/` montaria.

O contrato esperado de `core.entrada.api` está no topo de `test_ingress.py`. Nada aqui importa a
implementação no carregamento: os nomes novos são buscados em tempo de execução por `api()`, para
que cada teste falhe sozinho (`AttributeError`) enquanto a api não existe e para que o `mypy` passe
antes e depois da implementação.

- `AutenticadorDoIngress`: segredo fixo por namespace (uma instalação do Chatwoot por empresa,
  ADR-96, condição 3), com o `Vigia` (cópia do da C0.4d) opcional: a autenticação acontece sem
  conexão, transação nem trava abertas (ADR-89).
- `InterpretadorFalso`: lê o corpo JSON fictício e devolve `MensagemRecebida` do contrato
  `contracts.interpretacao` (v1). Faz o papel do conector, que no `bootstrap/` interpreta o
  payload do provedor; conta as chamadas. É **cru** de propósito (sem `blindar`): o core aplica
  `blindar` por conta própria, e os testes provam isso. O fake publicado
  (`contracts.fakes.interpretacao.InterpretadorFalso`) roda em `test_interpretador_do_contrato.py`.
- `montar`: `Entrada` (C0.4c) com `entregar=Envelopes(...).entregar` (C0.6) e, por padrão, os
  limites da quarentena de interpretação de cada conta (`limites_da_conta`, ADR-100).
- `receber`: o papel da rota HTTP do `bootstrap/`: `preparar` sem transação, `gravar` numa
  transação curta da conta do `Preparado`, e o código HTTP só depois do commit.

Dados fictícios: contas `conta-aaaaaaaaaaaaaaaag` e `conta-bbbbbbbbbbbbbbbbr`, "Cliente Teste", ids
sintéticos (WAMID
com menos de 24 caracteres depois de `wamid.`) e números montados em tempo de execução.
"""

from __future__ import annotations

import hmac
import importlib
import json
import os
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, text

from contracts.canal import CanalRef
from contracts.fakes.rotas import DiretorioFalso
from contracts.interpretacao import MensagemRecebida
from contracts.rotas import ContaDesconhecida, OrigemAutenticada, RotaResolvida
from core.entrada.api import (
    Entrada,
    EventoAutenticado,
    LimitesDaEntrada,
    Recusada,
    RequisicaoDeEntrada,
)
from core.entrada.tests.apoio import ChavesSobDemanda, CifraFalsa

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
CELULA = "celula-0001"
NS_A = "chatwoot:instalacao-aaaa"
NS_B = "chatwoot:instalacao-bbbb"
INBOX_A = "inbox-0001"
INBOX_B = "inbox-0002"
CANAL_A = CanalRef(tenant_id=A, id="canal-0001")
CANAL_B = CanalRef(tenant_id=B, id="canal-0001")
SEGREDOS = {NS_A: b"segredo-" + b"do-ingress-aaaa", NS_B: b"segredo-" + b"do-ingress-bbbb"}
INICIO = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)


class Falha(Exception):
    """Erro depois de `gravar` e antes do commit: a transação inteira é desfeita."""


def api(nome: str = "core.entrada.api") -> Any:
    """O módulo da `api`, sem tipo estático: o nome que faltar levanta `AttributeError` no uso."""
    return importlib.import_module(nome)


# ---------------------------------------------------------------------------------------------
# Relógio, cofre e chaves
# ---------------------------------------------------------------------------------------------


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


def chaves_ficticias(contas: Iterable[str] = (A, B)) -> dict[str, Any]:
    """`ChaveDaConta` de cada conta, com mestra sorteada (nunca fixa no código)."""
    from core.base.api import chave_da_conta, criar_chave_da_conta

    cofre = CofreFicticio()
    mestra = os.urandom(32)
    contas = tuple(contas)
    for conta in contas:
        criar_chave_da_conta(cofre, mestra, conta)
    return {conta: chave_da_conta(cofre, mestra, conta) for conta in contas}


# ---------------------------------------------------------------------------------------------
# Vigia: nada de conexão, transação ou trava durante o que pode esperar rede (o da C0.4d; cada
# módulo só importa a `api` do outro, nem nos testes, por isso a cópia)
# ---------------------------------------------------------------------------------------------


class Vigia:
    """Fotografa o banco no meio de uma chamada a porta externa e anota cada violação (ADR-89)."""

    def __init__(self, admin: Engine, papel_app: str, engines: Iterable[Engine]) -> None:
        self.admin = admin
        self.papel_app = papel_app
        self.engines = list(engines)
        self.violacoes: list[str] = []
        self.conferencias = 0

    def conferir(self, onde: str) -> None:
        self.conferencias += 1
        for engine in self.engines:
            em_uso = engine.pool.checkedout()  # type: ignore[attr-defined]
            if em_uso:
                self.violacoes.append(f"{onde}: {em_uso} conexão do pool em uso")
        with self.admin.connect() as con:
            abertas = con.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE usename = :p "
                    "AND datname = current_database() AND xact_start IS NOT NULL"
                ),
                {"p": self.papel_app},
            ).scalar_one()
            travas = con.execute(
                text(
                    "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
                    "WHERE a.usename = :p AND a.datname = current_database()"
                ),
                {"p": self.papel_app},
            ).scalar_one()
        if abertas:
            self.violacoes.append(f"{onde}: {abertas} transação aberta durante a rede")
        if travas:
            self.violacoes.append(f"{onde}: {travas} trava segurada durante a rede")


# ---------------------------------------------------------------------------------------------
# Banco (administrador, acima da RLS)
# ---------------------------------------------------------------------------------------------


def limpar_core(admin: Engine) -> None:
    """Esvazia toda tabela de conta do schema `core` (menos as de `base`) antes do teste."""
    with admin.connect() as con:
        tabelas = [
            str(r[0])
            for r in con.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'core' "
                    "AND tablename NOT LIKE 'base\\_%' ORDER BY 1"
                )
            )
        ]
        if tabelas:
            con.execute(text(f"TRUNCATE {', '.join(f'core.{t}' for t in tabelas)} CASCADE"))


def engine_curto(engine_app: Engine) -> Engine:
    """Engine da aplicação por `criar_engine`, pool de uma conexão e espera curta pelo pool."""
    from core.base.api import criar_engine

    url = engine_app.url.render_as_string(hide_password=False)
    return criar_engine(url, pool_size=1, max_overflow=0, pool_timeout=3)


def tabelas(admin: Engine, prefixo: str) -> list[str]:
    with admin.connect() as con:
        return [
            str(r[0])
            for r in con.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'core' "
                    "AND tablename LIKE :p ORDER BY 1"
                ),
                {"p": prefixo.replace("_", "\\_") + "%"},
            )
        ]


def linhas(admin: Engine, prefixo: str) -> list[str]:
    """Toda linha de toda tabela `core.<prefixo>*` como texto (bytea sai em hexadecimal)."""
    saida: list[str] = []
    with admin.connect() as con:
        for tabela in tabelas(admin, prefixo):
            saida.extend(
                str(r[0]) for r in con.execute(text(f'SELECT t::text FROM core."{tabela}" t'))
            )
    return saida


def contar(admin: Engine, tabela: str) -> int:
    """Linhas de `core.<tabela>`; 0 se a tabela ainda não existe (a implementação a cria)."""
    if tabela not in tabelas(admin, tabela):
        return 0
    with admin.connect() as con:
        return int(con.execute(text(f'SELECT count(*) FROM core."{tabela}"')).scalar_one())


def conferir_catalogo(admin: Engine, prefixo: str, esperadas: Iterable[str]) -> None:
    """Toda tabela `core.<prefixo>*`: RLS ligada e forçada, só a política padrão, `tenant_id NOT
    NULL` primeiro na chave primária e classe de dado em toda coluna (ADR-37, ADR-42, ADR-94)."""
    from core.base.api import EXPRESSAO_DA_POLITICA, colunas_sem_classe

    achadas = tabelas(admin, prefixo)
    assert achadas, f"nenhuma tabela core.{prefixo}*"
    assert set(achadas) >= set(esperadas), achadas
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


# ---------------------------------------------------------------------------------------------
# Números fictícios montados em tempo de execução (nenhum literal com forma de cartão)
# ---------------------------------------------------------------------------------------------


def com_luhn(prefixo: str) -> str:
    """Acrescenta o dígito verificador de Luhn a `prefixo` (só dígitos)."""
    soma = 0
    for posicao, digito in enumerate(reversed(prefixo)):
        valor = int(digito)
        if posicao % 2 == 0:
            valor *= 2
            if valor > 9:
                valor -= 9
        soma += valor
    return prefixo + str((10 - soma % 10) % 10)


def cartao_de_teste() -> str:
    """Número de teste publicado pelos provedores, em grupos de quatro, montado por partes."""
    return " ".join(["4111", "1111", "1111", "1111"])


def remetente_com_forma_de_cartao() -> str:
    """Id de 13 dígitos começando por 49, Luhn válido: um telefone estrangeiro fictício (prefixo
    de exemplo da Alemanha) que `redigir_cartoes` trocaria se fosse aplicado a campo estruturado."""
    return com_luhn("49" + "30123456" + "78")


def wamid_sintetico(sufixo: str) -> str:
    """WAMID sintético, sem telefone embutido e com menos de 24 caracteres depois de `wamid.`."""
    assert len(sufixo) < 24
    return "wamid." + sufixo


# ---------------------------------------------------------------------------------------------
# Portas falsas
# ---------------------------------------------------------------------------------------------


class AutenticadorDoIngress:
    """Segredo fixo por namespace; cobre a requisição inteira, inclusive o id alegado."""

    def __init__(self, vigia: Any | None = None) -> None:
        self.vigia = vigia
        self._trava = threading.Lock()
        self.chamadas = 0

    def autenticar(self, requisicao: RequisicaoDeEntrada) -> EventoAutenticado | None:
        with self._trava:
            self.chamadas += 1
        if self.vigia is not None:
            self.vigia.conferir("autenticar")
        segredo = SEGREDOS.get(requisicao.namespace)
        if segredo is None or not hmac.compare_digest(requisicao.credencial, segredo):
            return None
        return EventoAutenticado(
            origem=OrigemAutenticada(namespace=requisicao.namespace, conexao=requisicao.conexao),
            id_evento=requisicao.id_evento,
        )


class InterpretadorFalso:
    """O conector interpretando o corpo do provedor (aqui, um JSON fictício)."""

    def __init__(self) -> None:
        self._trava = threading.Lock()
        self.chamadas = 0

    def interpretar(self, origem: OrigemAutenticada, corpo: bytes) -> MensagemRecebida:
        with self._trava:
            self.chamadas += 1
        dados = json.loads(corpo)
        return MensagemRecebida(
            conversa=dados["conversa"],
            remetente=dados["remetente"],
            id_mensagem=dados["id_mensagem"],
            texto=dados["texto"],
            midias=tuple(dados.get("midias", ())),
        )


class SoResolver:
    """Visão só de consulta do diretório, como o `bootstrap/` entrega à `Entrada`."""

    __slots__ = ("_resolver",)

    def __init__(self, diretorio: DiretorioFalso) -> None:
        self._resolver = diretorio.resolver

    def resolver(self, origem: OrigemAutenticada) -> RotaResolvida | ContaDesconhecida:
        return self._resolver(origem)


def corpo(
    *,
    conversa: str = "conversa-0001",
    remetente: str = "remetente-0001",
    id_mensagem: str | None = None,
    texto: str | None = "Cliente Teste: oi",
    midias: Sequence[str] = (),
) -> bytes:
    return json.dumps(
        {
            "conversa": conversa,
            "remetente": remetente,
            "id_mensagem": id_mensagem or wamid_sintetico("id-sintetico-0001"),
            "texto": texto,
            "midias": list(midias),
        }
    ).encode()


def requisicao(
    id_evento: str,
    conteudo: bytes,
    *,
    namespace: str = NS_A,
    conexao: str = INBOX_A,
    credencial: bytes | None = None,
) -> RequisicaoDeEntrada:
    return RequisicaoDeEntrada(
        namespace=namespace,
        conexao=conexao,
        id_evento=id_evento,
        corpo=conteudo,
        credencial=credencial if credencial is not None else SEGREDOS[namespace],
    )


# ---------------------------------------------------------------------------------------------
# Montagem e o papel do ponto de entrada
# ---------------------------------------------------------------------------------------------


def limites(**ajustes: Any) -> LimitesDaEntrada:
    valores: dict[str, Any] = {
        "tamanho_maximo": 4096,
        "taxa_por_origem": 1000,
        "taxa_por_celula": 1000,
        "janela": timedelta(minutes=1),
        "backlog_por_origem": 1000,
        "backlog_por_celula": 1000,
        "retencao": timedelta(hours=24),
        "frescor": timedelta(minutes=10),
    }
    valores.update(ajustes)
    return LimitesDaEntrada(**valores)


def limites_da_conta(**ajustes: Any) -> Any:
    """`LimitesDaQuarentenaDaConta` folgados (ADR-100); o teste ajusta o que quer exercitar."""
    valores: dict[str, Any] = {
        "backlog_por_conta": 1000,
        "backlog_por_namespace": 1000,
        "taxa_por_conta": 1000,
        "taxa_por_namespace": 1000,
        "retencao": timedelta(days=30),
    }
    valores.update(ajustes)
    return api().LimitesDaQuarentenaDaConta(**valores)


_PADRAO: Any = object()


@dataclass
class Ingress:
    entrada: Entrada
    envelopes: Any
    diretorio: DiretorioFalso
    autenticador: AutenticadorDoIngress
    interpretador: InterpretadorFalso
    relogio: Relogio


def montar(
    chaves: Mapping[str, Any] | ChavesSobDemanda,
    *,
    relogio: Relogio | None = None,
    vigia: Any | None = None,
    versoes: Any | None = None,
    cronometro: Callable[[], float] | None = None,
    quarentena_da_conta: Any = _PADRAO,
    **ajustes: Any,
) -> Ingress:
    """Um processo novo do ingress: nada em memória sobrevive de uma montagem para outra.

    `quarentena_da_conta`: o `limites_da_conta` da `Entrada`; por padrão, `limites_da_conta()`
    para toda conta; `None` monta sem ele (a mensagem venenosa não tem onde ficar)."""
    if quarentena_da_conta is _PADRAO:
        padrao = limites_da_conta()
        quarentena_da_conta = lambda _conta: padrao  # noqa: E731
    modulo = api()
    diretorio = DiretorioFalso(
        vinculos=[
            (OrigemAutenticada(namespace=NS_A, conexao=INBOX_A), CANAL_A),
            (OrigemAutenticada(namespace=NS_B, conexao=INBOX_B), CANAL_B),
        ],
        celula=CELULA,
    )
    relogio = relogio if relogio is not None else Relogio()
    autenticador = AutenticadorDoIngress(vigia)
    interpretador = InterpretadorFalso()
    # Um `ChavesSobDemanda` pronto é reusado (dois processos com o mesmo cofre, inclusive a chave
    # da pseudo-conta da quarentena); um dicionário ganha a pseudo-conta sob demanda.
    fonte = chaves if isinstance(chaves, ChavesSobDemanda) else ChavesSobDemanda(chaves)
    envelopes = modulo.Envelopes(
        chaves=fonte, interpretador=interpretador, versoes_do_indice=versoes
    )
    entrada = Entrada(
        celula=CELULA,
        diretorio=SoResolver(diretorio),
        autenticador=autenticador,
        cifra=CifraFalsa(),
        chaves=fonte,
        limites=limites(**ajustes),
        relogio=relogio,
        entregar=envelopes.entregar,
        versoes_do_indice=versoes,
        limites_da_conta=quarentena_da_conta,
        **({} if cronometro is None else {"cronometro": cronometro}),
    )
    return Ingress(entrada, envelopes, diretorio, autenticador, interpretador, relogio)


@dataclass(frozen=True)
class Resposta:
    """O que a rota HTTP do `bootstrap/` devolve ao provedor."""

    status: int
    resultado: Any


def receber(engine: Engine, ingress: Ingress, req: RequisicaoDeEntrada) -> Resposta:
    """Rota HTTP: `preparar` sem transação, `gravar` em transação curta, código após o commit."""
    from core.base.api import transacao

    codigo_http: Callable[[Any], int] = api().codigo_http
    preparado = ingress.entrada.preparar(req)
    if isinstance(preparado, Recusada):
        return Resposta(codigo_http(preparado), preparado)
    with transacao(engine, preparado.conta) as tx:
        resultado = ingress.entrada.gravar(tx, preparado)
    return Resposta(codigo_http(resultado), resultado)


def pendentes(engine: Engine, chaves: Mapping[str, Any], conta: str) -> list[Any]:
    """Envelopes pendentes de turno da conta, conversa a conversa, na ordem da fila."""
    from core.base.api import transacao

    modulo = api()
    with transacao(engine, conta, somente_leitura=True) as tx:
        saida: list[Any] = []
        for ref in modulo.conversas_pendentes(tx, limite=100):
            saida.extend(modulo.envelopes_pendentes(tx, chaves[conta], ref, limite=100))
        return saida
