"""Eval: a conversa de teste não duplica, não perde mensagem e não fala por cima de um humano (E3).

Roda o `bootstrap/atendimento` real contra Postgres real e o Chatwoot simulado, sem rede. Cada
conversa vira uma linha do tempo, na ordem em que as mensagens aparecem no Chatwoot: `C` cliente,
`H` humano, `B` bot. `Ensaio.quebras` lê a linha e aponta o que `AGENTS.md` proíbe:

    BB                        resposta em dobro (critério 4)
    B depois de H             o bot fala por cima do humano (critério 5)
    C no fim, ou C não lida   cliente sem resposta; só vale com alerta (critério 6)

Um `B` que o canal recusa depois do recibo também é cliente sem resposta: só vale com alerta.

Depois de um `H`, o `C` no fim espera o humano, não o bot.

As cinco proteções da ADR-110 (`tests/test_modelo_entrada_por_leitura.py`) são retiradas uma a uma,
por fora do código: se o caso não acusasse a falta delas, também não provaria a presença.
"""

from __future__ import annotations

import itertools
import threading
import time
import urllib.request
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, text

from bootstrap.atendimento import ciclo
from bootstrap.atendimento.canais import CanalLigado
from bootstrap.atendimento.ciclo import RESPOSTA_FIXA, Atendimento, LimitesDoAtendimento
from bootstrap.atendimento.marcas import MarcasEmMemoria
from bootstrap.tests.apoio import CONTA_A, CONTA_B, Cenario, Instalacao
from connectors.chatwoot.tests.simulado import ATENDENTE, Resposta, com_status, sem_resposta
from contracts.canal import ConversaNoCanal, Envio, Recibo
from contracts.leitura import PaginaDeConversas, PaginaDeMensagens
from core import conftest as fixtures_do_core
from core.base.api import transacao
from core.conversas.api import LimitesDoTurno
from core.efeitos.api import LimitesDoDespacho
from core.efeitos.tests import conftest as fixtures_da_outbox
from core.entrada.api import LimitesDaLeitura
from core.entrada.tests.apoio_ingress import limpar_core
from core.envio.api import assumir

pytestmark = pytest.mark.banco

engine_admin = fixtures_do_core.engine_admin
engine_app = fixtures_do_core.engine_app
novo_engine = fixtures_da_outbox.novo_engine

DOBRO = "resposta em dobro"
POR_CIMA = "bot fala por cima do humano"
SILENCIO = "cliente sem resposta e sem alerta"

RELER, VARRER, CONFERIR, ESPERAR = "reler a página", "varrer", "conferir", "lista de espera"


# -- o que se retira para provar que faz falta ------------------------------------------------


class LeitorSem:
    """O leitor do conector sem uma das proteções da leitura."""

    def __init__(self, leitor: Any, sem: str) -> None:
        self._leitor = leitor
        self._sem = sem
        self._ate: dict[str, int] = {}

    def listar_alteradas(self, desde: datetime, cursor: str | None = None) -> PaginaDeConversas:
        if self._sem == VARRER:
            return PaginaDeConversas(itens=())
        pagina: PaginaDeConversas = self._leitor.listar_alteradas(desde, cursor)
        return pagina

    def listar_em_espera(self, cursor: str | None = None) -> PaginaDeConversas:
        if self._sem == ESPERAR:
            return PaginaDeConversas(itens=())
        pagina: PaginaDeConversas = self._leitor.listar_em_espera(cursor)
        return pagina

    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        pagina: PaginaDeMensagens = self._leitor.ler_mensagens(conversa, cursor)
        if self._sem != RELER or not pagina.itens:
            return pagina
        ate = self._ate.get(conversa.id, 0)
        self._ate[conversa.id] = max(ate, *(int(m.id) for m in pagina.itens))
        return pagina.model_copy(
            update={"itens": tuple(m for m in pagina.itens if int(m.id) > ate)}
        )


class TransporteSemConferir:
    """O transporte do conector sem a última vista: ele envia sem olhar se a conversa mudou."""

    def __init__(self, transporte: Any) -> None:
        self._transporte = transporte

    def enviar(self, envio: Envio) -> Recibo:
        recibo: Recibo = self._transporte.enviar(envio.model_copy(update={"ultima_vista": None}))
        return recibo

    def reconciliar(self, consulta: Any) -> Any:
        return self._transporte.reconciliar(consulta)

    def ler_status(self, consulta: Any) -> Any:
        return self._transporte.ler_status(consulta)


