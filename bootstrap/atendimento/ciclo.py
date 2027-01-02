"""As etapas do atendimento de cada conta (C0.9; ADR-82, ADR-89, ADR-110).

Cada método alterna transação curta e rede, nunca as duas juntas:

    varrer(conta)            lê as conversas do canal e põe as mensagens novas na fila do turno
    ler_conversa(conversa)   o mesmo, só para a conversa avisada
    responder_turnos(conta)  um turno por conversa, com a resposta fixa registrada na outbox
    despachar(conta)         envia o que está na outbox e relê as conversas que mudaram
    acompanhar(conta)        relê o status dos envios aceitos; recusa depois do aceite vira alerta
    vigiar(conta)            varredura parada, mensagem sem turno, releitura sem fim e limpeza
                             atrasada viram alerta
    conferir_caixas(conta)   caixa do `inbox_id` que não é a declarada, ou que não se consegue
                             conferir, vira alerta
    reter(conta)             apaga o que passou do prazo de retenção
    entregar_alertas(conta)  leva os alertas duráveis ao coletor

Canal sem copiloto recebe a resposta fixa, montada pelo servidor (ADR-24, ADR-69), que vira o aviso
de cartão quando o cliente mandou um (ADR-103). Canal com copiloto (C1.9) não recebe resposta
automática: o turno vira nota privada para o atendente (ADR-125), e só o aviso de cartão sai ao
cliente. Os métodos não guardam
conexão entre chamadas; contas diferentes podem rodar em threads diferentes, e
`responder_turnos` da mesma conta também: a reivindicação no banco dá cada conversa a uma só.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import threading
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from sqlalchemy import Connection, Engine

from bootstrap.atendimento import chamado, saida
from bootstrap.atendimento.alertas import MODULO, AlertaExterno, Coletor, MotivoDoAtendimento
from bootstrap.atendimento.canais import CanalLigado
from bootstrap.atendimento.copiloto import LigacaoDoCopiloto, SemProposta, TurnosDoCopiloto
from bootstrap.atendimento.marcas import RegistroDaMarca
from bootstrap.atendimento.medicao import Medidor, Momento
from bootstrap.atendimento.notas import NotasParadas
from bootstrap.atendimento.provedor import ProvedorDosCanais
from contracts.canal import CanalRef, ConversaNoCanal, IdentidadeNoCanal, Texto
from contracts.leitura import FalhaDeLeitura
from contracts.medicao import RegistroDeFatos
from contracts.pack import PedidoDeEscolha, Sugestao
from core.base.api import ChaveDaConta, chave_do_indice, ponto_de_salvamento, transacao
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
    tolerancia_da_caixa: timedelta = timedelta(minutes=5)
    """Quanto a conferência da caixa pode ficar sem completar antes de alertar."""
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

    @property
    def espera_pelo_modelo(self) -> timedelta:
        """O teto do turno do copiloto, seja qual for o prazo publicado: o áudio e o modelo
        precisam terminar antes de a reivindicação vencer."""
        return self.turno.reivindicacao * 2 / 3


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
        copiloto: Mapping[CanalRef, LigacaoDoCopiloto] | None = None,
        notas_paradas: NotasParadas | None = None,
        medicao: RegistroDeFatos | None = None,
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
        self._caixa_sem_conferir: dict[CanalRef, datetime] = {}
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
        self._medidor = Medidor(medicao, relogio)
        self._notas_paradas = notas_paradas
        self._copiloto = self._ligar_copiloto(dict(copiloto or {}))
        # Um só por processo: as vagas e as chamadas abandonadas vivem na instância.
        provedor = ProvedorDosCanais(
            {ref: canal.chatwoot.transporte for ref, canal in self._canais.items()},
            relogio=relogio,
            notas={ref: canal.chatwoot.notas for ref, canal in self._canais.items()},
            ao_publicar=lambda efeito: self._medidor.nota_publicada(efeito.operacao_id),
            ao_expor=self._parar_notas,
            parada=self._notas_do_canal_paradas,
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

    def _ligar_copiloto(
        self, ligacoes: dict[CanalRef, LigacaoDoCopiloto]
    ) -> TurnosDoCopiloto | None:
        if not ligacoes:
            return None
        paradas = self._notas_paradas
        if paradas is None:
            raise ValueError("copiloto exige o registro de notas paradas")
        if not ligacoes.keys() <= self._canais.keys():
            raise ValueError("copiloto de canal que o processo não atende")

        def com_notas(canal: CanalRef, ligacao: LigacaoDoCopiloto) -> LigacaoDoCopiloto:
            """Canal com notas paradas não gasta modelo: o turno vai a uma pessoa."""
            ligado = ligacao.modelo_ligado
            return replace(ligacao, modelo_ligado=lambda: not paradas.parada(canal) and ligado())

        return TurnosDoCopiloto(
            self._engine,
            turnos=self._turnos,
            chaves=self._chaves,
            relogio=self._relogio,
            ligacoes={ref: com_notas(ref, ligacao) for ref, ligacao in ligacoes.items()},
            # O áudio e o modelo precisam terminar antes de a reivindicação vencer.
            espera_maxima=self._limites.espera_pelo_modelo,
            abrir=self._com_alertas,
        )

    def _notas_do_canal_paradas(self, canal: CanalRef) -> bool:
        """Sem o registro não há como saber: nenhuma nota sai."""
        return self._notas_paradas is None or self._notas_paradas.parada(canal)

    def _parar_notas(self, canal: CanalRef, efeito: efeitos.Efeito) -> bool:
        """Uma nota saiu pública (ADR-125): o canal para e alguém é avisado. `False` se o alerta
        não gravou."""
        motivos = [MotivoDoAtendimento.NOTA_EXPOSTA]
        if self._notas_paradas is not None and not self._notas_paradas.parar(canal):
            motivos.append(MotivoDoAtendimento.PARADA_NAO_GRAVADA)
        try:
            with transacao(self._engine, canal.tenant_id) as tx:
                for motivo in motivos:
                    efeitos.registrar_alerta(
                        tx, modulo=MODULO, motivo=motivo.value, referencia=efeito.operacao_id
                    )
        except Exception as erro:  # noqa: BLE001 - o envio precisa terminar de ser anotado
            saida.falha("nota_exposta", canal.tenant_id, type(erro).__name__)
            return False
        return True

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

    def conferir_caixas(self, conta: str) -> None:
        """Fora de `vigiar`: é rede, e Chatwoot fora não conta como vigia que não completa."""
        for canal in self._canais_da_conta(conta):
            motivo = self._problema_da_caixa(canal)
            if motivo is None:
                continue
            with transacao(self._engine, conta) as tx:
                efeitos.registrar_alerta(
                    tx,
                    modulo=MODULO,
                    motivo=motivo.value,
                    agora=self._relogio(),
                    silencio=self._limites.repetir_alerta,
                )

    def _problema_da_caixa(self, canal: CanalLigado) -> MotivoDoAtendimento | None:
        ref = canal.canal
        try:
            confere = canal.caixa.confere()
        except Exception as erro:  # noqa: BLE001 - o outro canal ainda precisa ser conferido
            tipo = type(erro).__name__
            if isinstance(erro, FalhaDeLeitura):  # o código diz o que houve, sem dado pessoal
                tipo = f"{tipo} ({erro.codigo})"
            saida.falha(f"conferência da caixa do canal {ref.id}", ref.tenant_id, tipo)
            # A varredura não cobre: com conversa na lista, ela não consulta a caixa.
            agora = self._relogio()
            desde = self._caixa_sem_conferir.setdefault(ref, agora)
            if agora - desde < self._limites.tolerancia_da_caixa:
                return None
            return MotivoDoAtendimento.CAIXA_NAO_CONFERIDA
        self._caixa_sem_conferir.pop(ref, None)
        if confere:
            return None
        saida.caixa_divergente(ref.tenant_id, ref.id)
        return MotivoDoAtendimento.CAIXA_DIVERGENTE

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
        """Um turno por conversa livre; devolve quantos.

        Sem copiloto, o turno registra a resposta fixa. Com copiloto, volta depois de um turno com
        modelo, que demora: o envio não pode esperar por ele, e quem chama o faz de outra thread."""
        feitos = 0
        for _ in range(self._limites.turnos_por_volta):
            copiloto, preparo = None, None
            with self._com_alertas(conta) as tx:
                reivindicacao = self._turnos.reivindicar(tx)
                if reivindicacao is None:
                    versao = 0
                else:
                    # A versão da etapa 1: quem assumir daqui em diante derruba a resposta.
                    versao = envio.estado_do_controle(tx, reivindicacao.conversa_id).versao
                    if self._copiloto and self._copiloto.atende(reivindicacao.conversa.canal):
                        copiloto = self._copiloto
                        preparo = copiloto.preparar(tx, reivindicacao)
                        if isinstance(preparo, conversas.Parada):
                            self._avisar_do_cartao(tx, reivindicacao, preparo, versao)
                            self._chamar_pela_midia(tx, reivindicacao, preparo, versao)
            if reivindicacao is None:
                break
            if copiloto is not None and preparo is not None:
                observacao = preparo.observacao
                if observacao is not None and observacao.atribuida_agora:
                    conversa_id = reivindicacao.conversa_id
                    self._medidor.atribuida(reivindicacao.conta, conversa_id, observacao)
                self._turno_do_copiloto(copiloto, reivindicacao, preparo)
                feitos += 1
                if isinstance(preparo, conversas.Preparo):  # houve modelo
                    break
                continue
            with self._com_alertas(conta) as tx, retomar_contexto(reivindicacao.traceparent):
                registrado = self._turnos.concluir(tx, reivindicacao)
                if registrado is not None:
                    self._responder(tx, reivindicacao, registrado.turno_id, versao)
            feitos += 1
        return feitos

    def _avisar_do_cartao(
        self,
        tx: Connection,
        reivindicacao: conversas.Reivindicacao,
        parada: conversas.Parada,
        versao: int,
    ) -> None:
        """A única mensagem que um canal com copiloto manda ao cliente (ADR-103).

        Num ponto de salvamento: defeito aqui não desfaz a reivindicação nem a conclusão do turno.
        """
        com_cartao = parada.motivo is conversas.MotivoDaParada.CARTAO  # inclui o cartão falado
        if parada.turno_id is None or not (
            com_cartao or conversas.aviso_de_cartao(reivindicacao.envelopes)
        ):
            return
        try:
            with ponto_de_salvamento(tx):
                aviso = conversas.AVISO_DE_CARTAO
                self._responder(tx, reivindicacao, parada.turno_id, versao, aviso)
        except Exception as erro:  # noqa: BLE001 - o turno fica concluído e alguém é avisado
            saida.falha("aviso_de_cartao", reivindicacao.conta, type(erro).__name__)
            self._alertar_conversa(
                tx, MotivoDoAtendimento.RESPOSTA_NAO_MONTADA, reivindicacao.conversa_id
            )

    def _chamar_pela_midia(
        self,
        tx: Connection,
        reivindicacao: conversas.Reivindicacao,
        parada: conversas.Parada,
        versao: int,
    ) -> None:
        """Áudio, imagem ou texto que não vai ao modelo: o atendente é chamado na conversa.

        Num ponto de salvamento, como o aviso de cartão. O alerta do turno sai de todo jeito."""
        if parada.turno_id is None or parada.motivo is not conversas.MotivoDaParada.SEM_TEXTO:
            return
        try:
            with ponto_de_salvamento(tx):
                self._chamar(tx, reivindicacao, parada.turno_id, versao, chamado.SEM_TEXTO)
        except Exception as erro:  # noqa: BLE001 - o turno fica concluído, com o alerta dele
            saida.falha("chamado_do_atendente", reivindicacao.conta, type(erro).__name__)

    def _turno_do_copiloto(
        self,
        copiloto: TurnosDoCopiloto,
        reivindicacao: conversas.Reivindicacao,
        preparo: conversas.Preparo | conversas.Parada,
    ) -> None:
        conta, conversa = reivindicacao.conta, reivindicacao.conversa_id
        if isinstance(preparo, conversas.Parada):
            if preparo.observacao is not None and preparo.turno_id is not None:
                self._medidor.turno(Momento(conta, conversa, preparo.turno_id, preparo.observacao))
            return
        with retomar_contexto(reivindicacao.traceparent):
            feito = copiloto.propor(preparo)
            momento: Momento | None = None
            with self._com_alertas(conta) as tx:
                aplicada = (
                    copiloto.encerrar(tx, feito)
                    if isinstance(feito, SemProposta)
                    else copiloto.aplicar(tx, feito.preparo, feito.resultado)
                )
                if isinstance(aplicada, conversas.Parada):
                    if aplicada.turno_id is not None:
                        momento = Momento(conta, conversa, aplicada.turno_id, preparo.observacao)
                    versao = preparo.versao_do_controle
                    self._avisar_do_cartao(tx, reivindicacao, aplicada, versao)
                    self._chamar_pela_midia(tx, reivindicacao, aplicada, versao)
                elif isinstance(aplicada, conversas.Aplicada):
                    momento = Momento(conta, conversa, aplicada.turno_id, preparo.observacao)
                    operacao = self._anotar(tx, preparo, aplicada)
                    if operacao is not None:
                        # Antes do commit: depois dele, o envio já pode publicar a nota.
                        self._medidor.nota_na_fila(operacao, momento)
        if isinstance(feito, SemProposta):
            saida.sem_transcricao(conta, feito.detalhe)
        if momento is not None:
            self._medidor.turno(momento)

    def _anotar(
        self, tx: Connection, preparo: conversas.Preparo, aplicada: conversas.Aplicada
    ) -> uuid.UUID | None:
        """O turno vira nota privada na transação que o gravou (ADR-125): a sugestão ou, sem ela, o
        chamado ao atendente (ADR-133). Só devolve a operação da sugestão: chamado não é medido."""
        resposta = aplicada.resposta
        reivindicacao, versao = preparo.reivindicacao, preparo.versao_do_controle
        if isinstance(resposta, Sugestao | PedidoDeEscolha):
            return self._por_nota(tx, reivindicacao, aplicada.turno_id, versao, resposta.texto)
        try:
            with ponto_de_salvamento(tx):  # defeito no chamado não desfaz o turno nem o alerta
                texto = chamado.texto_do_chamado(resposta)
                self._chamar(tx, reivindicacao, aplicada.turno_id, versao, texto)
        except Exception as erro:  # noqa: BLE001 - o turno fica concluído, com o alerta dele
            saida.falha("chamado_do_atendente", reivindicacao.conta, type(erro).__name__)
        return None

    def _chamar(
        self,
        tx: Connection,
        reivindicacao: conversas.Reivindicacao,
        turno_id: uuid.UUID,
        versao: int,
        texto: str,
    ) -> None:
        """Chamado não entra na fila de canal parado: a outbox o recusaria, com um alerta além do
        que o turno já tem. A sugestão entra, porque a recusa dela é o único alerta imediato."""
        if not self._notas_do_canal_paradas(reivindicacao.conversa.canal):
            self._por_nota(tx, reivindicacao, turno_id, versao, texto)

    def _por_nota(
        self,
        tx: Connection,
        reivindicacao: conversas.Reivindicacao,
        turno_id: uuid.UUID,
        versao: int,
        texto: str,
    ) -> uuid.UUID | None:
        conversa = ConversaNoCanal(
            canal=reivindicacao.conversa.canal,
            id=reivindicacao.envelopes[-1].conversa.conversa,
        )
        registrada = envio.registrar_nota(
            tx,
            self._chaves[reivindicacao.conta],
            envio.NotaARegistrar(
                conversa_id=reivindicacao.conversa_id,
                origem=conversas.origem_da_nota(turno_id),
                versao_controle=versao,
                conversa=conversa,
                texto=texto,
            ),
        )
        if isinstance(registrada, envio.RespostaRegistrada):
            return registrada.operacao_id
        return None

    def _responder(
        self,
        tx: Connection,
        reivindicacao: conversas.Reivindicacao,
        turno_id: uuid.UUID,
        versao: int,
        aviso: str | None = None,
    ) -> None:
        # Quem manda cartão no chat recebe o aviso no lugar da resposta (ADR-103, #116).
        corpo = aviso or conversas.aviso_de_cartao(reivindicacao.envelopes) or RESPOSTA_FIXA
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
                conteudo=Texto(corpo=corpo),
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
