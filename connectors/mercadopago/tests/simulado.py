"""Payments API simulada, em memória e sem rede, com as regras escritas na referência pública.

As respostas são sintéticas. O que a documentação não confirma está em
``docs/spikes/mercadopago.md``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qs, urlsplit

from pydantic import SecretStr

from connectors.mercadopago import (
    ConfiguracaoDoMercadoPago,
    PagamentoMercadoPago,
    SegredosDoMercadoPago,
    build_mercadopago,
)
from connectors.mercadopago.cliente import Requisicao, Resposta
from contracts.conta import EmpresaRef
from contracts.fakes.pagamento import EMPRESA_FICTICIA, AvisoRecebido

AGORA = datetime(2027, 1, 15, 12, 0, tzinfo=UTC)
TOKEN = "TEST-token-ficticio"
SEGREDO = "segredo-ficticio"
RECEBEDOR = 123


def _erro(status: int, codigo: int) -> Resposta:
    return Resposta(status, json.dumps({"status": status, "cause": [{"code": codigo}]}).encode())


class ServidorSimulado:
    def __init__(self) -> None:
        self.pagamentos: dict[str, dict[str, Any]] = {}
        self.estornos: dict[str, dict[str, Any]] = {}
        self.idempotencia: dict[str, dict[str, Any]] = {}
        self.pedidos: list[Requisicao] = []
        self.perder = False
        self.recusa: Resposta | None = None
        self.leitura_fora = False
        self.escrita_fora = False
        self.lista_fora = False
        self.busca_atrasada = False
        self.lista_cortada = False
        self.lista_total_zero_com_resultados = False
        self.recebedor = RECEBEDOR

    def com_efeito(self) -> list[Requisicao]:
        return [pedido for pedido in self.pedidos if pedido.metodo != "GET"]

    def abrir(self, requisicao: Requisicao, limite: float) -> Resposta:
        assert limite > 0
        assert requisicao.cabecalhos["Authorization"] == f"Bearer {TOKEN}"
        self.pedidos.append(requisicao)
        url = urlsplit(requisicao.url)
        assert (url.scheme, url.netloc) == ("https", "api.mercadopago.com")
        partes = url.path.removeprefix("/v1/payments").strip("/").split("/")
        if requisicao.metodo == "GET":
            if self.leitura_fora:
                raise ConnectionError(f"queda com {TOKEN}")
            if partes == ["search"]:
                return self._buscar(parse_qs(url.query))
            if partes[1:] == ["refunds"]:
                if self.lista_fora:
                    return _erro(404, 2000)
                feitos = self.estornos.values()
                return self._json(200, [e for e in feitos if str(e["payment_id"]) == partes[0]])
            pagamento = self.pagamentos.get(partes[0])
            return self._json(200, pagamento) if pagamento else _erro(404, 2000)
        if self.escrita_fora:
            return Resposta(503, b"")
        if self.recusa is not None:
            recusa, self.recusa = self.recusa, None
            return recusa
        resposta = self._efeito(requisicao, partes)
        if self.perder:
            self.perder = False
            raise TimeoutError(f"tempo esgotado com {TOKEN}")
        return resposta

    @staticmethod
    def _json(status: int, dados: Any) -> Resposta:
        return Resposta(status, json.dumps(dados).encode())

    def _buscar(self, filtro: dict[str, list[str]]) -> Resposta:
        externos = filtro.get("external_reference")
        inicio = filtro.get("begin_date", [None])[0]
        fim = filtro.get("end_date", [None])[0]
        recebedor = filtro.get("collector.id", [None])[0]
        achados = []
        for pagamento in self.pagamentos.values():
            if externos and pagamento["external_reference"] != externos[0]:
                continue
            if recebedor and str(pagamento["collector_id"]) != recebedor:
                continue
            criada = datetime.fromisoformat(pagamento["date_created"].replace("Z", "+00:00"))
            if not externos:
                if inicio and criada < datetime.fromisoformat(inicio.replace("Z", "+00:00")):
                    continue
                if fim and criada > datetime.fromisoformat(fim.replace("Z", "+00:00")):
                    continue
            achados.append(
                {
                    campo: valor
                    for campo, valor in pagamento.items()
                    if campo != "point_of_interaction"
                }
            )
        if self.busca_atrasada:
            achados = []
        achados.sort(key=lambda item: (item.get("date_created", ""), str(item.get("id", ""))))
        limite = int(filtro.get("limit", [30])[0])
        offset = int(filtro.get("offset", [0])[0])
        total = len(achados) + (1 if self.lista_cortada and offset == 0 else 0)
        if self.lista_total_zero_com_resultados and recebedor is not None and achados:
            total = 0
        paginacao = {"total": total, "limit": limite, "offset": offset}
        return self._json(200, {"paging": paginacao, "results": achados[offset : offset + limite]})

    def _efeito(self, requisicao: Requisicao, partes: list[str]) -> Resposta:
        corpo = json.loads(requisicao.corpo or b"{}", parse_float=Decimal)
        chave = requisicao.cabecalhos["X-Idempotency-Key"]
        if requisicao.metodo == "PUT":
            pagamento = self.pagamentos[partes[0]]
            if pagamento["status"] != "pending":
                return _erro(400, 3005)
            pagamento.update(status="cancelled", status_detail="by_collector")
            return self._json(200, pagamento)
        if chave in self.idempotencia:
            return self._json(201, self.idempotencia[chave])
        criado = self._estornar(partes[0], corpo) if partes[-1] == "refunds" else self._criar(corpo)
        self.idempotencia[chave] = criado
        return self._json(201, criado)

    def _criar(self, corpo: dict[str, Any]) -> dict[str, Any]:
        assert corpo["payer"]["email"] and corpo["payment_method_id"] == "pix"
        assert not isinstance(corpo["transaction_amount"], str)
        numero = str(5_466_310_000 + len(self.pagamentos) + 1)
        self.pagamentos[numero] = {
            "id": int(numero),
            "date_created": AGORA.isoformat(timespec="milliseconds"),
            "status": "pending",
            "status_detail": "pending_waiting_transfer",
            "live_mode": False,
            "collector_id": self.recebedor,
            "currency_id": "BRL",
            "date_of_expiration": corpo["date_of_expiration"],
            "external_reference": corpo["external_reference"],
            "metadata": corpo["metadata"],
            "payer": {"email": corpo["payer"]["email"]},
            "transaction_amount": str(corpo["transaction_amount"]),
            "transaction_amount_refunded": 0,
            "transaction_details": {"total_paid_amount": 0, "overpaid_amount": 0},
            "point_of_interaction": {"transaction_data": {"qr_code": f"PIX-FICTICIO-{numero}"}},
        }
        return self.pagamentos[numero]

    def _estornar(self, numero: str, corpo: dict[str, Any]) -> dict[str, Any]:
        pagamento, valor = self.pagamentos[numero], Decimal(corpo["amount"])
        total = Decimal(str(pagamento["transaction_amount_refunded"])) + valor
        pago = Decimal(str(pagamento["transaction_details"]["total_paid_amount"]))
        assert total <= pago
        pagamento["transaction_amount_refunded"] = str(total)
        if total == pago:
            pagamento.update(status="refunded", status_detail="refunded")
        else:
            pagamento.update(status_detail="partially_refunded")
        numero_do_estorno = str(1_009_042_000 + len(self.estornos) + 1)
        self.estornos[numero_do_estorno] = {
            "id": int(numero_do_estorno),
            "payment_id": int(numero),
            "amount": str(valor),
            "status": "approved",
        }
        return self.estornos[numero_do_estorno]


def montar(
    servidor: ServidorSimulado, empresa: EmpresaRef, ligada: Callable[[], bool], falhas: int
) -> PagamentoMercadoPago:
    return build_mercadopago(
        ConfiguracaoDoMercadoPago(
            empresa=empresa,
            recebedor=str(RECEBEDOR),
            producao=False,
            tempo_limite=5.0,
            falhas_seguidas=falhas,
            pausa=60.0,
        ),
        SegredosDoMercadoPago(token=SecretStr(TOKEN), segredos_do_aviso=(SecretStr(SEGREDO),)),
        ligada=ligada,
        abrir=servidor.abrir,
        relogio=lambda: AGORA,
    )


class CenarioMercadoPago:
    """``ImplementacaoDePagamento`` do conector contra o servidor simulado."""

    def __init__(self, empresa: EmpresaRef = EMPRESA_FICTICIA, falhas: int = 100) -> None:
        self.servidor = ServidorSimulado()
        self.empresa = empresa
        self.falhas = falhas
        self.ligada = True
        self.reiniciar()

    def reiniciar(self) -> None:
        """Outro processo: o conector esquece as chaves, o provedor não."""
        portas = montar(self.servidor, self.empresa, lambda: self.ligada, self.falhas)
        self.provedor, self.consulta, self.avisos = portas.provedor, portas.consulta, portas.avisos
        self._listagem = portas.listagem

    def perder_resposta(self) -> None:
        self.servidor.perder = True

    def recusar(self) -> None:
        self.servidor.recusa = _erro(400, 4037)

    def derrubar_consulta(self) -> None:
        self.servidor.leitura_fora = True

    def pagar(self, cobranca: str, centavos: int | None = None) -> None:
        pagamento = self.servidor.pagamentos[cobranca]
        pago = pagamento["transaction_amount"] if centavos is None else str(Decimal(centavos) / 100)
        pagamento.update(status="approved", status_detail="accredited")
        pagamento["transaction_details"]["total_paid_amount"] = pago

    def vencer(self, cobranca: str) -> None:
        self.servidor.pagamentos[cobranca].update(status="cancelled", status_detail="expired")

    def cobrancas_criadas(self) -> int:
        return len(self.servidor.pagamentos)

    def estornos_criados(self) -> int:
        return len(self.servidor.estornos)

    def aviso(self, cobranca: str) -> AvisoRecebido:
        # O modelo do texto assinado é o da página de webhooks.
        texto = f"id:{cobranca};request-id:pedido-0001;ts:1704908010;"
        v1 = hmac.new(SEGREDO.encode(), texto.encode(), hashlib.sha256).hexdigest()
        corpo = json.dumps({"type": "payment", "data": {"id": cobranca}}).encode()
        return AvisoRecebido(
            {"X-Signature": f"ts=1704908010,v1={v1}", "X-Request-Id": "pedido-0001"},
            corpo,
            {"data.id": cobranca, "type": "payment"},
        )

    def aviso_adulterado(self, cobranca: str) -> AvisoRecebido:
        certo = self.aviso(cobranca)
        return replace(certo, consulta={**certo.consulta, "data.id": f"{cobranca}9"})

    @property
    def listagem(self) -> Any:
        return self._listagem

    def agora(self) -> datetime:
        return AGORA

    def recusar_email(self) -> None:
        self.servidor.recusa = _erro(400, 4050)

    def cortar_lista(self) -> None:
        self.servidor.lista_cortada = True

    def duplicar(self, cobranca: str) -> str:
        original = self.servidor.pagamentos[cobranca]
        novo = str(5_466_310_000 + len(self.servidor.pagamentos) + 1)
        copia = deepcopy(original)
        copia["id"] = int(novo)
        self.servidor.pagamentos[novo] = copia
        return novo

    def vender_por_fora(self, *, external_reference: str | None = "PDV-ficticio") -> str:
        original = deepcopy(next(iter(self.servidor.pagamentos.values())))
        novo = str(5_466_310_000 + len(self.servidor.pagamentos) + 1)
        original.update(id=int(novo), metadata={}, external_reference=external_reference)
        self.servidor.pagamentos[novo] = original
        return novo

    def tornar_ilegivel(self, cobranca: str) -> None:
        self.servidor.pagamentos[cobranca].update(status="in_mediation", status_detail="pending")

    def contestar(self, cobranca: str) -> None:
        self.servidor.pagamentos[cobranca].update(status="in_mediation", status_detail="pending")