# -- o mundo ----------------------------------------------------------------------------------


class Caixa(Instalacao):
    """A instalação simulada, com a linha do tempo de cada conversa.

    O mundo começa um minuto atrás: o transporte usa o relógio de verdade, e mensagem com hora à
    frente dele cairia em `fora_da_janela` por defeito do cenário."""

    def __init__(self, conta: str, sufixo: str, porta: int) -> None:
        super().__init__(conta, sufixo, porta)
        self.sem: str | None = None
        self.linha: dict[int, list[str]] = {}
        self._zero = time.time() - 60
        self._trava = threading.RLock()

    def abrir_url(self, request: urllib.request.Request, timeout: float) -> Resposta:
        with self._trava:
            antes = len(self.enviadas)
            try:
                return super().abrir_url(request, timeout)
            finally:
                for enviada in self.enviadas[antes:]:
                    self.linha[enviada["conversa"]].append("B")

    def ligar(self, *, marcador_verificado: bool = False) -> CanalLigado:
        canal = super().ligar(marcador_verificado=marcador_verificado)
        partes: Any = canal.chatwoot
        if self.sem == CONFERIR:
            partes = replace(partes, transporte=TransporteSemConferir(partes.transporte))
        elif self.sem is not None:
            partes = replace(partes, leitor=LeitorSem(partes.leitor, self.sem))
        return replace(canal, chatwoot=partes)

    def _agora_na_conversa(self, conversa: int) -> float:
        ultima = float(self.chatwoot.conversas[conversa]["last_activity_at"])
        return max(self._zero, ultima + 0.001)

    def _abrir(self, conversa: int) -> None:
        if conversa not in self.chatwoot.conversas:
            self.chatwoot.abrir(conversa, hora=int(self._zero))
            self.linha[conversa] = []

    def cliente_escreve(self, conversa: int = 1, texto: str = "Texto de teste") -> None:
        with self._trava:
            self._abrir(conversa)
            super().cliente_escreve(conversa, texto)
            self.linha[conversa].append("C")

    def atendente_responde(self, conversa: int = 1) -> None:
        with self._trava:
            super().atendente_responde(conversa)
            self.linha[conversa].append("H")

    def gravacao_demora(self, conversa: int = 1) -> Callable[[], None]:
        """O cliente escreve, mas a mensagem só aparece quando o retorno é chamado, atrás das que
        vieram depois dela."""
        self._abrir(conversa)
        dona = self.chatwoot.conversas[conversa]
        antes = (dona["last_activity_at"], dona["waiting_since"])
        super().cliente_escreve(conversa)
        oculta = self.chatwoot.mensagens[conversa].pop()
        dona["last_activity_at"], dona["waiting_since"] = antes

        def aparece() -> None:
            mensagens = self.chatwoot.mensagens[conversa]
            mensagens.append(oculta)
            mensagens.sort(key=lambda m: int(m["id"]))
            self.linha[conversa].append("C")

        return aparece

    def esquece_quem_espera(self, conversa: int = 1) -> None:
        """O Chatwoot cai depois de gravar a mensagem: nem aviso nem `waiting_since`."""
        self.chatwoot.conversas[conversa]["waiting_since"] = 0.0


