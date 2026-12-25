"""As etapas do atendimento de cada conta (C0.9; ADR-82, ADR-89, ADR-110).

Cada método alterna transação curta e rede, nunca as duas juntas:

    varrer(conta)            lê as conversas do canal e põe as mensagens novas na fila do turno
    ler_conversa(conversa)   o mesmo, só para a conversa avisada
    responder_turnos(conta)  um turno por conversa, com a resposta fixa registrada na outbox
    despachar(conta)         envia o que está na outbox e relê as conversas que mudaram
    acompanhar(conta)        relê o status dos envios aceitos; recusa depois do aceite vira alerta
    vigiar(conta)            varredura parada, mensagem sem turno, releitura sem fim e limpeza
                             atrasada viram alerta
    reter(conta)             apaga o que passou do prazo de retenção
    entregar_alertas(conta)  leva os alertas duráveis ao coletor

Não há modelo aqui: o texto é fixo, montado pelo servidor (ADR-24, ADR-69), e vira o aviso de cartão
quando o cliente mandou um (ADR-103). Os métodos não guardam
conexão entre chamadas; contas diferentes podem rodar em threads diferentes.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import threading
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import Connection, Engine

from bootstrap.atendimento.alertas import MODULO, AlertaExterno, Coletor, MotivoDoAtendimento
from bootstrap.atendimento.canais import CanalLigado
from bootstrap.atendimento.marcas import RegistroDaMarca
from bootstrap.atendimento.provedor import ProvedorDosCanais
from contracts.canal import CanalRef, ConversaNoCanal, IdentidadeNoCanal, Texto
from core.base.api import ChaveDaConta, chave_do_indice, transacao
from core.conversas import api as conversas
from core.efeitos import api as efeitos
from core.entrada import api as entrada
from core.envio import api as envio
from core.kernel import api as kernel
from core.observabilidade.api import retomar_contexto

RESPOSTA_FIXA = "Recebemos a sua mensagem. Esta é uma resposta automática."


def _despacho_padrao() -> efeitos.LimitesDoDespacho:
    return efeitos.LimitesDoDespacho(
        em_voo=timedelta(seconds=60),
        espera=timedelta(seconds=10),
        prazo_de_reconciliacao=timedelta(minutes=10),
        lote=10,
        carencia=timedelta(seconds=60),
        tempo_limite=timedelta(seconds=20),
        acompanhamento=efeitos.LimitesDoAcompanhamento(acoes=frozenset({envio.ACAO_RESPOSTA})),
    )


def _turno_padrao() -> conversas.LimitesDoTurno:
    return conversas.LimitesDoTurno(reivindicacao=timedelta(seconds=60), lote=20)


@dataclass(frozen=True)
class Limpeza:
    """Uma volta da retenção. `cheia`: algum lote veio cheio, e há mais a apagar. `falhas`: etapa e
    tipo do erro das que não concluíram, sem a mensagem, que pode trazer dado do cliente."""

    cheia: bool
    falhas: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class LimitesDoAtendimento:
    turno: conversas.LimitesDoTurno = field(default_factory=_turno_padrao)
    leitura: entrada.LimitesDaLeitura = field(default_factory=entrada.LimitesDaLeitura)
    despacho: efeitos.LimitesDoDespacho = field(default_factory=_despacho_padrao)
    retencao: entrada.LimitesDaRetencao = field(default_factory=entrada.LimitesDaRetencao)
    atraso_do_conector: timedelta = timedelta(seconds=10)
    margem_de_relogio: timedelta = timedelta(seconds=10)
    repetir_alerta: timedelta = timedelta(hours=1)
    turnos_por_volta: int = 50
    releituras_por_volta: int = 20

    def __post_init__(self) -> None:
        despacho = self.despacho
        carencia = despacho.carencia or despacho.espera
        minimo = despacho.tempo_limite + self.atraso_do_conector + self.margem_de_relogio
        if carencia < minimo:
            # #142: ler antes de a chamada anterior poder ter pousado dá "não saiu" falso.
            raise ValueError("carencia menor que o tempo da chamada, o atraso e a margem")
        if despacho.em_voo <= despacho.tempo_limite + self.margem_de_relogio:
            # `despachar` devolve à fila o que não tem tempo para uma chamada inteira.
            raise ValueError("em_voo curto demais: nenhum envio teria tempo para sair")


class Atendimento:
    def __init__(
        self,
        engine: Engine,
        canais: Sequence[CanalLigado],
        *,
        chaves: Mapping[str, ChaveDaConta],
        coletor: Coletor,
        relogio: Callable[[], datetime],
        marcas: RegistroDaMarca,
        limites: LimitesDoAtendimento | None = None,
    ) -> None:
        self._engine = engine
        self._marcas = marcas
        self._canais: dict[CanalRef, CanalLigado] = {canal.canal: canal for canal in canais}
        self._chaves = dict(chaves)
        self._coletor = coletor
        self._relogio = relogio
        self._limites = LimitesDoAtendimento() if limites is None else limites
        contas = {canal.tenant_id for canal in self._canais}
        if not contas <= self._chaves.keys():
            raise ValueError("conta sem chave")
        self._local = threading.local()
        self._avisados: dict[tuple[str, uuid.UUID], datetime] = {}
        self._leitura = entrada.LeituraDoCanal(
            chaves=self._chave,
            controle=conversas.ControlePeloCanal(),
            relogio=relogio,
            limites=self._limites.leitura,
        )
        self._retencao = entrada.RetencaoDaEntrada(
            chaves=self._chave, relogio=relogio, limites=lambda conta: self._limites.retencao
        )
        self._turnos = conversas.Turnos(
            chaves=self._chave,
            relogio=relogio,
            limites=self._limites.turno,
            alertar=self._guardar_alerta_do_turno,
        )
        # Um só por processo: as vagas e as chamadas abandonadas vivem na instância.
        provedor = ProvedorDosCanais(
            {ref: canal.chatwoot.transporte for ref, canal in self._canais.items()},
            relogio=relogio,
        )
        self._despachante = efeitos.Despachante(
            provedor=provedor,
            leitor_de_status=provedor,
            conferente=envio.ConferenteDoControle(),
            chaves=self._chave,
            alertar=self._alertar_do_despacho,
            relogio=relogio,
            limites=self._limites.despacho,
            refaz=self._turnos,
        )

    def __repr__(self) -> str:
        return "Atendimento()"

    def _chave(self, conta: str) -> ChaveDaConta:
        return self._chaves[conta]

    def _canais_da_conta(self, conta: str) -> list[CanalLigado]:
        return [canal for ref, canal in self._canais.items() if ref.tenant_id == conta]

    # -- alertas ------------------------------------------------------------------------------

    def _guardar_alerta_do_turno(self, alerta: conversas.AlertaDoTurno) -> None:
        self._local.alertas.append(alerta)

    @contextmanager
    def _com_alertas(self, conta: str) -> Iterator[Connection]:
        """Transação da conta em que os alertas do turno são gravados junto com o que os causou
        (issue #63). O mesmo alerta da mesma conversa só se repete depois de `repetir_alerta`."""
        self._local.alertas = []
        gravados: dict[tuple[str, uuid.UUID], datetime] = {}
        with transacao(self._engine, conta) as tx:
            yield tx
            agora = self._relogio()
            for alerta in self._local.alertas:
                chave = (alerta.motivo.value, alerta.conversa_id)
                anterior = gravados.get(chave, self._avisados.get(chave))
                if anterior is not None and agora - anterior < self._limites.repetir_alerta:
                    continue
                efeitos.registrar_alerta(
                    tx,
                    modulo=conversas.MODULO_DO_ALERTA,
                    motivo=alerta.motivo.value,
                    referencia=alerta.conversa_id,
                )
                gravados[chave] = agora
        self._avisados.update(gravados)

    def _alertar_do_despacho(self, alerta: efeitos.Alerta) -> None:
        if alerta.id is None:
            raise ValueError("alerta sem id durável")
        self._coletor(
            AlertaExterno(
                id=alerta.id,
                conta=alerta.conta,
                modulo="efeitos",
                motivo=alerta.motivo.value,
                referencia=alerta.operacao_id,
            )
        )

    def _coletar_gravado(self, alerta: efeitos.AlertaGravado) -> None:
        self._coletor(
            AlertaExterno(
                id=alerta.id,
                conta=alerta.conta,
                modulo=alerta.modulo,
                motivo=alerta.motivo,
                referencia=alerta.referencia,
            )
        )

    def entregar_alertas(self, conta: str) -> None:
        despacho = self._limites.despacho
        with transacao(self._engine, conta) as tx:
            do_despacho = self._despachante.reservar_alertas(tx)
        entrega = self._despachante.entregar_alertas(do_despacho)
        with transacao(self._engine, conta) as tx:
            self._despachante.confirmar_alertas(tx, entrega)
        for modulo in (entrada.MODULO_DO_ALERTA, conversas.MODULO_DO_ALERTA, MODULO):
            with transacao(self._engine, conta) as tx:
                gravados = efeitos.reservar_alertas(
                    tx,
                    modulo=modulo,
                    agora=self._relogio(),
                    reserva=despacho.em_voo,
                    limite=despacho.lote,
                )
            entrega = efeitos.entregar_alertas(
                gravados, self._coletar_gravado, id_de=lambda alerta: alerta.id
            )
            with transacao(self._engine, conta) as tx:
                efeitos.confirmar_alertas(
                    tx, entrega, modulo=modulo, agora=self._relogio(), espera=despacho.espera
                )

    # -- leitura ------------------------------------------------------------------------------

    def varrer(self, conta: str) -> None:
        for canal in self._canais_da_conta(conta):
            leitor = canal.chatwoot.leitor
            with transacao(self._engine, conta) as tx:
                varredura = self._leitura.iniciar(tx, canal.canal)
            listagem = self._leitura.listar(leitor, varredura)
            with transacao(self._engine, conta) as tx:
                plano = self._leitura.planejar(tx, listagem)
            feita = self._leitura.ler(leitor, plano)
            with transacao(self._engine, conta) as tx:
                self._leitura.gravar(tx, feita)

    def ler_conversa(self, conversa: ConversaNoCanal) -> None:
        canal = self._canais.get(conversa.canal)
        if canal is None:
            return
        conta = canal.canal.tenant_id
        with transacao(self._engine, conta) as tx:
            plano = self._leitura.planejar_aviso(tx, conversa)
        feita = self._leitura.ler(canal.chatwoot.leitor, plano)
        with transacao(self._engine, conta) as tx:
            self._leitura.gravar(tx, feita)

    def vigiar(self, conta: str) -> None:
        for canal in self._canais_da_conta(conta):
            with transacao(self._engine, conta) as tx:
                self._leitura.vigiar(tx, canal.canal)
        with self._com_alertas(conta) as tx:
            self._turnos.vigiar(tx)
        with transacao(self._engine, conta) as tx:
            self._despachante.vigiar_leituras_de_status(tx)
        with transacao(self._engine, conta) as tx:
            self._vigiar_retencao(tx)

    # -- retenção -----------------------------------------------------------------------------

    def reter(self, conta: str) -> Limpeza:
        """Apaga um lote de cada tabela com prazo (ADR-129, ADR-130). Uma que falha não para nem
        atrasa as outras; o atraso dela vira alerta em `vigiar`."""
        cheia = False
        falhas = []
        for etapa in (*self._retencao.etapas, self._apagar_decisoes, self._apagar_respostas):
            try:
                with transacao(self._engine, conta) as tx:
                    encheu = etapa(tx)
            except Exception as erro:  # noqa: BLE001 - quem chama registra
                falhas.append((etapa.__name__.strip("_"), type(erro).__name__))
            else:
                cheia = encheu or cheia
        return Limpeza(cheia, tuple(falhas))

    def _apagar_decisoes(self, tx: Connection) -> bool:
        lote = self._limites.retencao.lote
        return kernel.apagar_decisoes_vencidas(tx, agora=self._relogio(), lote=lote) >= lote

    def _apagar_respostas(self, tx: Connection) -> bool:
        # A resposta fica o mesmo tempo que a mensagem do cliente (ADR-130).
        prazo, lote = self._limites.retencao.envelope, self._limites.retencao.lote
        agora = self._relogio()
        return efeitos.apagar_cargas_vencidas(tx, agora=agora, prazo=prazo, lote=lote) >= lote

    def _vigiar_retencao(self, tx: Connection) -> None:
        agora = self._relogio()
        antes = agora - self._limites.retencao.tolerancia
        if (
            self._retencao.atrasada(tx)
            or kernel.ha_decisao_vencida(tx, antes=antes)
            or efeitos.ha_carga_vencida(tx, antes=antes - self._limites.retencao.envelope)
        ):
            efeitos.registrar_alerta(
                tx,
                modulo=MODULO,
                motivo=MotivoDoAtendimento.RETENCAO_ATRASADA.value,
                agora=agora,
                silencio=self._limites.retencao.tolerancia,
            )

    # -- turno --------------------------------------------------------------------------------

    def responder_turnos(self, conta: str) -> int:
        """Registra o turno de cada conversa livre e a resposta fixa dela; devolve quantos."""
        feitos = 0
        for _ in range(self._limites.turnos_por_volta):
            with self._com_alertas(conta) as tx:
                reivindicacao = self._turnos.reivindicar(tx)
                if reivindicacao is None:
                    versao = 0
                else:
                    # A versão da etapa 1: quem assumir daqui em diante derruba a resposta.
                    versao = envio.estado_do_controle(tx, reivindicacao.conversa_id).versao
            if reivindicacao is None:
                break
            with self._com_alertas(conta) as tx, retomar_contexto(reivindicacao.traceparent):
                registrado = self._turnos.concluir(tx, reivindicacao)
                if registrado is not None:
                    self._responder(tx, reivindicacao, registrado.turno_id, versao)
            feitos += 1
        return feitos

    def _responder(
        self,
        tx: Connection,
        reivindicacao: conversas.Reivindicacao,
        turno_id: uuid.UUID,
        versao: int,
    ) -> None:
        ultimo = reivindicacao.envelopes[-1]
        canal = self._canais.get(ultimo.conversa.canal)
        if ultimo.contato is None or canal is None:
            motivo = (
                MotivoDoAtendimento.SEM_CONTATO
                if canal is not None
                else MotivoDoAtendimento.RESPOSTA_NAO_MONTADA
            )
            self._alertar_conversa(tx, motivo, reivindicacao.conversa_id)
            return
        agora = self._relogio()
        entrada_em = ultimo.recebido_em
        if timedelta() < entrada_em - agora <= self._limites.margem_de_relogio:
            entrada_em = agora  # relógios um pouco diferentes não fecham a janela
        chave = self._chaves[reivindicacao.conta]
        try:
            pedido = envio.montar_resposta(
                conversa_id=reivindicacao.conversa_id,
                origem=conversas.origem_da_resposta(turno_id),
                destinatario=_destinatario(chave, canal.canal, ultimo.contato),
                versao_controle=versao,
                capacidades=canal.descricao.capacidades,
                para=IdentidadeNoCanal(canal=canal.canal, id_no_canal=ultimo.contato),
                # Quem manda cartão no chat recebe o aviso no lugar da resposta (ADR-103, #116).
                conteudo=Texto(
                    corpo=conversas.aviso_de_cartao(reivindicacao.envelopes) or RESPOSTA_FIXA
                ),
                ultima_entrada_em=entrada_em,
                conversa=ConversaNoCanal(canal=canal.canal, id=ultimo.conversa.conversa),
                ultima_vista=reivindicacao.ultima_vista,
            )
        except ValueError:  # fora do contrato: o erro pode ter o valor, então não sobe
            self._alertar_conversa(
                tx, MotivoDoAtendimento.RESPOSTA_NAO_MONTADA, reivindicacao.conversa_id
            )
            return
        # Recusada (humano no controle, ADR-115): o turno fica registrado e nada sai.
        envio.responder(tx, chave, pedido)

    @staticmethod
    def _alertar_conversa(
        tx: Connection, motivo: MotivoDoAtendimento, conversa_id: uuid.UUID
    ) -> None:
        efeitos.registrar_alerta(tx, modulo=MODULO, motivo=motivo.value, referencia=conversa_id)

    # -- envio --------------------------------------------------------------------------------

    def despachar(self, conta: str) -> int:
        externa = self._marca_externa(conta)
        with transacao(self._engine, conta) as tx:
            tentativas = self._despachante.admitir(tx, marca_externa=externa)
        guardada = self._guardar_marca(conta, tentativas)
        sem_conclusao = 0
        for tentativa in tentativas:
            # As tentativas são admitidas juntas e saem em série. A que ficou sem tempo para uma
            # chamada inteira não é chamada: volta à fila, em vez de virar resultado desconhecido.
            sem_marca = not guardada and tentativa.modo is efeitos.ModoDaTentativa.ENVIAR
            if sem_marca or tentativa.prazo - self._relogio() < self._limites.despacho.tempo_limite:
                desfecho = efeitos.Desfecho(tipo=efeitos.TipoDeDesfecho.NAO_TENTADO)
            else:
                desfecho = self._despachante.executar(tentativa)
            try:
                with transacao(self._engine, conta) as tx:
                    self._despachante.concluir(tx, tentativa, desfecho)
            except Exception:  # noqa: BLE001 - uma que falha não deixa as outras sem conclusão
                sem_conclusao += 1
        self._reler(conta)
        if sem_conclusao:
            raise RuntimeError(f"{sem_conclusao} envio(s) sem conclusão")
        if not guardada:
            raise RuntimeError("a marca do banco não foi gravada: envio adiado")
        return len(tentativas)

    def _marca_externa(self, conta: str) -> int:
        """A marca guardada fora do banco (#137, B2). Registro que não se lê ou não se cria não é
        registro ausente: nada sai, mesmo de um banco sem envio nenhum."""
        try:
            marca = self._marcas.ler(conta)
            if marca is not None:
                return marca
            with transacao(self._engine, conta, somente_leitura=True) as tx:
                nunca_enviou = efeitos.marca_do_banco(tx) == 0
            if not nunca_enviou:
                return efeitos.SEM_REGISTRO_DA_MARCA
            # O registro nasce antes do primeiro envio: queda no meio não deixa a conta sem ele.
            self._marcas.avancar(conta, 0)
            return 0
        except Exception:  # noqa: BLE001 - sem registro legível, o envio não sai
            self._alertar_marca(conta)
            return efeitos.REGISTRO_DA_MARCA_ILEGIVEL

    def _guardar_marca(self, conta: str, tentativas: Sequence[efeitos.Tentativa]) -> bool:
        """Grava a marca fora do banco depois da admissão e antes de qualquer envio."""
        marca = max((t.marca for t in tentativas), default=0)
        if marca == 0:
            return True
        try:
            registrada = self._marcas.ler(conta)
            # A marca admitida é sempre nova. Já registrada: o banco está atrás, ou outro
            # processo usou o número; nos dois casos nada sai nesta volta.
            usada = registrada is not None and registrada >= marca
            if not usada:
                self._marcas.avancar(conta, marca)
        except Exception:  # noqa: BLE001 - sem a marca gravada, o envio não sai
            usada = True
        if usada:
            self._alertar_marca(conta)
        return not usada

    def _alertar_marca(self, conta: str) -> None:
        # Se o alerta também não grava, as tentativas ainda precisam ser concluídas; a etapa
        # falha e o alerta direto do processo cobre o banco fora.
        with contextlib.suppress(Exception), transacao(self._engine, conta) as tx:
            efeitos.registrar_alerta(
                tx,
                modulo=MODULO,
                motivo=MotivoDoAtendimento.MARCA_INDISPONIVEL.value,
                agora=self._relogio(),
                silencio=self._limites.despacho.silencio_da_conta,
            )

    @property
    def lote_da_releitura(self) -> int:
        return self._limites.despacho.lote_da_releitura

    def acompanhar(self, conta: str) -> int:
        """Relê o status dos envios aceitos que estão na hora (ADR-116); devolve quantos."""
        with transacao(self._engine, conta) as tx:
            leituras = self._despachante.reservar_leituras_de_status(tx)
        sem_conclusao = 0
        for leitura in leituras:
            lido = self._despachante.ler_status(leitura)
            try:
                with transacao(self._engine, conta) as tx:
                    self._despachante.concluir_leitura_de_status(tx, leitura, lido)
            except Exception:  # noqa: BLE001 - uma que falha não deixa as outras sem conclusão
                sem_conclusao += 1
        if sem_conclusao:
            raise RuntimeError(f"{sem_conclusao} leitura(s) de status sem conclusão")
        return len(leituras)

    def _reler(self, conta: str) -> None:
        """Lê já a conversa cuja resposta caiu porque mudou; a varredura sozinha faria o cliente
        esperar até um minuto."""
        with transacao(self._engine, conta) as tx:
            pendentes = entrada.conversas_a_reler(tx, limite=self._limites.releituras_por_volta)
        for conversa in pendentes:
            self.ler_conversa(conversa)


def _destinatario(chave: ChaveDaConta, canal: CanalRef, contato: str) -> uuid.UUID:
    """Id estável do contato no canal, para a ordem de envio por destinatário (ADR-79). Sai do
    índice da conta: o id do provedor não fica em claro na outbox."""
    resumo = hmac.new(
        chave_do_indice(chave),
        f"destinatario\x1f{canal.id}\x1f{contato}".encode(),
        hashlib.sha256,
    ).digest()
    return uuid.UUID(bytes=resumo[:16], version=4)
