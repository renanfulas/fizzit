"""A mesma semana fictícia para conferir a prévia e fazer testes."""

from datetime import UTC, date, datetime, timedelta

from .resumo import Escopo, Estorno, Loja, Oferta, Venda

INICIO = date(2026, 12, 7)
AGORA = datetime(2026, 12, 14, 12, tzinfo=UTC)
NORTE = Escopo(conta="empresa-aaaa", loja="norte")
SUL = Escopo(conta="empresa-aaaa", loja="sul")
OUTRA = Escopo(conta="empresa-bbbb", loja="norte")

CATALOGO = (
    ("cafe", "Café coado"),
    ("suco", "Suco de laranja"),
    ("pao", "Pão de queijo"),
    ("torta", "Torta grande"),
    ("bolo", "Bolo de fubá"),
)
LOJA = Loja(
    escopo=NORTE,
    nome="Cafeteria Norte",
    fuso="America/Sao_Paulo",
    catalogo=CATALOGO,
    ofertas=tuple(
        Oferta(produto=produto, dia=INICIO + timedelta(days=dia), disponivel=produto != "torta")
        for dia in range(7)
        for produto, _ in CATALOGO
        if produto != "bolo" or dia < 2
    ),
    dias_conciliados=frozenset(INICIO + timedelta(days=dia) for dia in range(-7, 7)),
)


def venda(
    origem: str, produto: str, dia: int, unidades: int, centavos: int, escopo: Escopo = NORTE
) -> Venda:
    return Venda(
        escopo=escopo,
        origem=origem,
        produto=produto,
        instante=datetime(2026, 12, 7, 12, tzinfo=UTC) + timedelta(days=dia),
        centavos=centavos,
        unidades=unidades,
    )


CAFE = venda("v-cafe", "cafe", 1, 24, 12000)
VENDAS = (
    venda("v-anterior", "cafe", -2, 20, 10000),
    CAFE,
    CAFE,  # Reentrega do mesmo fato.
    venda("v-suco", "suco", 5, 6, 4500),
    venda("v-cafe", "cafe", 1, 200, 100000, SUL),
    venda("v-cafe", "cafe", 1, 300, 150000, OUTRA),
)
ESTORNO = Estorno(
    escopo=NORTE,
    origem="e-cafe",
    origem_venda=CAFE.origem,
    instante=datetime(2026, 12, 10, 16, tzinfo=UTC),
    centavos=500,
)
ESTORNOS = (ESTORNO, ESTORNO)
