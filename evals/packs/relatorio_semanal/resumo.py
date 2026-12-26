"""Fatos fictícios e cálculos da prévia semanal, independentes do transporte."""

from collections import Counter
from datetime import UTC, date, timedelta
from typing import Literal, Self
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator


class Dados(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Escopo(Dados):
    conta: str
    loja: str


class Movimento(Dados):
    escopo: Escopo
    origem: str = Field(min_length=1)
    instante: AwareDatetime
    centavos: int = Field(gt=0)
    moeda: Literal["BRL"] = "BRL"

    @field_validator("instante")
    @classmethod
    def normalizar_instante(cls, instante: AwareDatetime) -> AwareDatetime:
        return instante.astimezone(UTC)


class Venda(Movimento):
    produto: str
    unidades: int = Field(gt=0)


class Estorno(Movimento):
    origem_venda: str


class Oferta(Dados):
    produto: str
    dia: date
    disponivel: bool


class Loja(Dados):
    escopo: Escopo
    nome: str
    fuso: str
    catalogo: tuple[tuple[str, str], ...]
    ofertas: tuple[Oferta, ...]
    dias_conciliados: frozenset[date]

    @model_validator(mode="after")
    def conferir_catalogo(self) -> Self:
        produtos = dict(self.catalogo)
        if len(produtos) != len(self.catalogo):
            raise ValueError("Produto repetido no catálogo da amostra.")
        chaves = {(oferta.produto, oferta.dia) for oferta in self.ofertas}
        if len(chaves) != len(self.ofertas) or any(
            produto not in produtos for produto, _ in chaves
        ):
            raise ValueError("Oferta repetida ou sem produto no catálogo da amostra.")
        return self


class Item(Dados):
    nome: str
    unidades: int
    dias_disponivel: int
    dias_observados: int
    situacao: Literal["Vendeu", "Sem venda", "Indisponível", "Dados incompletos"]


class Financeiro(Dados):
    recebido: int
    estornado: int
    liquido: int
    liquido_anterior: int | None
    moeda: Literal["BRL"] = "BRL"


class Resumo(Dados):
    loja: str
    fuso: str
    inicio: date
    fim: date
    dias_conciliados: int
    itens: tuple[Item, ...]
    financeiro: Financeiro | None


def _unicos[T: Movimento](
    movimentos: tuple[T, ...], escopo: Escopo, fim: date, fuso: ZoneInfo
) -> dict[str, T]:
    unicos: dict[str, T] = {}
    for movimento in movimentos:
        if movimento.escopo != escopo or movimento.instante.astimezone(fuso).date() >= fim:
            continue
        anterior = unicos.setdefault(movimento.origem, movimento)
        if anterior != movimento:
            raise ValueError("A mesma origem tem fatos diferentes na loja.")
    return unicos


def _item(nome: str, unidades: int, oferta: list[bool], conciliados: int) -> Item:
    situacao: Literal["Vendeu", "Sem venda", "Indisponível", "Dados incompletos"]
    if unidades:
        situacao = "Vendeu"
    elif conciliados < 7 or len(oferta) < 7:
        situacao = "Dados incompletos"
    elif any(oferta):
        situacao = "Sem venda"
    else:
        situacao = "Indisponível"
    return Item(
        nome=nome,
        unidades=unidades,
        dias_disponivel=sum(oferta),
        dias_observados=len(oferta),
        situacao=situacao,
    )


def montar(
    loja: Loja,
    vendas: tuple[Venda, ...],
    estornos: tuple[Estorno, ...],
    *,
    inicio: date,
    agora: AwareDatetime,
    mostrar_valores: bool,
) -> Resumo:
    """Consolida a semana fechada, usando a ocorrência de cada fato no fuso da loja."""
    fuso = ZoneInfo(loja.fuso)
    fim = inicio + timedelta(days=7)
    if agora.utcoffset() is None or inicio.weekday() != 0 or fim > agora.astimezone(fuso).date():
        raise ValueError("Escolha uma semana de segunda a domingo já encerrada no fuso da loja.")

    anterior = inicio - timedelta(days=7)
    dias = {inicio + timedelta(days=n) for n in range(7)}
    conciliados = len(dias & loja.dias_conciliados)
    comparavel = all(anterior + timedelta(days=n) in loja.dias_conciliados for n in range(7))
    vendas_unicas = _unicos(vendas, loja.escopo, fim, fuso)
    estornos_unicos = _unicos(estornos, loja.escopo, fim, fuso)

    catalogo = dict(loja.catalogo)
    quantidades: Counter[str] = Counter()
    recebido: Counter[bool] = Counter()
    estornado: Counter[bool] = Counter()
    por_venda: Counter[str] = Counter()
    for venda in vendas_unicas.values():
        dia = venda.instante.astimezone(fuso).date()
        if anterior <= dia < fim:
            recebido[dia >= inicio] += venda.centavos
        if inicio <= dia < fim:
            if venda.produto not in catalogo:
                raise ValueError("Venda da semana precisa de produto no catálogo da amostra.")
            quantidades[venda.produto] += venda.unidades

    for estorno in estornos_unicos.values():
        venda_original = vendas_unicas.get(estorno.origem_venda)
        if venda_original is None or estorno.instante < venda_original.instante:
            raise ValueError("Estorno sem venda anterior na mesma loja da amostra.")
        por_venda[venda_original.origem] += estorno.centavos
        if por_venda[venda_original.origem] > venda_original.centavos:
            raise ValueError("Estornos da amostra excedem o valor recebido na venda.")
        dia = estorno.instante.astimezone(fuso).date()
        if anterior <= dia < fim:
            estornado[dia >= inicio] += estorno.centavos

    ofertas: dict[str, list[bool]] = {produto: [] for produto in catalogo}
    for registro in loja.ofertas:
        if registro.dia in dias:
            ofertas[registro.produto].append(registro.disponivel)
    itens = tuple(
        sorted(
            (
                _item(nome, quantidades[codigo], ofertas[codigo], conciliados)
                for codigo, nome in catalogo.items()
            ),
            key=lambda item: (-item.unidades, item.nome),
        )
    )
    financeiro = None
    if mostrar_valores and conciliados == 7:
        financeiro = Financeiro(
            recebido=recebido[True],
            estornado=estornado[True],
            liquido=recebido[True] - estornado[True],
            liquido_anterior=recebido[False] - estornado[False] if comparavel else None,
        )
    return Resumo(
        loja=loja.nome,
        fuso=loja.fuso,
        inicio=inicio,
        fim=fim - timedelta(days=1),
        dias_conciliados=conciliados,
        itens=itens,
        financeiro=financeiro,
    )