@dataclass
class Ensaio(Cenario):
    limites: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        super().__post_init__()  # as chaves das contas e o ponto de partida da varredura
        self.a: Caixa = Caixa(CONTA_A, "aaaa", 3001)
        self.b: Caixa = Caixa(CONTA_B, "bbbb", 3002)
        # Fora do banco: sobrevive à queda do processo. Já criado, como numa instalação em uso,
        # para as etapas de `NaEtapa` não contarem a leitura da marca da primeira volta.
        self.marcas = MarcasEmMemoria()
        for conta in (CONTA_A, CONTA_B):
            self.marcas.avancar(conta, 0)
        self.reiniciar()

    def reiniciar(self, *, sem: str | None = None) -> None:
        """Processo novo: do anterior só fica o banco, as marcas de fora dele e o Chatwoot."""
        self.a.sem = sem
        self.atendimento = self.novo_atendimento(**self.limites)

    def trabalhador(self, engine: Engine) -> Atendimento:
        """Outro processo do worker, com a própria conexão."""
        return Atendimento(
            engine,
            [caixa.ligar(marcador_verificado=self.marcador_verificado) for caixa in self.caixas],
            chaves=self.chaves,
            coletor=self.alertas.append,
            relogio=self.relogio,
            marcas=self.marcas,
            limites=LimitesDoAtendimento(**self.limites),
        )

    @property
    def caixas(self) -> tuple[Caixa, Caixa]:
        return self.a, self.b

    def seguir(self, *passos: timedelta, contas: Sequence[str] = (CONTA_A,)) -> None:
        """O tempo passa e o processo trabalha: varredura, turno, envio, vigia e alertas."""
        for passo in passos:
            self.relogio.avancar(passo)
            self.volta(*contas)
            for conta in contas:
                self.atendimento.vigiar(conta)
                self.atendimento.entregar_alertas(conta)

    def linha(self, conversa: int = 1) -> str:
        return "".join(self.a.linha[conversa])

    def conversa_do_core(self) -> uuid.UUID:
        (linha,) = self.consulta(
            "SELECT id FROM core.conversas_conversa WHERE tenant_id = :t", t=CONTA_A
        )
        return uuid.UUID(str(linha[0]))

    def humano_assume(self) -> None:
        """Só por código: nada na instalação chama `assumir` ainda (ver `bootstrap/README.md`)."""
        with transacao(self.engine, CONTA_A) as tx:
            assumir(tx, self.conversa_do_core())

    def quebras(self, conversa: int = 1) -> set[str]:
        linha = self.linha(conversa)
        achadas = set()
        if "BB" in linha:
            achadas.add(DOBRO)
        if "B" in linha.partition("H")[2]:
            achadas.add(POR_CIMA)
        ((lidas,),) = self.consulta(
            "SELECT count(*) FROM core.entrada_envelope WHERE tenant_id = :t AND conversa = :c",
            t=CONTA_A,
            c=str(conversa),
        )
        esperando_o_bot = linha.endswith("C") and "H" not in linha
        esquecida = esperando_o_bot or lidas < linha.count("C")
        if esquecida and not any(a.conta == CONTA_A for a in self.alertas):
            achadas.add(SILENCIO)
        return achadas


Montar = Callable[..., Ensaio]


@pytest.fixture
def ensaio(engine_app: Engine, engine_admin: Engine) -> Montar:
    def montar(*, marcador_verificado: bool = False, **limites: Any) -> Ensaio:
        limpar_core(engine_admin)
        return Ensaio(
            engine_app, engine_admin, marcador_verificado=marcador_verificado, limites=limites
        )

    return montar


UM_MINUTO, DOIS_MINUTOS = timedelta(minutes=1), timedelta(minutes=2)
ATE_ESCALAR = (DOIS_MINUTOS, DOIS_MINUTOS, timedelta(minutes=11), DOIS_MINUTOS)
"""Passa do prazo em voo, da carência da leitura e do prazo de reconciliação."""


class Queda(BaseException):
    """O processo morre: não é `Exception`, para nenhum `except` do caminho a segurar."""


def _cair() -> None:
    raise Queda


class NaEtapa:
    """Faz algo acontecer junto da enésima transação do atendimento: logo antes do commit dela, que
    se perde se `acao` levanta, ou logo depois. A rede fica entre uma transação e a seguinte."""

    def __init__(self, etapa: int, acao: Callable[[], None], *, antes: bool) -> None:
        self._etapa, self._acao, self._antes = etapa, acao, antes
        self.vistas = 0

    @contextmanager
    def __call__(self, engine: Engine, conta: str, **opcoes: Any) -> Iterator[Connection]:
        self.vistas += 1
        agora = self.vistas == self._etapa
        with transacao(engine, conta, **opcoes) as tx:
            yield tx
            if agora and self._antes:
                self._acao()
        if agora and not self._antes:
            self._acao()

    @property
    def aconteceu(self) -> bool:
        return self.vistas >= self._etapa


# -- entrega duplicada e mensagens em paralelo ------------------------------------------------


def test_avisos_repetidos_e_atrasados_dao_uma_resposta(ensaio: Montar) -> None:
    c = ensaio()
    c.a.cliente_escreve()
    cabecalhos, corpo = c.a.aviso()
    conversa = c.a.ligar().chatwoot.avisos.conversa_a_ler(cabecalhos, corpo)
    assert conversa is not None

    for _ in range(3):  # o último chega depois de a resposta ter saído
        c.atendimento.ler_conversa(conversa)
        c.atendimento.ler_conversa(conversa)
        c.volta(CONTA_A)

    assert c.linha() == "CB"
    assert [enviada["content"] for enviada in c.a.enviadas] == [RESPOSTA_FIXA]
    assert c.alertas == []


