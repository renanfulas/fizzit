"""Exemplos do contrato de pagamento v1. Tudo fictício."""

from __future__ import annotations

from typing import Any

EMPRESA: dict[str, Any] = {"tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "empresa-0001"}


def _brl(centavos: int) -> dict[str, Any]:
    return {"centavos": centavos, "moeda": "BRL"}


PEDIDO_DE_COBRANCA: dict[str, Any] = {
    "chave": "cobranca-0001",
    "empresa": EMPRESA,
    "pedido": {"tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "pedido-0001"},
    "revisao": 2,
    "valor": _brl(4800),
    "expira_em": "2027-01-15T12:30:00Z",
}

# Provedor que exige o e-mail de quem paga. É sempre o do próprio pagador, nunca um padrão.
PEDIDO_COM_PAGADOR: dict[str, Any] = {
    **PEDIDO_DE_COBRANCA,
    "pagador": {"email": "cliente@example.com"},
}

ABERTA: dict[str, Any] = {
    "chave": "cobranca-0001",
    "empresa": EMPRESA,
    "id_externo": "prov-0001",
    "estado": "aberta",
    "valor": _brl(4800),
    "pix": "PIX-FICTICIO-0001",
    "expira_em": "2027-01-15T12:30:00Z",
    "lida_em": "2027-01-15T12:05:00Z",
}
EXPIRADA: dict[str, Any] = {**ABERTA, "estado": "expirada", "lida_em": "2027-01-15T12:31:00Z"}
# O banco do cliente liquidou no limite: a leitura seguinte mostra o dinheiro.
PAGA: dict[str, Any] = {
    **ABERTA,
    "estado": "paga",
    "valor_pago": _brl(4800),
    "lida_em": "2027-01-15T12:32:00Z",
}
ESTORNADA_EM_PARTE: dict[str, Any] = {
    **PAGA,
    "estado": "estornada_em_parte",
    "valor_estornado": _brl(1000),
}

# O pedido expirou antes do pagamento e não há mais o item: devolve sozinho, dentro do teto que a
# empresa configurou.
ESTORNO_AUTOMATICO: dict[str, Any] = {
    "chave": "estorno-0001",
    "empresa": EMPRESA,
    "cobranca": "prov-0001",
    "valor": _brl(4800),
    "autorizacao": {
        "tipo": "automatico",
        "motivo": "pagamento_tardio_sem_recurso",
        "teto": _brl(10000),
    },
}

# A lista do dia traz esta marca no lugar da cobrança em disputa, sem perder as outras.
PERIODO: dict[str, Any] = {"desde": "2027-01-15T03:00:00Z", "ate": "2027-01-16T03:00:00Z"}
CONTESTADA_NA_LISTA: dict[str, Any] = {
    "id_externo": "prov-0002",
    "chave": "cobranca-0002",
    "codigo": "cobranca_contestada",
}
# Nem o id se lê: ainda assim o item aparece.
ILEGIVEL_NA_LISTA: dict[str, Any] = {
    "id_externo": None,
    "chave": None,
    "codigo": "resposta_ilegivel",
}

# Recusados com ValidationError.
PERIODOS_INVALIDOS: dict[str, dict[str, Any]] = {
    "vazio": {**PERIODO, "ate": PERIODO["desde"]},
    "ao contrário": {"desde": PERIODO["ate"], "ate": PERIODO["desde"]},
    "sem fuso": {**PERIODO, "desde": "2027-01-15T03:00:00"},
}
MARCAS_INVALIDAS: dict[str, dict[str, Any]] = {
    "texto do provedor": {**CONTESTADA_NA_LISTA, "codigo": "Payment in mediation"},
}
COBRANCAS_INVALIDAS: dict[str, dict[str, Any]] = {
    "paga sem o valor pago": {**ABERTA, "estado": "paga"},
    "aberta com valor pago": {**ABERTA, "valor_pago": _brl(4800)},
    "aberta sem código Pix": {k: v for k, v in ABERTA.items() if k != "pix"},
    "estornada só em parte": {**ESTORNADA_EM_PARTE, "estado": "estornada"},
    "estorno maior que o pago": {**ESTORNADA_EM_PARTE, "valor_estornado": _brl(4801)},
    "estado do provedor sem tradução": {**ABERTA, "estado": "in_process"},
}
PEDIDOS_INVALIDOS: dict[str, dict[str, Any]] = {
    "sem vencimento": {k: v for k, v in PEDIDO_DE_COBRANCA.items() if k != "expira_em"},
    "valor zero": {**PEDIDO_DE_COBRANCA, "valor": _brl(0)},
    "empresa de outra conta": {
        **PEDIDO_DE_COBRANCA,
        "empresa": {**EMPRESA, "tenant_id": "conta-bbbbbbbbbbbbbbbbr"},
    },
    "pagador sem e-mail": {**PEDIDO_DE_COBRANCA, "pagador": {}},
    "e-mail sem domínio": {**PEDIDO_DE_COBRANCA, "pagador": {"email": "cliente@"}},
}
ESTORNOS_INVALIDOS: dict[str, dict[str, Any]] = {
    "acima do teto": {**ESTORNO_AUTOMATICO, "valor": _brl(10001)},
    "automático sem teto": {
        **ESTORNO_AUTOMATICO,
        "autorizacao": {"tipo": "automatico", "motivo": "cobranca_duplicada"},
    },
    "automático por outro motivo": {
        **ESTORNO_AUTOMATICO,
        "autorizacao": {**ESTORNO_AUTOMATICO["autorizacao"], "motivo": "cliente_pediu"},
    },
    "sem autorização": {k: v for k, v in ESTORNO_AUTOMATICO.items() if k != "autorizacao"},
}
