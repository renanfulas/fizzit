"""Aceite da C0.4c: admissão pré-conta e quarentena cifrada com limites (ADR-57, ADR-59, ADR-71).

Escrito antes do código (risco alto): estes testes falham até `core.entrada.api` oferecer o que
segue. Os testes fazem o papel do `bootstrap/`: só eles abrem transação, por
`core.base.api.transacao` (ADR-82), e a `api` recebe a conexão da etapa.

Contrato esperado de `core.entrada.api`
---------------------------------------

Entradas e portas (injetadas pelo `bootstrap/`):

- `RequisicaoDeEntrada(namespace: str, conexao: str, id_evento: str, corpo: bytes,
  credencial: bytes)`, imutável. `namespace` e `conexao` são o que a requisição alega;
  `id_evento` é o id que a origem dá ao evento (por exemplo o id da mensagem no Chatwoot), nunca o
  id original da Meta, que segue não verificado (ADR-96, condição 2). `repr` sem `corpo` nem
  `credencial`.
- `Autenticador` (`Protocol`): `autenticar(requisicao) -> EventoAutenticado | None`, com a
  `origem: OrigemAutenticada` e o `id_evento` cobertos pela credencial (revisão de segurança do PR
  #44: a deduplicação usa só o id autenticado); `None` é origem não autenticada.
- `CifraDaQuarentena` (`Protocol`): `cifrar(dado: bytes) -> bytes` e `decifrar(dado: bytes) ->
  bytes`, com a chave dedicada da quarentena (exceção restrita da ADR-57 à ADR-11). Em produção, o
  `bootstrap/` liga a cifra de `core/base` da C0.4b com essa chave; aqui o teste injeta uma cifra
  falsa determinística, e a quarentena não pode depender de outra cifra.
- `LimitesDaEntrada(tamanho_maximo: int, taxa_por_origem: int, taxa_por_celula: int,
  janela: timedelta, backlog_por_origem: int, backlog_por_celula: int, retencao: timedelta,
  frescor: timedelta)`, todos finitos.
- `entregar(tx: Connection, evento: EventoAdmitido) -> None`: o passo seguinte da admissão normal
  (o envelope da C0.6, que recifra com a chave da conta), chamado dentro da transação da conta da
  rota.
- `EventoAdmitido`: `rota: RotaResolvida`, `id_evento: str`, `corpo: bytes`, `recebido_em:
  datetime` (UTC, o da primeira chegada) e `atrasado: bool` (`agora - recebido_em > frescor`).

`Entrada(*, celula: str, diretorio: DiretorioDeRotas, autenticador: Autenticador,
cifra: CifraDaQuarentena, limites: LimitesDaEntrada, relogio: Callable[[], datetime],
entregar: Callable[[Connection, EventoAdmitido], None])`:

- Recebe só a porta de consulta: objeto com `vincular` levanta `TypeError` na construção, e o
  código de `core/entrada` não cita `vincular` nem `CadastroDeVinculos` (ADR-81, ADR-88).
- `conta_da_quarentena: str`: a conta (no formato de `transacao`) em que o `bootstrap/` abre as
  transações da quarentena. Não é conta de cliente nem conta padrão: nenhuma rota leva a ela.
- `preparar(requisicao) -> Preparado | Recusada`, sem transação, nesta ordem: (1) tamanho do
  `corpo` acima de `tamanho_maximo` → `Recusada("tamanho")`, sem chamar o autenticador; (2)
  autenticação → `Recusada("nao_autenticada")`, sem consultar o diretório; origem devolvida que não
  é `OrigemAutenticada` exata também é `nao_autenticada`; (3) taxa por origem autenticada e por
  célula na `janela` → `Recusada("taxa_origem")` ou `Recusada("taxa_celula")`; evento recusado não
  consome cota, para que uma origem saturada não esgote a célula; (4) rota pelo diretório.
  `Preparado.conta` é a conta da rota ou `conta_da_quarentena`.
- `gravar(tx, preparado) -> Admitida | Duplicada | EmQuarentena | Recusada`, na transação aberta
  pelo `bootstrap/` com `preparado.conta`. Deduplicação pelo namespace da origem autenticada e o
  `id_evento` (ADR-71), durável no banco (sobrevive a uma `Entrada` nova), nunca por id lido do
  `corpo`. Rota resolvida → `entregar` e `Admitida`; já visto → `Duplicada` sem `entregar`.
  Conta desconhecida → quarentena: `backlog_por_origem` e `backlog_por_celula` cheios dão
  `Recusada("backlog_origem")` ou `Recusada("backlog_celula")`; senão grava cifrado e devolve
  `EmQuarentena`.
- Todo resultado tem `ack: bool`. `Admitida`, `Duplicada` e `EmQuarentena` têm `ack=True` e só
  saem depois da persistência (ou da deduplicação já durável); `Recusada(motivo)` tem `ack=False`,
  nada persiste e o `bootstrap/` responde com o erro do contrato, nunca 200 (ADR-71).
- `listar_quarentena(tx, origem) -> list[ItemDaQuarentena]` (`ItemDaQuarentena.id_evento`),
  `preparar_reprocesso(item) -> Preparado | None` (decifra e resolve a rota; `None` se a conta
  segue desconhecida) e `apagar_da_quarentena(tx, item)`: o reprocessamento volta por `gravar`, a
  admissão normal, e a cópia só sai da quarentena depois que a admissão confirmou. Uma queda entre
  as duas etapas não duplica: o reprocesso seguinte dá `Duplicada`.
- `descartar_vencidas(tx) -> list[RegistroDeDescarte]`: apaga o que passou de `retencao` desde a
  chegada e grava um registro sem conteúdo (`origem`, `id_evento`, `recebido_em`,
  `descartado_em`). Antes do prazo não apaga nada; repetir não duplica o registro.
- `drenar_alertas() -> list[AlertaAgregado]`: um alerta por `(motivo, origem)` desde a drenagem
  anterior, com `quantidade`; `origem` é `None` nos motivos de célula (`taxa_celula`,
  `backlog_celula`) e nos anteriores à autenticação (`tamanho`, `nao_autenticada`). Motivos:
  `tamanho`, `nao_autenticada`, `taxa_origem`, `taxa_celula`, `backlog_origem`, `backlog_celula`,
  `quarentena` (entrou na quarentena: cliente sem resposta, critério 6) e `descarte`. Um
  `AlertaAgregado` tem `motivo`, `celula`, `origem` e `quantidade`; nunca corpo, credencial,
  `id_evento` nem dado do cliente.

Banco (`migrations/core/`):

- `core.entrada_quarentena`: o conteúdo só em `conteudo_cifrado bytea`, saída de `cifrar` sobre
  bytes que trazem o `corpo` como recebido (pode ir junto de outros campos); `namespace`,
  `conexao` e `id_evento` em claro para backlog, deduplicação e reprocesso; `recebido_em` e
  `expira_em = recebido_em + retencao` em `timestamptz`.
- `core.entrada_quarentena_descarte`: `namespace`, `conexao`, `id_evento`, `recebido_em`,
  `descartado_em`; nenhuma coluna `bytea`, `json` ou `jsonb` e nenhuma de conteúdo.
- Nenhuma tabela `core.entrada_*` guarda corpo em claro. Log (`logging`) e alerta sem corpo,
  credencial, nem a forma hexadecimal ou base64 deles (ADR-71, ADR-85).

A ordem dos limites segue a ADR-71: tamanho e autenticação antes de qualquer persistência,
cotas por origem autenticada e por célula, backlog e retenção finitos.
"""

