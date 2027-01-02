"""Cobrança, cancelamento e estorno na conta de uma empresa. Só a outbox chama (ADR-50)."""

from __future__ import annotations

import json
import threading
from collections import OrderedDict
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta

from contracts.conta import EmpresaRef
from contracts.dinheiro import Money
from contracts.pagamento import (
    EMAIL_DO_PAGADOR_AUSENTE,
    EMAIL_DO_PAGADOR_INVALIDO,
    CapacidadesDePagamento,
    Cobranca,
    EmpresaDivergente,
    EstadoDaCobranca,
    Estorno,
    PedidoDeCancelamento,
    PedidoDeCobranca,
    PedidoDeEstorno,
    ProvedorDePagamento,
)
from contracts.provedor import (
    ChaveDeOperacaoReutilizada,
    ConsultaIndisponivel,
    OperacaoDesconhecida,
    OperacaoRecusada,
)

from .cliente import ClienteMercadoPago, Prazo, Resposta
from .leitura import (
    CAMPO_DA_CHAVE,
    ConsultaMercadoPago,
    ContaNoProvedor,
    ler_cobranca,
    ler_estorno,
    referencia,
    referencia_da_cobranca,
)

VALIDADE_MINIMA = timedelta(minutes=30)
VALIDADE_MAXIMA = timedelta(days=30)
"""Limites do Pix no guia oficial, contados da emissão."""

MAX_CHAVES = 10_000
"""Chaves lembradas por processo. Esquecer é seguro: a garantia durável é da outbox."""

_COBRANCA_NAO_CRIADA = frozenset(
    {1, 3, 8, 23, 2034, 2072, 2131, 3028, 4001, 4002, 4003, 4006, 4020, 4022, 4023, 4024, 4037}
    | {4292, 7523}
)
"""Códigos que a referência descreve como pedido inválido: nada foi criado.

Ficam fora os de falha interna (2004), os de repetição (2001) e tudo o que não está documentado:
para esses o resultado é desconhecido.
"""

_ESTORNO_NAO_CRIADO = frozenset({2000, 2024, 2063, 3024, 4040, 4041, 4292, 15016})

_NAO_PAGA = (EstadoDaCobranca.ABERTA, EstadoDaCobranca.EXPIRADA, EstadoDaCobranca.CANCELADA)


def _numero(valor: Money) -> str:
    """O valor como número JSON com duas casas, sem passar por ``float``."""
    return f"{valor.centavos // 100}.{valor.centavos % 100:02d}"


def _codigos(resposta: Resposta) -> list[int]:
    """Os códigos de ``cause``; vazio se algum não se lê."""
    dados = resposta.json()
    causas = dados.get("cause") if isinstance(dados, dict) else None
    codigos = []
    for causa in causas if isinstance(causas, list) else []:
        codigo = causa.get("code") if isinstance(causa, dict) else None
        texto = str(codigo)
        if isinstance(codigo, bool) or not (texto.isascii() and texto.isdigit()):
            return []
        codigos.append(int(texto[:9]))
    return codigos


def _prova_de_recusa(resposta: Resposta, conhecidos: frozenset[int]) -> str | None:
    """O código da recusa, ou ``None`` se a resposta não prova que nada aconteceu."""
    if resposta.status in (401, 403):
        return f"credencial_recusada_{resposta.status}"
    if resposta.status not in (400, 404):
        return None
    codigos = _codigos(resposta)
    return f"mp_{codigos[0]}" if codigos and conhecidos.issuperset(codigos) else None


class _Chaves:
    """O que este processo já pediu com cada chave."""

    def __init__(self) -> None:
        self._trava = threading.Lock()
        self._pedidos: OrderedDict[str, tuple[object, ...]] = OrderedDict()

    def conferir(self, chave: str, pedido: tuple[object, ...]) -> None:
        with self._trava:
            self._conferir(chave, pedido)

    def reservar(self, chave: str, pedido: tuple[object, ...]) -> bool:
        """``True`` para quem pode enviar; ``False`` se a chave já foi enviada."""
        with self._trava:
            if self._conferir(chave, pedido):
                return False
            self._pedidos[chave] = pedido
            if len(self._pedidos) > MAX_CHAVES:
                self._pedidos.popitem(last=False)
            return True

    def soltar(self, chave: str) -> None:
        with self._trava:
            self._pedidos.pop(chave, None)

    def _conferir(self, chave: str, pedido: tuple[object, ...]) -> bool:
        anterior = self._pedidos.get(chave)
        if anterior is not None and anterior != pedido:
            raise ChaveDeOperacaoReutilizada("chave já usada com outra operação")
        return anterior is not None


