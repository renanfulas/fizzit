"""Apuração fictícia por atribuição inicial, sem acesso a dados operacionais."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from typing import Literal

from .publico import Loja, Revisao


def _utc(instante: datetime) -> datetime:
    if instante.utcoffset() is None:
        raise ValueError("Os instantes da amostra precisam de fuso explícito.")
    return instante.astimezone(UTC)


@dataclass(frozen=True)
class Janela:
    inicio: datetime
    fim: datetime
    fechamento: datetime

    def __post_init__(self) -> None:
        for campo in ("inicio", "fim", "fechamento"):
            object.__setattr__(self, campo, _utc(getattr(self, campo)))
        if not self.inicio < self.fim <= self.fechamento:
            raise ValueError("Confira a janela de compra e o fechamento de estornos.")


@dataclass(frozen=True)
class Cobertura:
    pedidos_ate: datetime
    mensagens_ate: datetime
    estornos_ate: datetime

    def __post_init__(self) -> None:
        for campo in ("pedidos_ate", "mensagens_ate", "estornos_ate"):
            object.__setattr__(self, campo, _utc(getattr(self, campo)))


@dataclass(frozen=True)
class Experimento:
    revisao: Revisao
    janela: Janela
    minimo_por_grupo: int

    def __post_init__(self) -> None:
        oferta = set(self.revisao.oferta)
        controle = set(self.revisao.controle)
        if (
            self.revisao.bloqueios
            or not oferta
            or not controle
            or oferta & controle
            or len(oferta) != len(self.revisao.oferta)
            or len(controle) != len(self.revisao.controle)
            or self.minimo_por_grupo <= 0
        ):
            raise ValueError("O experimento precisa de uma revisão válida e dois grupos disjuntos.")


@dataclass(frozen=True)
class Fato:
    loja: Loja
    origem: str
    instante: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "instante", _utc(self.instante))


@dataclass(frozen=True)
class Venda(Fato):
    contato: str
    produto: str
    recebido: int
    custo: int

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.recebido <= 0 or self.custo < 0:
            raise ValueError("Uma venda paga precisa de recebimento positivo e custo conhecido.")


@dataclass(frozen=True)
class Estorno(Fato):
    venda: str
    valor: int

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.valor <= 0:
            raise ValueError("O estorno precisa de valor positivo.")


@dataclass(frozen=True)
class Mensagem(Fato):
    experimento: str
    contato: str
    estado: Literal["entregue", "falhou"]
    custo: int

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.custo < 0:
            raise ValueError("A mensagem precisa de custo não negativo.")


@dataclass(frozen=True)
class Grupo:
    pessoas: int
    recompraram: int
    entregues: int
    falharam: int
    recebido: int
    custo_produto: int
    estornado: int
    custo_mensagens: int

    @property
    def taxa(self) -> Fraction:
        return Fraction(self.recompraram, self.pessoas)

    @property
    def margem_por_pessoa(self) -> Fraction:
        return Fraction(
            self.recebido - self.estornado - self.custo_produto - self.custo_mensagens,
            self.pessoas,
        )


@dataclass(frozen=True)
class Comparacao:
    oferta: Grupo
    controle: Grupo
    moeda: Literal["BRL"] = "BRL"

    @property
    def ganho_recompra(self) -> Fraction:
        return self.oferta.taxa - self.controle.taxa

    @property
    def ganho_margem(self) -> Fraction:
        return self.oferta.margem_por_pessoa - self.controle.margem_por_pessoa


@dataclass(frozen=True)
class Apuracao:
    comparacao: Comparacao | None
    pendencias: tuple[str, ...] = ()


def _unicos[T: Fato](fatos: Iterable[T]) -> dict[str, T]:
    unicos: dict[str, T] = {}
    for fato in fatos:
        if unicos.setdefault(fato.origem, fato) != fato:
            raise ValueError("A mesma origem tem fatos diferentes dentro do recorte.")
    return unicos


def _grupo(
    pessoas: tuple[str, ...],
    vendas: dict[str, Venda],
    estornos: Counter[str],
    mensagens: dict[str, Mensagem],
) -> Grupo:
    ids = set(pessoas)
    compraram = set()
    recebido = custo_produto = estornado = 0
    for origem, venda in vendas.items():
        if venda.contato not in ids:
            continue
        recebido += venda.recebido
        custo_produto += venda.custo
        estornado += estornos[origem]
        if estornos[origem] < venda.recebido:
            compraram.add(venda.contato)
    envios = [mensagens[id_contato] for id_contato in pessoas if id_contato in mensagens]
    return Grupo(
        pessoas=len(pessoas),
        recompraram=len(compraram),
        entregues=sum(msg.estado == "entregue" for msg in envios),
        falharam=sum(msg.estado == "falhou" for msg in envios),
        recebido=recebido,
        custo_produto=custo_produto,
        estornado=estornado,
        custo_mensagens=sum(msg.custo for msg in envios),
    )


def apurar(
    experimento: Experimento,
    cobertura: Cobertura,
    vendas: tuple[Venda, ...],
    estornos: tuple[Estorno, ...],
    mensagens: tuple[Mensagem, ...],
) -> Apuracao:
    janela = experimento.janela
    revisao = experimento.revisao
    campanha = revisao.campanha
    pendencias = []
    if min(cobertura.pedidos_ate, cobertura.mensagens_ate) < janela.fim:
        pendencias.append("Faltam pedidos ou mensagens na janela de compra.")
    if cobertura.estornos_ate < janela.fechamento:
        pendencias.append("A janela de estornos ainda não foi conciliada.")
    if min(len(revisao.oferta), len(revisao.controle)) < experimento.minimo_por_grupo:
        pendencias.append("Pelo menos um grupo está abaixo da amostra declarada.")
    if pendencias:
        return Apuracao(None, tuple(pendencias))

    pessoas = set(revisao.oferta + revisao.controle)
    vendas_unicas = _unicos(
        venda
        for venda in vendas
        if venda.loja == campanha.loja
        and venda.produto == campanha.produto
        and venda.contato in pessoas
        and janela.inicio <= venda.instante < janela.fim
    )
    devolucoes = _unicos(
        estorno
        for estorno in estornos
        if estorno.loja == campanha.loja
        and estorno.venda in vendas_unicas
        and estorno.instante < janela.fechamento
    )
    abatimentos: Counter[str] = Counter()
    for estorno in devolucoes.values():
        venda = vendas_unicas[estorno.venda]
        abatimentos[estorno.venda] += estorno.valor
        if estorno.instante < venda.instante or abatimentos[estorno.venda] > venda.recebido:
            raise ValueError("A devolução é anterior à venda ou supera o valor recebido.")

    envios = _unicos(
        msg
        for msg in mensagens
        if msg.loja == campanha.loja
        and msg.experimento == campanha.experimento
        and msg.instante < janela.fim
    )
    por_contato: dict[str, Mensagem] = {}
    alvos = set(revisao.oferta)
    for msg in envios.values():
        if msg.instante < janela.inicio:
            raise ValueError("A mensagem do experimento saiu antes de abrir a janela.")
        if msg.contato not in alvos:
            raise ValueError("Houve mensagem fora do grupo que podia receber a oferta.")
        if msg.contato in por_contato:
            raise ValueError("Mais de uma mensagem por pessoa neste ensaio de oferta única.")
        por_contato[msg.contato] = msg

    return Apuracao(
        Comparacao(
            _grupo(revisao.oferta, vendas_unicas, abatimentos, por_contato),
            _grupo(revisao.controle, vendas_unicas, abatimentos, por_contato),
        )
    )