def _juntos(trabalhos: Sequence[Callable[[], object]]) -> None:
    erros: list[BaseException] = []
    largada = threading.Barrier(len(trabalhos))

    def correr(trabalho: Callable[[], object]) -> None:
        try:
            largada.wait(10)
            trabalho()
        except BaseException as erro:  # noqa: BLE001 - reaparece na thread do teste
            erros.append(erro)

    threads = [threading.Thread(target=correr, args=(trabalho,)) for trabalho in trabalhos]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert not any(thread.is_alive() for thread in threads)
    assert erros == []


def test_tres_processos_disputam_as_mesmas_mensagens(
    ensaio: Montar, novo_engine: Callable[[], Engine]
) -> None:
    engines = [novo_engine() for _ in range(3)]
    for _ in range(4):
        c = ensaio()
        c.a.cliente_escreve(texto="primeira")
        c.a.cliente_escreve(texto="segunda")
        processos = [c.trabalhador(engine) for engine in engines]

        for etapa in ("varrer", "responder_turnos", "despachar") * 2:
            _juntos([partial(getattr(p, etapa), CONTA_A) for p in processos])
        c.seguir(UM_MINUTO, UM_MINUTO)

        assert c.linha() == "CCB"
        assert c.operacoes(CONTA_A) == ["aceita"]


def test_mensagem_chega_enquanto_dois_processos_trabalham(
    ensaio: Montar, novo_engine: Callable[[], Engine]
) -> None:
    engines = [novo_engine(), novo_engine()]
    for rodada in range(4):
        c = ensaio()
        c.a.cliente_escreve()
        processos = [c.trabalhador(engine) for engine in engines]

        def escrever(c: Ensaio = c, espera: float = rodada * 0.03) -> None:
            time.sleep(espera)
            c.a.cliente_escreve()

        _juntos([*(partial(_volta_do, p) for p in processos), escrever])
        c.seguir(UM_MINUTO, UM_MINUTO, UM_MINUTO)

        assert c.linha() in {"CCB", "CBCB"}
        assert c.quebras() == set()


def _volta_do(processo: Atendimento) -> None:
    processo.varrer(CONTA_A)
    processo.responder_turnos(CONTA_A)
    processo.despachar(CONTA_A)


# -- queda, humano e cliente em cada etapa ----------------------------------------------------


@pytest.mark.parametrize("antes", [True, False], ids=["antes-do-commit", "depois-do-commit"])
def test_queda_em_cada_etapa_termina_em_uma_resposta_ou_alerta(
    ensaio: Montar, monkeypatch: pytest.MonkeyPatch, antes: bool
) -> None:
    """Sem o marcador verificado, o pior caso: a leitura não prova que o envio saiu."""
    fins: Counter[tuple[str, str]] = Counter()
    for etapa in itertools.count(1):
        c = ensaio()
        c.a.cliente_escreve()
        with monkeypatch.context() as trocado:
            trocado.setattr(ciclo, "transacao", NaEtapa(etapa, _cair, antes=antes))
            try:
                c.volta(CONTA_A)
                break  # passou da última etapa
            except Queda:
                pass
        c.reiniciar()
        c.seguir(*ATE_ESCALAR)

        assert c.quebras() == set(), etapa
        (estado,) = c.operacoes(CONTA_A)
        if estado != "aceita":
            assert ("efeitos", "prazo_de_reconciliacao") in c.motivos(), etapa
        fins[c.linha(), estado] += 1

    # Uma queda só deixa dúvida entre admitir e concluir o envio: antes do POST ou depois dele.
    duvida = ("CB", "escalada") if antes else ("C", "escalada")
    assert fins[duvida] == 1
    assert fins.keys() == {duvida, ("CB", "aceita")}


@pytest.mark.parametrize("quem", ["humano", "cliente"])
def test_alguem_escreve_em_cada_etapa(
    ensaio: Montar, monkeypatch: pytest.MonkeyPatch, quem: str
) -> None:
    linhas: Counter[str] = Counter()
    for etapa in itertools.count(1):
        c = ensaio()
        c.a.cliente_escreve()
        escrever = c.a.atendente_responde if quem == "humano" else c.a.cliente_escreve
        na_etapa = NaEtapa(etapa, escrever, antes=False)
        with monkeypatch.context() as trocado:
            trocado.setattr(ciclo, "transacao", na_etapa)
            c.volta(CONTA_A)
        if not na_etapa.aconteceu:
            break
        c.seguir(UM_MINUTO, UM_MINUTO)

        assert c.quebras() == set(), etapa
        assert c.alertas == [], etapa
        linhas[c.linha()] += 1

    esperadas = {"CH", "CBH"} if quem == "humano" else {"CCB", "CBCB"}
    assert linhas.keys() == esperadas  # houve quem escrevesse antes e depois da resposta


