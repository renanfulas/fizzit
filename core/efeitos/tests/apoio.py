"""Apoio dos testes de aceite da C0.4d: portas falsas e o papel do `bootstrap/`.

O contrato esperado de `core.efeitos.api` está no topo de `test_outbox.py`. Nada aqui importa a
implementação no carregamento: os nomes de `core.efeitos.api` são importados dentro das funções,
para que cada teste falhe sozinho enquanto a api não existe.

- `ProvedorFalso`: o provedor de efeito injetado (`ProvedorDeEfeito`), com modos por operação
  (`ok`, `timeout_enviado`, `timeout_nao_enviado`, `erro_transitorio`, `erro_definitivo`) e a
  leitura de reconciliação. Como o Chatwoot no modo transporte (ADR-96, condição 1), ele **não**
  deduplica pela chave: repetir o envio com a mesma chave gera outro efeito, e `efeitos` conta cada
  um. A reconciliação responde pela verdade do que saiu, salvo quando o teste força
  `indeterminado` (sem consulta confiável).
- `Vigia`: chamada dentro do provedor, confere que nenhuma conexão do pool está em uso e que
  nenhuma sessão do papel da aplicação tem transação aberta ou trava no banco durante a chamada de
  rede (ADR-89).
- `ConferenteFalso`: o conferente de precondições que o `bootstrap/` registra por tipo de agregado
  (na produção, o dono do agregado, numa camada acima). Lê o estado atual do agregado na
  transação de admissão que recebe, com `FOR UPDATE`, numa tabela de andaime dos testes.
- `ciclo`/`ciclos`: o que o worker do `bootstrap/` faz a cada volta: admite numa transação curta,
  chama o provedor sem transação e conclui noutra transação curta. Depois de cada commit, entrega
  os alertas gravados (`entregar`: reserva curta, coletor sem transação, confirmação curta).

Dados fictícios: contas `conta-aaaaaaaaaaaaaaaag` e `conta-bbbbbbbbbbbbbbbbr`, "Cliente Teste" e
marcadores de texto.
"""

from __future__ import annotations

import base64
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, text

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
INICIO = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)
EM_VOO = timedelta(seconds=60)
ESPERA = timedelta(seconds=10)
PRAZO = timedelta(minutes=30)
LOTE = 50
ACAO = "enviar_mensagem"
ANDAIME = "teste_efeitos"


# ---------------------------------------------------------------------------------------------
# Cofre e relógio
# ---------------------------------------------------------------------------------------------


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
    """Relógio UTC controlado pelo teste; compartilhado entre despachantes e threads."""

    agora: datetime = INICIO
    _trava: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __call__(self) -> datetime:
        with self._trava:
            return self.agora

    def avancar(self, delta: timedelta) -> None:
        with self._trava:
            self.agora += delta


# ---------------------------------------------------------------------------------------------
# Carga com dado pessoal fictício e as formas em que ela vaza
# ---------------------------------------------------------------------------------------------


def carga(marcador: str) -> bytes:
    """Carga de uma mensagem ao cliente: tem nome e texto livre, logo é dado pessoal."""
    return ('{"para": "Cliente Teste", "texto": "Seu pedido ' + marcador + ' saiu"}').encode()


def formas(marcador: str) -> list[str]:
    """O marcador e as formas em que uma carga costuma vazar: hexadecimal, base64 e repr."""
    dado = carga(marcador)
    return [
        marcador,
        marcador.encode().hex(),
        dado.hex(),
        base64.b64encode(dado).decode(),
        base64.b64encode(marcador.encode()).decode(),
    ]


# ---------------------------------------------------------------------------------------------
# Vigia: nada de conexão, transação ou trava durante a chamada de rede
# ---------------------------------------------------------------------------------------------


class Vigia:
    """Fotografa o banco no meio da chamada de rede e anota cada violação da ADR-89."""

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
# Provedor de efeito falso
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Chamada:
    tipo: str  # "executar" ou "reconciliar"
    conta: str
    operacao_id: UUID
    chave: str
    destinatario: UUID | None
    carga: bytes


