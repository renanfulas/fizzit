"""A conversa de simulação de uma candidata, aprovada por uma pessoa (ADR-22, ADR-139).

Cada fala do roteiro passa pelo agente com o modelo do canal, o cardápio publicado da loja e os
textos da candidata, e a resposta aparece no terminal. Nada é enviado nem gravado, e nenhuma fala
de cliente real entra aqui: quem escreve o roteiro é quem opera.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from sqlalchemy import Engine

from bootstrap.atendimento import saida
from bootstrap.atendimento.avaliacao import SEM_RESPOSTA
from bootstrap.atendimento.copiloto import LigacaoDoCopiloto
from bootstrap.atendimento.publicacao import (
    Motivo,
    PublicacaoRecusada,
    Simulacao,
    prazo_no_atendimento,
)
from contracts.catalogo import (
    EscopoDoCatalogo,
    FiltroDeCatalogo,
    ItensConsultados,
    PaginaDeCatalogo,
    SemCatalogo,
    VersaoObsoleta,
)
from contracts.informacoes import InformacoesAprovadas
from contracts.pack import Encaminhamento
from contracts.privacidade import contem_cartao
from contracts.provedor_de_modelo import FalaDoCliente
from core.agente.api import Agente, RegrasDoTurno
from core.base.api import transacao
from core.catalogo import api as catalogo
from core.configuracao import api as configuracao

APROVA = "aprovo"
REPROVA = "reprovo"


def carregar_roteiro(caminho: Path) -> tuple[FalaDoCliente, ...]:
    """Uma fala de cliente por linha. Levanta `ValueError` se vazio ou com número de cartão, que
    nunca vai ao modelo (ADR-103)."""
    linhas = [linha.strip() for linha in caminho.read_text(encoding="utf-8-sig").splitlines()]
    falas = tuple(FalaDoCliente(texto=linha) for linha in linhas if linha)
    if not falas or any(contem_cartao(fala.texto) for fala in falas):
        raise ValueError("roteiro vazio ou com número de cartão")
    return falas


class _CatalogoPublicado:
    """O catálogo vigente da loja, uma transação só de leitura por consulta.

    Sem o crachá do bot: quem consulta é quem opera, e o item é dado público. No atendimento, o
    crachá continua conferido a cada consulta (`copiloto.py`).
    """

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def obter(self, escopo: EscopoDoCatalogo, ids: Sequence[str]) -> ItensConsultados | SemCatalogo:
        with transacao(self._engine, escopo.tenant_id, somente_leitura=True) as tx:
            return catalogo.obter(tx, escopo, ids)

    def buscar(
        self, escopo: EscopoDoCatalogo, filtro: FiltroDeCatalogo, cursor: str | None = None
    ) -> PaginaDeCatalogo | SemCatalogo | VersaoObsoleta:
        with transacao(self._engine, escopo.tenant_id, somente_leitura=True) as tx:
            return catalogo.buscar(tx, escopo, filtro, cursor)


class _TextosDaCandidata:
    """Os textos que passam a valer se a candidata for publicada."""

    def __init__(self, conteudo: configuracao.ConfiguracaoDoCopiloto) -> None:
        self._itens = conteudo.informacoes

    def listar(self, escopo: EscopoDoCatalogo) -> InformacoesAprovadas:
        return InformacoesAprovadas(escopo=escopo, versao="candidata", itens=self._itens)


def tem_catalogo(engine: Engine, escopo: EscopoDoCatalogo) -> bool:
    achado = _CatalogoPublicado(engine).buscar(escopo, FiltroDeCatalogo())
    return not isinstance(achado, SemCatalogo)


def descartar_o_ja_digitado() -> None:
    """Joga fora o que entrou no terminal antes da pergunta: um `aprovo` colado junto do comando,
    ou digitado durante os evals, aprovaria respostas que ninguém leu."""
    if sys.platform == "win32":
        import msvcrt

        while msvcrt.kbhit():
            msvcrt.getwch()
    else:
        import termios

        termios.tcflush(0, termios.TCIFLUSH)


def perguntar_no_terminal() -> str:
    descartar_o_ja_digitado()
    return input()


def simulacao_no_terminal(
    engine: Engine,
    ligacao: LigacaoDoCopiloto,
    roteiro: Sequence[FalaDoCliente],
    perguntar: Callable[[], str],
) -> Simulacao:
    """`perguntar` lê o que a pessoa digitou. Só `aprovo` aprova e só `reprovo` reprova: qualquer
    outra coisa não é veredito, e a candidata fica sem verificação."""

    def simular(conteudo: configuracao.ConfiguracaoDoCopiloto) -> bool:
        _mostrar_as_respostas(engine, ligacao, conteudo, roteiro)
        saida.simulacao_pergunta(APROVA, REPROVA)
        try:
            resposta = perguntar().strip().lower()
        except EOFError:
            resposta = ""
        if resposta not in (APROVA, REPROVA):
            raise PublicacaoRecusada(Motivo.SEM_APROVACAO_DA_PESSOA)
        return resposta == APROVA

    return simular


def _mostrar_as_respostas(
    engine: Engine,
    ligacao: LigacaoDoCopiloto,
    conteudo: configuracao.ConfiguracaoDoCopiloto,
    roteiro: Sequence[FalaDoCliente],
) -> None:
    agente = Agente(
        provedor=ligacao.provedor,
        catalogo=_CatalogoPublicado(engine),
        informacoes=_TextosDaCandidata(conteudo),
        pack=ligacao.pack,
    )
    regras = RegrasDoTurno(
        escopo=ligacao.escopo,
        modelo=conteudo.modelo,
        instrucoes=conteudo.instrucoes,
        maximo_de_tokens=conteudo.maximo_de_tokens,
        prazo_em_segundos=prazo_no_atendimento(conteudo),
        maximo_de_chamadas=conteudo.maximo_de_chamadas,
    )
    for numero, fala in enumerate(roteiro, start=1):
        resultado = agente.propor(regras, (fala,))
        if resultado.falha in SEM_RESPOSTA:
            saida.modelo_sem_resposta(ligacao.escopo.tenant_id, resultado.falha)
            raise PublicacaoRecusada(Motivo.SEM_VEREDITO)
        resposta = resultado.resposta
        if resposta is None:
            saida.simulacao_sem_sugestao(numero, len(roteiro), fala.texto, str(resultado.motivo))
        elif isinstance(resposta, Encaminhamento):
            saida.simulacao_para_pessoa(numero, len(roteiro), fala.texto, resposta.motivo)
        else:
            saida.simulacao_sugestao(numero, len(roteiro), fala.texto, resposta.texto)