# -- todas as ordens --------------------------------------------------------------------------

PASSOS = ("varrer", "responder_turnos", "despachar") * 2


def _limites_de_muitas_conversas() -> dict[str, Any]:
    """Todas as conversas cabem em cada passo: a ordem é a do caso, não a dos limites."""
    segundos = timedelta(seconds=1)
    return {
        "turnos_por_volta": 500,
        "releituras_por_volta": 500,
        "turno": LimitesDoTurno(reivindicacao=600 * segundos, lote=20, varredura=500),
        "leitura": LimitesDaLeitura(conversas_por_rodada=500),
        "despacho": LimitesDoDespacho(
            em_voo=600 * segundos,
            espera=10 * segundos,
            prazo_de_reconciliacao=1800 * segundos,
            lote=500,
            carencia=60 * segundos,
            tempo_limite=20 * segundos,
        ),
    }


def _todas_as_ordens(c: Ensaio, mundo: str) -> int:
    """Encaixa `mundo` de todas as formas entre os passos do processo, uma conversa por forma."""
    ordens = list(itertools.combinations_with_replacement(range(len(PASSOS) + 1), len(mundo)))
    for vez in range(len(PASSOS) + 1):
        for conversa, posicoes in enumerate(ordens, 1):
            for quem, posicao in zip(mundo, posicoes, strict=True):
                if posicao == vez:
                    (c.a.cliente_escreve if quem == "C" else c.a.atendente_responde)(conversa)
        if vez < len(PASSOS):
            getattr(c.atendimento, PASSOS[vez])(CONTA_A)
    c.seguir(*[UM_MINUTO] * 4)
    return len(ordens)


@pytest.mark.parametrize("mundo", ["CC", "CH", "CCH", "CHC"])
def test_em_nenhuma_ordem_o_bot_repete_esquece_ou_atropela(ensaio: Montar, mundo: str) -> None:
    c = ensaio(**_limites_de_muitas_conversas())
    ordens = _todas_as_ordens(c, mundo)

    ruins = {n: c.linha(n) for n in range(1, ordens + 1) if c.quebras(n)}
    assert ruins == {}
    if mundo != "CHC":  # ali quem deve a resposta é o humano, e alertar a espera é o certo
        assert c.alertas == []


# -- as proteções da ADR-110, uma a uma -------------------------------------------------------


def _gravacao_lenta(c: Ensaio) -> None:
    aparece = c.a.gravacao_demora()
    c.a.cliente_escreve()
    c.volta(CONTA_A)  # responde à segunda; a primeira ainda não apareceu
    aparece()
    c.a.esquece_quem_espera()
    c.a.cliente_escreve()  # algo novo acorda a leitura da conversa


def _aviso_nunca_enviado(c: Ensaio) -> None:
    c.a.cliente_escreve()
    c.a.esquece_quem_espera()


def _humano_antes_do_envio(c: Ensaio) -> None:
    c.a.cliente_escreve()
    c.atendimento.varrer(CONTA_A)
    c.atendimento.responder_turnos(CONTA_A)
    c.a.atendente_responde()
    c.atendimento.despachar(CONTA_A)  # antes de qualquer leitura ver o atendente


def _aviso_perdido_e_fora_da_janela(c: Ensaio) -> None:
    aparece = c.a.gravacao_demora()
    c.a.cliente_escreve(conversa=2)
    c.a.chatwoot.conversas[2]["last_activity_at"] += 30  # a marca passa da hora da conversa 1
    c.volta(CONTA_A)
    aparece()
    c.a.chatwoot.conversas[1]["waiting_since"] = c.a.chatwoot.conversas[1]["last_activity_at"]


