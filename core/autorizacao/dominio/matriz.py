"""Papéis, ações, níveis e a matriz mínima de crachás (ADR-21). Regra pura.

A matriz diz o nível máximo de cada papel em cada ação. Papel ou ação fora dela não existe: o
código não improvisa. Quem pode o quê é decidido só aqui; o banco guarda apenas quem tem qual
crachá.
"""

from __future__ import annotations

from enum import IntEnum, StrEnum

from contracts.classificacao import ClasseDeDado


class Papel(StrEnum):
    """Papéis gravados. Crachás da agência nunca são papel gravado (ADR-47)."""

    TITULAR = "titular"
    GERENTE = "gerente"
    ATENDENTE = "atendente"
    BOT = "bot"


class Nivel(IntEnum):
    """Nível de acesso à classe de dados, do menor ao maior (ADR-21)."""

    NENHUM = 0
    AGREGADO = 1
    SEM_PESSOAIS = 2
    COMPLETO = 3


class Acao(StrEnum):
    """Classes de dados da ADR-21, ações não delegáveis do titular e decisões do gerente."""

    LER_CONVERSAS = "ler_conversas"
    LER_PEDIDOS = "ler_pedidos"
    LER_ESTOQUE = "ler_estoque"
    LER_CATALOGO = "ler_catalogo"
    LER_FINANCEIRO = "ler_financeiro"
    LER_CONFIGURACAO = "ler_configuracao"
    LER_RELATORIOS = "ler_relatorios"
    EXPORTAR = "exportar"
    GERIR_CRACHAS = "gerir_crachas"
    # Mensagem que o sistema desistiu de enviar sozinho: só o gerente decide (ADR-131).
    REENVIAR_ENVIO = "reenviar_envio"
    DESCARTAR_ENVIO = "descartar_envio"
    # Pausar e voltar item pela equipe: só titular e gerente (ADR-143).
    ALTERAR_DISPONIBILIDADE = "alterar_disponibilidade"


_C, _S, _A, _N = Nivel.COMPLETO, Nivel.SEM_PESSOAIS, Nivel.AGREGADO, Nivel.NENHUM

MATRIZ: dict[Papel, dict[Acao, Nivel]] = {
    Papel.TITULAR: {
        Acao.LER_CONVERSAS: _C,
        Acao.LER_PEDIDOS: _C,
        Acao.LER_ESTOQUE: _C,
        Acao.LER_CATALOGO: _C,
        Acao.LER_FINANCEIRO: _C,
        Acao.LER_CONFIGURACAO: _C,
        Acao.LER_RELATORIOS: _C,
        Acao.EXPORTAR: _C,
        Acao.GERIR_CRACHAS: _C,
        Acao.REENVIAR_ENVIO: _N,
        Acao.DESCARTAR_ENVIO: _N,
        Acao.ALTERAR_DISPONIBILIDADE: _C,
    },
    Papel.GERENTE: {
        Acao.LER_CONVERSAS: _C,
        Acao.LER_PEDIDOS: _C,
        Acao.LER_ESTOQUE: _C,
        Acao.LER_CATALOGO: _C,
        Acao.LER_FINANCEIRO: _A,
        Acao.LER_CONFIGURACAO: _N,
        Acao.LER_RELATORIOS: _C,
        Acao.EXPORTAR: _N,
        Acao.GERIR_CRACHAS: _N,
        Acao.REENVIAR_ENVIO: _C,
        Acao.DESCARTAR_ENVIO: _C,
        Acao.ALTERAR_DISPONIBILIDADE: _C,
    },
    Papel.ATENDENTE: {
        Acao.LER_CONVERSAS: _C,
        Acao.LER_PEDIDOS: _C,
        Acao.LER_ESTOQUE: _A,
        Acao.LER_CATALOGO: _C,
        Acao.LER_FINANCEIRO: _N,
        Acao.LER_CONFIGURACAO: _N,
        Acao.LER_RELATORIOS: _N,
        Acao.EXPORTAR: _N,
        Acao.GERIR_CRACHAS: _N,
        Acao.REENVIAR_ENVIO: _N,
        Acao.DESCARTAR_ENVIO: _N,
        Acao.ALTERAR_DISPONIBILIDADE: _N,
    },
    Papel.BOT: {
        Acao.LER_CONVERSAS: _C,
        Acao.LER_PEDIDOS: _S,
        Acao.LER_ESTOQUE: _C,
        Acao.LER_CATALOGO: _C,
        Acao.LER_FINANCEIRO: _N,
        Acao.LER_CONFIGURACAO: _N,
        Acao.LER_RELATORIOS: _N,
        Acao.EXPORTAR: _N,
        Acao.GERIR_CRACHAS: _N,
        Acao.REENVIAR_ENVIO: _N,
        Acao.DESCARTAR_ENVIO: _N,
        Acao.ALTERAR_DISPONIBILIDADE: _N,
    },
}

# Acesso que gera registro de auditoria sem o dado (ADR-21): dado pessoal, financeiro e exportação.
# A decisão sobre o envio escalado também: a auditoria é o registro dela (ADR-131). E a pausa de
# item, que muda o que a loja vende (ADR-143).
_SEMPRE_AUDITADAS = frozenset(
    {
        Acao.LER_CONVERSAS,
        Acao.LER_FINANCEIRO,
        Acao.EXPORTAR,
        Acao.REENVIAR_ENVIO,
        Acao.DESCARTAR_ENVIO,
        Acao.ALTERAR_DISPONIBILIDADE,
    }
)

# Classes que o nível "sem dados pessoais" mascara (ADR-37).
CLASSES_PESSOAIS = frozenset({ClasseDeDado.PESSOAL, ClasseDeDado.SENSIVEL})


def nivel_do_papel(papel: Papel, acao: Acao) -> Nivel:
    """Nível máximo do papel na ação, conforme a matriz."""
    return MATRIZ[papel][acao]


def exige_auditoria(acao: Acao, nivel: Nivel) -> bool:
    """Acesso a dado pessoal, financeiro ou exportação e decisão sobre envio escalado são auditados;
    pedido só no nível completo."""
    return acao in _SEMPRE_AUDITADAS or (acao is Acao.LER_PEDIDOS and nivel is Nivel.COMPLETO)
