"""Verifica e publica a configuração do copiloto de uma loja (ADR-22, ADR-64).

    registra a candidata          transação curta
    evals com o modelo dela       sem transação
    grava o veredito dos evals    transação curta
    simulação                     sem transação
    grava o veredito e publica    transação curta

Só publica com os dois vereditos aprovados, e só grava veredito do que rodou: se o provedor não
responde, a candidata fica sem verificação.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from enum import StrEnum
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from bootstrap.atendimento import saida
from bootstrap.atendimento.avaliacao import Candidata, Caso, SemVeredito, ensaiar
from bootstrap.atendimento.copiloto import LigacaoDoCopiloto
from contracts.catalogo import AutorDaPublicacao, EscopoDesconhecido
from contracts.informacoes import InformacaoAprovada
from contracts.provedor_de_modelo import ProvedorDeModelo
from core.base.api import transacao
from core.configuracao import api as configuracao


class PedidoDePublicacao(BaseModel):
    """O que quem opera escolhe, no arquivo de `--configuracao`. Nada tem valor padrão.

    O resto vem de onde já está decidido: provedor, região e retenção, do canal no arquivo de
    contas; instruções, pack e tools, do código instalado.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    modelo: str
    maximo_de_tokens: Annotated[int, Field(strict=True)]
    prazo_em_segundos: Annotated[int, Field(strict=True)]
    maximo_de_chamadas: Annotated[int, Field(strict=True)]
    retencao_da_decisao_em_dias: Annotated[int, Field(strict=True)]
    informacoes: tuple[InformacaoAprovada, ...]


def carregar_pedido(caminho: Path) -> PedidoDePublicacao:
    return PedidoDePublicacao.model_validate_json(caminho.read_text(encoding="utf-8"))


def montar_conteudo(
    pedido: PedidoDePublicacao, ligacao: LigacaoDoCopiloto
) -> configuracao.ConfiguracaoDoCopiloto:
    manifesto = ligacao.pack.manifesto
    return configuracao.ConfiguracaoDoCopiloto(
        provedor=ligacao.destino.nome,
        regiao=ligacao.destino.regiao,
        retencao_no_provedor_em_dias=ligacao.destino.retencao_em_dias,
        modelo=pedido.modelo,
        maximo_de_tokens=pedido.maximo_de_tokens,
        prazo_em_segundos=pedido.prazo_em_segundos,
        maximo_de_chamadas=pedido.maximo_de_chamadas,
        instrucoes=manifesto.instrucoes,
        pack=configuracao.fixar_pack(manifesto),
        ferramentas=configuracao.fixar_ferramentas(manifesto),
        informacoes=pedido.informacoes,
        retencao_da_decisao_em_dias=pedido.retencao_da_decisao_em_dias,
    )


class Motivo(StrEnum):
    LOJA_SEM_CADASTRO = "loja_sem_cadastro"
    SEM_VEREDITO = "sem_veredito"
    EVALS_REPROVADOS = "evals_reprovados"
    SIMULACAO_REPROVADA = "simulacao_reprovada"
    OUTRA_PUBLICACAO = "outra_publicacao"


class PublicacaoRecusada(Exception):
    """Nada passou a valer. `codigo` diz por quê, em vocabulário fechado."""

    def __init__(self, codigo: Motivo) -> None:
        super().__init__(codigo)
        self.codigo = codigo


type Simulacao = Callable[[configuracao.ConfiguracaoDoCopiloto], bool]
"""Faz a conversa de simulação da candidata e devolve se ela foi aprovada."""


def publicar_copiloto(
    engine: Engine,
    ligacao: LigacaoDoCopiloto,
    conteudo: configuracao.ConfiguracaoDoCopiloto,
    *,
    autor: AutorDaPublicacao,
    casos: Sequence[Caso],
    simular: Simulacao,
    provedor_dos_evals: Callable[[Caso], ProvedorDeModelo] | None = None,
) -> configuracao.ConfiguracaoPublicada:
    """Levanta `PublicacaoRecusada`. `provedor_dos_evals` é o do canal; só os testes trocam."""
    escopo = ligacao.escopo
    conta = escopo.tenant_id
    try:
        with transacao(engine, conta) as tx:
            # O que o autor viu: se outra publicação entrar durante as verificações, esta não passa
            # por cima dela.
            esperada = configuracao.versao_vigente(tx, escopo)
            candidata = configuracao.registrar_candidata(tx, escopo, conteudo, autor=autor)
    except EscopoDesconhecido:
        raise PublicacaoRecusada(Motivo.LOJA_SEM_CADASTRO) from None

    def gravar(tipo: configuracao.TipoDeVerificacao, aprovada: bool, evidencia: str) -> None:
        with transacao(engine, conta) as tx:
            configuracao.registrar_verificacao(
                tx, escopo, candidata, tipo, aprovada=aprovada, evidencia=evidencia, autor=autor
            )

    _conferir_evals(
        conta,
        Candidata(
            provedor=provedor_dos_evals or (lambda caso: ligacao.provedor),
            pack=ligacao.pack,
            instrucoes=conteudo.instrucoes,
            modelo=conteudo.modelo,
            maximo_de_tokens=conteudo.maximo_de_tokens,
            prazo_em_segundos=conteudo.prazo_em_segundos,
            maximo_de_chamadas=conteudo.maximo_de_chamadas,
        ),
        casos,
        gravar,
    )

    aprovada = simular(conteudo) is True
    gravar(configuracao.TipoDeVerificacao.SIMULACAO, aprovada, f"simulacao-{uuid.uuid4().hex}")
    if not aprovada:
        raise PublicacaoRecusada(Motivo.SIMULACAO_REPROVADA)

    try:
        with transacao(engine, conta) as tx:
            return configuracao.publicar(tx, escopo, candidata, esperada=esperada, autor=autor)
    except configuracao.VersaoObsoleta:
        raise PublicacaoRecusada(Motivo.OUTRA_PUBLICACAO) from None


def _conferir_evals(
    conta: str,
    candidata: Candidata,
    casos: Sequence[Caso],
    gravar: Callable[[configuracao.TipoDeVerificacao, bool, str], None],
) -> None:
    saida.evals_iniciados(conta, candidata.modelo, len(casos) * 2)
    try:
        relatorio = ensaiar(candidata, casos)
    except SemVeredito as erro:
        saida.evals_sem_resposta(conta, erro.codigo)
        raise PublicacaoRecusada(Motivo.SEM_VEREDITO) from None
    aprovada = relatorio.aprovada()
    evidencia = f"evals-{uuid.uuid4().hex}"
    saida.evals_concluidos(
        conta,
        evidencia,
        aprovada,
        relatorio.acerto,
        relatorio.falhas,
        relatorio.uso.entrada,
        relatorio.uso.saida,
    )
    gravar(configuracao.TipoDeVerificacao.EVALS, aprovada, evidencia)
    if not aprovada:
        raise PublicacaoRecusada(Motivo.EVALS_REPROVADOS)
