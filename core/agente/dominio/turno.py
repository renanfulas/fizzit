"""O que o agente recebe num turno e o que ele devolve. Regra pura."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from contracts.catalogo import EscopoDoCatalogo, ItensConsultados
from contracts.informacoes import InformacoesAprovadas
from contracts.pack import RespostaDoPack
from contracts.proposta import Proposta
from contracts.provedor_de_modelo import CodigoDaFalhaDoModelo, FalhaDoModelo, Mensagem, UsoDeTokens


@dataclass(frozen=True, slots=True)
class RegrasDoTurno:
    """Da configuração publicada, sem nada montado aqui. `instrucoes` vai ao modelo como está.

    `prazo_em_segundos` é a espera pelo modelo no turno inteiro; `maximo_de_chamadas`, o teto de
    chamadas de tool no turno inteiro.
    """

    escopo: EscopoDoCatalogo
    modelo: str
    instrucoes: str = field(repr=False)
    maximo_de_tokens: int
    prazo_em_segundos: float
    maximo_de_chamadas: int


@dataclass(frozen=True, slots=True)
class LimitesDoAgente:
    """Limites do processo, iguais para toda configuração.

    `falhas` seguidas abrem o disjuntor por `pausa_em_segundos`. `folga_do_provedor` é o quanto o
    provedor pode passar do prazo antes de ser abandonado; `tempo_do_pack`, o prazo do pack.
    """

    falhas: int = 3
    pausa_em_segundos: float = 30.0
    folga_do_provedor: float = 1.0
    tempo_do_pack: float = 2.0

    def __post_init__(self) -> None:
        if self.falhas < 1 or self.pausa_em_segundos <= 0:
            raise ValueError("falhas e pausa precisam ser positivas")
        if self.folga_do_provedor < 0 or self.tempo_do_pack <= 0:
            raise ValueError("folga negativa ou tempo do pack não positivo")


class Saida(StrEnum):
    """Para onde o turno vai."""

    SUGESTAO = "sugestao"  # há resposta do pack para o atendente revisar
    SEM_LLM = "sem_llm"  # o modelo não está disponível (ADR-04)
    PESSOA = "pessoa"  # uma pessoa precisa responder


class MotivoSemSugestao(StrEnum):
    MODELO_DESLIGADO = "modelo_desligado"  # por flag ou por teto de gasto da conta
    DISJUNTOR_ABERTO = "disjuntor_aberto"
    FALHA_DO_MODELO = "falha_do_modelo"  # o código está em `falha`
    TETO_DE_CHAMADAS = "teto_de_chamadas"
    PROPOSTA_INVALIDA = "proposta_invalida"  # fora do que o pack declarou
    FORA_DO_ESCOPO = "fora_do_escopo"  # cita id que a loja não tem
    CONSULTA_FALHOU = "consulta_falhou"
    PACK_FALHOU = "pack_falhou"
    ENCAMINHADO = "encaminhado"  # o modelo ou o pack pediu uma pessoa


@dataclass(frozen=True, slots=True)
class ResultadoDoAgente:
    """Um turno do agente. Não autoriza nada: quem grava revalida antes.

    `mensagens` é o que o modelo recebeu. `itens` e `informacoes` são as consultas que sustentam a
    `resposta`, para conferir de novo na gravação.
    """

    saida: Saida
    motivo: MotivoSemSugestao | None
    mensagens: tuple[Mensagem, ...] = field(repr=False)
    modelo: str | None = None
    uso: UsoDeTokens | None = None
    falha: CodigoDaFalhaDoModelo | None = None
    proposta: Proposta | None = field(default=None, repr=False)
    itens: ItensConsultados | None = field(default=None, repr=False)
    informacoes: InformacoesAprovadas | None = field(default=None, repr=False)
    resposta: RespostaDoPack | None = field(default=None, repr=False)

    @property
    def precisa_do_operador(self) -> bool:
        """Esperar não resolve: credencial ou configuração errada."""
        return self.falha is not None and FalhaDoModelo(self.falha).precisa_do_operador
