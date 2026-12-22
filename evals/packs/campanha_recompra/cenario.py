"""Uma cafeteria de exemplo e três revisões da mesma campanha."""

from dataclasses import replace
from datetime import date, timedelta

from .publico import Campanha, Compra, Contato, Loja, Marca, Revisao, preparar

DIA = date(2026, 12, 21)
MARCA = Marca("empresa-aaaa", "cafeteria")
LOJA = Loja(MARCA, "norte")
CAMPANHA = Campanha(
    experimento="suco-dezembro",
    loja=LOJA,
    produto="suco",
    nome_produto="Suco de laranja",
    preco_cheio=750,
    desconto=100,
    custo_unitario=290,
    custo_mensagem=30,
    margem_minima=300,
    teto_gasto=3600,
)
CONTATOS = (
    *(Contato(MARCA, f"cliente-{n:02}", "ativo") for n in range(1, 25)),
    Contato(MARCA, "cliente-sem-adesao", "ausente"),
    Contato(MARCA, "cliente-revogado", "revogado"),
    Contato(MARCA, "cliente-frequencia", "ativo", DIA - timedelta(days=2)),
    Contato(MARCA, "cliente-esporadico", "ativo"),
)
COMPRAS = tuple(
    Compra(
        LOJA,
        f"compra-{contato.id}-{idade}",
        contato.id,
        "suco",
        DIA - timedelta(days=idade),
    )
    for contato in CONTATOS
    for idade in ((7, 14, 21) if contato.id != "cliente-esporadico" else (7, 10, 22))
)


def exemplo() -> tuple[Revisao, Revisao, Revisao]:
    inicial = preparar(CAMPANHA, DIA, CONTATOS, COMPRAS, estoque_livre=28)
    desistiu = inicial.oferta[0]
    contatos = tuple(
        replace(c, whatsapp="revogado") if c.id == desistiu else c for c in CONTATOS
    )
    descadastro = preparar(CAMPANHA, DIA, contatos, COMPRAS, estoque_livre=28)
    esgotado = preparar(CAMPANHA, DIA, CONTATOS, COMPRAS, estoque_livre=0)
    return inicial, descadastro, esgotado
