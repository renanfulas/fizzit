"""Conferência com a lista do provedor: a diária e a de depois de um restore do banco (ADR-53).

A lista só aponta: diferença vira exceção com alerta e nunca muda o estado sozinha. A cobrança com
diferença também volta à frente da varredura, que a lê uma a uma. Lista vazia ou incompleta não
prova que nada foi cobrado (ADR-123).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import NAMESPACE_OID, UUID, uuid5

from sqlalchemy import Connection

from contracts.conta import EmpresaRef
from contracts.pagamento import (
    Cobranca,
    CobrancaIlegivel,
    EstadoDaCobranca,
    PeriodoDeCobrancas,
)
from contracts.provedor import ConsultaIndisponivel
from core.base.api import conta_da_transacao, novo_id
from core.efeitos import api as efeitos
from core.pagamentos.dominio.modelos import (
    COM_DINHEIRO,
    Conexao,
    DestinoDaCobranca,
    MotivoDaExcecao,
    PoliticaDePagamento,
    Situacao,
)
from core.pagamentos.infra import repositorio as repo
from core.pagamentos.servicos import esquecidas
from core.pagamentos.servicos.comum import (
    MODULO,
    LerPolitica,
    abrir_excecao,
    destino_de,
    excecao_da_cobranca,
    restauracao_atual,
    utc,
)

_E = EstadoDaCobranca
_M = MotivoDaExcecao


@dataclass(frozen=True, slots=True)
class Conferencia:
    """Um período a ler na lista de um provedor. `restauracao` é nula na diária."""

    id: UUID
    destino: DestinoDaCobranca
    periodo: PeriodoDeCobrancas
    restauracao: UUID | None


@dataclass(frozen=True, slots=True)
class ListaLida:
    """`itens` nulo: a lista não veio inteira. `sem_suporte`: o provedor não lista."""

    itens: tuple[Cobranca | CobrancaIlegivel, ...] | None = field(repr=False)
    sem_suporte: bool = False


@dataclass(frozen=True, slots=True)
class RecebedoresAConfirmar:
    """O que uma pessoa confere antes de o módulo voltar a cobrar."""

    desde: datetime
    destinos: tuple[DestinoDaCobranca, ...]
    restauracoes: frozenset[UUID]


@dataclass(frozen=True, slots=True)
class PendenciasDaRestauracao:
    """O que ainda prende a conta. Só contagens."""

    listas: int
    leituras: int
    excecoes: int

    @property
    def total(self) -> int:
        return self.listas + self.leituras + self.excecoes


# --- Conferência ---------------------------------------------------------------------------------


def destinos_com_cobranca(tx: Connection) -> tuple[DestinoDaCobranca, ...]:
    """Todo provedor e recebedor em que esta conta já cobrou, mesmo que não use mais."""
    conta = conta_da_transacao(tx)
    return tuple(destino_de(conta, linha) for linha in repo.destinos(tx, conta))


def abrir_conferencia(
    tx: Connection, destino: DestinoDaCobranca, *, desde: datetime, ate: datetime
) -> Conferencia:
    """Grava o período antes da leitura, para se saber que ela não terminou."""
    conta = conta_da_transacao(tx)
    periodo = PeriodoDeCobrancas(desde=utc(desde), ate=utc(ate))
    if destino.empresa.tenant_id != conta:
        raise ValueError("destino de outra conta")
    id_ = novo_id()
    repo.inserir_conferencia(tx, conta, id_, destino, periodo.desde, periodo.ate, None)
    return Conferencia(id_, destino, periodo, None)


def ler_lista(conferencia: Conferencia, conexao: Conexao) -> ListaLida:
    """Fora de transação. Nunca levanta: o que falha é lista que não veio."""
    try:
        lista = conexao.listagem
        if lista is None or not conexao.provedor.descrever().lista_cobrancas_por_periodo:
            return ListaLida(None, sem_suporte=True)
        return ListaLida(lista.listar(conferencia.periodo))
    except ConsultaIndisponivel:
        return ListaLida(None)
    except Exception:  # noqa: BLE001 - o core não confia no conector; a mensagem é descartada
        return ListaLida(None)


def concluir_conferencia(
    tx: Connection,
    conferencia: Conferencia,
    lida: ListaLida,
    *,
    ler_politica: LerPolitica,
    agora: datetime,
) -> int | None:
    """Compara os dois lados e devolve quantas diferenças achou; `None` se a lista não veio.

    Também `None`, sem gravar nada, se a restauração desta lista já foi substituída por outra.
    """
    conta, agora = conta_da_transacao(tx), utc(agora)
    linha = repo.ler_conferencia(tx, conta, conferencia.id)
    if linha is None or linha.concluida_em is not None:
        return None
    if linha.restauracao_id is not None:
        # Travada: quem começa outra espera esta gravar, e aí herda também os casos que ela abriu.
        dona = repo.restauracao(tx, conta, linha.restauracao_id)
        if dona is None or dona.substituida_por is not None:
            return None
    destino = destino_de(conta, linha)
    c = _Comparacao(
        tx, conta, destino, ler_politica(tx, destino.empresa), agora, linha.restauracao_id
    )
    if lida.itens is None:
        if lida.sem_suporte:
            abrir_excecao(
                tx,
                destino,
                _M.PROVEDOR_SEM_LISTA,
                destino.provedor,
                agora=agora,
                politica=c.politica,
                restauracao=linha.restauracao_id,
            )
        else:
            _alertar_destino(tx, destino, "conferencia_sem_lista")
        return None
    c.comparar(lida.itens, conferencia.periodo)
    repo.reler_ja(tx, conta, sorted(c.reler), agora)
    repo.concluir_conferencia(
        tx, conta, linha.id, ate=conferencia.periodo.ate, agora=agora, provada=c.provada
    )
    return c.diferencas


class _Comparacao:
    def __init__(
        self,
        tx: Connection,
        conta: str,
        destino: DestinoDaCobranca,
        politica: PoliticaDePagamento | None,
        agora: datetime,
        restauracao: UUID | None,
    ) -> None:
        self.tx, self.conta, self.destino, self.politica = tx, conta, destino, politica
        self.agora, self.restauracao = agora, restauracao
        self.lugar = (destino.provedor, destino.recebedor)
        self.diferencas = 0
        # Todo item trouxe id e chave: o que não está na lista não existe.
        self.provada = True
        self.reler: set[UUID] = set()

    def comparar(
        self, itens: Sequence[Cobranca | CobrancaIlegivel], periodo: PeriodoDeCobrancas
    ) -> None:
        vistas: set[UUID] = set()
        chaves: dict[str, str] = {}
        for item in itens:
            linha = repo.achar_no_provedor(
                self.tx, self.conta, self.lugar, externo=item.id_externo, chave=item.chave
            )
            if linha is not None:
                vistas.add(linha.id)
            if isinstance(item, CobrancaIlegivel):
                self.ilegivel(item, linha)
                continue
            repetida = chaves.setdefault(item.chave, item.id_externo) != item.id_externo
            nossa = linha is not None and linha.id_externo == item.id_externo
            if not nossa and (repetida or (linha is not None and linha.id_externo is not None)):
                self.esquecida(_M.COBRANCA_DUPLICADA_NO_PROVEDOR, item, linha)
            elif linha is None:
                # Só o provedor conhece: um banco restaurado a perdeu.
                self.esquecida(_M.COBRANCA_SEM_PAR, item, None)
            else:
                self.estados(item, linha)
        for linha in repo.nascidas_no_periodo(
            self.tx, self.conta, self.lugar, periodo.desde, periodo.ate
        ):
            if linha.id not in vistas:
                self.da_linha(_M.COBRANCA_SEM_PAR, linha)

    def ilegivel(self, item: CobrancaIlegivel, linha: Any) -> None:
        if item.id_externo is None or item.chave is None:
            self.provada = False
        if linha is not None and linha.id_externo is None and item.id_externo is not None:
            repo.mudar_cobranca(self.tx, self.conta, linha.id, id_na_lista=item.id_externo)
        self.esquecida(_M.COBRANCA_ILEGIVEL, item, linha)

    def esquecida(
        self, motivo: MotivoDaExcecao, item: Cobranca | CobrancaIlegivel, linha: Any
    ) -> None:
        self.diferencas += 1
        if linha is not None:
            self.reler.add(linha.id)
        esquecidas.registrar(
            self.tx,
            self.destino,
            motivo,
            item,
            politica=self.politica,
            agora=self.agora,
            cobranca=None if linha is None else linha.id,
            restauracao=self.restauracao,
        )

    def estados(self, item: Cobranca, linha: Any) -> None:
        la_paga = item.valor_pago is not None
        la_devolvida = item.valor_estornado is not None
        aqui_paga = linha.situacao in COM_DINHEIRO
        aqui_devolvida = linha.situacao == Situacao.DEVOLVIDA or linha.devolvida_em_parte
        if la_paga and not aqui_paga:
            self.da_linha(_M.PAGO_SO_NO_PROVEDOR, linha)
        elif aqui_paga and not la_paga:
            self.da_linha(_M.PAGO_SO_AQUI, linha)
        if la_devolvida and (
            not aqui_devolvida
            or (item.estado is _E.ESTORNADA) != (linha.situacao == Situacao.DEVOLVIDA)
        ):
            self.da_linha(_M.DEVOLVIDO_SO_NO_PROVEDOR, linha)
        elif aqui_devolvida and la_paga and not la_devolvida:
            self.da_linha(_M.PAGO_SO_AQUI, linha)
        if linha.id_externo is None:
            repo.mudar_cobranca(self.tx, self.conta, linha.id, id_na_lista=item.id_externo)
            self.reler.add(linha.id)

    def da_linha(self, motivo: MotivoDaExcecao, linha: Any) -> None:
        self.diferencas += 1
        self.reler.add(linha.id)
        excecao_da_cobranca(
            self.tx,
            linha,
            motivo,
            agora=self.agora,
            politica=self.politica,
            restauracao=self.restauracao if motivo is _M.COBRANCA_SEM_PAR else None,
        )


def alertar_conferencia_atrasada(
    tx: Connection,
    destinos: Iterable[DestinoDaCobranca],
    *,
    agora: datetime,
    prazo: timedelta,
) -> int:
    """Alerta cada destino que nenhuma conferência inteira cobriu dentro do prazo.

    Passe os publicados junto dos de `destinos_com_cobranca`. Um alerta por destino de cada vez.
    """
    conta, agora = conta_da_transacao(tx), utc(agora)
    if prazo <= timedelta():
        raise ValueError("prazo da conferência precisa ser positivo")
    atrasados = 0
    for destino in dict.fromkeys(destinos):
        coberto = repo.conferido_ate(tx, conta, destino.provedor, destino.recebedor)
        if coberto is None or coberto < agora - prazo:
            atrasados += 1
            _alertar_destino(tx, destino, "conferencia_atrasada")
    return atrasados


def _alertar_destino(tx: Connection, destino: DestinoDaCobranca, motivo: str) -> None:
    referencia = uuid5(
        NAMESPACE_OID,
        "\x1f".join(("pagamentos", conta_da_transacao(tx), destino.provedor, destino.recebedor)),
    )
    efeitos.registrar_alerta(
        tx, modulo=MODULO, motivo=motivo, referencia=referencia, enquanto_pendente=True
    )


# --- Restauração ---------------------------------------------------------------------------------


def iniciar_restauracao(
    tx: Connection,
    destinos: Iterable[DestinoDaCobranca],
    *,
    desde: datetime,
    agora: datetime,
) -> tuple[Conferencia, ...]:
    """Chame na transação de `core.efeitos.api.iniciar_restauracao`, a cada restore.

    Toda cobrança e devolução em andamento fica em dúvida e a conta não é liberada até
    `concluir_restauracao`. `desde`: o ponto a que o banco voltou, com folga. `destinos`: todo
    recebedor usado desde esse ponto, e não só o publicado hoje; os que o banco conhece entram
    sozinhos. O que ficar de fora não é conferido e pode cobrar de novo, sem alerta.
    Devolve as listas a ler.

    Iniciada de novo antes de acabar, a nova toma o lugar da anterior e herda os destinos, o ponto
    mais antigo e os casos sem resolver: nada que a primeira ia conferir fica sem conferir. Da que
    acabou sem os recebedores confirmados ela herda o ponto e os destinos.
    """
    conta, agora, desde = conta_da_transacao(tx), utc(agora), utc(desde)
    if desde >= agora:
        raise ValueError("o ponto restaurado fica no passado")
    restauracao = restauracao_atual(tx)
    if restauracao is None:
        raise ValueError("a conta não está em restauração")
    herdadas = repo.restauracoes_em_aberto(tx, conta)
    desde = min((desde, *(utc(x.desde) for x in herdadas)))
    repo.iniciar_restauracao(tx, conta, restauracao, desde, agora)
    repo.substituir_restauracoes(tx, conta, restauracao)
    abertas = []
    deles = (destino_de(conta, x) for x in herdadas if x.provedor is not None)
    for destino in dict.fromkeys((*destinos, *destinos_com_cobranca(tx), *deles)):
        if destino.empresa.tenant_id != conta:
            raise ValueError("destino de outra conta")
        id_ = novo_id()
        repo.inserir_conferencia(tx, conta, id_, destino, desde, agora, restauracao)
        abertas.append(
            Conferencia(id_, destino, PeriodoDeCobrancas(desde=desde, ate=agora), restauracao)
        )
    if efeitos.situacao_da_restauracao(tx).em_curso:
        efeitos.prender_restauracao(tx, MODULO)
    return tuple(abertas)


def conferencias_da_restauracao(tx: Connection, *, agora: datetime) -> tuple[Conferencia, ...]:
    """As que faltam, com o período esticado até agora: o processo antigo pode ter cobrado."""
    conta, agora = conta_da_transacao(tx), utc(agora)
    restauracao = restauracao_atual(tx)
    if restauracao is None:
        return ()
    return tuple(
        Conferencia(
            linha.id,
            DestinoDaCobranca(
                linha.provedor,
                linha.recebedor,
                EmpresaRef(tenant_id=conta, id=str(linha.empresa_id)),
            ),
            PeriodoDeCobrancas(desde=linha.desde, ate=max(agora, linha.ate)),
            restauracao,
        )
        for linha in repo.conferencias_por_ler(tx, conta, restauracao)
    )


def recebedores_a_confirmar(tx: Connection) -> RecebedoresAConfirmar | None:
    """O ponto mais antigo e os recebedores conferidos desde então. `None`: nada a confirmar."""
    conta = conta_da_transacao(tx)
    linhas = repo.destinos_por_confirmar(tx, conta)
    if not linhas:
        return None
    destinos = (destino_de(conta, x) for x in linhas if x.provedor is not None)
    return RecebedoresAConfirmar(
        min(utc(x.desde) for x in linhas),
        tuple(dict.fromkeys(destinos)),
        frozenset(x.restauracao_id for x in linhas),
    )


def confirmar_recebedores(
    tx: Connection,
    visto: RecebedoresAConfirmar,
    *,
    pessoa: str,
    agora: datetime,
) -> bool:
    """A pessoa afirma que os destinos de `visto` são todos os usados desde `visto.desde`.

    `visto` é o de `recebedores_a_confirmar`, como a pessoa o leu. `False`: nada a confirmar, ou
    mudou o ponto, a lista ou a restauração. Se falta um recebedor, não confirme: inicie nova
    restauração com todos (`core.efeitos` e depois `iniciar_restauracao`).
    """
    conta, agora = conta_da_transacao(tx), utc(agora)
    atual = recebedores_a_confirmar(tx)
    if atual is None or (atual.desde, atual.restauracoes) != (visto.desde, visto.restauracoes):
        return False
    lugares = {(x.provedor, x.recebedor) for x in visto.destinos}
    if lugares != {(x.provedor, x.recebedor) for x in atual.destinos}:
        return False
    repo.confirmar_recebedores(tx, conta, atual.restauracoes, pessoa, agora)
    return True


def pendencias_da_restauracao(tx: Connection) -> PendenciasDaRestauracao:
    """O que falta para este módulo soltar a conta."""
    conta, restauracao = conta_da_transacao(tx), restauracao_atual(tx)
    if restauracao is None:
        return PendenciasDaRestauracao(0, 0, 0)
    if repo.restauracao(tx, conta, restauracao) is None:
        # Ninguém iniciou a conferência desta restauração.
        return PendenciasDaRestauracao(1, 0, 0)
    return PendenciasDaRestauracao(*repo.pendentes_da_restauracao(tx, conta, restauracao))


def concluir_restauracao(tx: Connection, *, agora: datetime) -> PendenciasDaRestauracao:
    """Solta a parte deste módulo se nada falta; senão, diz o que falta e nada muda.

    Chame antes de `core.efeitos.api.concluir_restauracao`, na mesma transação.
    """
    conta, agora = conta_da_transacao(tx), utc(agora)
    pendencias, restauracao = pendencias_da_restauracao(tx), restauracao_atual(tx)
    if restauracao is not None and not pendencias.total:
        repo.concluir_restauracao(tx, conta, restauracao, agora)
        efeitos.soltar_restauracao(tx, MODULO)
    return pendencias
