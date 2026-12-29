"""O que o servidor lê para decidir um comando e a conferência que não toca no banco.

Os motivos são conferidos na ordem de `contracts.pedido.MotivoDaNegativa`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from contracts.catalogo import ItensConsultados, SemCatalogo
from contracts.pedido import (
    ESTADOS_COM_PAGAMENTO,
    TRANSICOES,
    AcaoDoPedido,
    ComandoDoPedido,
    MotivoDaNegativa,
    SituacaoDoPedido,
    TaxaDePreco,
    TipoDeAtor,
)

_COM_PRAZO = (AcaoDoPedido.CONFIRMAR, AcaoDoPedido.ACEITAR, AcaoDoPedido.CORRIGIR_EMAIL)


@dataclass(frozen=True, slots=True)
class DadosDaVenda:
    """Catálogo com a disponibilidade efetiva e o que a loja publicou. Nenhum campo tem padrão.

    - `limite_por_cliente` e `limite_por_loja`: pedidos confirmados e não pagos nesta loja.
    - `limite_de_correcoes`: correções de e-mail por pedido; zero é não aceitar nenhuma.
    - `vencimento_minimo`: o menor prazo de cobrança que o provedor aceita, com a folga.
    - `exige_email`: o provedor da empresa pede o e-mail do pagador.
    """

    catalogo: ItensConsultados | SemCatalogo
    versao_da_configuracao: str
    validade_da_revisao: timedelta
    espera_do_aceite: timedelta
    espera_do_pagamento: timedelta
    vencimento_minimo: timedelta
    limite_por_cliente: int
    limite_por_loja: int
    limite_de_correcoes: int
    exige_email: bool
    loja_aberta: bool
    taxa_de_entrega: TaxaDePreco | None
    destino_atendido: bool

    def __post_init__(self) -> None:
        prazos = (self.validade_da_revisao, self.espera_do_aceite, self.espera_do_pagamento)
        if min(prazos) <= timedelta() or self.vencimento_minimo < timedelta():
            raise ValueError("prazos de venda devem ser positivos")
        if min(self.limite_por_cliente, self.limite_por_loja) < 1 or self.limite_de_correcoes < 0:
            raise ValueError("limites de venda fora do intervalo")


class LeituraDaCobrancaPaga(StrEnum):
    """O que a última leitura no provedor diz da cobrança que quitou o pedido."""

    PAGA = "paga"
    DEVOLVIDA = "devolvida"
    CONTESTADA = "contestada"
    SEM_LEITURA = "sem_leitura"


@dataclass(frozen=True, slots=True)
class CobrancasDoPedido:
    """O que o módulo de pagamentos sabe das cobranças de um pedido, de qualquer revisão.

    - `emitidas`: a revisão de cada cobrança emitida para este pedido, pelo id dela.
    - `pode_receber`: o provedor ainda pode receber alguma, ou não se sabe (ADR-51).
    - `leitura`: `SEM_LEITURA` enquanto nada foi pago ou nenhuma leitura resolve.
    """

    emitidas: Mapping[str, int]
    pode_receber: bool
    leitura: LeituraDaCobrancaPaga


COM_DINHEIRO = (LeituraDaCobrancaPaga.PAGA, LeituraDaCobrancaPaga.CONTESTADA)
"""O dinheiro entrou e não foi devolvido: encerrar o pedido em silêncio o deixaria órfão."""

_IMPEDEM_O_PREPARO = {
    LeituraDaCobrancaPaga.DEVOLVIDA: MotivoDaNegativa.COBRANCA_DEVOLVIDA,
    LeituraDaCobrancaPaga.CONTESTADA: MotivoDaNegativa.COBRANCA_CONTESTADA,
    LeituraDaCobrancaPaga.SEM_LEITURA: MotivoDaNegativa.COBRANCA_SEM_LEITURA,
}


def impede_o_preparo(leitura: LeituraDaCobrancaPaga) -> MotivoDaNegativa | None:
    return _IMPEDEM_O_PREPARO.get(leitura)


def conferir_comando(
    comando: ComandoDoPedido, atual: SituacaoDoPedido, agora: datetime
) -> MotivoDaNegativa | None:
    """Validade, revisão, versão, estado, quem pode cancelar e prazo do estado."""
    acao = comando.acao
    vencido = atual.prazo is not None and agora >= atual.prazo
    if agora >= comando.valida_ate:
        return MotivoDaNegativa.COMANDO_VENCIDO
    if comando.revisao != atual.revisao:
        return MotivoDaNegativa.REVISAO_OBSOLETA
    if comando.versao_esperada != atual.versao:
        return MotivoDaNegativa.VERSAO_OBSOLETA
    if (atual.estado, acao) not in TRANSICOES:
        return MotivoDaNegativa.ESTADO_NAO_PERMITE
    if (
        acao is AcaoDoPedido.CANCELAR
        and atual.estado in ESTADOS_COM_PAGAMENTO
        and comando.ator.tipo is TipoDeAtor.CLIENTE
    ):
        return MotivoDaNegativa.EXIGE_EQUIPE
    if acao in _COM_PRAZO and vencido:
        return MotivoDaNegativa.PRAZO_VENCIDO
    if acao is AcaoDoPedido.EXPIRAR and not vencido:
        return MotivoDaNegativa.PRAZO_NAO_VENCEU
    return None
