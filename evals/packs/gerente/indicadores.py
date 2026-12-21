"""Cenários com cortes explícitos. Valores monetários em centavos de BRL."""

from collections import Counter
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Dados(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Lote(Dados):
    codigo: str
    livres: int = Field(ge=0, le=100000)
    dias: int = Field(ge=0, le=365)
    custo: int = Field(gt=0, le=999999)
    moeda: Literal["BRL"] = "BRL"


class Cenario(Dados):
    ritmo: int = Field(ge=0, le=30)
    caminho: int = Field(ge=0, le=200)
    cobertura: bool


LOTES = (
    Lote(codigo="A", livres=120, dias=30, custo=320),
    Lote(codigo="B", livres=24, dias=45, custo=320),
)


def projetar(cenario: Cenario, lotes: tuple[Lote, ...] = LOTES) -> dict[str, object]:
    """A entrega a caminho chega junto com a compra no início do dia 4.

    Lotes recebidos duram 30 dias de venda. Revisamos de novo no dia 30.
    A compra em caixas fechadas não pode elevar a perda nem deslocar o lote anterior.
    """
    if len({lote.codigo for lote in lotes}) != len(lotes):
        raise ValueError("Lote duplicado.")
    existentes = sorted(lotes, key=lambda lote: lote.dias)
    saldo = [lote.livres for lote in existentes]
    transito = cenario.caminho
    falta_antes = falta_ate_revisao = falta_total = 0
    prazo = 3
    # A carga em trânsito entra na ordem de validade só no dia em que chega.
    for dia in range(1, max(33, max((lote.dias for lote in existentes), default=0)) + 1):
        falta = cenario.ritmo
        recebido = prazo < dia <= prazo + 30
        for n, lote in enumerate(existentes):
            if recebido and lote.dias > prazo + 30:
                saida = min(falta, transito)
                transito -= saida
                falta -= saida
                recebido = False
            if dia <= lote.dias:
                saida = min(saldo[n], falta)
                saldo[n] -= saida
                falta -= saida
        if dia <= prazo:
            falta_antes += falta
        elif dia <= prazo + 30:
            if recebido:
                saida = min(falta, transito)
                transito -= saida
                falta -= saida
            falta_total += falta
            if dia <= 30:
                falta_ate_revisao += falta
    risco = [
        {
            "codigo": lote.codigo,
            "livres": lote.livres,
            "dias": lote.dias,
            "sobra": q,
            "custo": q * lote.custo,
        }
        for lote, q in zip(existentes, saldo, strict=True)
    ]
    # Uma diária de segurança, respeitando a venda provável até o vencimento.
    teto = min(falta_ate_revisao + cenario.ritmo, falta_total)
    unidades = (teto // 12) * 12 if cenario.cobertura else None
    return {
        "moeda": "BRL",
        "lotes": risco,
        "custo": sum(q * lote.custo for lote, q in zip(existentes, saldo, strict=True))
        + transito * 320,
        "antes": falta_antes,
        "compra": unidades,
        "total": None if unidades is None else unidades * 320,
        "sem_caixa": 0 < teto < 12,
        "sobra_caminho": transito,
        "cenario": cenario.model_dump(),
    }


class Venda(Dados):
    conta: str
    loja: str
    id: str
    dia: date
    produto: str
    unidades: int = Field(gt=0, le=100000)
    valor: int = Field(gt=0, le=99999999)
    moeda: Literal["BRL"] = "BRL"


def resumo(
    vendas: tuple[Venda, ...],
    *,
    conta: str,
    loja: str,
    inicio: date,
    dias_oferta: dict[str, int],
    financeiro: bool,
) -> dict[str, object]:
    """Somar vendas líquidas do recorte com data já convertida ao fuso da loja."""
    unicas: dict[str, Venda] = {}
    totais = [0, 0]
    quantidades: Counter[str] = Counter()
    por_dia = [0] * 7
    for v in vendas:
        if (v.conta, v.loja) != (conta, loja):
            continue
        if v.id in unicas:
            if unicas[v.id] != v:
                raise ValueError("Duas vendas diferentes usam a mesma origem.")
            continue
        unicas[v.id] = v
        posicao = (v.dia - inicio).days
        if -7 <= posicao < 7:
            totais[int(posicao >= 0)] += v.valor
        if 0 <= posicao < 7:
            quantidades[v.produto] += v.unidades
            por_dia[posicao] += v.unidades
    if not quantidades.keys() <= dias_oferta.keys() or any(
        not 0 <= n <= 7 or (n == 0 and quantidades[k]) for k, n in dias_oferta.items()
    ):
        raise ValueError("Confira a disponibilidade do período.")
    return {
        "inicio": inicio.isoformat(),
        "fim": (inicio + timedelta(days=6)).isoformat(),
        "por_dia": por_dia,
        "unidades": sum(por_dia),
        "itens": [
            {"nome": k, "dias": dias_oferta[k], "qtd": quantidades[k]}
            for k in sorted(dias_oferta, key=lambda k: -quantidades[k])
        ],
        "financeiro": {"moeda": "BRL", "anterior": totais[0], "atual": totais[1]}
        if financeiro
        else None,
    }


def semana_exemplo(*, financeiro: bool) -> dict[str, object]:
    inicio = date(2026, 12, 7)
    produtos = (("Café coado", 500), ("Torta pequena", 1250), ("Suco de laranja", 750))
    vendas = tuple(
        Venda(
            conta="empresa-aaaa",
            loja="norte",
            id=f"v-{dia}-{idx}",
            dia=inicio + timedelta(days=dia),
            produto=nome,
            unidades=qtd,
            valor=preco * qtd,
        )
        for dia, total in enumerate([9, 11, 8, 10, 14, 17, 16, 11, 13, 9, 15, 20, 25, 18], -7)
        for idx, (nome, preco) in enumerate(produtos)
        if (qtd := total // (idx + 1)) > 0
    )
    return resumo(
        vendas,
        conta="empresa-aaaa",
        loja="norte",
        inicio=inicio,
        dias_oferta={
            **dict.fromkeys([p[0] for p in produtos], 7),
            "Pão de queijo": 7,
            "Torta grande": 0,
        },
        financeiro=financeiro,
    )