from __future__ import annotations

import ast
import base64
import hashlib
import hmac
import logging
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, text

from contracts.canal import CanalRef
from contracts.fakes.rotas import DiretorioFalso, origem_ficticia
from contracts.rotas import (
    CadastroDeVinculos,
    ContaDesconhecida,
    DiretorioDeRotas,
    OrigemAutenticada,
    RotaResolvida,
)
from core.entrada.tests.apoio import ChavesSobDemanda

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
CELULA = "celula-0001"
NS = "chatwoot:instalacao-0001"
OUTRO_NS = "chatwoot:instalacao-0002"
CANAL_A = CanalRef(tenant_id=A, id="canal-0001")
CANAL_B = CanalRef(tenant_id=B, id="canal-0001")
INICIO = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)
MODULO = Path(__file__).resolve().parent.parent

# Segredos fictícios de teste, montados por concatenação: nunca aparecem em log ou alerta.
SEGREDOS = {NS: b"segredo-" + b"de-teste-0001", OUTRO_NS: b"segredo-" + b"de-teste-0002"}


# ---------------------------------------------------------------------------------------------
# Portas falsas e o papel do bootstrap
# ---------------------------------------------------------------------------------------------


class CifraFalsa:
    """Cifra determinística só para teste: prefixo e XOR com fluxo SHA-256 de uma chave fixa.

    A implementação real é a cifra de `core/base` (C0.4b) com a chave dedicada da quarentena; a
    `Entrada` a recebe injetada, e estes testes não dependem dela.
    """

    PREFIXO = b"cifra-falsa:v1:"

    def __init__(self) -> None:
        self.cifrados: list[bytes] = []

    @staticmethod
    def _fluxo(tamanho: int) -> bytes:
        blocos = (
            hashlib.sha256(b"chave-da-quarentena-de-teste" + i.to_bytes(8, "big")).digest()
            for i in range(tamanho // 32 + 1)
        )
        return b"".join(blocos)[:tamanho]

    def cifrar(self, dado: bytes) -> bytes:
        saida = self.PREFIXO + bytes(
            a ^ b for a, b in zip(dado, self._fluxo(len(dado)), strict=True)
        )
        self.cifrados.append(saida)
        return saida

    def decifrar(self, dado: bytes) -> bytes:
        assert dado.startswith(self.PREFIXO), "decifrar recebeu o que a cifra não produziu"
        corpo = dado[len(self.PREFIXO) :]
        return bytes(a ^ b for a, b in zip(corpo, self._fluxo(len(corpo)), strict=True))


@dataclass
class AutenticadorFalso:
    """Confere a credencial pelo segredo do namespace; conta as chamadas."""

    chamadas: int = 0
    forjar: bool = False

    def autenticar(self, requisicao: Any) -> Any:
        self.chamadas += 1
        segredo = SEGREDOS.get(requisicao.namespace)
        if segredo is None or not hmac.compare_digest(requisicao.credencial, segredo):
            return None
        from core.entrada.api import EventoAutenticado

        if self.forjar:
            # Parece uma origem, mas não é `OrigemAutenticada`: o diretório a recusa.
            forjada = SimpleNamespace(namespace=requisicao.namespace, conexao=requisicao.conexao)
            return EventoAutenticado(origem=forjada, id_evento=requisicao.id_evento)  # type: ignore[arg-type]
        return EventoAutenticado(
            origem=OrigemAutenticada(namespace=requisicao.namespace, conexao=requisicao.conexao),
            id_evento=requisicao.id_evento,
        )


class SoResolver:
    """A visão que o `bootstrap/` entrega ao core: só `resolver`, nunca `vincular`."""

    __slots__ = ("_resolver",)

    def __init__(self, diretorio: DiretorioFalso) -> None:
        self._resolver = diretorio.resolver

    def resolver(self, origem: OrigemAutenticada) -> RotaResolvida | ContaDesconhecida:
        return self._resolver(origem)


@dataclass
class Relogio:
    agora: datetime = INICIO

    def __call__(self) -> datetime:
        return self.agora

    def avancar(self, **delta: float) -> None:
        self.agora += timedelta(**delta)


@dataclass
class Entregas:
    """O passo seguinte da admissão normal; anota a conta da transação e o evento."""

    feitas: list[tuple[str, Any]] = field(default_factory=list)

    def __call__(self, tx: Connection, evento: Any) -> None:
        from core.base.api import conta_da_transacao

        self.feitas.append((conta_da_transacao(tx), evento))


@dataclass
class Cena:
    entrada: Any
    diretorio: DiretorioFalso
    autenticador: AutenticadorFalso
    cifra: CifraFalsa
    relogio: Relogio
    entregas: Entregas
    chaves: Any = None


def _limites(**ajustes: Any) -> Any:
    from core.entrada.api import LimitesDaEntrada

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


def _cena(
    diretorio: DiretorioFalso | None = None, *, cena: Cena | None = None, **limites: Any
) -> Cena:
    """Monta uma `Entrada` com portas falsas; com `cena`, reaproveita as portas (reinício)."""
    from core.entrada.api import Entrada

    base = cena or Cena(
        entrada=None,
        diretorio=diretorio or DiretorioFalso(),
        autenticador=AutenticadorFalso(),
        cifra=CifraFalsa(),
        relogio=Relogio(),
        entregas=Entregas(),
        chaves=ChavesSobDemanda(),
    )
    entrada = Entrada(
        celula=CELULA,
        diretorio=SoResolver(base.diretorio),
        autenticador=base.autenticador,
        cifra=base.cifra,
        chaves=base.chaves,
        limites=_limites(**limites),
        relogio=base.relogio,
        entregar=base.entregas,
    )
    return replace(base, entrada=entrada)


def _requisicao(
    id_evento: str,
    *,
    conexao: str = "inbox-0001",
    namespace: str = NS,
    corpo: bytes | None = None,
    credencial: bytes | None = None,
) -> Any:
    from core.entrada.api import RequisicaoDeEntrada

    return RequisicaoDeEntrada(
        namespace=namespace,
        conexao=conexao,
        id_evento=id_evento,
        corpo=corpo if corpo is not None else _corpo(id_evento),
        credencial=credencial if credencial is not None else SEGREDOS[namespace],
    )


def _corpo(id_evento: str, marcador: str = "", id_meta: str = "wamid.FICTICIO-0001") -> bytes:
    """Payload fictício no formato de um webhook; `id_meta` é o id alegado do provedor."""
    return (
        '{"event": "message_created", "id": "' + id_evento + '", "content": "Cliente Teste '
        "pergunta o horario " + marcador + '", "source_id": "' + id_meta + '"}'
    ).encode()


def _receber(cena: Cena, engine: Engine, requisicao: Any) -> Any:
    """O que o ponto de entrada do `bootstrap/` faz: prepara sem transação, grava numa só."""
    from core.base.api import transacao
    from core.entrada import api

    passo = cena.entrada.preparar(requisicao)
    if isinstance(passo, api.Recusada):
        return passo
    with transacao(engine, passo.conta) as tx:
        return cena.entrada.gravar(tx, passo)


def _reprocessar(cena: Cena, engine: Engine, origem: OrigemAutenticada) -> list[Any]:
    """Job do operador: cada item volta pela admissão normal e só então sai da quarentena."""
    from core.base.api import transacao

    entrada = cena.entrada
    with transacao(engine, entrada.conta_da_quarentena) as tx:
        itens = entrada.listar_quarentena(tx, origem)
    resultados = []
    for item in itens:
        passo = entrada.preparar_reprocesso(item)
        if passo is None:
            continue
        with transacao(engine, passo.conta) as tx:
            resultados.append(entrada.gravar(tx, passo))
        if not resultados[-1].ack:
            continue  # sem ACK do reprocesso, a cópia da quarentena fica (M1)
        with transacao(engine, entrada.conta_da_quarentena) as tx:
            entrada.apagar_da_quarentena(tx, item, resultado=resultados[-1])
    return resultados


def _descartar(cena: Cena, engine: Engine) -> list[Any]:
    from core.base.api import transacao

    with transacao(engine, cena.entrada.conta_da_quarentena) as tx:
        return list(cena.entrada.descartar_vencidas(tx))


def _alertas(cena: Cena) -> dict[tuple[str, OrigemAutenticada | None], int]:
    agregados: dict[tuple[str, OrigemAutenticada | None], int] = {}
    for alerta in cena.entrada.drenar_alertas():
        assert alerta.celula == CELULA
        chave = (alerta.motivo, alerta.origem)
        assert chave not in agregados, f"alerta repetido em vez de agregado: {chave}"
        agregados[chave] = alerta.quantidade
    return agregados


# ---------------------------------------------------------------------------------------------
# Banco: limpeza e leitura do que a entrada gravou (administrador, acima da RLS)
# ---------------------------------------------------------------------------------------------


def _tabelas_da_entrada(admin: Engine) -> list[str]:
    with admin.connect() as con:
        return [
            str(r[0])
            for r in con.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'core' "
                    "AND tablename LIKE 'entrada\\_%' ORDER BY 1"
                )
            )
        ]


