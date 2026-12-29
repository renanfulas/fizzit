"""O turno do copiloto em três etapas (C1.7; ADR-82, ADR-88, ADR-89).

    atender(conta)   transação curta: reivindica e prepara
                     sem transação: áudio em texto (C1.8), modelo, tools (uma leitura curta cada)
                     e pack
                     transação curta: revalida e grava

Devolve a sugestão e não a publica: quem registra a nota na outbox é o `Atendimento` (C1.9), na
transação da etapa 3. `servir.py` o liga nos canais com `copiloto` na
configuração.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import Connection, Engine

from contracts.canal import CanalRef, ConversaNoCanal
from contracts.catalogo import (
    EscopoDoCatalogo,
    FiltroDeCatalogo,
    ItensConsultados,
    PaginaDeCatalogo,
    SemCatalogo,
    VersaoObsoleta,
)
from contracts.informacoes import InformacoesAprovadas
from contracts.pack import Pack
from contracts.provedor_de_modelo import ProvedorDeModelo
from contracts.transcricao import BaixadorDeAudio, Transcritor
from core.agente.api import Agente, Disjuntor, LimitesDoAgente, ResultadoDoAgente, com_prazo
from core.base.api import ChaveDaConta, transacao
from core.catalogo import api as catalogo
from core.configuracao import api as configuracao
from core.conversas import api as conversas
from core.midia import api as midia
from core.observabilidade.api import retomar_contexto

type AbrirTransacao = Callable[[str], AbstractContextManager[Connection]]


@dataclass(frozen=True)
class TranscricaoDoCanal:
    """As duas portas do áudio de um canal (ADR-138), já com a credencial e o modelo da conta."""

    baixador: BaixadorDeAudio = field(repr=False)
    transcritor: Transcritor = field(repr=False)


@dataclass(frozen=True)
class LigacaoDoCopiloto:
    """O copiloto de um canal. `modelo_ligado` é a flag ou o teto de gasto da conta (ADR-04).

    `destino` descreve `provedor` com os nomes da configuração, e só quem monta sabe se é verdade.
    Se a publicada disser outro provedor, região ou retenção, o turno para antes de mandar a fala
    do cliente (ADR-34).

    `modelo_ligado` é consultada no começo de cada turno, por várias threads: os turnos que já
    passaram por ela terminam, e o gasto pode exceder o teto em até um turno por thread a mais.

    Sem `transcricao`, o áudio vai ao atendente, como qualquer anexo.
    """

    escopo: EscopoDoCatalogo
    bot_id: uuid.UUID
    fracao_sem_sugestao: float
    pack: Pack = field(repr=False)
    destino: conversas.ProvedorLigado
    provedor: ProvedorDeModelo = field(repr=False)
    modelo_ligado: Callable[[], bool] = field(default=lambda: True, repr=False)
    transcricao: TranscricaoDoCanal | None = None


@dataclass(frozen=True)
class Proposto:
    """A etapa 2 chegou ao modelo. `preparo` já tem as falas dos áudios."""

    preparo: conversas.Preparo
    resultado: ResultadoDoAgente


@dataclass(frozen=True)
class SemProposta:
    """A etapa 2 parou no áudio: `SEM_TEXTO` ou `CARTAO`. `detalhe` pode ir a log."""

    preparo: conversas.Preparo
    motivo: conversas.MotivoDaParada
    detalhe: str
    precisa_do_operador: bool = False


class _Leitura:
    """Uma transação curta e só de leitura por consulta, com o crachá do bot conferido nela."""

    def __init__(self, engine: Engine, bot_id: uuid.UUID, tempo_limite: timedelta) -> None:
        self._engine = engine
        self._bot = bot_id
        self._tempo = tempo_limite

    def _ler[T](self, escopo: EscopoDoCatalogo, consulta: Callable[[Connection], T]) -> T:
        with transacao(
            self._engine, escopo.tenant_id, somente_leitura=True, tempo_limite=self._tempo
        ) as tx:
            if not conversas.bot_autorizado(tx, self._bot, escopo):
                raise PermissionError("o bot não tem crachá para esta loja")
            return consulta(tx)


class CatalogoParaOAgente(_Leitura):
    """`contracts.catalogo.ConsultaDeCatalogo` sobre o banco."""

    def obter(self, escopo: EscopoDoCatalogo, ids: Sequence[str]) -> ItensConsultados | SemCatalogo:
        return self._ler(escopo, lambda tx: catalogo.obter(tx, escopo, ids))

    def buscar(
        self, escopo: EscopoDoCatalogo, filtro: FiltroDeCatalogo, cursor: str | None = None
    ) -> PaginaDeCatalogo | SemCatalogo | VersaoObsoleta:
        return self._ler(escopo, lambda tx: catalogo.buscar(tx, escopo, filtro, cursor))


class InformacoesParaOAgente(_Leitura):
    """`contracts.informacoes.ConsultaDeInformacoes` sobre o banco."""

    def listar(self, escopo: EscopoDoCatalogo) -> InformacoesAprovadas:
        return self._ler(escopo, lambda tx: configuracao.listar_informacoes(tx, escopo))


@dataclass(frozen=True)
class _Ligado:
    alvo: conversas.AlvoDoCopiloto
    agente: Agente
    transcricao: TranscricaoDoCanal | None
    disjuntor_do_audio: Disjuntor  # o provedor de transcrição travado não ocupa as vagas
    consultas: tuple[CatalogoParaOAgente, InformacoesParaOAgente]


class TurnosDoCopiloto:
    """Use um por processo: os disjuntores vivem nos agentes.

    `turnos` é o mesmo `Turnos` do atendimento e `limites`, os dele. `abrir` troca a transação das
    etapas 1 e 3 por uma que também grave os alertas de `turnos` (`Atendimento` tem a dele).

    Levanta `ValueError` se os limites somados já passam do prazo da reivindicação: o turno pronto
    seria recusado sempre. A conta é por baixo: `tempo_da_consulta` vale por comando, e cada leitura
    tem cerca de dez; a espera por conexão também fica de fora. Quem garante que turno vencido não
    grava é a etapa 3, e quem alerta é o teto de tentativas.

    `espera_maxima` cobre o áudio e o modelo juntos. `transcricao_maxima` é o teto do áudio, com o
    download; o modelo fica com o que sobrar.
    """

    def __init__(
        self,
        engine: Engine,
        *,
        turnos: conversas.Turnos,
        chaves: Mapping[str, ChaveDaConta],
        relogio: Callable[[], datetime],
        ligacoes: Mapping[CanalRef, LigacaoDoCopiloto],
        limites: LimitesDoAgente | None = None,
        tempo_da_consulta: timedelta = timedelta(seconds=2),
        espera_maxima: timedelta = timedelta(seconds=40),
        transcricao_maxima: timedelta = timedelta(seconds=20),
        abrir: AbrirTransacao | None = None,
    ) -> None:
        limites = LimitesDoAgente() if limites is None else limites
        # Depois da espera: o que já tinha começado, a leitura do que a proposta cita e o pack.
        folga = max(timedelta(seconds=limites.folga_do_provedor), tempo_da_consulta)
        do_pack = timedelta(seconds=limites.tempo_do_pack)
        pior = espera_maxima + folga + 2 * tempo_da_consulta + do_pack
        if pior >= turnos.limites.reivindicacao:
            raise ValueError("o turno do copiloto não cabe no prazo da reivindicação")
        self._folga = limites.folga_do_provedor
        do_audio = transcricao_maxima + timedelta(seconds=self._folga)
        if do_audio >= espera_maxima and any(li.transcricao for li in ligacoes.values()):
            raise ValueError("a transcrição não deixa tempo para o modelo")
        self._transcricao = transcricao_maxima.total_seconds()
        self._turnos = turnos
        self._espera = espera_maxima
        self._abrir: AbrirTransacao = abrir or (lambda conta: transacao(engine, conta))
        self._copiloto = conversas.Copiloto(
            turnos=turnos, chaves=lambda conta: chaves[conta], relogio=relogio
        )
        self._ligados: dict[CanalRef, _Ligado] = {}
        for canal, ligacao in ligacoes.items():
            if canal.tenant_id != ligacao.escopo.tenant_id:
                raise ValueError("canal de uma conta com copiloto de outra")
            consultas = (
                CatalogoParaOAgente(engine, ligacao.bot_id, tempo_da_consulta),
                InformacoesParaOAgente(engine, ligacao.bot_id, tempo_da_consulta),
            )
            self._ligados[canal] = _Ligado(
                alvo=conversas.AlvoDoCopiloto(
                    ligacao.escopo,
                    ligacao.bot_id,
                    ligacao.destino,
                    ligacao.pack.manifesto,
                    ligacao.fracao_sem_sugestao,
                    transcreve=ligacao.transcricao is not None,
                ),
                agente=Agente(
                    provedor=ligacao.provedor,
                    catalogo=consultas[0],
                    informacoes=consultas[1],
                    pack=ligacao.pack,
                    limites=limites,
                    modelo_ligado=ligacao.modelo_ligado,
                ),
                transcricao=ligacao.transcricao,
                disjuntor_do_audio=Disjuntor(
                    limites.falhas, limites.pausa_em_segundos, time.monotonic
                ),
                consultas=consultas,
            )

    def __repr__(self) -> str:
        return "TurnosDoCopiloto()"

    def consultas(self, canal: CanalRef) -> tuple[CatalogoParaOAgente, InformacoesParaOAgente]:
        """As portas de leitura que o agente do canal recebe."""
        return self._ligados[canal].consultas

    def atende(self, canal: CanalRef) -> bool:
        return canal in self._ligados

    def preparar(
        self, tx: Connection, reivindicacao: conversas.Reivindicacao
    ) -> conversas.Preparo | conversas.Parada:
        """Etapa 1, na transação de quem reivindicou."""
        ligado = self._ligados.get(reivindicacao.conversa.canal)
        return self._copiloto.preparar(tx, reivindicacao, None if ligado is None else ligado.alvo)

    def propor(self, preparo: conversas.Preparo) -> Proposto | SemProposta:
        """Etapa 2, sem transação. O que o áudio gasta sai da espera pelo modelo."""
        ate = time.monotonic() + self._espera.total_seconds()
        ligado = self._ligados[preparo.reivindicacao.conversa.canal]
        if preparo.midias:
            ouvido = self._ouvir(ligado, preparo)
            if isinstance(ouvido, SemProposta):
                return ouvido
            preparo = ouvido
        resultado = ligado.agente.propor(
            preparo.regras, preparo.falas, limite_em_segundos=ate - time.monotonic()
        )
        return Proposto(preparo, resultado)

    def _ouvir(
        self, ligado: _Ligado, preparo: conversas.Preparo
    ) -> conversas.Preparo | SemProposta:
        """Os áudios em texto, sem guardar arquivo nem texto (ADR-138)."""
        sem_texto = conversas.MotivoDaParada.SEM_TEXTO
        portas = ligado.transcricao
        # Canal com notas paradas ou sem verba: não haveria sugestão, então nada é baixado.
        if portas is None or not ligado.agente.pode_gastar():
            return SemProposta(preparo, sem_texto, "modelo_desligado")
        if ligado.agente.modelo_em_pausa():
            return SemProposta(preparo, sem_texto, "modelo_em_pausa")
        if not ligado.disjuntor_do_audio.permite():
            return SemProposta(preparo, sem_texto, "transcricao_em_pausa")
        conversa = preparo.reivindicacao.conversa
        no_canal = ConversaNoCanal(canal=conversa.canal, id=conversa.conversa)
        try:
            ouvido = com_prazo(
                lambda: midia.transcrever(
                    portas.baixador,
                    portas.transcritor,
                    no_canal,
                    preparo.midias,
                    prazo_em_segundos=self._transcricao,
                ),
                self._transcricao + self._folga,
            )
        except TimeoutError:  # uma porta passou do prazo que recebeu
            ouvido = midia.SemTexto(midia.MotivoSemTexto.PRAZO_VENCIDO)
        if not isinstance(ouvido, midia.SemTexto) or ouvido.provedor_respondeu:
            ligado.disjuntor_do_audio.registrar(ok=True)
        elif ouvido.falha_do_provedor:
            ligado.disjuntor_do_audio.registrar(ok=False)
        if isinstance(ouvido, midia.SemTexto):
            return SemProposta(preparo, sem_texto, str(ouvido), ouvido.precisa_do_operador)
        completo = conversas.com_transcricao(preparo, ouvido)
        if completo is None:
            return SemProposta(preparo, conversas.MotivoDaParada.CARTAO, "cartao_falado")
        return completo

    def aplicar(
        self, tx: Connection, preparo: conversas.Preparo, resultado: ResultadoDoAgente
    ) -> conversas.Aplicada | conversas.Recusada:
        """Etapa 3. Quem publica a sugestão registra a nota nesta mesma transação."""
        return self._copiloto.aplicar(tx, preparo, resultado)

    def encerrar(self, tx: Connection, parou: SemProposta) -> conversas.Parada | conversas.Recusada:
        """Etapa 3 do turno que parou no áudio. Quem chama avisa o cliente ou o atendente."""
        return self._copiloto.encerrar(
            tx, parou.preparo, parou.motivo, precisa_do_operador=parou.precisa_do_operador
        )

    def atender(
        self, conta: str
    ) -> conversas.Aplicada | conversas.Recusada | conversas.Parada | None:
        """As três etapas sem publicar nada; `None` se não há conversa livre."""
        with self._abrir(conta) as tx:
            reivindicacao = self._turnos.reivindicar(tx)
            if reivindicacao is None:
                return None
            preparo = self.preparar(tx, reivindicacao)
        if isinstance(preparo, conversas.Parada):
            return preparo
        with retomar_contexto(reivindicacao.traceparent):
            feito = self.propor(preparo)
            with self._abrir(conta) as tx:
                if isinstance(feito, SemProposta):
                    return self.encerrar(tx, feito)
                return self.aplicar(tx, feito.preparo, feito.resultado)