@pytest.mark.parametrize(
    ("protecao", "acontece", "quebra"),
    [
        (RELER, _gravacao_lenta, SILENCIO),
        (VARRER, _aviso_nunca_enviado, SILENCIO),
        (CONFERIR, _humano_antes_do_envio, POR_CIMA),
        (ESPERAR, _aviso_perdido_e_fora_da_janela, SILENCIO),
    ],
    ids=["reler-a-pagina", "varrer-alteradas", "conferir-antes", "lista-de-espera"],
)
def test_cada_quebra_do_modelo_so_acontece_sem_a_protecao(
    ensaio: Montar, protecao: str, acontece: Callable[[Ensaio], None], quebra: str
) -> None:
    for sem, esperada in ((None, set()), (protecao, {quebra})):
        c = ensaio(leitura=LimitesDaLeitura(folga=timedelta(seconds=1)))
        c.reiniciar(sem=sem)
        acontece(c)
        c.seguir(UM_MINUTO, UM_MINUTO, UM_MINUTO)
        assert c.quebras() == esperada, sem


@pytest.mark.parametrize("junto", [True, False], ids=["marca-atomica", "marca-solta"])
def test_queda_na_varredura_so_perde_mensagem_se_a_marca_anda_sozinha(
    ensaio: Montar, monkeypatch: pytest.MonkeyPatch, junto: bool
) -> None:
    c = ensaio(leitura=LimitesDaLeitura(folga=timedelta(seconds=1)))
    _aviso_nunca_enviado(c)
    c.a.cliente_escreve(conversa=2)
    c.a.chatwoot.conversas[2]["last_activity_at"] += 30
    with monkeypatch.context() as trocado:
        trocado.setattr(ciclo, "transacao", NaEtapa(3, _cair, antes=True))  # a que grava
        with pytest.raises(Queda):
            c.atendimento.varrer(CONTA_A)
    if not junto:
        topo = datetime.fromtimestamp(c.a.chatwoot.conversas[2]["last_activity_at"], UTC)
        with c.admin.connect() as con:
            con.execute(
                text("UPDATE core.entrada_varredura SET marca = :m WHERE tenant_id = :t"),
                {"m": topo, "t": CONTA_A},
            )
    c.reiniciar()
    c.seguir(UM_MINUTO, UM_MINUTO)

    assert c.quebras(1) == (set() if junto else {SILENCIO})
    assert c.quebras(2) == set()


# -- atraso -----------------------------------------------------------------------------------


def test_processo_parado_alerta_e_responde_quando_volta(ensaio: Montar) -> None:
    c = ensaio()
    c.a.cliente_escreve()
    c.atendimento.varrer(CONTA_A)  # leu, e o worker do turno parou
    c.relogio.avancar(timedelta(minutes=8))
    c.atendimento.varrer(CONTA_A)
    c.atendimento.vigiar(CONTA_A)
    c.atendimento.entregar_alertas(CONTA_A)

    assert c.linha() == "C"
    assert set(c.motivos()) == {("conversas", "sem_resposta"), ("entrada", "espera_vencida")}

    c.volta(CONTA_A)
    assert c.linha() == "CB"


# -- humano -----------------------------------------------------------------------------------


@pytest.mark.parametrize("passo", ["responder_turnos", "varrer"])
def test_humano_assume_antes_de_o_envio_ser_admitido(
    ensaio: Montar, monkeypatch: pytest.MonkeyPatch, passo: str
) -> None:
    """Tomada por código no meio do turno (entre reivindicar e concluir) ou depois dele."""
    c = ensaio()
    c.a.cliente_escreve()
    c.atendimento.varrer(CONTA_A)
    if passo == "responder_turnos":
        with monkeypatch.context() as trocado:
            trocado.setattr(ciclo, "transacao", NaEtapa(1, c.humano_assume, antes=False))
            c.atendimento.responder_turnos(CONTA_A)
    else:
        c.atendimento.responder_turnos(CONTA_A)
        c.humano_assume()
    c.atendimento.despachar(CONTA_A)
    c.seguir(*[DOIS_MINUTOS] * 4)

    assert c.linha() == "C"
    assert ("entrada", "espera_vencida") in c.motivos()  # o humano assumiu e não respondeu


def test_replica_do_cliente_depois_do_atendente_nao_recebe_o_bot(ensaio: Montar) -> None:
    c = ensaio()
    c.a.cliente_escreve()
    c.volta(CONTA_A)
    c.a.atendente_responde()
    c.volta(CONTA_A)
    c.a.cliente_escreve()
    c.seguir(UM_MINUTO, UM_MINUTO)

    assert c.linha() == "CBHC"