class ProvedorFalso:
    """`ProvedorDeEfeito` falso; o roteiro de cada operação diz o que acontece em cada envio."""

    def __init__(self, vigia: Vigia | None = None, atraso: float = 0.0) -> None:
        self.vigia = vigia
        self.atraso = atraso
        self._trava = threading.Lock()
        self.chamadas: list[Chamada] = []
        # Efeito real no mundo: chave de idempotência -> ids externos (um por mensagem que saiu).
        self.efeitos: dict[str, list[str]] = defaultdict(list)
        self.roteiro: dict[UUID, list[str]] = defaultdict(list)
        self.reconciliacao: dict[UUID, list[str]] = defaultdict(list)
        self.sempre_indeterminado: set[UUID] = set()
        self.em_voo: dict[UUID | None, int] = defaultdict(int)
        self.violacoes: list[str] = []
        self.ordem: dict[UUID, list[UUID]] = defaultdict(list)
        self._contador = 0

    # -- api do provedor ---------------------------------------------------------------------

    def executar(self, efeito: Any) -> str:
        self._anotar("executar", efeito)
        with self._trava:
            modo = (
                self.roteiro[efeito.operacao_id].pop(0)
                if self.roteiro[efeito.operacao_id]
                else "ok"
            )
            destinatario = efeito.destinatario
            if destinatario is not None:
                self.em_voo[destinatario] += 1
                if self.em_voo[destinatario] > 1:
                    self.violacoes.append("duas tentativas em voo para o mesmo destinatário")
                self.ordem[destinatario].append(efeito.operacao_id)
        try:
            if self.vigia is not None:
                self.vigia.conferir("executar")
            if self.atraso:
                time.sleep(self.atraso)
            return self._resolver(modo, efeito)
        finally:
            if destinatario is not None:
                with self._trava:
                    self.em_voo[destinatario] -= 1

    def reconciliar(self, efeito: Any) -> Any:
        from core.efeitos.api import Reconciliacao, Reconciliado

        self._anotar("reconciliar", efeito)
        if self.vigia is not None:
            self.vigia.conferir("reconciliar")
        with self._trava:
            fila = self.reconciliacao[efeito.operacao_id]
            forcada = fila.pop(0) if fila else None
            if efeito.operacao_id in self.sempre_indeterminado or forcada == "indeterminado":
                return Reconciliado(situacao=Reconciliacao.INDETERMINADO)
            saidas = self.efeitos.get(efeito.chave_idempotencia, [])
        if saidas:
            return Reconciliado(situacao=Reconciliacao.EFETIVADO, id_externo=saidas[0])
        return Reconciliado(situacao=Reconciliacao.NAO_EFETIVADO)

    # -- apoio -------------------------------------------------------------------------------

    def _anotar(self, tipo: str, efeito: Any) -> None:
        with self._trava:
            self.chamadas.append(
                Chamada(
                    tipo=tipo,
                    conta=efeito.conta,
                    operacao_id=efeito.operacao_id,
                    chave=efeito.chave_idempotencia,
                    destinatario=efeito.destinatario,
                    carga=bytes(efeito.carga),
                )
            )

    def _efetivar(self, efeito: Any) -> str:
        with self._trava:
            self._contador += 1
            id_externo = f"externo-{self._contador:04d}"
            self.efeitos[efeito.chave_idempotencia].append(id_externo)
            return id_externo

    def _resolver(self, modo: str, efeito: Any) -> str:
        from core.efeitos.api import EfeitoDesconhecido, EfeitoRecusado

        if modo == "ok":
            return self._efetivar(efeito)
        if modo == "timeout_enviado":
            # A mensagem saiu; a resposta se perdeu.
            self._efetivar(efeito)
            raise EfeitoDesconhecido("tempo esgotado")
        if modo == "timeout_nao_enviado":
            # Erro cru de biblioteca de rede, que costuma trazer o corpo da requisição.
            raise TimeoutError("tempo esgotado enviando " + bytes(efeito.carga).decode())
        if modo == "erro_transitorio":
            raise EfeitoRecusado("limite_de_taxa", definitivo=False)
        if modo == "erro_definitivo":
            raise EfeitoRecusado("destino_invalido", definitivo=True)
        raise AssertionError(f"modo desconhecido no roteiro: {modo}")

    # -- leitura para as asserções -----------------------------------------------------------

    def tipos(self, operacao_id: UUID) -> list[str]:
        return [c.tipo for c in self.chamadas if c.operacao_id == operacao_id]

    def executadas(self) -> list[UUID]:
        return [c.operacao_id for c in self.chamadas if c.tipo == "executar"]

    def chaves(self, operacao_id: UUID) -> set[str]:
        return {c.chave for c in self.chamadas if c.operacao_id == operacao_id}


# ---------------------------------------------------------------------------------------------
# Conferente de precondições e o estado do agregado (andaime dos testes)
# ---------------------------------------------------------------------------------------------


def gravar_estado(
    tx: Connection, agregado: UUID, versao: int, versao_controle: int | None = None
) -> None:
    """Grava o estado local do agregado na transação recebida (o papel do dono do agregado)."""
    from core.base.api import conta_da_transacao

    tx.execute(
        text(
            f"INSERT INTO {ANDAIME}.estado (tenant_id, agregado_id, versao, versao_controle) "
            "VALUES (:c, :a, :v, :vc) ON CONFLICT (tenant_id, agregado_id) "
            "DO UPDATE SET versao = excluded.versao, versao_controle = excluded.versao_controle"
        ),
        {"c": conta_da_transacao(tx), "a": agregado, "v": versao, "vc": versao_controle},
    )


