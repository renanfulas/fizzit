"""Etapas 1 e 3 do turno do copiloto (C1.7; ADR-82, ADR-88, ADR-89).

`preparar` e `aplicar` recebem, cada uma, a sua transação curta. Entre as duas roda o agente, sem
transação. `aplicar` confere de novo tudo o que `preparar` e o agente leram; se algo mudou, desfaz o
que fez, solta a conversa e devolve `Recusada`: o próximo turno recomeça com o dado novo, até o teto
de tentativas de `Turnos`. Áudio que não virou texto, ou que trazia cartão, fecha por `encerrar`, no
lugar de `aplicar` (C1.8).

O copiloto nunca responde ao cliente. Turno sem sugestão sai com alerta durável, menos quando já há
uma pessoa no controle ou quando a conversa é do grupo sem sugestão (ADR-76), sorteado aqui.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from secrets import SystemRandom

from pydantic import ValidationError
from sqlalchemy import Connection

from contracts.catalogo import EscopoDoCatalogo
from contracts.classificacao import ClasseDeDado
from contracts.medicao import GrupoDaConversa, VersoesDoCopiloto
from contracts.provedor_de_modelo import FalaDoCliente
from core.agente.api import MotivoSemSugestao, RegrasDoTurno, ResultadoDoAgente, Saida
from core.autorizacao import api as autorizacao
from core.base.api import ChaveDaConta, ponto_de_salvamento
from core.catalogo import api as catalogo
from core.configuracao import api as configuracao
from core.conversas.dominio.aviso_de_cartao import aviso_de_cartao
from core.conversas.dominio.copiloto import (
    AlvoDoCopiloto,
    Aplicada,
    MotivoDaParada,
    MotivoDaRecusa,
    MotivoDoAlertaDoCopiloto,
    ObservacaoDaConversa,
    Parada,
    Preparo,
    ProvedorLigado,
    Recusada,
    tem_texto,
)
from core.conversas.dominio.turno import MODULO_DO_ALERTA, Reivindicacao
from core.conversas.infra import repositorio
from core.conversas.servicos.turnos import Turnos
from core.efeitos.api import registrar_alerta
from core.entrada.api import Envelope
from core.envio import api as envio
from core.kernel import api as kernel
from core.organizacao.api import marcas_da_loja

_DO_OPERADOR = frozenset(
    {
        MotivoDaParada.SEM_AUTORIZACAO,
        MotivoDaParada.SEM_CONFIGURACAO,
        MotivoDaParada.CONFIGURACAO_RECUSADA,
        MotivoDaParada.VERSAO_DIVERGENTE,
        MotivoDaParada.PREPARO_FALHOU,
    }
)
_SORTEIO = SystemRandom()
_SEM_ALERTA = frozenset({MotivoDaParada.HUMANO_NO_CONTROLE, MotivoDaParada.GRUPO_SEM_SUGESTAO})


class _Desfazer(Exception):
    """Desfaz o ponto de salvamento do `aplicar`."""


def bot_autorizado(tx: Connection, bot_id: uuid.UUID, escopo: EscopoDoCatalogo) -> bool:
    """O crachá de bot ainda dá as conversas e o catálogo da loja, e a loja ainda vende pela marca?

    Só lê. Passa por `contexto_do_bot`: outro crachá da mesma identidade não conta (ADR-21).
    """
    try:
        marca, loja = uuid.UUID(escopo.marca.id), uuid.UUID(escopo.loja.id)
    except ValueError:
        return False
    acoes = autorizacao.Acao
    visto = autorizacao.contexto_do_bot(
        tx,
        bot_id,
        loja,
        {
            acoes.LER_CONVERSAS: [autorizacao.Campo("fala", ClasseDeDado.PESSOAL, True)],
            acoes.LER_CATALOGO: [autorizacao.Campo("item", ClasseDeDado.PUBLICA, True)],
        },
    )
    return (
        "fala" in visto.get(acoes.LER_CONVERSAS, {})
        and "item" in visto.get(acoes.LER_CATALOGO, {})
        and marca in marcas_da_loja(tx, loja)
    )


class Copiloto:
    """As etapas com banco do turno. Não guarda conexão nem estado entre chamadas.

    `sorteio` devolve um número em `[0, 1)`; abaixo da fração do alvo, a conversa fica sem sugestão.
    """

    def __init__(
        self,
        *,
        turnos: Turnos,
        chaves: Callable[[str], ChaveDaConta],
        relogio: Callable[[], datetime],
        sorteio: Callable[[], float] = _SORTEIO.random,
    ) -> None:
        self._turnos = turnos
        self._chaves = chaves
        self._relogio = relogio
        self._sorteio = sorteio

    def __repr__(self) -> str:
        return "Copiloto()"

    # -- etapa 1 ------------------------------------------------------------------------------

    def preparar(
        self, tx: Connection, reivindicacao: Reivindicacao, alvo: AlvoDoCopiloto | None
    ) -> Preparo | Parada:
        """O que o agente precisa, na transação da reivindicação. Se o modelo não pode ser
        chamado, conclui o turno aqui mesmo e devolve `Parada`. `alvo` é `None` se o canal não tem
        copiloto.

        Erro aqui não pode subir: desfaria a contagem da tentativa junto com a reivindicação, e a
        mesma conversa voltaria para sempre, sem alerta e na frente das outras."""
        try:
            with ponto_de_salvamento(tx):
                return self._preparar(tx, reivindicacao, alvo)
        except Exception:  # noqa: BLE001 - o turno fecha com alerta, seja qual for o defeito
            return self._parar(tx, reivindicacao, MotivoDaParada.PREPARO_FALHOU)

    def _preparar(
        self, tx: Connection, reivindicacao: Reivindicacao, alvo: AlvoDoCopiloto | None
    ) -> Preparo | Parada:
        controle = envio.estado_do_controle(tx, reivindicacao.conversa_id)
        if controle.controle is not envio.Controle.BOT:
            return self._parar(tx, reivindicacao, MotivoDaParada.HUMANO_NO_CONTROLE)
        if alvo is None:
            return self._parar(tx, reivindicacao, MotivoDaParada.SEM_CONFIGURACAO)
        if not bot_autorizado(tx, alvo.bot_id, alvo.escopo):
            return self._parar(tx, reivindicacao, MotivoDaParada.SEM_AUTORIZACAO)
        try:
            publicada = configuracao.obter(tx, alvo.escopo)
        except configuracao.ConfiguracaoRecusada:
            return self._parar(tx, reivindicacao, MotivoDaParada.CONFIGURACAO_RECUSADA)
        if publicada is None:
            return self._parar(tx, reivindicacao, MotivoDaParada.SEM_CONFIGURACAO)
        aprovado = ProvedorLigado(
            publicada.conteudo.provedor,
            publicada.conteudo.regiao,
            publicada.conteudo.retencao_no_provedor_em_dias,
        )
        if aprovado != alvo.provedor:
            return self._parar(tx, reivindicacao, MotivoDaParada.VERSAO_DIVERGENTE)
        try:
            configuracao.conferir_pack(publicada, alvo.manifesto)
            configuracao.conferir_ferramentas(publicada, alvo.manifesto)
        except (configuracao.PackDivergente, configuracao.FerramentasDivergentes):
            return self._parar(tx, reivindicacao, MotivoDaParada.VERSAO_DIVERGENTE)
        # Dividido em mensagens, o cartão passa pela redação de cada uma e se juntaria no modelo.
        if aviso_de_cartao(reivindicacao.envelopes) is not None:
            return self._parar(tx, reivindicacao, MotivoDaParada.CARTAO)
        falas = _falas(reivindicacao.envelopes, transcreve=alvo.transcreve)
        if falas is None:
            return self._parar(tx, reivindicacao, MotivoDaParada.SEM_TEXTO)
        midias = tuple(m for envelope in reivindicacao.envelopes for m in envelope.midias)
        conteudo = publicada.conteudo
        # Por último: o que para um grupo para o outro, e nada depois daqui desfaz o sorteio.
        observacao = self._observar(tx, reivindicacao, alvo, publicada)
        if observacao.grupo is GrupoDaConversa.SEM_SUGESTAO:
            # O chamado do áudio e da imagem é igual nos dois grupos (ADR-133); aqui, sem baixar.
            motivo = MotivoDaParada.SEM_TEXTO if midias else MotivoDaParada.GRUPO_SEM_SUGESTAO
            return self._parar(tx, reivindicacao, motivo, observacao)
        return Preparo(
            reivindicacao=reivindicacao,
            alvo=alvo,
            versao_do_controle=controle.versao,
            configuracao_versao=publicada.versao,
            observacao=observacao,
            regras=RegrasDoTurno(
                escopo=alvo.escopo,
                modelo=conteudo.modelo,
                instrucoes=conteudo.instrucoes,
                maximo_de_tokens=conteudo.maximo_de_tokens,
                prazo_em_segundos=conteudo.prazo_em_segundos,
                maximo_de_chamadas=conteudo.maximo_de_chamadas,
            ),
            falas=falas,
            midias=midias,
        )

    def _observar(
        self,
        tx: Connection,
        reivindicacao: Reivindicacao,
        alvo: AlvoDoCopiloto,
        publicada: configuracao.ConfiguracaoPublicada,
    ) -> ObservacaoDaConversa:
        """O grupo da conversa, sorteado e gravado se ela ainda não tem um (ADR-76)."""
        conta, conversa_id = reivindicacao.conta, reivindicacao.conversa_id
        gravado = repositorio.grupo_da_conversa(tx, conta, conversa_id)
        agora_mesmo = False
        if gravado is None:
            sorteado = (
                GrupoDaConversa.SEM_SUGESTAO
                if self._sorteio() < alvo.fracao_sem_sugestao
                else GrupoDaConversa.COM_SUGESTAO
            )
            agora_mesmo = repositorio.inserir_grupo(
                tx, conta, conversa_id, sorteado.value, self._relogio()
            )
            gravado = repositorio.grupo_da_conversa(tx, conta, conversa_id)
            assert gravado is not None
        grupo, atribuida_em = gravado
        fixadas = publicada.versoes
        return ObservacaoDaConversa(
            grupo=GrupoDaConversa(grupo),
            atribuida_agora=agora_mesmo,
            atribuida_em=atribuida_em.astimezone(UTC),
            versoes=VersoesDoCopiloto(
                configuracao=publicada.identificador,
                modelo=fixadas.modelo,
                prompt=fixadas.prompt,
                pack=fixadas.pack,
                versao_do_pack=fixadas.versao_do_pack,
            ),
        )

    def _parar(
        self,
        tx: Connection,
        reivindicacao: Reivindicacao,
        motivo: MotivoDaParada,
        observacao: ObservacaoDaConversa | None = None,
    ) -> Parada:
        registrado = self._turnos.concluir(tx, reivindicacao)
        if registrado is None:
            return Parada(motivo, None, observacao)
        if motivo not in _SEM_ALERTA:
            _alertar(tx, reivindicacao, _alerta_da_parada(motivo in _DO_OPERADOR))
        return Parada(motivo, registrado.turno_id, observacao)

    # -- etapa 3 ------------------------------------------------------------------------------

    def aplicar(
        self, tx: Connection, preparo: Preparo, resultado: ResultadoDoAgente
    ) -> Aplicada | Recusada:
        """Revalida e grava: turno, registro de decisão e alerta, ou nada.

        Proposta que cita id fora da loja não é gravada nem no registro de decisão; o turno fecha e
        vai a uma pessoa. Não registra saída nenhuma: quem chama registra a nota nesta mesma
        transação (`core.envio.api.registrar_nota`).
        """
        turno_id = self._fechar(
            tx,
            preparo,
            lambda: self._revalidar(tx, preparo, resultado),
            lambda turno_id: self._gravar(tx, preparo, resultado, turno_id),
        )
        if isinstance(turno_id, Recusada):
            return turno_id
        return Aplicada(
            turno_id=turno_id,
            saida=resultado.saida,
            motivo=resultado.motivo,
            resposta=resultado.resposta,
        )

    def encerrar(
        self,
        tx: Connection,
        preparo: Preparo,
        motivo: MotivoDaParada,
        *,
        precisa_do_operador: bool = False,
    ) -> Parada | Recusada:
        """A etapa 3 do turno que parou antes do modelo por causa do áudio (ADR-138): fecha com
        alerta, sem registro de decisão. Só o controle é conferido de novo, porque nada do que foi
        lido na etapa 1 é usado. Quem chama avisa o cliente ou o atendente nesta transação."""
        turno_id = self._fechar(
            tx,
            preparo,
            lambda: None if _no_controle(tx, preparo) else MotivoDaRecusa.CONTROLE_MUDOU,
            lambda _: _alertar(tx, preparo.reivindicacao, _alerta_da_parada(precisa_do_operador)),
        )
        if isinstance(turno_id, Recusada):
            return turno_id
        return Parada(motivo, turno_id, preparo.observacao)

    def _fechar(
        self,
        tx: Connection,
        preparo: Preparo,
        revalidar: Callable[[], MotivoDaRecusa | None],
        gravar: Callable[[uuid.UUID], None],
    ) -> uuid.UUID | Recusada:
        """Conclui o turno e grava, se tudo ainda vale; senão, nada fica e a conversa é solta."""
        recusa: MotivoDaRecusa | None = None
        try:
            with ponto_de_salvamento(tx):
                registrado = self._turnos.concluir(tx, preparo.reivindicacao)
                if registrado is None:
                    return Recusada(MotivoDaRecusa.REIVINDICACAO_PERDIDA)
                recusa = revalidar()
                if recusa is not None:
                    raise _Desfazer
                gravar(registrado.turno_id)
        except _Desfazer:
            assert recusa is not None
            self._turnos.soltar(tx, preparo.reivindicacao)
            return Recusada(recusa)
        return registrado.turno_id

    def _revalidar(
        self, tx: Connection, preparo: Preparo, resultado: ResultadoDoAgente
    ) -> MotivoDaRecusa | None:
        """O que mudou desde a etapa 1 e as consultas do agente; `None` se tudo ainda vale."""
        escopo = preparo.alvo.escopo
        if not _no_controle(tx, preparo):
            return MotivoDaRecusa.CONTROLE_MUDOU
        if not bot_autorizado(tx, preparo.alvo.bot_id, escopo):
            return MotivoDaRecusa.SEM_AUTORIZACAO
        # A resposta foi escrita com estes dados: relidos, precisam ser os mesmos, na mesma versão.
        try:
            vigente = configuracao.obter(tx, escopo)
            if vigente is None or vigente.versao != preparo.configuracao_versao:
                return MotivoDaRecusa.CONFIGURACAO_MUDOU
            if (
                resultado.informacoes is not None
                and configuracao.listar_informacoes(tx, escopo) != resultado.informacoes
            ):
                return MotivoDaRecusa.CONFIGURACAO_MUDOU
        except configuracao.ConfiguracaoRecusada:  # publicada no meio do turno; o próximo alerta
            return MotivoDaRecusa.CONFIGURACAO_MUDOU
        if resultado.itens is not None:
            ids = [item.id for item in resultado.itens.itens]
            if not ids or catalogo.obter(tx, escopo, ids) != resultado.itens:
                return MotivoDaRecusa.CATALOGO_MUDOU
        return None

    def _gravar(
        self, tx: Connection, preparo: Preparo, resultado: ResultadoDoAgente, turno_id: uuid.UUID
    ) -> None:
        reivindicacao = preparo.reivindicacao
        if resultado.motivo is not MotivoSemSugestao.FORA_DO_ESCOPO:
            kernel.registrar_decisao(
                tx,
                self._chaves(reivindicacao.conta),
                turno=turno_id,
                conversa=reivindicacao.conversa_id,
                escopo=preparo.alvo.escopo,
                configuracao_versao=preparo.configuracao_versao,
                decisao=kernel.DecisaoDoCopiloto(
                    mensagens=resultado.mensagens,
                    modelo=resultado.modelo,
                    uso=resultado.uso,
                    proposta=resultado.proposta,
                    falha=resultado.falha,
                    resposta=resultado.resposta,
                ),
                agora=self._relogio(),
            )
        if resultado.saida is not Saida.SUGESTAO:
            _alertar(tx, reivindicacao, _alerta_do(resultado))


def _no_controle(tx: Connection, preparo: Preparo) -> bool:
    conversa_id = preparo.reivindicacao.conversa_id
    return envio.bot_no_controle(tx, conversa_id, preparo.versao_do_controle)


def _alerta_da_parada(precisa_do_operador: bool) -> MotivoDoAlertaDoCopiloto:
    if precisa_do_operador:
        return MotivoDoAlertaDoCopiloto.PARADO
    return MotivoDoAlertaDoCopiloto.PESSOA


def _alerta_do(resultado: ResultadoDoAgente) -> MotivoDoAlertaDoCopiloto:
    if resultado.saida is Saida.PESSOA:
        return MotivoDoAlertaDoCopiloto.PESSOA
    if resultado.precisa_do_operador:
        return MotivoDoAlertaDoCopiloto.PARADO
    return MotivoDoAlertaDoCopiloto.SEM_MODELO


def _alertar(
    tx: Connection, reivindicacao: Reivindicacao, motivo: MotivoDoAlertaDoCopiloto
) -> None:
    registrar_alerta(
        tx, modulo=MODULO_DO_ALERTA, motivo=motivo.value, referencia=reivindicacao.conversa_id
    )


def _falas(
    envelopes: tuple[Envelope, ...], *, transcreve: bool
) -> tuple[FalaDoCliente, ...] | None:
    """Uma fala por mensagem escrita; `None` se alguma não vai virar texto. Responder ao resto sem
    dizer que faltou um áudio enganaria o atendente. Com `transcreve`, o anexo ainda pode virar."""
    if any(not (transcreve if e.midias else tem_texto(e)) for e in envelopes):
        return None
    try:
        return tuple(FalaDoCliente(texto=e.texto or "") for e in envelopes if tem_texto(e))
    except ValidationError:
        return None
