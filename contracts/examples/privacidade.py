"""Exemplos do contrato de privacidade v1 (ADR-95): redação de cartão e índice cego.

Só o PAN de teste público ``"4" + "1" * 15``; textos com número vizinho são montados em partes para
o scanner do repositório não ver um candidato literal. Chave do índice fictícia. Desde a tabela de
comprimento por bandeira (IIN), o vizinho só sai junto quando forma outro cartão de bandeira.
"""

from __future__ import annotations

from typing import Final

from contracts.privacidade import passa_luhn, redigir_cartoes

PAN_DE_TESTE: Final = "4" + "1" * 15
AGRUPADO: Final = " ".join(PAN_DE_TESTE[i : i + 4] for i in range(0, 16, 4))
MARCADOR: Final = "<cartao-redigido>"
VIZINHO_MASTERCARD: Final = next(
    str(n) for n in range(5500, 5600) if passa_luhn(str(n) + PAN_DE_TESTE[:12])
)
# CPF e CEP fictícios que, juntos, teriam a forma de um Visa de 19 dígitos: o campo com pontuação
# não se junta aos números vizinhos (ADR-114).
CPF_FICTICIO: Final = "{}{}{}.{}{}{}.{}{}{}-{}{}".format(*PAN_DE_TESTE[:11])
CEP_FICTICIO: Final = next(
    f"00000-00{d}" for d in "0123456789" if passa_luhn(PAN_DE_TESTE[:11] + "0000000" + d)
)

# Caminho feliz: texto livre -> texto redigido por ``redigir_cartoes``.
REDACOES: Final[dict[str, tuple[str, str]]] = {
    "colado": (f"pago com {PAN_DE_TESTE}, valeu", f"pago com {MARCADOR}, valeu"),
    "agrupado": (f"cartão {AGRUPADO}", f"cartão {MARCADOR}"),
    "dois cartões": (f"{PAN_DE_TESTE} e {PAN_DE_TESTE}", f"{MARCADOR} e {MARCADOR}"),
}

# Casos de borda (issue #22): separador incomum e número vizinho. O cartão sai inteiro; o vizinho
# que forma outro candidato Luhn com parte do cartão sai junto (lado seguro).
BORDAS: Final[dict[str, tuple[str, str]]] = {
    "NBSP": ("cartão " + " ".join(AGRUPADO.split(" ")), f"cartão {MARCADOR}"),
    "quebra de linha": ("cartão " + "\n".join(AGRUPADO.split(" ")), f"cartão {MARCADOR}"),
    "largura zero": ("cartão " + "​".join(PAN_DE_TESTE), f"cartão {MARCADOR}"),
    # 4 dígitos 55xx + os 12 primeiros do PAN formam um Mastercard de 16 com Luhn válido.
    "vizinho sobreposto": (VIZINHO_MASTERCARD + " " + AGRUPADO, MARCADOR),
    # Com a tabela IIN, ``20000`` + parte do PAN não tem comprimento de bandeira: fica de fora.
    "vizinho do issue #22": ("20000 " + AGRUPADO, f"20000 {MARCADOR}"),
    "vizinho que não forma candidato": ("12 " + AGRUPADO, f"12 {MARCADOR}"),
    # Forma do cartão impresso (ADR-111): o mesmo separador repetido e CVV ou validade colados.
    "vírgula entre os grupos": ("cartão " + ", ".join(AGRUPADO.split(" ")), f"cartão {MARCADOR}"),
    "HTML entre os grupos": ("cartão " + "<br>".join(AGRUPADO.split(" ")), f"cartão {MARCADOR}"),
    "CVV colado ao último grupo": ("cartão " + AGRUPADO + "123", f"cartão {MARCADOR}"),
    "validade colada ao primeiro grupo": ("cartão 1227" + AGRUPADO, f"cartão {MARCADOR}"),
    "cartão entre CPF e CEP": (
        f"{CPF_FICTICIO}\n{AGRUPADO}\n{CEP_FICTICIO}",
        f"{CPF_FICTICIO}\n{MARCADOR}\n{CEP_FICTICIO}",
    ),
}

# Não é cartão: fica intacto.
INTACTOS: Final[tuple[str, ...]] = (
    "id 123e4567-e89b-12d3-a456-426614174000",
    "total R$ 1.234,50",
    "entrega 08/12/2026 às 19:30",
    "pedido " + "9" * 25,
    "R$ 1500, 2300, 4100",  # três preços; uma lista de quatro pode ter forma de cartão (ADR-111)
    f"Cliente Teste\n{CPF_FICTICIO}\n{CEP_FICTICIO}\n45",  # cadastro em linhas (ADR-114)
)

# Telefone com DDI 55 (13 dígitos começando por 55) nunca tem comprimento de Mastercard (16):
# mesmo passando no Luhn, como este fictício, fica intacto desde a tabela IIN.
WA_ID_BRASILEIRO_COM_LUHN: Final = next(
    numero
    for numero in ("55" + "11" + "9" + "0000" + f"000{d}" for d in "0123456789")
    if passa_luhn(numero)
)

# Campo estruturado continua fora da redação. Telefone estrangeiro de 13 dígitos começando por 4
# tem comprimento de Visa; cerca de 1 em 10 passa no Luhn. Este, fictício, foi escolhido entre
# eles. Redigir o payload inteiro o trocaria pelo marcador e a resposta ao cliente se perderia sem
# alerta. Só o texto livre sai.
WA_ID_COM_FORMA_DE_CARTAO: Final = next(
    numero
    for numero in ("49" + "15" + "0000" + f"0000{d}" for d in "0123456789")
    if passa_luhn(numero)
)
PAYLOAD_DO_PROVEDOR: Final[dict[str, str]] = {
    "from": WA_ID_COM_FORMA_DE_CARTAO,
    "id": "wamid.ficticio-0001",
    "text": f"meu cartão é {AGRUPADO}",
}
CAMPOS_DE_TEXTO_LIVRE: Final = frozenset({"text"})


def redigir_payload(payload: dict[str, str]) -> dict[str, str]:
    """Redige só os campos de texto livre; id, telefone e ``wa_id`` passam intactos."""
    return {
        campo: redigir_cartoes(valor) if campo in CAMPOS_DE_TEXTO_LIVRE else valor
        for campo, valor in payload.items()
    }


PAYLOAD_REDIGIDO: Final[dict[str, str]] = {
    "from": WA_ID_COM_FORMA_DE_CARTAO,
    "id": "wamid.ficticio-0001",
    "text": f"meu cartão é {MARCADOR}",
}

# Índice cego: o mesmo telefone fictício em formatos diferentes dá o mesmo índice na mesma conta.
CHAVE_FICTICIA: Final = bytes(range(32))
TELEFONES_EQUIVALENTES: Final[tuple[str, ...]] = (
    "(11) 9" + "0000-0000",
    "+55 11 9" + "00000000",
    "55" + "11" + "900000000",
)
