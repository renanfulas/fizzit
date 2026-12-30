"""Tipos do turno do copiloto (C1.7; ADR-88, ADR-89). Regra pura, sem banco."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from itertools import islice
from typing import TYPE_CHECKING

from contracts.catalogo import EscopoDoCatalogo
from contracts.medicao import GrupoDaConversa, VersoesDoCopiloto
from contracts.pack import ManifestoDoPack, RespostaDoPack
from contracts.provedor_de_modelo import FalaDoCliente
from core.agente.api import MotivoSemSugestao, RegrasDoTurno, Saida
from core.conversas.dominio.aviso_de_cartao import aviso_de_cartao
from core.conversas.dominio.turno import Reivindicacao

if TYPE_CHECKING:  # só tipos: o domínio não carrega a api da entrada (que fala com o banco)
    from core.entrada.api import Envelope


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
    `fracao_sem_sugestao`, de 0 a 1, é a parte das conversas que fica sem sugestão para comparação
    (ADR-76). É escolha do negócio: sem valor padrão (ADR-119). Mudá-la só vale para conversa ainda
    sem grupo.
    `transcreve` diz que o canal tem transcrição de áudio ligada (ADR-138). Sem ela, mensagem com
    anexo vai a uma pessoa antes do modelo.
    """

    escopo: EscopoDoCatalogo
    bot_id: uuid.UUID
    provedor: ProvedorLigado
    manifesto: ManifestoDoPack = field(repr=False)
    fracao_sem_sugestao: float
    transcreve: bool = False

    def __post_init__(self) -> None:
        fracao = self.fracao_sem_sugestao
        if type(fracao) not in (int, float) or not 0 <= fracao <= 1:
            raise ValueError("fracao_sem_sugestao precisa ser número de 0 a 1")


@dataclass(frozen=True, slots=True)
class ObservacaoDaConversa:
    """O que os fatos de `contracts.medicao` pedem, sem consultar de novo.

    `atribuida_agora` só é `True` na transação que sorteou o grupo; `atribuida_em` é sempre a do
    sorteio. `versoes` são as da configuração vigente neste turno.
    """

    grupo: GrupoDaConversa
    atribuida_agora: bool
    atribuida_em: datetime
    versoes: VersoesDoCopiloto


@dataclass(frozen=True, slots=True)
class Preparo:
    """A etapa 1 pronta. `versao_do_controle` e `configuracao_versao` são conferidas de novo na
    etapa 3. Só existe para conversa do grupo com sugestão.

    `midias` são os anexos que ainda precisam virar texto. Enquanto houver algum, `falas` só tem o
    que foi escrito e não pode ir ao modelo: `com_transcricao` devolve o preparo completo."""

    reivindicacao: Reivindicacao
    alvo: AlvoDoCopiloto
    versao_do_controle: int
    configuracao_versao: int
    observacao: ObservacaoDaConversa
    regras: RegrasDoTurno
    falas: tuple[FalaDoCliente, ...] = field(repr=False)
    midias: tuple[str, ...] = ()


def com_transcricao(preparo: Preparo, transcritas: Sequence[FalaDoCliente]) -> Preparo | None:
    """O preparo com as falas dos anexos, uma por anexo de `midias`, na ordem das mensagens. O texto
    da mesma mensagem vem antes, como fala separada. `None` se o cliente falou número de cartão:
    nada disso pode ir ao modelo (ADR-103)."""
    if len(transcritas) != len(preparo.midias):
        raise ValueError("uma fala por anexo")
    envelopes = preparo.reivindicacao.envelopes
    if aviso_de_cartao(envelopes, transcritas) is not None:
        return None
    escritas, faladas = iter(preparo.falas), iter(transcritas)
    falas: list[FalaDoCliente] = []
    for envelope in envelopes:
        if tem_texto(envelope):
            falas.append(next(escritas))
        falas += islice(faladas, len(envelope.midias))
    return replace(preparo, falas=tuple(falas), midias=())


def tem_texto(envelope: Envelope) -> bool:
    return bool((envelope.texto or "").strip())


class MotivoDaParada(StrEnum):
    """Por que o turno terminou antes do modelo."""

    HUMANO_NO_CONTROLE = "humano_no_controle"  # sem alerta: já há uma pessoa
    GRUPO_SEM_SUGESTAO = "grupo_sem_sugestao"  # sem alerta: é o grupo de comparação (ADR-76)
    SEM_AUTORIZACAO = "sem_autorizacao"
    SEM_CONFIGURACAO = "sem_configuracao"
    CONFIGURACAO_RECUSADA = "configuracao_recusada"  # a publicada não passa no validador atual
    VERSAO_DIVERGENTE = "versao_divergente"  # pack, tools ou provedor ligado não é o publicado
    CARTAO = "cartao"  # número de cartão, inteiro ou dividido em mensagens, escrito ou falado
    SEM_TEXTO = "sem_texto"  # mídia que não virou texto, mensagem vazia ou longa demais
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
    """O turno foi concluído sem modelo. `observacao` vem se o grupo da conversa já foi sorteado:
    com `GRUPO_SEM_SUGESTAO` e, em canal que transcreve, também com `SEM_TEXTO` e `CARTAO`."""

    motivo: MotivoDaParada
    turno_id: uuid.UUID | None
    observacao: ObservacaoDaConversa | None = None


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