@pytest.fixture
def banco(engine_app: Engine, engine_admin: Engine) -> Iterator[Engine]:
    """Engine da aplicação com as tabelas de `entrada` vazias antes do teste."""
    tabelas = _tabelas_da_entrada(engine_admin)
    if tabelas:
        lista = ", ".join(f'core."{t}"' for t in tabelas)
        with engine_admin.connect() as con:
            con.execute(text(f"TRUNCATE {lista} CASCADE"))
    yield engine_app


def _linhas_da_entrada(admin: Engine) -> list[str]:
    """Toda linha de toda tabela `core.entrada_*` como texto (bytea sai em hexadecimal)."""
    linhas: list[str] = []
    with admin.connect() as con:
        for tabela in _tabelas_da_entrada(admin):
            linhas.extend(
                str(r[0]) for r in con.execute(text(f'SELECT t::text FROM core."{tabela}" t'))
            )
    return linhas


def _formas(segredo: bytes) -> list[str]:
    """O segredo e as formas em que ele vaza com frequência: hexadecimal, base64 e repr."""
    return [
        segredo.decode(),
        segredo.hex(),
        base64.b64encode(segredo).decode(),
        repr(segredo),
    ]


def _quarentena(admin: Engine, cena: Cena) -> list[dict[str, Any]]:
    """Itens da quarentena com o id do evento decifrado pela chave da pseudo-conta (issue #54:
    no banco só ficam o cifrado e o índice cego, nunca o id em claro)."""
    from core.entrada.api import conta_da_quarentena
    from core.entrada.infra.id_evento import decifrar_id

    chave = cena.chaves(conta_da_quarentena(CELULA))
    with admin.connect() as con:
        linhas = [
            dict(r._mapping)
            for r in con.execute(
                text(
                    "SELECT id, namespace, conexao, id_evento_cifrado, id_evento_indice, "
                    "conteudo_cifrado, recebido_em, expira_em FROM core.entrada_quarentena"
                )
            )
        ]
    for linha in linhas:
        cifrado = bytes(linha["id_evento_cifrado"])
        linha["id_evento"] = decifrar_id(
            chave, cifrado, tabela=b"core.entrada_quarentena", linha=linha["id"]
        )
        assert linha["id_evento"].encode() not in cifrado, "id do evento em claro no banco"
        assert linha["id_evento"] not in str(linha["id_evento_indice"])
    return sorted(linhas, key=lambda linha: str(linha["id_evento"]))


