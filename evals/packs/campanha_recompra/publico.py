"""Classificação e revisão de um público fictício, sem efeitos externos."""

from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from hashlib import sha256
from itertools import pairwise
from typing import Literal

Consentimento = Literal["ativo", "ausente", "revogado"]
Motivo = Literal["Sem adesão", "Descadastrado", "Frequência atingida", "Fora do ciclo de compra"]


@dataclass(frozen=True)
class Marca:
    conta: str
    marca: str


@dataclass(frozen=True)
class Loja:
    marca: Marca
    loja: str


@dataclass(frozen=True)
class Compra:
    loja: Loja
    origem: str
    contato: str
    produto: str
    dia: date
    estornada: bool = False


@dataclass(frozen=True)
class Contato:
    marca: Marca
    id: str
    whatsapp: Consentimento
    ultimo_marketing: date | None = None


@dataclass(frozen=True)
class Campanha:
    experimento: str
    loja: Loja
    produto: str
    nome_produto: str
    preco_cheio: int
    desconto: int
    custo_unitario: int
    custo_mensagem: int
    margem_minima: int
    teto_gasto: int
    moeda: Literal["BRL"] = "BRL"

    def __post_init__(self) -> None:
        if (
            not 0 < self.desconto < self.preco_cheio
            or min(self.custo_unitario, self.custo_mensagem, self.teto_gasto) < 0
            or self.margem_minima <= 0
        ):
            raise ValueError("Confira os valores da oferta de exemplo.")

    @property
    def preco_oferta(self) -> int:
        return self.preco_cheio - self.desconto

    @property
    def margem_por_resgate(self) -> int:
        return self.preco_oferta - self.custo_unitario - self.custo_mensagem


@dataclass(frozen=True)
class Revisao:
    campanha: Campanha
    dia: date
    oferta: tuple[str, ...]
    controle: tuple[str, ...]
    exclusoes: tuple[tuple[Motivo, int], ...]
    maximo_gasto: int
    estoque_livre: int
    bloqueios: tuple[str, ...]


def _controle(campanha: Campanha, contato: str) -> bool:
    """Fixa 25% no controle por experimento, marca e contato, sem depender da ordem."""
    chave = (campanha.loja.marca.conta, campanha.loja.marca.marca, campanha.experimento, contato)
    dados = "".join(f"{len(parte)}:{parte}" for parte in chave)
    return sha256(dados.encode()).digest()[0] < 64


def _verificar(contato: Contato, compras: set[date], dia: date) -> Motivo | None:
    if contato.whatsapp == "revogado":
        return "Descadastrado"
    if contato.whatsapp != "ativo":
        return "Sem adesão"
    if contato.ultimo_marketing is not None and dia - contato.ultimo_marketing < timedelta(days=7):
        return "Frequência atingida"

    tres = sorted(compras, reverse=True)[:3]
    if len(tres) < 3 or not 6 <= (dia - tres[0]).days <= 9:
        return "Fora do ciclo de compra"
    if any(not 5 <= (a - b).days <= 9 for a, b in pairwise(tres)):
        return "Fora do ciclo de compra"
    return None


def preparar(
    campanha: Campanha,
    dia: date,
    contatos: tuple[Contato, ...],
    compras: tuple[Compra, ...],
    *,
    estoque_livre: int,
) -> Revisao:
    if estoque_livre < 0:
        raise ValueError("O estoque da amostra não pode ser negativo.")

    pessoas: dict[str, Contato] = {}
    for contato in contatos:
        if contato.marca != campanha.loja.marca:
            continue
        if pessoas.setdefault(contato.id, contato) != contato:
            raise ValueError("O mesmo contato tem estados de consentimento diferentes.")
    historico: dict[str, set[date]] = {id_contato: set() for id_contato in pessoas}
    unicas: dict[str, Compra] = {}
    for compra in compras:
        if compra.loja != campanha.loja or compra.dia > dia:
            continue
        if unicas.setdefault(compra.origem, compra) != compra:
            raise ValueError("A origem de compra aparece com dois estados.")
        if (
            compra.produto == campanha.produto
            and compra.contato in historico
            and not compra.estornada
        ):
            historico[compra.contato].add(compra.dia)

    oferta, controle = [], []
    excluidos: Counter[Motivo] = Counter()
    for id_contato, contato in sorted(pessoas.items()):
        motivo = _verificar(contato, historico[id_contato], dia)
        if motivo is not None:
            excluidos[motivo] += 1
        elif _controle(campanha, id_contato):
            controle.append(id_contato)
        else:
            oferta.append(id_contato)

    # Um resgate por contato na hipótese do ensaio. O teto soma descontos e custos das mensagens.
    maximo_gasto = len(oferta) * (campanha.desconto + campanha.custo_mensagem)
    bloqueios = []
    if not oferta or not controle:
        bloqueios.append("A amostra precisa de contatos para receber e para comparar.")
    if len(oferta) > estoque_livre:
        bloqueios.append("Estoque livre insuficiente para a oferta revisada.")
    if maximo_gasto > campanha.teto_gasto:
        bloqueios.append("O gasto máximo supera o teto da campanha.")
    if campanha.margem_por_resgate < campanha.margem_minima:
        bloqueios.append("A margem por resgate fica abaixo do mínimo revisado.")
    return Revisao(
        campanha,
        dia,
        tuple(oferta),
        tuple(controle),
        tuple(sorted(excluidos.items())),
        maximo_gasto,
        estoque_livre,
        tuple(bloqueios),
    )


def conferir(revisada: Revisao, atual: Revisao) -> bool:
    """A revisão aprovada só seria utilizável com escopo, condições e público ainda vigentes."""
    return (
        not revisada.bloqueios
        and not atual.bloqueios
        and revisada.campanha == atual.campanha
        and revisada.dia == atual.dia
        and revisada.oferta == atual.oferta
        and revisada.controle == atual.controle
    )
