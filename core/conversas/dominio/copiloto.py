"""Tipos do turno do copiloto (C1.7; ADR-88, ADR-89). Regra pura, sem banco."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import StrEnum

from contracts.catalogo import EscopoDoCatalogo
from contracts.pack import ManifestoDoPack, RespostaDoPack
from contracts.provedor_de_modelo import FalaDoCliente
from core.agente.api import MotivoSemSugestao, RegrasDoTurno, Saida
from core.conversas.dominio.turno import Reivindicacao


@dataclass(frozen=True, slots=True)
class ProvedorLigado:
    """Para onde a fala do cliente vai de fato, com os nomes da configuração (ADR-34)."""

    nome: str
    regiao: str
    retencao_em_dias: int


@dataclass(frozen=True, slots=True)
class AlvoDoCopiloto:
    """Por quem o copiloto fala num canal: vem do servidor, nunca da mensagem nem do modelo.

    `provedor` precisa ser o publicado: a fala não vai a outro provedor, região ou retenção.
    """

    escopo: EscopoDoCatalogo
    bot_id: uuid.UUID
    provedor: ProvedorLigado
    manifesto: ManifestoDoPack = field(repr=False)


@dataclass(frozen=True, slots=True)
class Preparo:
    """A etapa 1 pronta. `versao_do_controle` e `configuracao_versao` são conferidas de novo na
    etapa 3."""

    reivindicacao: Reivindicacao
    alvo: AlvoDoCopiloto
    versao_do_controle: int
    configuracao_versao: int
    regras: RegrasDoTurno
    falas: tuple[FalaDoCliente, ...] = field(repr=False)


class MotivoDaParada(StrEnum):
    """Por que o turno terminou antes do modelo."""

    HUMANO_NO_CONTROLE = "humano_no_controle"  # o único sem alerta: já há uma pessoa
    SEM_AUTORIZACAO = "sem_autorizacao"
    SEM_CONFIGURACAO = "sem_configuracao"
    CONFIGURACAO_RECUSADA = "configuracao_recusada"  # a publicada não passa no validador atual
    VERSAO_DIVERGENTE = "versao_divergente"  # pack, tools ou provedor ligado não é o publicado
    CARTAO = "cartao"  # número de cartão, inteiro ou dividido em mensagens
    SEM_TEXTO = "sem_texto"  # mídia, mensagem vazia ou longa demais
    PREPARO_FALHOU = "preparo_falhou"  # defeito antes do modelo


class MotivoDaRecusa(StrEnum):
    """Por que a etapa 3 não gravou nada."""

    REIVINDICACAO_PERDIDA = "reivindicacao_perdida"
    CONTROLE_MUDOU = "controle_mudou"
    SEM_AUTORIZACAO = "sem_autorizacao"
    CONFIGURACAO_MUDOU = "configuracao_mudou"
    CATALOGO_MUDOU = "catalogo_mudou"


class MotivoDoAlertaDoCopiloto(StrEnum):
    """Alerta durável do módulo `conversas`, com o id da conversa (critério 6)."""

    PESSOA = "copiloto_pessoa"  # este cliente precisa de uma pessoa
    SEM_MODELO = "copiloto_sem_modelo"  # sem sugestão agora; o provedor pode voltar sozinho
    PARADO = "copiloto_parado"  # só o operador resolve: crachá, publicação, deploy ou credencial


@dataclass(frozen=True, slots=True)
class Parada:
    """O turno foi concluído sem modelo."""

    motivo: MotivoDaParada
    turno_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class Aplicada:
    """O turno foi concluído. `resposta` só vem com `Saida.SUGESTAO` ou com encaminhamento.

    Nada foi enviado: quem publica a sugestão registra a saída na mesma transação.
    """

    turno_id: uuid.UUID
    saida: Saida
    motivo: MotivoSemSugestao | None
    resposta: RespostaDoPack | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class Recusada:
    """Nada foi gravado e as mensagens seguem na fila."""

    motivo: MotivoDaRecusa