# ---------------------------------------------------------------------------------------------
# Aceites
# ---------------------------------------------------------------------------------------------


@pytest.mark.banco
def test_conta_desconhecida_autenticada_entra_cifrada_nos_limites(
    banco: Engine, engine_admin: Engine
) -> None:
    from core.entrada import api

    cena = _cena(tamanho_maximo=256, retencao=timedelta(hours=6))
    entrada = cena.entrada
    origem = origem_ficticia("inbox-0001")
    marcador = "MARCADOR-DO-CORPO-0001"

    # Exatamente no limite de tamanho: entra na quarentena, cifrado.
    corpo = _corpo("evento-0001", marcador)
    corpo += b" " * (256 - len(corpo))
    assert len(corpo) == 256
    resultado = _receber(cena, banco, _requisicao("evento-0001", corpo=corpo))
    assert isinstance(resultado, api.EmQuarentena) and resultado.ack is True
    assert cena.entregas.feitas == []
    assert entrada.conta_da_quarentena not in (A, B)

    linhas = _quarentena(engine_admin, cena)
    assert len(linhas) == 1
    guardada = linhas[0]
    assert (guardada["namespace"], guardada["conexao"]) == (origem.namespace, origem.conexao)
    assert guardada["id_evento"] == "evento-0001"
    cifrado = bytes(guardada["conteudo_cifrado"])
    assert cifrado in cena.cifra.cifrados, "o conteúdo não saiu da cifra da quarentena"
    assert corpo in cena.cifra.decifrar(cifrado)
    assert guardada["recebido_em"] == INICIO
    assert guardada["expira_em"] == INICIO + timedelta(hours=6)
    for linha in _linhas_da_entrada(engine_admin):
        for forma in _formas(marcador.encode()) + _formas(corpo):
            assert forma not in linha, "corpo em claro numa tabela de entrada"

    # Um byte acima do limite: recusado antes de autenticar, sem ACK e sem gravar nada.
    chamadas = cena.autenticador.chamadas
    grande = corpo + b" "
    recusada = _receber(cena, banco, _requisicao("evento-0002", corpo=grande))
    assert isinstance(recusada, api.Recusada) and recusada.motivo == "tamanho"
    assert recusada.ack is False
    assert cena.autenticador.chamadas == chamadas, "autenticou antes de limitar o tamanho"
    assert [r["id_evento"] for r in _quarentena(engine_admin, cena)] == ["evento-0001"]

    alertas = _alertas(cena)
    assert alertas.get(("quarentena", origem)) == 1
    assert alertas.get(("tamanho", None)) == 1


