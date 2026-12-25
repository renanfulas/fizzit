"""Traduz o que o Mercado Pago devolve para o contrato. O que não se traduz com certeza falha."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from contracts.conta import EmpresaRef
from contracts.dinheiro import Moeda, Money
from contracts.pagamento import (
    Cobranca,
    ConsultaDePagamento,
    EstadoDaCobranca,
    EstadoDoEstorno,
    Estorno,
    PedidoDeEstorno,
)
from contracts.provedor import ConsultaIndisponivel, NaoLocalizado

from .cliente import ClienteMercadoPago, Prazo, Resposta

CAMPO_DA_CHAVE = "fizzit_chave"
"""Campo de ``metadata`` com a chave original: ``external_reference`` só aceita 64 caracteres."""

_PREFIXO = "fz-"

_CANCELADAS = {
    "expired": EstadoDaCobranca.EXPIRADA,
    "by_collector": EstadoDaCobranca.CANCELADA,
    "by_payer": EstadoDaCobranca.CANCELADA,
    "by_admin": EstadoDaCobranca.CANCELADA,
}
_ESTORNOS = {
    "in_process": EstadoDoEstorno.SOLICITADO,
    "approved": EstadoDoEstorno.EFETIVADO,
    "rejected": EstadoDoEstorno.RECUSADO,
    "cancelled": EstadoDoEstorno.RECUSADO,
}


@dataclass(frozen=True, slots=True)
class ContaNoProvedor:
    """A empresa e a conta do Mercado Pago que recebe por ela, no modo esperado."""

    empresa: EmpresaRef
    recebedor: str
    producao: bool


class _Ilegivel(ValueError):
    def __init__(self, codigo: str) -> None:
        self.codigo = codigo
        super().__init__(codigo)


def referencia(empresa: EmpresaRef, operacao: str, chave: str) -> str:
    """Referência de 46 caracteres aceitos pela API, sempre a mesma para a mesma chave."""
    partes = json.dumps([empresa.tenant_id, empresa.id, operacao, chave]).encode()
    resumo = base64.urlsafe_b64encode(hashlib.sha256(partes).digest())
    return _PREFIXO + resumo.decode().rstrip("=")


def referencia_da_cobranca(empresa: EmpresaRef, chave: str) -> str:
    return referencia(empresa, "cobranca", chave)


def _centavos(valor: object) -> int:
    """Centavos exatos. A API devolve o valor ora como número, ora como texto."""
    if isinstance(valor, bool) or not isinstance(valor, int | str | Decimal):
        raise _Ilegivel("valor_ilegivel")
    if isinstance(valor, str) and len(valor) > 24:
        raise _Ilegivel("valor_ilegivel")
    numero = Decimal(valor)
    if not numero.is_finite() or abs(numero) > 10**15:
        raise _Ilegivel("valor_ilegivel")
    centavos = numero * 100
    if centavos != int(centavos):
        raise _Ilegivel("valor_ilegivel")
    return int(centavos)


def _dinheiro(valor: object) -> Money:
    return Money(centavos=_centavos(valor), moeda=Moeda.BRL)


def _id(valor: object) -> str:
    texto = str(valor) if isinstance(valor, int | str) and not isinstance(valor, bool) else ""
    if not (texto.isascii() and texto.isdigit()):
        raise _Ilegivel("id_ilegivel")
    return texto


def _estado(dados: dict[str, Any], estornado: int) -> EstadoDaCobranca:
    status, detalhe = dados.get("status"), dados.get("status_detail")
    if status == "pending" and not estornado:
        return EstadoDaCobranca.ABERTA
    if status == "cancelled" and not estornado and detalhe in _CANCELADAS:
        return _CANCELADAS[detalhe]
    if status == "approved" and detalhe == "accredited" and not estornado:
        return EstadoDaCobranca.PAGA
    if status == "approved" and detalhe == "partially_refunded" and estornado:
        return EstadoDaCobranca.ESTORNADA_EM_PARTE
    if status == "refunded" and estornado:
        return EstadoDaCobranca.ESTORNADA
    # Disputa, análise, captura e qualquer detalhe novo: uma pessoa olha.
    raise _Ilegivel("estado_sem_traducao")


def _traduzir(dados: Any, conta: ContaNoProvedor, lida_em: datetime) -> Cobranca | None:
    if not isinstance(dados, dict):
        raise _Ilegivel("resposta_ilegivel")
    id_externo = _id(dados.get("id"))
    metadados = dados.get("metadata")
    chave = metadados.get(CAMPO_DA_CHAVE) if isinstance(metadados, dict) else None
    externa = dados.get("external_reference")
    if chave is None:
        if isinstance(externa, str) and externa.startswith(_PREFIXO):
            raise _Ilegivel("chave_perdida")  # é nossa, mas não se sabe qual
        return None
    if not isinstance(chave, str) or externa != referencia_da_cobranca(conta.empresa, chave):
        raise _Ilegivel("referencia_divergente")
    if _id(dados.get("collector_id")) != conta.recebedor:
        raise _Ilegivel("recebedor_divergente")
    if dados.get("live_mode") is not conta.producao:
        raise _Ilegivel("modo_divergente")
    if dados.get("currency_id") != Moeda.BRL:
        raise _Ilegivel("moeda_divergente")
    estornado = _centavos(dados.get("transaction_amount_refunded") or 0)
    estado = _estado(dados, estornado)
    pago = None
    if estado not in (
        EstadoDaCobranca.ABERTA,
        EstadoDaCobranca.EXPIRADA,
        EstadoDaCobranca.CANCELADA,
    ):
        detalhes = dados["transaction_details"]
        # Não está escrito se o total já inclui o que foi pago a mais.
        if _centavos(detalhes.get("overpaid_amount") or 0):
            raise _Ilegivel("pago_a_mais")
        pago = _dinheiro(detalhes["total_paid_amount"])
    pix = None
    if estado is EstadoDaCobranca.ABERTA:
        pix = dados.get("point_of_interaction", {}).get("transaction_data", {}).get("qr_code")
        if not pix:
            raise _Ilegivel("sem_codigo_pix")
    return Cobranca(
        chave=chave,
        empresa=conta.empresa,
        id_externo=id_externo,
        estado=estado,
        valor=_dinheiro(dados["transaction_amount"]),
        valor_pago=pago,
        valor_estornado=_dinheiro(dados["transaction_amount_refunded"]) if estornado else None,
        pix=pix,
        expira_em=datetime.fromisoformat(dados["date_of_expiration"]),
        lida_em=lida_em,
    )


def _sem_cadeia[T](ler: Callable[[], T]) -> T:
    """A exceção original guarda pedaços da resposta; a nossa sai fora do ``except``."""
    codigo = "resposta_ilegivel"
    try:
        return ler()
    except _Ilegivel as erro:
        codigo = erro.codigo
    except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError):
        pass
    raise ConsultaIndisponivel(codigo)


def ler_cobranca(resposta: Resposta, conta: ContaNoProvedor, lida_em: datetime) -> Cobranca | None:
    """``None`` se a venda não tem chave nossa. Levanta ``ConsultaIndisponivel``."""
    return _sem_cadeia(lambda: _traduzir(resposta.json(), conta, lida_em))


def ler_estorno(resposta: Resposta, pedido: PedidoDeEstorno, lido_em: datetime) -> Estorno:
    """O estorno recém-pedido. Levanta ``ConsultaIndisponivel`` se é de outro ou ilegível."""

    def ler() -> Estorno:
        dados = resposta.json()
        if _id(dados["payment_id"]) != pedido.cobranca or _dinheiro(dados["amount"]) != (
            pedido.valor
        ):
            raise _Ilegivel("estorno_divergente")
        return Estorno(
            chave=pedido.chave,
            empresa=pedido.empresa,
            cobranca=pedido.cobranca,
            id_externo=_id(dados["id"]),
            estado=_ESTORNOS[dados["status"]],
            valor=pedido.valor,
            lido_em=lido_em,
        )

    return _sem_cadeia(ler)


def _estornos_vivos(dados: Any, cobranca: str) -> dict[str, Money]:
    """Valor de cada estorno feito ou em andamento. O recusado não devolveu nada."""
    if not isinstance(dados, list):
        raise _Ilegivel("lista_de_estornos_ilegivel")
    if any(_id(item["payment_id"]) != cobranca for item in dados):
        raise _Ilegivel("estorno_divergente")
    return {
        _id(item["id"]): _dinheiro(item["amount"])
        for item in dados
        if _ESTORNOS[item["status"]] is not EstadoDoEstorno.RECUSADO
    }


class ConsultaMercadoPago(ConsultaDePagamento):
    """Leitura na conta de uma empresa, sem efeito."""

    def __init__(
        self,
        cliente: ClienteMercadoPago,
        conta: ContaNoProvedor,
        *,
        tempo_limite: float,
        relogio: Callable[[], datetime],
    ) -> None:
        self._cliente = cliente
        self._conta = conta
        self._tempo_limite = tempo_limite
        self._relogio = relogio

    def consultar(self, cobranca: str) -> Cobranca | None:
        return self.obter(Prazo(self._tempo_limite), cobranca)

    def consultar_por_chave(self, chave: str) -> Cobranca | NaoLocalizado:
        achada = self.localizar(Prazo(self._tempo_limite), chave)
        # Não está escrito em quanto tempo a cobrança nova aparece na busca: ausência não prova.
        return achada or NaoLocalizado(conclusiva=False)

    def consultar_estorno(self, cobranca: str, chave: str) -> Estorno | NaoLocalizado:
        """Sempre inconclusiva: o estorno do Mercado Pago não guarda referência nossa."""
        return NaoLocalizado(conclusiva=False)

    def obter(self, prazo: Prazo, cobranca: str) -> Cobranca | None:
        antes = (
            self._relogio()
        )  # consulta lenta não pode parecer mais nova que o aviso do pagamento
        resposta = self._cliente.obter(prazo, cobranca)
        if resposta is not None and resposta.status == 404:
            return None
        lida = ler_cobranca(_lida(resposta), self._conta, antes)
        if lida is not None and lida.id_externo != cobranca:
            raise ConsultaIndisponivel("cobranca_divergente")
        return lida

    def estornos(self, prazo: Prazo, cobranca: str) -> dict[str, Money]:
        """Os estornos feitos ou em andamento na cobrança, por id."""
        resposta = _lida(self._cliente.listar_estornos(prazo, cobranca))
        return _sem_cadeia(lambda: _estornos_vivos(resposta.json(), cobranca))

    def localizar(self, prazo: Prazo, chave: str) -> Cobranca | None:
        esperada = referencia_da_cobranca(self._conta.empresa, chave)
        resposta = _lida(self._cliente.buscar(prazo, esperada))
        achado = _sem_cadeia(lambda: _unico(resposta.json(), esperada))
        if achado is None:
            return None
        # O resultado da busca não traz o código Pix; a leitura pelo id é a completa.
        cobranca = self.obter(prazo, achado)
        if cobranca is None or cobranca.chave != chave:
            raise ConsultaIndisponivel("cobranca_divergente")
        return cobranca


def _lida(resposta: Resposta | None) -> Resposta:
    if resposta is None:
        raise ConsultaIndisponivel("sem_resposta")
    if not resposta.ok:
        raise ConsultaIndisponivel(f"http_{resposta.status}")
    return resposta


def _unico(dados: Any, esperada: str) -> str | None:
    """O id do único resultado. Página que não fecha com o total é leitura incompleta."""
    if isinstance(dados, list) and len(dados) == 1:  # é como o exemplo da referência aparece
        dados = dados[0]
    resultados, total = dados["results"], dados["paging"]["total"]
    if any(item["external_reference"] != esperada for item in resultados):
        raise _Ilegivel("busca_divergente")
    if len({_id(item["id"]) for item in resultados}) > 1:
        raise _Ilegivel("chave_duplicada")
    if type(total) is not int or total != len(resultados):
        raise _Ilegivel("busca_incompleta")
    return _id(resultados[0]["id"]) if resultados else None