class ConferenteFalso:
    """Confere a versão atual do agregado e a versão de controle, na transação de admissão."""

    def __init__(self) -> None:
        self._trava = threading.Lock()
        self.chamadas: list[tuple[str, Any]] = []
        self.violacoes: list[str] = []

    def conferir(self, tx: Connection, conferencia: Any) -> str | None:
        from core.base.api import conta_da_transacao

        if not tx.in_transaction():
            self.violacoes.append("conferência fora de transação")
        conta = conta_da_transacao(tx)
        with self._trava:
            self.chamadas.append((conta, conferencia))
        if conta != conferencia.conta:
            self.violacoes.append("conferência na transação de outra conta")
            return "conta_divergente"
        linha = tx.execute(
            text(
                f"SELECT versao, versao_controle FROM {ANDAIME}.estado "
                "WHERE tenant_id = :c AND agregado_id = :a FOR UPDATE"
            ),
            {"c": conta, "a": conferencia.agregado.id},
        ).first()
        if linha is None:
            return "agregado_ausente"
        if linha.versao != conferencia.versao:
            return "versao_mudou"
        if conferencia.versao_controle is not None and (
            linha.versao_controle != conferencia.versao_controle
        ):
            return "controle_mudou"
        return None

    def de(self, operacao_id: UUID) -> list[tuple[str, Any]]:
        return [c for c in self.chamadas if c[1].operacao_id == operacao_id]


# ---------------------------------------------------------------------------------------------
# Pedido, registro e o despachante
# ---------------------------------------------------------------------------------------------


def pedido(
    *,
    origem: str | None = None,
    destinatario: UUID | None = None,
    agregado: UUID | None = None,
    classe: str = "transacional",
    tipo_agregado: str = "rascunho",
    revisao: int = 1,
    versao: int = 1,
    versao_controle: int | None = None,
    precondicoes: Mapping[str, Any] | None = None,
    marcador: str = "MARCADOR-0001",
    uso: tuple[tuple[str, int], ...] = (),
    acao: str = ACAO,
) -> Any:
    """Monta um `PedidoDeOperacao`; os valores padrão formam um pedido transacional válido."""
    from core.efeitos.api import ClasseDoEfeito, PedidoDeOperacao, RefAgregado, Uso

    return PedidoDeOperacao(
        origem=origem or f"kernel:confirmacao:{uuid4()}",
        acao=acao,
        classe=ClasseDoEfeito(classe),
        agregado=RefAgregado(tipo=tipo_agregado, id=agregado or uuid4()),
        revisao=revisao,
        versao=versao,
        precondicoes=dict(precondicoes or {}),
        versao_controle=versao_controle,
        destinatario=destinatario,
        carga=carga(marcador),
        uso=tuple(Uso(medida=m, quantidade=q) for m, q in uso),
    )


def registrar(engine: Engine, chave: Any, conta: str, **campos: Any) -> Any:
    """Grava o estado do agregado e registra a operação na mesma transação; devolve o registro."""
    from core.base.api import transacao
    from core.efeitos.api import registrar_operacao

    campos.setdefault("agregado", uuid4())
    novo = pedido(**campos)
    with transacao(engine, conta) as tx:
        gravar_estado(tx, novo.agregado.id, novo.versao, novo.versao_controle)
        return registrar_operacao(tx, chave, novo)


@dataclass
class Cena:
    despachante: Any
    provedor: ProvedorFalso
    conferente: ConferenteFalso
    relogio: Relogio
    alertas: list[Any]


def cena(
    chaves: Mapping[str, Any],
    *,
    provedor: ProvedorFalso | None = None,
    conferente: ConferenteFalso | None = None,
    relogio: Relogio | None = None,
    alertas: list[Any] | None = None,
) -> Cena:
    """Um despachante novo (o worker do `bootstrap/` depois de subir); portas podem ser reusadas."""
    from core.efeitos.api import Despachante, LimitesDoDespacho

    provedor = provedor if provedor is not None else ProvedorFalso()
    conferente = conferente if conferente is not None else ConferenteFalso()
    relogio = relogio if relogio is not None else Relogio()
    alertas = alertas if alertas is not None else []
    despachante = Despachante(
        provedor=provedor,
        conferente=conferente,
        chaves=lambda conta: chaves[conta],
        alertar=alertas.append,
        relogio=relogio,
        # Sem janela de silêncio do alerta da conta: os aceites da C0.4d contam um
        # `chave_indisponivel` por despachante, cada um com o relógio recomeçado em `INICIO`. A
        # janela padrão tem os testes próprios em `test_alerta_duravel.py`.
        limites=LimitesDoDespacho(
            em_voo=EM_VOO,
            espera=ESPERA,
            prazo_de_reconciliacao=PRAZO,
            lote=LOTE,
            silencio_da_conta=None,
        ),
    )
    return Cena(despachante, provedor, conferente, relogio, alertas)