@pytest.mark.banco
def test_evento_sem_autenticacao_nao_e_guardado(banco: Engine, engine_admin: Engine) -> None:
    from core.entrada import api

    cena = _cena()
    marcador = "MARCADOR-SEM-AUTENTICACAO-0001"
    errada = b"credencial-" + b"errada-0001"
    tentativas = [
        _requisicao("evento-0001", corpo=_corpo("evento-0001", marcador), credencial=errada),
        _requisicao("evento-0002", corpo=_corpo("evento-0002", marcador), credencial=b""),
        _requisicao(
            "evento-0003",
            namespace="chatwoot:instalacao-desconhecida",
            corpo=_corpo("evento-0003", marcador),
            credencial=SEGREDOS[NS],
        ),
    ]
    for requisicao in tentativas:
        resultado = _receber(cena, banco, requisicao)
        assert isinstance(resultado, api.Recusada), resultado
        assert resultado.motivo == "nao_autenticada" and resultado.ack is False
    assert cena.diretorio.consultas == 0, "consultou a rota antes de autenticar"

    # Autenticador que devolve algo que não é `OrigemAutenticada`: também não entra.
    cena.autenticador.forjar = True
    forjada = _receber(
        cena, banco, _requisicao("evento-0004", corpo=_corpo("evento-0004", marcador))
    )
    assert isinstance(forjada, api.Recusada) and forjada.motivo == "nao_autenticada"
    assert forjada.ack is False

    assert _linhas_da_entrada(engine_admin) == [], "evento sem autenticação foi guardado"
    assert cena.cifra.cifrados == []
    assert cena.entregas.feitas == []
    alertas = _alertas(cena)
    assert alertas.get(("nao_autenticada", None)) == 4
    assert all(origem is None for motivo, origem in alertas if motivo == "nao_autenticada")