class ProvedorMercadoPago(ProvedorDePagamento):
    def __init__(
        self,
        cliente: ClienteMercadoPago,
        consulta: ConsultaMercadoPago,
        conta: ContaNoProvedor,
        *,
        ligada: Callable[[], bool],
        tempo_limite: float,
        relogio: Callable[[], datetime],
    ) -> None:
        self._cliente = cliente
        self._consulta = consulta
        self._conta = conta
        self._empresa = conta.empresa
        self._ligada = ligada
        self._tempo_limite = tempo_limite
        self._relogio = relogio
        self._chaves = _Chaves()
        self._estornos_confirmados: set[str] = set()

    def descrever(self) -> CapacidadesDePagamento:
        return CapacidadesDePagamento(
            localiza_cobranca_por_chave=True,
            localiza_estorno_por_chave=False,
            exige_email_do_pagador=True,
            lista_cobrancas_por_periodo=True,
            cancela=True,
            estorna=True,
            estorna_em_parte=True,
            validade_minima=VALIDADE_MINIMA,
            validade_maxima=VALIDADE_MAXIMA,
        )

    def cobrar(self, pedido: PedidoDeCobranca) -> Cobranca:
        self._mesma_empresa(pedido.empresa)
        if pedido.pagador is None:
            raise OperacaoRecusada(EMAIL_DO_PAGADOR_AUSENTE, definitiva=True)
        assinatura = (
            "cobrar",
            pedido.pedido,
            pedido.revisao,
            pedido.valor,
            pedido.expira_em,
            pedido.pagador.email,
        )
        self._chaves.conferir(pedido.chave, assinatura)
        prazo = Prazo(self._tempo_limite)
        existente = self._ler_antes(lambda: self._consulta.localizar(prazo, pedido.chave))
        if existente is not None:
            if (existente.valor, existente.expira_em) != (pedido.valor, pedido.expira_em):
                raise ChaveDeOperacaoReutilizada("chave já usada com outra cobrança")
            return existente
        if not self._chaves.reservar(pedido.chave, assinatura):
            raise OperacaoDesconhecida
        desligamento = self._desligamento()
        if desligamento is not None:
            self._chaves.soltar(pedido.chave)
            raise OperacaoRecusada(desligamento, definitiva=False)
        motivo = self._vencimento_recusado(pedido.expira_em)
        if motivo is not None:
            self._chaves.soltar(pedido.chave)
            raise OperacaoRecusada(motivo, definitiva=True)
        nossa = referencia_da_cobranca(self._empresa, pedido.chave)
        resto = json.dumps(
            {
                "description": "Pedido",
                "payment_method_id": "pix",
                "external_reference": nossa,
                "metadata": {CAMPO_DA_CHAVE: pedido.chave},
                "date_of_expiration": pedido.expira_em.astimezone(UTC).isoformat(
                    timespec="milliseconds"
                ),
                "payer": {"email": pedido.pagador.email},
            }
        )
        corpo = f'{{"transaction_amount":{_numero(pedido.valor)},{resto[1:]}'.encode()
        antes = self._relogio()
        resposta = self._confirmada(
            pedido.chave,
            self._cliente.criar(prazo, corpo, nossa),
            _COBRANCA_NAO_CRIADA,
            email_do_pagador=True,
        )
        criada = None
        with suppress(ConsultaIndisponivel):
            criada = ler_cobranca(resposta, self._conta, antes)
        if criada is None or (criada.chave, criada.valor, criada.expira_em) != (
            pedido.chave,
            pedido.valor,
            pedido.expira_em,
        ):
            raise OperacaoDesconhecida  # algo foi criado, e não se sabe o quê
        return criada

    def cancelar(self, pedido: PedidoDeCancelamento) -> Cobranca:
        self._mesma_empresa(pedido.empresa)
        assinatura = ("cancelar", pedido.cobranca)
        self._chaves.conferir(pedido.chave, assinatura)
        prazo = Prazo(self._tempo_limite)
        atual = self._cobranca(prazo, pedido.cobranca)
        if atual.estado is not EstadoDaCobranca.ABERTA:
            return atual
        self._chaves.reservar(pedido.chave, assinatura)  # repetir é seguro: só fecha a mesma
        resposta = self._cliente.cancelar(
            prazo, pedido.cobranca, referencia(self._empresa, "cancelar", pedido.chave)
        )
        if resposta is None:
            raise OperacaoDesconhecida
        if resposta.status in (401, 403):
            raise OperacaoRecusada(f"credencial_recusada_{resposta.status}", definitiva=True)
        # Com ou sem erro, quem diz como ficou é a leitura: o cliente pode ter pago no meio.
        depois = self._ler_antes(lambda: self._consulta.obter(prazo, pedido.cobranca))
        if depois is None or depois.estado is EstadoDaCobranca.ABERTA:
            raise OperacaoDesconhecida
        return depois

    def estornar(self, pedido: PedidoDeEstorno) -> Estorno:
        self._mesma_empresa(pedido.empresa)
        assinatura = ("estornar", pedido.cobranca, pedido.valor)
        if not self._chaves.reservar(pedido.chave, assinatura):
            raise OperacaoDesconhecida  # o provedor não localiza o estorno pela nossa chave
        prazo = Prazo(self._tempo_limite)
        enviado = False
        try:
            cobranca = self._cobranca(prazo, pedido.cobranca)
            pago = cobranca.valor_pago
            if cobranca.estado in _NAO_PAGA or pago is None:
                raise OperacaoRecusada("sem_pagamento", definitiva=True)
            self._conferir_estornos_feitos(prazo, cobranca, pedido.valor)
            devolvido = cobranca.valor_estornado or Money.zero(pago.moeda)
            if pedido.valor.centavos > pago.subtrair(devolvido).centavos:
                raise OperacaoRecusada("acima_do_pago", definitiva=True)
            enviado = True
        finally:
            if not enviado:
                self._chaves.soltar(pedido.chave)
        antes = self._relogio()
        resposta = self._confirmada(
            pedido.chave,
            self._cliente.estornar(
                prazo,
                pedido.cobranca,
                # Sempre com o valor: sem ele a API devolve tudo o que resta.
                f'{{"amount":{_numero(pedido.valor)}}}'.encode(),
                referencia(self._empresa, "estornar", pedido.chave),
            ),
            _ESTORNO_NAO_CRIADO,
        )
        estorno = None
        with suppress(ConsultaIndisponivel):
            estorno = ler_estorno(resposta, pedido, antes)
        if estorno is None:
            raise OperacaoDesconhecida
        self._estornos_confirmados.add(estorno.id_externo)
        return estorno

    def _mesma_empresa(self, empresa: EmpresaRef) -> None:
        if empresa != self._empresa:
            raise EmpresaDivergente("pedido de outra empresa")

    def _desligamento(self) -> str | None:
        """Por que não cobrar agora. Sem conseguir ler, não emite, com código próprio: é defeito."""
        with suppress(Exception):
            ligada = self._ligada()
            if ligada is True:
                return None
            if ligada is False:
                return "cobranca_desligada"
        return "desligamento_ilegivel"

    def _vencimento_recusado(self, expira_em: datetime) -> str | None:
        if expira_em.microsecond % 1000:
            return "vencimento_com_fracao_de_milissegundo"  # a API não a guardaria
        falta = expira_em - self._relogio()
        if not VALIDADE_MINIMA <= falta <= VALIDADE_MAXIMA:
            return "vencimento_fora_do_limite"
        return None

    def _conferir_estornos_feitos(self, prazo: Prazo, cobranca: Cobranca, valor: Money) -> None:
        """Lista e acumulado precisam fechar, e nenhum estorno igual pode ser de outro processo.

        O desta chave pode ter saído numa resposta perdida: aparecer só na lista, só no acumulado
        ou nos dois. Reenviar devolveria duas vezes e recusar diria que nada aconteceu: uma pessoa
        confere.
        """
        feitos = self._ler_antes(lambda: self._consulta.estornos(prazo, cobranca.id_externo))
        acumulado = cobranca.valor_estornado or Money.zero(valor.moeda)
        if sum(feito.centavos for feito in feitos.values()) != acumulado.centavos:
            raise OperacaoDesconhecida
        iguais = {id_externo for id_externo, feito in feitos.items() if feito == valor}
        if iguais - self._estornos_confirmados:
            raise OperacaoDesconhecida

    def _ler_antes[T](self, ler: Callable[[], T]) -> T:
        """Sem conseguir ler, não se sabe se a chave já teve efeito: nada mais é enviado."""
        try:
            return ler()
        except ConsultaIndisponivel:
            pass
        raise OperacaoDesconhecida

    def _cobranca(self, prazo: Prazo, id_externo: str) -> Cobranca:
        atual = self._ler_antes(lambda: self._consulta.obter(prazo, id_externo))
        if atual is None:
            raise OperacaoRecusada("cobranca_inexistente", definitiva=True)
        return atual

    def _confirmada(
        self,
        chave: str,
        resposta: Resposta | None,
        recusas: frozenset[int],
        *,
        email_do_pagador: bool = False,
    ) -> Resposta:
        if resposta is None:
            raise OperacaoDesconhecida
        if resposta.ok:
            return resposta
        if email_do_pagador and resposta.status == 400 and _codigos(resposta) in ([4050], [4051]):
            raise OperacaoRecusada(EMAIL_DO_PAGADOR_INVALIDO, definitiva=True)
        codigo = _prova_de_recusa(resposta, recusas)
        if codigo is None:
            raise OperacaoDesconhecida
        self._chaves.soltar(chave)
        raise OperacaoRecusada(codigo, definitiva=True)