def entregar(despachante: Any, engine: Engine, conta: str) -> Any:
    """Entrega dos alertas gravados, depois do commit: reserva curta, coletor sem transação,
    confirmação curta (issue #63, ADR-89). Devolve a `EntregaDeAlertas`, ou `None` sem alerta."""
    from core.base.api import transacao

    with transacao(engine, conta) as tx:
        reservados = list(despachante.reservar_alertas(tx))
    if not reservados:
        return None
    entrega = despachante.entregar_alertas(reservados)
    with transacao(engine, conta) as tx:
        despachante.confirmar_alertas(tx, entrega)
    return entrega


def admitir(despachante: Any, engine: Engine, conta: str) -> list[Any]:
    """Admissão numa transação curta e, depois do commit, a entrega dos alertas dela."""
    from core.base.api import transacao

    with transacao(engine, conta) as tx:
        tentativas = list(despachante.admitir(tx))
    entregar(despachante, engine, conta)
    return tentativas


def concluir(despachante: Any, engine: Engine, conta: str, tentativa: Any, desfecho: Any) -> None:
    """Conclusão numa transação curta e, depois do commit, a entrega dos alertas dela."""
    from core.base.api import transacao

    with transacao(engine, conta) as tx:
        despachante.concluir(tx, tentativa, desfecho)
    entregar(despachante, engine, conta)


def ciclo(despachante: Any, engine: Engine, *contas: str) -> list[Any]:
    """Uma volta do worker: admissão curta, rede sem transação, conclusão curta (ADR-89)."""
    feitas: list[Any] = []
    for conta in contas:
        tentativas = admitir(despachante, engine, conta)
        for tentativa in tentativas:
            desfecho = despachante.executar(tentativa)
            concluir(despachante, engine, conta, tentativa, desfecho)
        feitas.extend(tentativas)
    return feitas


def ciclos(
    despachante: Any, engine: Engine, relogio: Relogio, *contas: str, voltas: int = 8
) -> None:
    """Várias voltas, avançando `ESPERA` entre elas (bem menos que `PRAZO` no total)."""
    for _ in range(voltas):
        ciclo(despachante, engine, *contas)
        relogio.avancar(ESPERA)


def situacao(engine: Engine, conta: str, operacao_id: UUID) -> Any:
    from core.base.api import transacao
    from core.efeitos import api

    with transacao(engine, conta, somente_leitura=True) as tx:
        return api.situacao(tx, operacao_id)


def motivos(alertas: Iterable[Any], operacao_id: UUID) -> list[str]:
    return [str(a.motivo) for a in alertas if a.operacao_id == operacao_id]


# ---------------------------------------------------------------------------------------------
# Leitura do banco pelo administrador (acima da RLS)
# ---------------------------------------------------------------------------------------------


def tabelas_de_efeitos(admin: Engine) -> list[str]:
    with admin.connect() as con:
        return [
            str(r[0])
            for r in con.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'core' "
                    "AND tablename LIKE 'efeitos\\_%' ORDER BY 1"
                )
            )
        ]


def linhas_de_efeitos(admin: Engine) -> list[str]:
    """Toda linha de toda tabela `core.efeitos_*` como texto (bytea sai em hexadecimal)."""
    linhas: list[str] = []
    with admin.connect() as con:
        for tabela in tabelas_de_efeitos(admin):
            linhas.extend(
                str(r[0]) for r in con.execute(text(f'SELECT t::text FROM core."{tabela}" t'))
            )
    return linhas


def contar(admin: Engine, sql: str, **parametros: Any) -> int:
    with admin.connect() as con:
        return int(con.execute(text(sql), parametros).scalar_one())


def operacoes_da_origem(admin: Engine, conta: str, origem: str) -> int:
    return contar(
        admin,
        "SELECT count(*) FROM core.efeitos_operacao WHERE tenant_id = :c AND origem = :o",
        c=conta,
        o=origem,
    )


def esperar(condicao: Callable[[], bool], limite: float = 30.0) -> bool:
    fim = time.monotonic() + limite
    while time.monotonic() < fim:
        if condicao():
            return True
        time.sleep(0.01)
    return condicao()