@pytest.mark.banco
def test_saturacao_por_origem_e_celula_e_contida_sem_ack_e_com_alerta_agregado(
    banco: Engine, engine_admin: Engine
) -> None:
    from core.entrada import api

    conhecida = origem_ficticia("inbox-0100")
    cena = _cena(
        DiretorioFalso(vinculos=[(conhecida, CANAL_A)]),
        taxa_por_origem=3,
        taxa_por_celula=5,
        janela=timedelta(minutes=1),
        backlog_por_origem=4,
        backlog_por_celula=7,
    )
    x, y, z = (origem_ficticia(f"inbox-000{i}") for i in (1, 2, 3))
    aceitos: list[str] = []

    def enviar(origem: OrigemAutenticada, id_evento: str) -> Any:
        resultado = _receber(cena, banco, _requisicao(id_evento, conexao=origem.conexao))
        if resultado.ack:
            aceitos.append(id_evento)
        return resultado

    # Janela 1: a origem X inunda; só ela é contida pela cota por origem.
    saidas_x = [enviar(x, f"x-{i:03d}") for i in range(50)]
    assert [s.ack for s in saidas_x] == [True] * 3 + [False] * 47
    assert all(isinstance(s, api.Recusada) and s.motivo == "taxa_origem" for s in saidas_x[3:])
    # As recusas de X não consumiram a célula: Y ainda entra.
    saidas_y = [enviar(y, f"y-{i:03d}") for i in range(2)]
    assert all(isinstance(s, api.EmQuarentena) and s.ack for s in saidas_y)
    # A célula chegou à cota (5): Z e até a conta conhecida esperam a próxima janela.
    saidas_z = [enviar(z, f"z-{i:03d}") for i in range(3)]
    saida_k = enviar(conhecida, "k-000")
    for saida in [*saidas_z, saida_k]:
        assert isinstance(saida, api.Recusada) and saida.motivo == "taxa_celula"
        assert saida.ack is False

    # Janela 2: cotas renovadas; o backlog da quarentena é que limita.
    cena.relogio.avancar(minutes=1, seconds=1)
    assert isinstance(enviar(x, "x-100"), api.EmQuarentena)  # X: 4 de 4
    saida = enviar(x, "x-101")
    assert isinstance(saida, api.Recusada) and saida.motivo == "backlog_origem"
    assert saida.ack is False
    assert isinstance(enviar(y, "y-100"), api.EmQuarentena)  # célula: 7 de 7
    saida = enviar(y, "y-101")
    assert isinstance(saida, api.Recusada) and saida.motivo == "backlog_celula"
    assert saida.ack is False
    # Quarentena cheia não afeta a conta conhecida: ela segue pela admissão normal.
    admitida = enviar(conhecida, "k-001")
    assert isinstance(admitida, api.Admitida) and admitida.ack is True

    guardados = sorted(r["id_evento"] for r in _quarentena(engine_admin, cena))
    assert guardados == sorted(a for a in aceitos if not a.startswith("k-"))
    assert len(guardados) == 7
    assert [evento.id_evento for _, evento in cena.entregas.feitas] == ["k-001"]

    alertas = _alertas(cena)
    assert alertas.get(("taxa_origem", x)) == 47
    assert alertas.get(("taxa_celula", None)) == 4
    assert alertas.get(("backlog_origem", x)) == 1
    assert alertas.get(("backlog_celula", None)) == 1
    permitidos = {"taxa_origem", "taxa_celula", "backlog_origem", "backlog_celula", "quarentena"}
    assert {motivo for motivo, _ in alertas} <= permitidos
    assert len(alertas) <= 7, "alertas não agregados"
    assert cena.entrada.drenar_alertas() == []


@pytest.mark.banco
def test_reprocessar_volta_pela_admissao_normal_e_nao_duplica(
    banco: Engine, engine_admin: Engine
) -> None:
    from core.base.api import transacao
    from core.entrada import api

    cena = _cena(frescor=timedelta(minutes=10))
    origem = origem_ficticia("inbox-0001")
    corpos = {i: _corpo(i, f"MARCADOR-{i}") for i in ("evento-0001", "evento-0002")}

    for id_evento, corpo in corpos.items():
        assert isinstance(
            _receber(cena, banco, _requisicao(id_evento, corpo=corpo)), api.EmQuarentena
        )
    # O provedor repete o evento ainda em quarentena: ACK sem segunda cópia.
    repetido = _receber(cena, banco, _requisicao("evento-0001", corpo=corpos["evento-0001"]))
    assert isinstance(repetido, api.Duplicada) and repetido.ack is True
    assert len(_quarentena(engine_admin, cena)) == 2

    # Ainda sem rota: reprocessar não tira nada da quarentena.
    assert _reprocessar(cena, banco, origem) == []
    assert len(_quarentena(engine_admin, cena)) == 2

    # O operador cria o vínculo; o reprocesso chega depois do prazo de frescor.
    cena.diretorio.vincular(origem, CANAL_A)
    cena.relogio.avancar(minutes=20)

    # Queda entre a admissão e a remoção da cópia: o primeiro item foi admitido e ficou lá.
    entrada = cena.entrada
    with transacao(banco, entrada.conta_da_quarentena) as tx:
        itens = entrada.listar_quarentena(tx, origem)
    primeiro = next(i for i in itens if i.id_evento == "evento-0001")
    passo = entrada.preparar_reprocesso(primeiro)
    assert passo is not None and passo.conta == A
    with transacao(banco, passo.conta) as tx:
        assert isinstance(entrada.gravar(tx, passo), api.Admitida)

    resultados = _reprocessar(cena, banco, origem)
    assert sorted(type(r).__name__ for r in resultados) == ["Admitida", "Duplicada"]
    assert _quarentena(engine_admin, cena) == []
    assert _reprocessar(cena, banco, origem) == []

    entregues = {evento.id_evento: (conta, evento) for conta, evento in cena.entregas.feitas}
    assert len(cena.entregas.feitas) == 2 and set(entregues) == set(corpos)
    for id_evento, (conta, evento) in entregues.items():
        assert conta == A, "a admissão normal não rodou na transação da conta da rota"
        assert evento.rota == cena.diretorio.resolver(origem)
        assert evento.corpo == corpos[id_evento], "o corpo não foi decifrado intacto"
        assert evento.recebido_em == INICIO and evento.atrasado is True

    # O provedor repete depois do reprocesso, inclusive numa `Entrada` nova (reinício).
    for atual in (cena, _cena(cena=cena)):
        repetido = _receber(atual, banco, _requisicao("evento-0001", corpo=corpos["evento-0001"]))
        assert isinstance(repetido, api.Duplicada) and repetido.ack is True
    assert len(cena.entregas.feitas) == 2

    # A deduplicação é por namespace autenticado e id do evento, nunca pelo id da Meta no corpo.
    mesmo_id_meta = [
        _requisicao(i, corpo=_corpo(i, id_meta="wamid.FICTICIO-0099"))
        for i in ("evento-0003", "evento-0004")
    ]
    for requisicao in mesmo_id_meta:
        admitida = _receber(cena, banco, requisicao)
        assert isinstance(admitida, api.Admitida) and admitida.ack is True
    assert cena.entregas.feitas[-1][1].atrasado is False

    # Mesmo id de evento noutro namespace autenticado é outro evento.
    outra = origem_ficticia("inbox-0001", OUTRO_NS)
    cena.diretorio.vincular(outra, CANAL_B)
    alheio = _receber(cena, banco, _requisicao("evento-0001", namespace=OUTRO_NS))
    assert isinstance(alheio, api.Admitida)
    assert cena.entregas.feitas[-1][0] == B
    assert len(cena.entregas.feitas) == 5