def test_limites_aceitos_do_humano_custam_uma_mensagem(
    ensaio: Montar, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O que as ADRs aceitam: responder entre a conferência e o POST (ADR-110) e assumir com o envio
    já admitido (ADR-54). Uma mensagem sai, e nada depois dela."""
    fresta = ensaio()
    fresta.a.cliente_escreve()
    fresta.atendimento.varrer(CONTA_A)
    fresta.atendimento.responder_turnos(CONTA_A)
    simulado = fresta.a.chatwoot

    def ao_pedir() -> None:
        if simulado.pedidos[-1].endswith("/messages"):
            simulado.ao_pedir = lambda: None
            fresta.a.atendente_responde()

    simulado.ao_pedir = ao_pedir
    fresta.atendimento.despachar(CONTA_A)
    fresta.seguir(UM_MINUTO, UM_MINUTO)
    assert fresta.linha() == "CHB"

    admitido = ensaio()
    admitido.a.cliente_escreve()
    admitido.atendimento.varrer(CONTA_A)
    admitido.atendimento.responder_turnos(CONTA_A)
    with monkeypatch.context() as trocado:
        trocado.setattr(ciclo, "transacao", NaEtapa(1, admitido.humano_assume, antes=False))
        admitido.atendimento.despachar(CONTA_A)
    admitido.a.cliente_escreve()
    admitido.seguir(UM_MINUTO, UM_MINUTO)
    assert admitido.linha() == "CBC"


# -- resultado desconhecido -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("criou", "verificado", "linha", "estados"),
    [
        ("depois", True, "CBCB", ["aceita", "aceita"]),
        ("depois", False, "CBCB", ["escalada", "aceita"]),
        ("antes", True, "CCB", ["escalada", "aceita"]),
        ("antes", False, "CCB", ["escalada", "aceita"]),
    ],
)
def test_tempo_esgotado_nunca_reenvia_e_a_mensagem_seguinte_tem_resposta(
    ensaio: Montar, criou: str, verificado: bool, linha: str, estados: list[str]
) -> None:
    c = ensaio(marcador_verificado=verificado)
    c.a.cliente_escreve()
    c.a.tempo_esgotado = criou
    c.volta(CONTA_A)
    c.a.tempo_esgotado = None
    c.a.cliente_escreve()
    c.seguir(*ATE_ESCALAR)

    assert c.linha() == linha
    assert c.operacoes(CONTA_A) == estados
    assert ("efeitos", "resultado_desconhecido") in c.motivos()
    assert (("efeitos", "prazo_de_reconciliacao") in c.motivos()) == ("escalada" in estados)


def test_tempo_esgotado_na_conferencia_nao_envia_e_tenta_de_novo(ensaio: Montar) -> None:
    c = ensaio()
    c.a.cliente_escreve()
    c.atendimento.varrer(CONTA_A)
    c.atendimento.responder_turnos(CONTA_A)
    c.a.chatwoot.falhas = [sem_resposta]
    c.atendimento.despachar(CONTA_A)
    assert (c.linha(), c.operacoes(CONTA_A)) == ("C", ["pendente"])

    c.seguir(UM_MINUTO, UM_MINUTO)
    assert (c.linha(), c.operacoes(CONTA_A)) == ("CB", ["aceita"])


# -- recusa depois do recibo (ADR-116) ---------------------------------------------------------

FALHA_NA_ENTREGA = ("efeitos", "falha_na_entrega")
SEM_LEITURA = ("efeitos", "entrega_sem_leitura")
DEPOIS_DO_PRAZO = (UM_MINUTO, DOIS_MINUTOS, DOIS_MINUTOS, timedelta(minutes=6), DOIS_MINUTOS)


def _resposta_do_bot(c: Ensaio) -> dict[str, Any]:
    """Responde à primeira mensagem e devolve a mensagem do bot, como o Chatwoot a guarda."""
    c.a.cliente_escreve()
    c.volta(CONTA_A)
    assert (c.linha(), c.operacoes(CONTA_A), c.motivos()) == ("CB", ["aceita"], [])
    return c.a.chatwoot.mensagens[1][-1]


def test_recusa_posterior_ao_recibo_gera_um_alerta_e_nada_e_reenviado(ensaio: Montar) -> None:
    c = ensaio()
    resposta = _resposta_do_bot(c)
    resposta["status"] = "failed"
    resposta["content_attributes"] = resposta["content_attributes"] | {
        "external_error": "131047: texto do provedor"
    }
    c.seguir(*DEPOIS_DO_PRAZO, contas=(CONTA_A, CONTA_B))

    assert c.linha() == "CB"
    assert [(a.conta, a.modulo, a.motivo) for a in c.alertas] == [(CONTA_A, *FALHA_NA_ENTREGA)]
    assert c.consulta("SELECT status_de_entrega, codigo_da_falha FROM core.efeitos_operacao") == [
        ("falhou", "131047")
    ]


def test_status_que_nao_se_le_ate_o_prazo_gera_alerta(ensaio: Montar) -> None:
    c = ensaio()
    resposta = _resposta_do_bot(c)
    c.a.chatwoot.mensagens[1].remove(resposta)  # a leitura não a acha mais

    c.seguir(UM_MINUTO, DOIS_MINUTOS)
    assert c.motivos() == [], "antes do prazo, só tenta de novo"
    c.seguir(*DEPOIS_DO_PRAZO)

    assert c.motivos() == [SEM_LEITURA]


def test_releitura_parada_ainda_gera_alerta(ensaio: Montar) -> None:
    c = ensaio()
    _resposta_do_bot(c)["status"] = "failed"

    for passo in DEPOIS_DO_PRAZO:  # a etapa de releitura não roda; a vigia e os alertas, sim
        c.relogio.avancar(passo)
        c.atendimento.vigiar(CONTA_A)
        c.atendimento.entregar_alertas(CONTA_A)

    assert SEM_LEITURA in c.motivos()


def test_uma_leitura_que_nao_se_grava_nao_segura_as_outras(
    ensaio: Montar, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = ensaio()
    for conversa in (1, 2):
        c.a.cliente_escreve(conversa)
    c.volta(CONTA_A)
    for conversa in (1, 2):
        c.a.chatwoot.mensagens[conversa][-1]["status"] = "failed"
    despachante = c.atendimento._despachante
    concluir = despachante.concluir_leitura_de_status
    vistas: list[uuid.UUID] = []

    def falha_na_primeira(tx: Connection, leitura: Any, lido: Any) -> None:
        vistas.append(leitura.operacao_id)
        if len(vistas) == 1:
            raise RuntimeError("falha injetada")
        concluir(tx, leitura, lido)

    monkeypatch.setattr(despachante, "concluir_leitura_de_status", falha_na_primeira)
    c.relogio.avancar(UM_MINUTO)
    with pytest.raises(RuntimeError, match="1 leitura"):
        c.atendimento.acompanhar(CONTA_A)
    c.atendimento.entregar_alertas(CONTA_A)

    assert c.motivos() == [FALHA_NA_ENTREGA]


def test_sem_a_releitura_a_recusa_passa_em_silencio(ensaio: Montar) -> None:
    """Prova que o caso acima depende da releitura: sem ela, ninguém fica sabendo."""
    c = ensaio(despacho=replace(LimitesDoAtendimento().despacho, acompanhamento=None))
    _resposta_do_bot(c)["status"] = "failed"

    c.seguir(*DEPOIS_DO_PRAZO)

    assert c.motivos() == []


# -- duas contas ------------------------------------------------------------------------------


def test_uma_conta_fora_do_ar_nao_atrasa_nem_aparece_na_outra(ensaio: Montar) -> None:
    c = ensaio()
    c.a.cliente_escreve(texto="da empresa a")
    c.b.cliente_escreve(texto="da empresa b")  # o mesmo id de conversa, em outra instalação
    c.a.chatwoot.falhas = [com_status(503)] * 500
    contas = (CONTA_A, CONTA_B)
    c.seguir(*[DOIS_MINUTOS] * 4, contas=contas)

    assert (c.a.linha[1], c.b.linha[1]) == (["C"], ["C", "B"])
    assert {(a.conta, a.motivo) for a in c.alertas} == {(CONTA_A, "varredura_parada")}

    c.a.chatwoot.falhas = []
    c.seguir(UM_MINUTO, UM_MINUTO, contas=contas)

    assert (c.a.linha[1], c.b.linha[1]) == (["C", "B"], ["C", "B"])
    for conta in contas:
        assert c.operacoes(conta) == ["aceita"]
        with transacao(c.engine, conta) as tx:
            for tabela in ("entrada_envelope", "conversas_turno", "efeitos_operacao"):
                vistas = tx.execute(text(f"SELECT DISTINCT tenant_id FROM core.{tabela}"))
                assert vistas.scalars().all() == [conta]


def test_o_atendente_do_cenario_e_humano_para_o_chatwoot() -> None:
    """Se o simulado passasse a marcar o atendente como bot, os casos acima não provariam nada."""
    assert ATENDENTE["type"] == "user"
