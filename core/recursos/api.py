"""Interface pública do módulo `recursos`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Estoque por local e reserva atômica ligada à revisão do pedido (ADR-20, ADR-51). Toda função recebe
a transação aberta pelo ponto de entrada e nunca confirma, desfaz nem abre outra (ADR-82).
Recusa esperada é valor de retorno (`ReservaNegada`, `RecursoMudou`); exceção é uso errado.

O módulo não lê catálogo, pedido nem cobrança: quem chama registra aqui a abertura e o desfecho da
cobrança, na mesma transação em que muda o próprio estado. Referência de outra conta levanta
`ContaDivergente`. `agora` e `expira_em` vêm de quem chama, com fuso; nenhum prazo tem valor padrão.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError

from contracts.catalogo import AutorDaPublicacao
from contracts.conta import ContaDivergente, IdOpaco, LojaRef
from contracts.pedido import LIMITE_DE_LINHAS, ItemPedido, NumeroDaRevisao, PedidoRef
from core.base.api import conta_da_transacao, novo_id
from core.observabilidade.api import iniciar_span
from core.organizacao.api import locais_estoque_da_loja
from core.recursos.dominio.recurso import (
    Controle,
    LinhaReservada,
    PorDisponibilidade,
    PorQuantidade,
    Recurso,
    SemControle,
    alocar,
)
from core.recursos.dominio.reserva import (
    REPETIDA,
    Conferencia,
    DesfechoDaCobranca,
    EstadoDaReserva,
    MotivoDaLiberacao,
    MotivoDaRecusa,
    Reserva,
    SituacaoDaCobranca,
    conferir_abertura,
    conferir_consumo,
    conferir_encerramento,
    conferir_liberacao,
)
from core.recursos.infra import repositorio

__all__ = [
    "Controle",
    "DesfechoDaCobranca",
    "EstadoDaReserva",
    "LinhaReservada",
    "LocalDesconhecido",
    "MotivoDaLiberacao",
    "MotivoDaRecusa",
    "PorDisponibilidade",
    "PorQuantidade",
    "Recurso",
    "RecursoMudou",
    "Reserva",
    "ReservaAplicada",
    "ReservaDivergente",
    "ReservaNegada",
    "SemControle",
    "SituacaoDaCobranca",
    "abrir_cobranca",
    "conferir_saldo_da_reserva",
    "consumir",
    "encerrar_cobranca",
    "gravar_recurso",
    "ler_recurso",
    "ler_reserva",
    "liberar",
    "reservar",
    "vencidas",
]

_ID: TypeAdapter[str] = TypeAdapter(IdOpaco)
_REVISAO: TypeAdapter[int] = TypeAdapter(NumeroDaRevisao)


class LocalDesconhecido(Exception):
    """O local de estoque não existe na conta. A transação de quem chama precisa ser desfeita."""


class ReservaDivergente(Exception):
    """A revisão já está reservada com outros itens ou outra loja; revisão não muda de conteúdo."""


@dataclass(frozen=True, slots=True)
class RecursoMudou:
    """Nada foi gravado: a versão de agora é `atual` (`None`: o recurso não existe)."""

    atual: int | None


@dataclass(frozen=True, slots=True)
class ReservaAplicada:
    """A reserva como ficou. `repetida`: já estava assim, e nada foi feito de novo."""

    reserva: Reserva
    repetida: bool


@dataclass(frozen=True, slots=True)
class ReservaNegada:
    """Nada mudou. `itens`: os que faltam, só com `indisponivel`."""

    motivo: MotivoDaRecusa
    itens: tuple[str, ...] = ()


# --- Recursos ------------------------------------------------------------------------------------


def gravar_recurso(
    tx: Connection,
    local: uuid.UUID,
    item: str,
    controle: Controle,
    *,
    esperada: int | None,
    autor: AutorDaPublicacao,
) -> Recurso | RecursoMudou:
    """Cadastra o item no local (`esperada` nula) ou troca o controle dele, com trilha.

    A versão também avança quando uma reserva é consumida: contagem feita antes da saída recebe
    `RecursoMudou`. Contagem menor que o reservado é aceita e aparece em `Recurso.falta`; quem
    chama avisa a equipe. Autorizar é de quem chama. Levanta `LocalDesconhecido`.
    """
    conta, item = conta_da_transacao(tx), _validar(_ID, item)
    try:
        gravado = repositorio.gravar_controle(
            tx, conta, local, item, controle, esperada=esperada, autor=autor
        )
    except IntegrityError:
        # Item, controle e autor já vêm validados: só a chave estrangeira do local pode falhar.
        raise LocalDesconhecido("local de estoque desconhecido") from None
    if gravado is not None:
        return gravado
    atual = repositorio.ler_recurso(tx, conta, local, item)
    return RecursoMudou(atual=None if atual is None else atual.versao)


def ler_recurso(tx: Connection, local: uuid.UUID, item: str) -> Recurso | None:
    """O item no local, com o reservado e a versão de agora."""
    return repositorio.ler_recurso(tx, conta_da_transacao(tx), local, item)


# --- Reserva -------------------------------------------------------------------------------------


def reservar(
    tx: Connection,
    loja: LojaRef,
    pedido: PedidoRef,
    revisao: int,
    itens: Sequence[ItemPedido],
    *,
    expira_em: datetime,
    agora: datetime,
) -> ReservaAplicada | ReservaNegada:
    """Reserva todos os itens da revisão nos locais da loja, ou nenhum.

    A última unidade é de quem trava primeiro; a outra transação espera e recebe `indisponivel`.
    Um pedido tem no máximo uma reserva ativa; depois de consumida, nenhuma revisão dele reserva de
    novo (`encerrada`). Repetir a mesma revisão devolve a que existe, sem renovar o prazo; depois de
    liberada, reservar de novo cria outra (pagamento tardio, ADR-51).
    Levanta `ReservaDivergente` e `ValueError` (prazo sem fuso ou já vencido, item repetido).
    """
    conta = _conta(tx, loja.tenant_id, pedido.tenant_id)
    revisao = _validar(_REVISAO, revisao)
    _conferir_prazo(expira_em, agora)
    if not 1 <= len(itens) <= LIMITE_DE_LINHAS or len({i.item for i in itens}) != len(itens):
        raise ValueError(f"reserve de 1 a {LIMITE_DE_LINHAS} itens, sem repetir")
    with iniciar_span(
        "recursos.reservar",
        {"fizzit.modulo": "recursos", "fizzit.tenant": conta, "fizzit.itens": len(itens)},
    ) as span:
        loja_id = _id_do_cadastro(loja.id)
        vigente = repositorio.ler_vigente(tx, conta, pedido.id, travar=True)
        recursos: list[Recurso] = []
        if vigente is None and loja_id is not None:
            locais = locais_estoque_da_loja(tx, loja_id)
            recursos = repositorio.travar_recursos(tx, conta, locais, [i.item for i in itens])
            # De novo: a mesma confirmação pode ter terminado enquanto esta esperava a trava.
            vigente = repositorio.ler_vigente(tx, conta, pedido.id)
        linhas, faltam = alocar(itens, recursos)
        if vigente is None and (faltam or loja_id is None):
            span.definir_atributos({"fizzit.resultado": "recusado", "fizzit.motivo": "sem_estoque"})
            return ReservaNegada(MotivoDaRecusa.INDISPONIVEL, faltam)
        while vigente is None and loja_id is not None:
            criada = repositorio.inserir_reserva(
                tx,
                conta,
                ident=novo_id(),
                pedido=pedido.id,
                revisao=revisao,
                loja=loja_id,
                criada_em=agora,
                expira_em=expira_em,
                linhas=linhas,
            )
            vigente = repositorio.ler_vigente(tx, conta, pedido.id)
            if criada:
                repositorio.somar_reservado(tx, conta, linhas)
                span.definir_atributos({"fizzit.resultado": "ok"})
                return ReservaAplicada(_exigir(vigente), repetida=False)
            # Outra revisão, sem item em comum, ganhou o pedido. Se já foi solta, tenta de novo.
        resposta = _repetir(_exigir(vigente), loja_id, revisao, itens)
        repetida = isinstance(resposta, ReservaAplicada)
        span.definir_atributos({"fizzit.resultado": "repetido" if repetida else "recusado"})
        return resposta


def ler_reserva(tx: Connection, pedido: PedidoRef, revisao: int) -> Reserva | None:
    """A reserva ativa da revisão ou, sem ela, a última encerrada."""
    return repositorio.ler_da_revisao(tx, _conta(tx, pedido.tenant_id), pedido.id, revisao)


def abrir_cobranca(
    tx: Connection,
    pedido: PedidoRef,
    revisao: int,
    cobranca: str,
    *,
    expira_em: datetime,
    agora: datetime,
) -> ReservaAplicada | ReservaNegada:
    """Prende a reserva à cobrança, que passa a valer até `expira_em` (o prazo do pagamento).

    Chame na transação que grava a intenção de cobrar na outbox, antes de qualquer chamada ao
    provedor. A partir daí nada libera a reserva até `encerrar_cobranca`.
    """
    cobranca = _validar(_ID, cobranca)
    _conferir_prazo(expira_em, agora)

    def abrir(conta: str, r: Reserva) -> None:
        repositorio.gravar_cobranca(tx, conta, r.id, SituacaoDaCobranca.ABERTA, cobranca, expira_em)

    return _mudar(tx, pedido, revisao, lambda r: conferir_abertura(r, cobranca, agora), abrir)


def encerrar_cobranca(
    tx: Connection, pedido: PedidoRef, revisao: int, cobranca: str, desfecho: DesfechoDaCobranca
) -> ReservaAplicada | ReservaNegada:
    """Registra o que a consulta ao provedor provou; não libera nem consome nada.

    Tempo esgotado e resultado desconhecido não são desfecho: a cobrança segue aberta (ADR-51).
    """
    cobranca = _validar(_ID, cobranca)

    def encerrar(conta: str, r: Reserva) -> None:
        situacao = SituacaoDaCobranca(desfecho.value)
        repositorio.gravar_cobranca(tx, conta, r.id, situacao, cobranca, r.expira_em)

    return _mudar(
        tx, pedido, revisao, lambda r: conferir_encerramento(r, cobranca, desfecho), encerrar
    )


def liberar(
    tx: Connection, pedido: PedidoRef, revisao: int, motivo: MotivoDaLiberacao, *, agora: datetime
) -> ReservaAplicada | ReservaNegada:
    """Devolve o recurso, menos com cobrança aberta (ADR-51).

    `vencimento` também exige o prazo passado. Reserva paga só sai por `cancelamento`.
    """
    _exigir_fuso(agora)

    def soltar(conta: str, r: Reserva) -> None:
        repositorio.encerrar_reserva(tx, conta, r.id, EstadoDaReserva.LIBERADA, motivo, agora)
        repositorio.devolver(tx, conta, r.linhas)

    return _mudar(tx, pedido, revisao, lambda r: conferir_liberacao(r, motivo, agora), soltar)


def consumir(
    tx: Connection, pedido: PedidoRef, revisao: int, *, agora: datetime
) -> ReservaAplicada | ReservaNegada:
    """Baixa o recurso do saldo: o pedido começou a ser feito.

    Não autoriza preparo: estado, aceite e pagamento são do kernel, na mesma transação (ADR-90).
    """
    _exigir_fuso(agora)

    def baixar(conta: str, r: Reserva) -> None:
        repositorio.encerrar_reserva(tx, conta, r.id, EstadoDaReserva.CONSUMIDA, None, agora)
        repositorio.baixar(tx, conta, r.linhas)

    return _mudar(tx, pedido, revisao, conferir_consumo, baixar)


def conferir_saldo_da_reserva(
    tx: Connection, pedido: PedidoRef, revisao: int
) -> ReservaAplicada | ReservaNegada:
    """Confere o saldo físico nos locais da reserva ativa e segura as travas até o fim da tx.

    A quantidade já reservada para este pedido não precisa caber no saldo livre para venda.
    """
    conta = _conta(tx, pedido.tenant_id)
    reserva = repositorio.travar_da_revisao(tx, conta, pedido.id, revisao)
    if reserva is None:
        return ReservaNegada(MotivoDaRecusa.SEM_RESERVA)
    if reserva.estado is not EstadoDaReserva.ATIVA:
        return ReservaNegada(MotivoDaRecusa.ENCERRADA)
    linhas = reserva.linhas
    recursos = repositorio.travar_recursos(
        tx, conta, tuple({linha.local for linha in linhas}), tuple(linha.item for linha in linhas)
    )
    por_local = {(recurso.local, recurso.item): recurso.controle for recurso in recursos}
    faltam = tuple(
        linha.item
        for linha in linhas
        if not _cobre_reserva(por_local.get((linha.local, linha.item)), linha.quantidade)
    )
    if faltam:
        return ReservaNegada(MotivoDaRecusa.INDISPONIVEL, faltam)
    return ReservaAplicada(reserva, repetida=False)


def _cobre_reserva(controle: Controle | None, quantidade: int) -> bool:
    match controle:
        case PorQuantidade(saldo=saldo):
            return saldo >= quantidade
        case PorDisponibilidade(esgotado=esgotado):
            return not esgotado
        case _:
            return isinstance(controle, SemControle)


def vencidas(
    tx: Connection, *, agora: datetime, limite: int, apos: Reserva | None = None
) -> list[Reserva]:
    """Reservas ativas e não pagas que passaram do prazo, da mais antiga à mais nova.

    Só lê. As de cobrança `aberta` precisam de reconciliação antes de `liberar`; `apos` continua
    depois da última lida, para que elas não escondam as outras.
    """
    _exigir_fuso(agora)
    if limite < 1:
        raise ValueError("limite precisa ser positivo")
    return repositorio.ler_vencidas(tx, conta_da_transacao(tx), agora, limite, apos)


# --- Apoio ---------------------------------------------------------------------------------------


def _mudar(
    tx: Connection,
    pedido: PedidoRef,
    revisao: int,
    conferir: Callable[[Reserva], Conferencia],
    aplicar: Callable[[str, Reserva], None],
) -> ReservaAplicada | ReservaNegada:
    """Trava a reserva da revisão, confere e aplica."""
    conta = _conta(tx, pedido.tenant_id)
    reserva = repositorio.travar_da_revisao(tx, conta, pedido.id, revisao)
    if reserva is None:
        return ReservaNegada(MotivoDaRecusa.SEM_RESERVA)
    resposta = conferir(reserva)
    if isinstance(resposta, MotivoDaRecusa):
        return ReservaNegada(resposta)
    if resposta is REPETIDA:
        return ReservaAplicada(reserva, repetida=True)
    aplicar(conta, reserva)
    depois = repositorio.ler_por_id(tx, conta, reserva.id)
    return ReservaAplicada(_exigir(depois), repetida=False)


def _repetir(
    vigente: Reserva, loja: uuid.UUID | None, revisao: int, itens: Sequence[ItemPedido]
) -> ReservaAplicada | ReservaNegada:
    if vigente.estado is EstadoDaReserva.CONSUMIDA:
        return ReservaNegada(MotivoDaRecusa.ENCERRADA)
    if vigente.revisao != revisao:
        return ReservaNegada(MotivoDaRecusa.OUTRA_REVISAO)
    pedidos = {i.item: i.quantidade for i in itens}
    if vigente.loja != loja or {x.item: x.quantidade for x in vigente.linhas} != pedidos:
        raise ReservaDivergente("revisão já reservada com outro conteúdo")
    return ReservaAplicada(vigente, repetida=True)


def _exigir(reserva: Reserva | None) -> Reserva:
    if reserva is None:
        raise RuntimeError("reserva sumiu na própria transação")
    return reserva


def _conta(tx: Connection, *referencias: str) -> str:
    conta = conta_da_transacao(tx)
    for referencia in referencias:
        if referencia != conta:
            raise ContaDivergente(conta, referencia)
    return conta


def _id_do_cadastro(valor: str) -> uuid.UUID | None:
    """Só a forma canônica: dois textos diferentes nunca dão a mesma loja."""
    try:
        ident = uuid.UUID(valor)
    except ValueError:
        return None
    return ident if str(ident) == valor else None


def _validar[T](tipo: TypeAdapter[T], valor: T) -> T:
    try:
        return tipo.validate_python(valor)
    except ValidationError:
        raise ValueError("valor fora do formato do contrato") from None


def _exigir_fuso(instante: datetime) -> None:
    if instante.utcoffset() is None:
        raise ValueError("instante sem fuso")


def _conferir_prazo(expira_em: datetime, agora: datetime) -> None:
    _exigir_fuso(expira_em)
    _exigir_fuso(agora)
    if expira_em <= agora:
        raise ValueError("prazo já vencido")