@pytest.mark.banco
def test_prazo_vencido_descarta_com_registro_sem_conteudo(
    banco: Engine, engine_admin: Engine
) -> None:
    cena = _cena(retencao=timedelta(hours=1))
    origem = origem_ficticia("inbox-0001")
    marcador = "MARCADOR-DO-DESCARTE-0001"
    corpo = _corpo("evento-0001", marcador)
    _receber(cena, banco, _requisicao("evento-0001", corpo=corpo))
    cifrado = bytes(_quarentena(engine_admin, cena)[0]["conteudo_cifrado"])
    cena.entrada.drenar_alertas()

    # Antes do prazo nada sai.
    cena.relogio.avancar(minutes=59)
    assert _descartar(cena, banco) == []
    assert len(_quarentena(engine_admin, cena)) == 1

    # Depois do prazo: apaga a cópia e deixa só o registro sem conteúdo.
    cena.relogio.avancar(minutes=2)
    registros = _descartar(cena, banco)
    assert len(registros) == 1
    registro = registros[0]
    assert registro.origem == origem and registro.id_evento == "evento-0001"
    assert registro.recebido_em == INICIO
    assert registro.descartado_em == INICIO + timedelta(minutes=61)
    assert _quarentena(engine_admin, cena) == []

    with engine_admin.connect() as con:
        colunas = {
            str(r[0]): str(r[1])
            for r in con.execute(
                text(
                    "SELECT column_name, data_type FROM information_schema.columns "
                    "WHERE table_schema = 'core' AND table_name = 'entrada_quarentena_descarte'"
                )
            )
        }
        guardados = con.execute(
            text(
                "SELECT id, namespace, conexao, id_evento_cifrado "
                "FROM core.entrada_quarentena_descarte"
            )
        ).all()
    # Sem conteúdo: o único bytea é o id do evento cifrado (issue #54, ADR-98).
    assert {
        "namespace",
        "conexao",
        "id_evento_cifrado",
        "id_evento_indice",
        "recebido_em",
        "descartado_em",
    } <= set(colunas)
    assert "id_evento" not in colunas, "id do evento em claro no descarte"
    sem_id = {c: t for c, t in colunas.items() if c != "id_evento_cifrado"}
    assert not {"bytea", "json", "jsonb"} & set(sem_id.values()), colunas
    assert not any(p in c for c in colunas for p in ("conteudo", "corpo", "payload"))
    from core.entrada.api import conta_da_quarentena
    from core.entrada.infra.id_evento import decifrar_id

    chave = cena.chaves(conta_da_quarentena(CELULA))
    assert [
        (
            g.namespace,
            g.conexao,
            decifrar_id(
                chave,
                bytes(g.id_evento_cifrado),
                tabela=b"core.entrada_quarentena_descarte",
                linha=g.id,
            ),
        )
        for g in guardados
    ] == [(origem.namespace, origem.conexao, "evento-0001")]

    textos = [*_linhas_da_entrada(engine_admin), repr(registros)]
    for forma in _formas(marcador.encode()) + _formas(corpo) + [cifrado.hex()]:
        assert not any(forma in t for t in textos), "conteúdo sobreviveu ao descarte"

    assert _alertas(cena).get(("descarte", origem)) == 1
    # Repetir não duplica o registro; vincular depois não ressuscita o evento.
    assert _descartar(cena, banco) == []
    cena.diretorio.vincular(origem, CANAL_A)
    assert _reprocessar(cena, banco, origem) == []
    assert cena.entregas.feitas == []
    with engine_admin.connect() as con:
        assert (
            con.execute(text("SELECT count(*) FROM core.entrada_quarentena_descarte")).scalar_one()
            == 1
        )


