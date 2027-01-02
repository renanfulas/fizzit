"""Pedidos fictícios do ensaio. O chamador serializa as operações com a trava da loja."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from time import monotonic
from typing import Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field

from evals.packs.vendas.atendimento import Produto, Revisao

Estado = Literal["aguardando", "aceito", "recusado", "expirado"]


def _nome_exibido(nome: str, descricao: str) -> str:
    return f"{nome} ({descricao})"


class ItemDaSemana(TypedDict):
    nome: str
    qtd: int


class SemanaFila(TypedDict):
    inicio: str
    fim: str
    solicitados: int
    aguardando: int
    aceitos: int
    recusados: int
    expirados: int
    aceitos_centavos: int
    itens_aceitos: list[ItemDaSemana]


class Decisao(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    evento: str = Field(pattern=r"^[0-9a-f]{32}$")
    pedido: str = Field(pattern=r"^P-[0-9]{3,}$")
    versao: int = Field(ge=1)
    aceitar: bool


@dataclass(frozen=True)
class Pedido:
    numero: str
    criado: datetime
    ate: float
    linhas: tuple[tuple[str, int, Produto], ...]
    estado: Estado = "aguardando"
    versao: int = 1

    @property
    def total(self) -> int:
        return sum(qtd * item.centavos for _, qtd, item in self.linhas)

    def cliente(self) -> dict[str, object]:
        return {"numero": self.numero, "estado": self.estado}

    def painel(self) -> dict[str, object]:
        return {
            **self.cliente(),
            "versao": self.versao,
            "hora": self.criado.isoformat(),
            "centavos": self.total,
            "moeda": "BRL",
            "itens": [
                {
                    "nome": _nome_exibido(item.nome, item.descricao),
                    "qtd": qtd,
                    "centavos": qtd * item.centavos,
                }
                for _, qtd, item in self.linhas
            ],
        }


class Fila:
    def __init__(
        self,
        data_loja: Callable[[], datetime],
        relogio: Callable[[], float] = monotonic,
        *,
        prazo: float = 300,
    ) -> None:
        self._agora = data_loja
        self._relogio = relogio
        self._prazo = prazo
        self._pedidos: dict[str, Pedido] = {}
        self._revisoes: dict[str, str] = {}
        self._decisoes: dict[str, Decisao] = {}

    def registrar(self, revisao: Revisao) -> str:
        if revisao.chave in self._revisoes:
            return self._revisoes[revisao.chave]
        if len(self._pedidos) >= 200:
            raise ValueError("A fila de teste está cheia. Reinicie o ensaio para continuar.")
        numero = f"P-{len(self._pedidos) + 1:03d}"
        self._pedidos[numero] = Pedido(
            numero, self._agora(), self._relogio() + self._prazo, revisao.linhas
        )
        self._revisoes[revisao.chave] = numero
        return numero

    def _atual(self, numero: str) -> Pedido | None:
        pedido = self._pedidos.get(numero)
        if pedido is not None and pedido.estado == "aguardando" and self._relogio() >= pedido.ate:
            pedido = replace(pedido, estado="expirado", versao=pedido.versao + 1)
            self._pedidos[numero] = pedido
        return pedido

    def consultar(self, numero: str) -> dict[str, object] | None:
        pedido = self._atual(numero)
        return pedido.cliente() if pedido else None

    def decidir(self, decisao: Decisao, *, disponivel: Callable[[str], bool]) -> dict[str, object]:
        anterior = self._decisoes.get(decisao.evento)
        if anterior is not None and anterior != decisao:
            raise ValueError("A mesma decisão foi recebida com dados diferentes.")
        pedido = self._atual(decisao.pedido)
        if pedido is None:
            raise ValueError("Pedido não encontrado.")
        if anterior is None:
            if pedido.estado != "aguardando" or pedido.versao != decisao.versao:
                raise ValueError("O pedido mudou. Confira a situação antes de decidir.")
            if decisao.aceitar and any(not disponivel(k) for k, _, _ in pedido.linhas):
                raise ValueError("Há um item indisponível. Confira o estoque ou recuse o pedido.")
            estado: Estado = "aceito" if decisao.aceitar else "recusado"
            pedido = replace(pedido, estado=estado, versao=pedido.versao + 1)
            self._pedidos[decisao.pedido] = pedido
            self._decisoes[decisao.evento] = decisao
        return {"pedido": pedido.painel(), "repetido": anterior is not None}

    def _listar(self) -> list[Pedido]:
        return [p for k in reversed(self._pedidos) if (p := self._atual(k))]

    def _semana(self, pedidos: list[Pedido]) -> SemanaFila:
        dia = self._agora().date()
        inicio = dia - timedelta(days=dia.weekday())
        fim = inicio + timedelta(days=7)
        semana = [p for p in pedidos if inicio <= p.criado.date() < fim]
        contagem = Counter(p.estado for p in semana)
        aceitos = [p for p in semana if p.estado == "aceito"]
        # Uma troca de unidade separa as contagens. Um reajuste só muda o valor.
        itens: Counter[tuple[str, str]] = Counter()
        for pedido in aceitos:
            for _, qtd, item in pedido.linhas:
                itens[item.nome, item.descricao] += qtd
        return {
            "inicio": inicio.isoformat(),
            "fim": (fim - timedelta(days=1)).isoformat(),
            "solicitados": len(semana),
            "aguardando": contagem["aguardando"],
            "aceitos": contagem["aceito"],
            "recusados": contagem["recusado"],
            "expirados": contagem["expirado"],
            "aceitos_centavos": sum(p.total for p in aceitos),
            "itens_aceitos": [
                {"nome": _nome_exibido(nome, descricao), "qtd": qtd}
                for (nome, descricao), qtd in sorted(itens.items(), key=lambda i: (-i[1], i[0]))
            ],
        }

    def semana(self) -> SemanaFila:
        return self._semana(self._listar())

    def painel(self) -> dict[str, object]:
        pedidos = self._listar()
        return {"pedidos": [p.painel() for p in pedidos], "semana": self._semana(pedidos)}