@pytest.mark.banco
def test_log_e_alerta_sem_payload_nem_credencial(
    banco: Engine, engine_admin: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    conhecida = origem_ficticia("inbox-0100")
    cena = _cena(
        DiretorioFalso(vinculos=[(conhecida, CANAL_A)]),
        tamanho_maximo=512,
        taxa_por_origem=2,
        retencao=timedelta(hours=1),
    )
    marcador = b"MARCADOR-" + b"DO-PAYLOAD-0001"
    errada = b"credencial-" + b"errada-0002"
    segredos = [marcador, errada, *SEGREDOS.values()]
    resultados: list[Any] = []

    def corpo(id_evento: str) -> bytes:
        return _corpo(id_evento, marcador.decode())

    caplog.set_level(logging.DEBUG)
    requisicoes = [
        _requisicao("evento-0001", corpo=corpo("evento-0001") + b" " * 600),  # tamanho
        _requisicao("evento-0002", corpo=corpo("evento-0002"), credencial=errada),  # autenticação
        _requisicao("evento-0003", corpo=corpo("evento-0003")),  # quarentena
        _requisicao("evento-0003", corpo=corpo("evento-0003")),  # duplicada
        _requisicao("evento-0004", corpo=corpo("evento-0004")),  # taxa da origem
        _requisicao("evento-0005", conexao="inbox-0100", corpo=corpo("evento-0005")),  # admitida
    ]
    resultados.extend(_receber(cena, banco, r) for r in requisicoes)
    cena.relogio.avancar(hours=2)
    resultados.extend(_descartar(cena, banco))
    _receber(cena, banco, _requisicao("evento-0006", corpo=corpo("evento-0006")))
    cena.diretorio.vincular(origem_ficticia("inbox-0001"), CANAL_A)
    resultados.extend(_reprocessar(cena, banco, origem_ficticia("inbox-0001")))
    alertas = cena.entrada.drenar_alertas()
    assert alertas, "nenhum alerta agregado foi emitido"

    textos = [repr(r) for r in [*requisicoes, *resultados, *alertas]]
    for registro in caplog.records:
        textos.extend(
            [
                registro.getMessage(),
                repr(registro.args),
                registro.exc_text or "",
                repr(registro.__dict__),
            ]
        )
    for segredo in segredos:
        for forma in _formas(segredo):
            vazou = [t for t in textos if forma in t]
            assert vazou == [], f"payload ou credencial vazou: {vazou[:1]}"
    for alerta in alertas:
        assert set(vars(alerta) if hasattr(alerta, "__dict__") else {}) <= {
            "motivo",
            "celula",
            "origem",
            "quantidade",
            "desde",
            "ate",
        }
        assert "evento-" not in repr(alerta), "alerta agregado com id de evento"


def test_entrada_recebe_so_a_porta_de_consulta_sem_vincular() -> None:
    from core.entrada.api import Entrada

    completo = DiretorioFalso()
    assert isinstance(completo, CadastroDeVinculos)
    portas: dict[str, Any] = {
        "celula": CELULA,
        "autenticador": AutenticadorFalso(),
        "cifra": CifraFalsa(),
        "chaves": ChavesSobDemanda(),
        "limites": _limites(),
        "relogio": Relogio(),
        "entregar": Entregas(),
    }
    with pytest.raises(TypeError):
        Entrada(diretorio=completo, **portas)

    visao = SoResolver(completo)
    assert isinstance(visao, DiretorioDeRotas) and not hasattr(visao, "vincular")
    entrada = Entrada(diretorio=visao, **portas)
    guardados = vars(entrada).values() if hasattr(entrada, "__dict__") else ()
    assert not any(hasattr(v, "vincular") for v in guardados)

    proibidos: list[str] = []
    for arquivo in sorted(MODULO.rglob("*.py")):
        if "tests" in arquivo.relative_to(MODULO).parts:
            continue
        for no in ast.walk(ast.parse(arquivo.read_text(encoding="utf-8"))):
            nomes: list[str] = []
            if isinstance(no, ast.Attribute):
                nomes = [no.attr]
            elif isinstance(no, ast.Name):
                nomes = [no.id]
            elif isinstance(no, ast.ImportFrom | ast.Import):
                nomes = [a.asname or a.name for a in no.names] + [a.name for a in no.names]
            linha = getattr(no, "lineno", 0)
            for nome in nomes:
                if nome.rsplit(".", 1)[-1] in ("vincular", "CadastroDeVinculos"):
                    proibidos.append(f"{arquivo.name}:{linha}: {nome}")
    assert proibidos == [], proibidos
    assert (MODULO / "api.py").exists()
