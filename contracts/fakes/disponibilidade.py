"""Fake da disponibilidade v1 e casos de contrato compartilhados. Contrato: disponibilidade v1.

- ``DisponibilidadeFalsa``: core em memória, com ``comandos`` e ``consulta`` em objetos separados.
- ``casos_de_contrato``: para quem implementa as duas portas (core). Recebem uma
  ``ImplementacaoDeDisponibilidade``, que soma às portas os ganchos do ensaio, já cadastrada como
  ``cenario_ficticio()`` descreve.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from contracts.catalogo import Disponibilidade, EscopoDoCatalogo, ItemDeCatalogo
from contracts.conta import LojaRef, MarcaRef, TenantContext
from contracts.disponibilidade import (
    AcaoDeDisponibilidade,
    AjusteAMao,
    AlteracaoAplicada,
    AlteracaoNegada,
    AppDeVenda,
    ChaveDePropostaReutilizada,
    ComandoDeDisponibilidade,
    ComandosDeDisponibilidade,
    ConsultaDeDisponibilidade,
    ItemAgora,
    ItemDaRevisao,
    ItemPausado,
    MotivoDaRecusaDaAlteracao,
    PausasDaLoja,
    PedidoDeAlteracao,
    ReciboDaAlteracao,
    RevisaoDaAlteracao,
    RevisaoProposta,
    SituacaoAqui,
    ViaDaConfirmacao,
)
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.catalogo import escopo_ficticio, item_ficticio

_A, _M, _S = AcaoDeDisponibilidade, MotivoDaRecusaDaAlteracao, SituacaoAqui
_VALIDADE = timedelta(minutes=10)
"""Validade das listas no ensaio; não é sugestão para loja."""


@dataclass(frozen=True, slots=True)
class CenarioDeDisponibilidade:
    """O que a implementação sob teste precisa ter cadastrado.

    Os quatro escopos com catálogo vendem os dois ``itens``, disponíveis, nos dois ``apps``:
    ``escopo``, ``outra_marca`` (a mesma loja por outra marca), ``outra_loja`` e ``outra_conta``.
    ``sem_catalogo`` é uma loja sem nada publicado. ``gerente`` e ``outro_gerente`` têm crachá de
    gerente em todas as lojas (na outra conta, com o mesmo id: só a conta os separa).
    ``gerente_local`` só na loja de ``escopo``. ``gerente_de_marca`` só na marca de ``escopo``, que
    opera todas essas lojas. ``atendente`` tem crachá de atendente, que não
    pausa. As lojas publicam uma validade de lista de dez minutos.
    """

    escopo: EscopoDoCatalogo
    outra_loja: EscopoDoCatalogo
    outra_conta: EscopoDoCatalogo
    outra_marca: EscopoDoCatalogo
    sem_catalogo: EscopoDoCatalogo
    itens: tuple[ItemDeCatalogo, ItemDeCatalogo]
    apps: tuple[AppDeVenda, AppDeVenda]
    gerente: str
    outro_gerente: str
    atendente: str
    gerente_local: str
    gerente_de_marca: str
    inicio: datetime

    @property
    def escopos(self) -> tuple[EscopoDoCatalogo, ...]:
        """Os que têm catálogo publicado."""
        return (self.escopo, self.outra_marca, self.outra_loja, self.outra_conta)

    def conta(self, escopo: EscopoDoCatalogo) -> TenantContext:
        return TenantContext(tenant_id=escopo.tenant_id, fuso_horario="America/Sao_Paulo")


def cenario_ficticio() -> CenarioDeDisponibilidade:
    """Cenário inventado; quem usa banco cadastra o equivalente com os próprios ids."""
    return CenarioDeDisponibilidade(
        escopo=escopo_ficticio(),
        outra_loja=escopo_ficticio(loja="loja-sul"),
        outra_conta=escopo_ficticio("conta-bbbbbbbbbbbbbbbbr"),
        outra_marca=escopo_ficticio(marca="marca-0002"),
        sem_catalogo=escopo_ficticio(loja="loja-leste"),
        itens=(
            item_ficticio("M", "Milkshake de morango", 1800),
            item_ficticio("P", "Torta de paçoca", 1500),
        ),
        apps=(AppDeVenda(id="app-um", nome="App Um"), AppDeVenda(id="app-dois", nome="App Dois")),
        gerente="pessoa-0001",
        outro_gerente="pessoa-0002",
        atendente="pessoa-0003",
        gerente_local="pessoa-0004",
        gerente_de_marca="pessoa-0005",
        inicio=datetime(2027, 1, 15, 12, 0, tzinfo=UTC),
    )


@dataclass
class _Lista:
    revisao: RevisaoDaAlteracao
    recibo: ReciboDaAlteracao | None = None
    enviada_em: datetime | None = None


@dataclass
class _Estado:
    catalogo: dict[EscopoDoCatalogo, dict[str, ItemDeCatalogo]]
    apps: tuple[AppDeVenda, ...]
    gestores: set[tuple[LojaRef, str]]
    agora: datetime
    configurada: bool = True
    revogados: set[str] = field(default_factory=set)
    so_da_marca: dict[str, MarcaRef] = field(default_factory=dict)
    listas: dict[tuple[EscopoDoCatalogo, int], _Lista] = field(default_factory=dict)
    vigente: dict[tuple[EscopoDoCatalogo, str], int] = field(default_factory=dict)
    chaves: dict[tuple[str, str], tuple[PedidoDeAlteracao, int]] = field(default_factory=dict)
    pausas: dict[EscopoDoCatalogo, dict[str, ItemPausado]] = field(default_factory=dict)
    versoes: dict[EscopoDoCatalogo, int] = field(default_factory=dict)
    recibos: list[ReciboDaAlteracao] = field(default_factory=list)
    trava: threading.Lock = field(default_factory=threading.Lock)

    def pode(self, escopo: EscopoDoCatalogo, pessoa: str) -> bool:
        na_marca = self.so_da_marca.get(pessoa, escopo.marca) == escopo.marca
        return na_marca and (escopo.loja, pessoa) in self.gestores and pessoa not in self.revogados

    def enviada(self, lista: _Lista, ate: datetime) -> bool:
        return lista.enviada_em is not None and lista.enviada_em < ate

    def situacao(self, escopo: EscopoDoCatalogo, item: str) -> SituacaoAqui:
        if item in self.pausas.get(escopo, {}):
            return _S.PAUSADO
        publicado = self.catalogo.get(escopo, {}).get(item)
        if publicado is None:
            return _S.FORA_DO_CATALOGO
        if publicado.disponibilidade is Disponibilidade.ESGOTADO:
            return _S.ESGOTADO_NO_CATALOGO
        return _S.DISPONIVEL

    def aplicada(self, lista: _Lista, *, repetido: bool) -> AlteracaoAplicada:
        recibo = lista.recibo
        assert recibo is not None
        escopo = recibo.escopo
        agora = tuple(
            ItemAgora(**item.model_dump(), situacao=self.situacao(escopo, item.item))
            for item in lista.revisao.itens
        )
        alvo = _S.PAUSADO if recibo.acao is _A.PAUSAR else _S.DISPONIVEL
        pendentes = tuple(i.item for i in agora if i.situacao is alvo)
        ajustes = (
            tuple(AjusteAMao(app=app, itens=pendentes) for app in lista.revisao.apps)
            if pendentes
            else ()
        )
        return AlteracaoAplicada(
            recibo=recibo, agora=agora, ajustes_a_mao=ajustes, repetido=repetido
        )

    def mudar(self, comando: ComandoDeDisponibilidade, lista: _Lista) -> int:
        """Aplica a lista às pausas e devolve a versão nova."""
        pausas = self.pausas.setdefault(comando.escopo, {})
        for item in lista.revisao.itens:
            if comando.acao is _A.VOLTAR:
                pausas.pop(item.item, None)
            else:
                pausas.setdefault(
                    item.item,
                    ItemPausado(
                        **item.model_dump(), pausado_por=comando.pessoa, pausado_em=self.agora
                    ),
                )
        self.versoes[comando.escopo] = self.versoes.get(comando.escopo, 0) + 1
        return self.versoes[comando.escopo]


class _ComandosFalsos:
    def __init__(self, estado: _Estado) -> None:
        self._estado = estado

    def propor(self, pedido: PedidoDeAlteracao) -> RevisaoProposta | AlteracaoNegada:
        e = self._estado
        with e.trava:
            if not e.pode(pedido.escopo, pedido.pessoa):
                return AlteracaoNegada(motivo=_M.NAO_AUTORIZADO)
            chave = (pedido.escopo.tenant_id, pedido.chave)
            if (antigo := e.chaves.get(chave)) is not None:
                anterior, numero = antigo
                if anterior != pedido:
                    raise ChaveDePropostaReutilizada("chave usada com outro pedido")
                return RevisaoProposta(
                    revisao=e.listas[(pedido.escopo, numero)].revisao, repetido=True
                )
            if not e.configurada:
                return AlteracaoNegada(motivo=_M.CONFIGURACAO_AUSENTE)
            publicado = e.catalogo.get(pedido.escopo)
            if publicado is None:
                return AlteracaoNegada(motivo=_M.SEM_CATALOGO)
            pausados = e.pausas.get(pedido.escopo, {})
            fora = tuple(i for i in pedido.itens if i not in publicado and i not in pausados)
            if fora:
                return AlteracaoNegada(motivo=_M.ITEM_DESCONHECIDO, itens=fora)
            numero = 1 + sum(1 for escopo, _ in e.listas if escopo == pedido.escopo)
            textos = {i: publicado.get(i) or pausados[i] for i in pedido.itens}
            revisao = RevisaoDaAlteracao(
                escopo=pedido.escopo,
                pessoa=pedido.pessoa,
                revisao=numero,
                acao=pedido.acao,
                itens=tuple(
                    ItemDaRevisao(item=i, nome=t.nome, grupo=t.grupo, variacao=t.variacao)
                    for i, t in textos.items()
                ),
                apps=e.apps,
                versao_esperada=e.versoes.get(pedido.escopo, 0),
                criada_em=e.agora,
                valida_ate=e.agora + _VALIDADE,
            )
            e.listas[(pedido.escopo, numero)] = _Lista(revisao)
            e.vigente[(pedido.escopo, pedido.pessoa)] = numero
            e.chaves[chave] = (pedido, numero)
            return RevisaoProposta(revisao=revisao, repetido=False)

    def confirmar(self, comando: ComandoDeDisponibilidade) -> AlteracaoAplicada | AlteracaoNegada:
        e = self._estado
        with e.trava:
            if not e.pode(comando.escopo, comando.pessoa):
                return AlteracaoNegada(motivo=_M.NAO_AUTORIZADO)
            lista = e.listas.get((comando.escopo, comando.revisao))
            if lista is None or lista.revisao.pessoa != comando.pessoa:
                return AlteracaoNegada(motivo=_M.NAO_ENCONTRADA)
            revisao = lista.revisao
            if (
                comando.acao is not revisao.acao
                or set(comando.itens) != {i.item for i in revisao.itens}
                or comando.versao_esperada != revisao.versao_esperada
                or comando.valida_ate > revisao.valida_ate
            ):
                return AlteracaoNegada(motivo=_M.COMANDO_DIVERGENTE)
            if lista.recibo is not None:
                return e.aplicada(lista, repetido=True)
            if e.vigente.get((comando.escopo, comando.pessoa)) != comando.revisao:
                return AlteracaoNegada(motivo=_M.REVISAO_OBSOLETA)
            if comando.dita_em is not None and not e.enviada(lista, comando.dita_em):
                return AlteracaoNegada(motivo=_M.LISTA_NAO_MOSTRADA)
            if e.agora >= comando.valida_ate:
                return AlteracaoNegada(motivo=_M.VENCIDA)
            if e.versoes.get(comando.escopo, 0) != revisao.versao_esperada:
                return AlteracaoNegada(motivo=_M.VERSAO_OBSOLETA)
            versao = e.mudar(comando, lista)
            lista.recibo = ReciboDaAlteracao(
                escopo=comando.escopo,
                pessoa=comando.pessoa,
                revisao=comando.revisao,
                acao=comando.acao,
                itens=tuple(i.item for i in revisao.itens),
                via=comando.via,
                versao=versao,
                aplicado_em=e.agora,
            )
            e.recibos.append(lista.recibo)
            return e.aplicada(lista, repetido=False)


class _ConsultaFalsa:
    def __init__(self, estado: _Estado) -> None:
        self._estado = estado

    def pausas(self, escopo: EscopoDoCatalogo) -> PausasDaLoja:
        e = self._estado
        with e.trava:
            return PausasDaLoja(
                escopo=escopo,
                versao=e.versoes.get(escopo, 0),
                itens=tuple(e.pausas.get(escopo, {}).values()),
            )

    def pendentes(self, conta: TenantContext, pessoa: str) -> Sequence[RevisaoDaAlteracao]:
        e = self._estado
        with e.trava:
            listas = (
                e.listas[(escopo, numero)]
                for (escopo, de_quem), numero in e.vigente.items()
                if de_quem == pessoa and escopo.tenant_id == conta.tenant_id
            )
            return tuple(
                lista.revisao
                for lista in listas
                if lista.recibo is None and e.agora < lista.revisao.valida_ate
            )

    def ultima_aplicada(self, conta: TenantContext, pessoa: str) -> ReciboDaAlteracao | None:
        e = self._estado
        with e.trava:
            for recibo in reversed(e.recibos):
                if recibo.pessoa == pessoa and recibo.escopo.tenant_id == conta.tenant_id:
                    return recibo
            return None


class ImplementacaoDeDisponibilidade(Protocol):
    """As portas sob teste e os ganchos do ensaio, como ``DisponibilidadeFalsa`` os oferece."""

    @property
    def comandos(self) -> ComandosDeDisponibilidade: ...

    @property
    def consulta(self) -> ConsultaDeDisponibilidade: ...

    def ir_para(self, instante: datetime) -> None: ...

    def mostrar(self, revisao: RevisaoDaAlteracao) -> None:
        """O envio desta lista à pessoa foi efetivado agora."""

    def no_catalogo(self, escopo: EscopoDoCatalogo, item: str) -> Disponibilidade:
        """Como a consulta do catálogo publicado responde agora por este item."""

    def rebaixar(self, pessoa: str) -> None:
        """A pessoa passa a atendente em todas as lojas: tem crachá, mas não pausa."""

    def retirar(self, item: str) -> None:
        """Nova publicação do catálogo sem o item, em todos os escopos."""

    def mudar_apps(self, apps: tuple[AppDeVenda, ...]) -> None:
        """As lojas passam a publicar estes apps."""

    def revogar(self, pessoa: str) -> None:
        """A pessoa perde o crachá em todas as lojas."""

    def restringir_a_marca(self, pessoa: str, marca: MarcaRef) -> None:
        """A pessoa troca o crachá de gerente que tinha por um só dessa marca."""

    def esgotar(self, item: str) -> None:
        """O catálogo publicado passa a marcar o item como esgotado, em todos os escopos."""

    def publicar_de_novo(self) -> None:
        """Nova publicação do catálogo, com todos os itens disponíveis."""

    def despublicar_configuracao(self) -> None:
        """As lojas ficam sem validade de lista publicada."""


@dataclass
class DisponibilidadeFalsa:
    """Core em memória. A consulta não alcança os comandos."""

    _estado: _Estado
    comandos: ComandosDeDisponibilidade = field(init=False)
    consulta: ConsultaDeDisponibilidade = field(init=False)

    def __post_init__(self) -> None:
        self.comandos = _ComandosFalsos(self._estado)
        self.consulta = _ConsultaFalsa(self._estado)

    def ir_para(self, instante: datetime) -> None:
        self._estado.agora = instante

    def mostrar(self, revisao: RevisaoDaAlteracao) -> None:
        self._estado.listas[(revisao.escopo, revisao.revisao)].enviada_em = self._estado.agora

    def no_catalogo(self, escopo: EscopoDoCatalogo, item: str) -> Disponibilidade:
        if self._estado.situacao(escopo, item) is _S.DISPONIVEL:
            return Disponibilidade.DISPONIVEL
        return Disponibilidade.ESGOTADO

    def rebaixar(self, pessoa: str) -> None:
        self._estado.gestores = {g for g in self._estado.gestores if g[1] != pessoa}

    def retirar(self, item: str) -> None:
        for itens in self._estado.catalogo.values():
            itens.pop(item, None)

    def mudar_apps(self, apps: tuple[AppDeVenda, ...]) -> None:
        self._estado.apps = apps

    def revogar(self, pessoa: str) -> None:
        self._estado.revogados.add(pessoa)

    def restringir_a_marca(self, pessoa: str, marca: MarcaRef) -> None:
        self._estado.so_da_marca[pessoa] = marca

    def devolver_cracha(self, pessoa: str) -> None:
        """Só para os testes deste contrato: uma implementação que ignora a revogação."""
        self._estado.revogados.discard(pessoa)
        self._estado.gestores.update((e.loja, pessoa) for e in list(self._estado.catalogo))

    def esgotar(self, item: str) -> None:
        self._marcar(Disponibilidade.ESGOTADO, item)

    def publicar_de_novo(self) -> None:
        self._marcar(Disponibilidade.DISPONIVEL, None)

    def _marcar(self, disponibilidade: Disponibilidade, item: str | None) -> None:
        for itens in self._estado.catalogo.values():
            for codigo, publicado in itens.items():
                if item in (None, codigo):
                    itens[codigo] = publicado.model_copy(
                        update={"disponibilidade": disponibilidade}
                    )

    def despublicar_configuracao(self) -> None:
        self._estado.configurada = False

    def reaplicar(self, comando: ComandoDeDisponibilidade) -> None:
        """Só para os testes deste contrato: uma implementação que executa a repetição."""
        self._estado.mudar(comando, self._estado.listas[(comando.escopo, comando.revisao)])

    def todas_as_pendentes(self, pessoa: str) -> Sequence[RevisaoDaAlteracao]:
        """Só para os testes deste contrato: uma consulta que esquece a conta."""
        return tuple(
            self._estado.listas[(escopo, numero)].revisao
            for (escopo, de_quem), numero in self._estado.vigente.items()
            if de_quem == pessoa
        )


def disponibilidade_falsa(
    cenario: CenarioDeDisponibilidade | None = None,
) -> DisponibilidadeFalsa:
    """``DisponibilidadeFalsa`` com o cenário cadastrado."""
    c = cenario or cenario_ficticio()
    return DisponibilidadeFalsa(
        _Estado(
            catalogo={escopo: {i.id: i for i in c.itens} for escopo in c.escopos},
            apps=c.apps,
            gestores={
                (escopo.loja, p)
                for escopo in (*c.escopos, c.sem_catalogo)
                for p in (c.gerente, c.outro_gerente, c.gerente_de_marca)
            }
            | {(c.escopo.loja, c.gerente_local)},
            so_da_marca={c.gerente_de_marca: c.escopo.marca},
            agora=c.inicio,
        )
    )


# ---------------------------------------------------------------------------------------------
# Casos de contrato
# ---------------------------------------------------------------------------------------------


class _Roteiro:
    """Atalhos para propor e confirmar, guardando o que cada passo respondeu."""

    def __init__(
        self, impl: ImplementacaoDeDisponibilidade, cenario: CenarioDeDisponibilidade
    ) -> None:
        self.impl = impl
        self.c = cenario
        self.ids = (cenario.itens[0].id, cenario.itens[1].id)
        self._chaves = 0

    def pedido(
        self,
        acao: AcaoDeDisponibilidade = _A.PAUSAR,
        itens: tuple[str, ...] | None = None,
        *,
        chave: str | None = None,
        escopo: EscopoDoCatalogo | None = None,
        pessoa: str | None = None,
    ) -> PedidoDeAlteracao:
        self._chaves += 1
        return PedidoDeAlteracao(
            chave=chave or f"mensagem-{self._chaves:04}",
            acao=acao,
            escopo=escopo or self.c.escopo,
            pessoa=pessoa or self.c.gerente,
            itens=itens or self.ids[:1],
        )

    def propor(self, *args: Any, **kwargs: Any) -> RevisaoDaAlteracao:
        resposta = self.impl.comandos.propor(self.pedido(*args, **kwargs))
        assert isinstance(resposta, RevisaoProposta), resposta
        return resposta.revisao

    def confirmar(
        self, revisao: RevisaoDaAlteracao, via: ViaDaConfirmacao = ViaDaConfirmacao.BOTAO
    ) -> AlteracaoAplicada | AlteracaoNegada:
        """Com ``sim``, a lista foi enviada e a pessoa respondeu logo depois."""
        dita_em = None
        if via is ViaDaConfirmacao.SIM:
            self.impl.mostrar(revisao)
            dita_em = revisao.criada_em + timedelta(days=2)
        comando = ComandoDeDisponibilidade.da_revisao(revisao, via, dita_em)
        return self.impl.comandos.confirmar(comando)

    def pausados(self, escopo: EscopoDoCatalogo | None = None) -> list[str]:
        return sorted(i.item for i in self.impl.consulta.pausas(escopo or self.c.escopo).itens)

    def versao(self) -> int:
        return self.impl.consulta.pausas(self.c.escopo).versao

    def pendentes(
        self, escopo: EscopoDoCatalogo | None = None, pessoa: str | None = None
    ) -> list[int]:
        conta = self.c.conta(escopo or self.c.escopo)
        listas = self.impl.consulta.pendentes(conta, pessoa or self.c.gerente)
        return [r.revisao for r in listas]

    def ultima(self, pessoa: str | None = None, escopo: EscopoDoCatalogo | None = None) -> object:
        conta = self.c.conta(escopo or self.c.escopo)
        return self.impl.consulta.ultima_aplicada(conta, pessoa or self.c.gerente)

    def no_catalogo(self, item: str, escopo: EscopoDoCatalogo | None = None) -> Disponibilidade:
        return self.impl.no_catalogo(escopo or self.c.escopo, item)


def _motivo(resposta: object) -> MotivoDaRecusaDaAlteracao | None:
    return resposta.motivo if isinstance(resposta, AlteracaoNegada) else None


def _aplicada(resposta: object) -> AlteracaoAplicada:
    assert isinstance(resposta, AlteracaoAplicada), resposta
    return resposta


def _situacoes(resposta: AlteracaoAplicada) -> dict[str, SituacaoAqui]:
    return {i.item: i.situacao for i in resposta.agora}


def casos_de_contrato(cenario: CenarioDeDisponibilidade | None = None) -> list[CasoDeContrato]:
    """Casos para a implementação das duas portas. Cada um parte de uma implementação nova."""
    c = cenario or cenario_ficticio()
    um, dois = c.itens[0].id, c.itens[1].id
    apps = [a.id for a in c.apps]
    casos: list[CasoDeContrato] = []

    def caso(nome: str) -> Callable[[Callable[[_Roteiro], None]], None]:
        # O roteiro confere enquanto anda: ``executar`` devolve a falha, e ``verificar`` a levanta.
        def registrar(passos: Callable[[_Roteiro], None]) -> None:
            def executar(impl: ImplementacaoDeDisponibilidade) -> AssertionError | None:
                try:
                    passos(_Roteiro(impl, c))
                except AssertionError as erro:
                    return erro
                return None

            def verificar(erro: AssertionError | None) -> None:
                if erro is not None:
                    raise erro

            casos.append(CasoDeContrato(nome, executar, verificar))

        return registrar

    @caso("propor não muda nada")
    def _(r: _Roteiro) -> None:
        lista = r.propor()
        assert [i.nome for i in lista.itens] == [c.itens[0].nome]
        assert [a.id for a in lista.apps] == apps
        assert r.pausados() == [] and r.versao() == 0
        assert r.pendentes() == [lista.revisao]

    @caso("confirma e diz o que fazer à mão em cada app")
    def _(r: _Roteiro) -> None:
        feito = _aplicada(r.confirmar(r.propor(itens=(um, dois)), ViaDaConfirmacao.SIM))
        assert not feito.repetido and feito.recibo.via is ViaDaConfirmacao.SIM
        assert _situacoes(feito) == {um: _S.PAUSADO, dois: _S.PAUSADO}
        assert [(a.app.id, sorted(a.itens)) for a in feito.ajustes_a_mao] == [
            (app, sorted((um, dois))) for app in apps
        ]
        assert r.pausados() == sorted((um, dois)) and r.versao() == 1
        assert r.pendentes() == []
        assert r.impl.consulta.ultima_aplicada(c.conta(c.escopo), c.gerente) == feito.recibo

    @caso("repetir devolve o recibo e o estado de agora")
    def _(r: _Roteiro) -> None:
        lista = r.propor()
        primeiro = _aplicada(r.confirmar(lista))
        r.impl.ir_para(c.inicio + timedelta(days=1))
        segundo = _aplicada(r.confirmar(lista, ViaDaConfirmacao.SIM))
        assert segundo.repetido and segundo.recibo == primeiro.recibo
        assert r.versao() == 1

    @caso("repetir depois de voltar não pausa de novo")
    def _(r: _Roteiro) -> None:
        pausa = r.propor()
        _aplicada(r.confirmar(pausa))
        _aplicada(r.confirmar(r.propor(_A.VOLTAR)))
        repetida = _aplicada(r.confirmar(pausa))
        assert r.pausados() == [] and r.versao() == 2
        assert repetida.repetido and _situacoes(repetida) == {um: _S.DISPONIVEL}
        assert repetida.ajustes_a_mao == ()

    @caso("voltar não vende o que o catálogo marca como esgotado")
    def _(r: _Roteiro) -> None:
        _aplicada(r.confirmar(r.propor(itens=(um, dois))))
        r.impl.esgotar(um)
        volta = _aplicada(r.confirmar(r.propor(_A.VOLTAR, (um, dois))))
        assert _situacoes(volta) == {um: _S.ESGOTADO_NO_CATALOGO, dois: _S.DISPONIVEL}
        assert [list(a.itens) for a in volta.ajustes_a_mao] == [[dois], [dois]]
        assert r.pausados() == []

    @caso("a pausa sobrevive a uma nova publicação")
    def _(r: _Roteiro) -> None:
        _aplicada(r.confirmar(r.propor()))
        r.impl.publicar_de_novo()
        assert r.pausados() == [um]

    @caso("a lista nova substitui a pendente")
    def _(r: _Roteiro) -> None:
        antiga = r.propor()
        nova = r.propor(itens=(dois,))
        assert nova.revisao > antiga.revisao and r.pendentes() == [nova.revisao]
        assert _motivo(r.confirmar(antiga)) is _M.REVISAO_OBSOLETA
        assert r.pausados() == []

    @caso("a mesma mensagem não cria outra lista")
    def _(r: _Roteiro) -> None:
        pedido = r.pedido(chave="mensagem-igual")
        primeira = r.impl.comandos.propor(pedido)
        segunda = r.impl.comandos.propor(pedido)
        assert isinstance(primeira, RevisaoProposta) and isinstance(segunda, RevisaoProposta)
        assert segunda.repetido and segunda.revisao == primeira.revisao
        try:
            r.impl.comandos.propor(r.pedido(itens=(dois,), chave="mensagem-igual"))
        except ChaveDePropostaReutilizada:
            return
        raise AssertionError("chave de proposta reutilizada foi aceita")

    @caso("comando diferente da lista é negado")
    def _(r: _Roteiro) -> None:
        lista = r.propor()
        certo = ComandoDeDisponibilidade.da_revisao(lista, ViaDaConfirmacao.BOTAO)
        for mudanca in (
            {"itens": (um, dois)},
            {"itens": (dois,)},
            {"acao": _A.VOLTAR},
            {"versao_esperada": 7},
            {"valida_ate": lista.valida_ate + timedelta(minutes=1)},
        ):
            errado = certo.model_copy(update=mudanca)
            assert _motivo(r.impl.comandos.confirmar(errado)) is _M.COMANDO_DIVERGENTE, mudanca
        assert r.pausados() == [] and r.versao() == 0

    @caso("lista vencida não se aplica")
    def _(r: _Roteiro) -> None:
        lista = r.propor()
        r.impl.ir_para(lista.valida_ate)
        assert r.pendentes() == []
        assert _motivo(r.confirmar(lista)) is _M.VENCIDA
        assert r.pausados() == []

    @caso("quem não é titular nem gerente é negado")
    def _(r: _Roteiro) -> None:
        negado = r.impl.comandos.propor(r.pedido(pessoa=c.atendente))
        assert _motivo(negado) is _M.NAO_AUTORIZADO
        aplicada, pendente = r.propor(), r.propor(pessoa=c.outro_gerente)
        _aplicada(r.confirmar(aplicada))
        r.impl.revogar(c.gerente)
        r.impl.revogar(c.outro_gerente)
        assert _motivo(r.confirmar(pendente)) is _M.NAO_AUTORIZADO
        assert _motivo(r.confirmar(aplicada)) is _M.NAO_AUTORIZADO

    @caso("a lista de outra pessoa não se confirma")
    def _(r: _Roteiro) -> None:
        lista = r.propor()
        comando = ComandoDeDisponibilidade.da_revisao(lista, ViaDaConfirmacao.BOTAO)
        alheio = comando.model_copy(update={"pessoa": c.outro_gerente})
        assert _motivo(r.impl.comandos.confirmar(alheio)) is _M.NAO_ENCONTRADA
        assert r.pausados() == []

    @caso("outra conta e outra loja não se misturam")
    def _(r: _Roteiro) -> None:
        lista = r.propor()
        comando = ComandoDeDisponibilidade.da_revisao(lista, ViaDaConfirmacao.BOTAO)
        for escopo in (c.outra_conta, c.outra_loja):
            alheio = comando.model_copy(update={"escopo": escopo})
            assert _motivo(r.impl.comandos.confirmar(alheio)) is _M.NAO_ENCONTRADA
        assert r.pendentes(c.outra_conta) == []
        _aplicada(r.confirmar(lista))
        assert r.pausados(c.outra_conta) == [] and r.pausados(c.outra_loja) == []
        assert r.impl.consulta.ultima_aplicada(c.conta(c.outra_conta), c.gerente) is None

    @caso("duas confirmações juntas aplicam uma vez")
    def _(r: _Roteiro) -> None:
        lista = r.propor()
        with ThreadPoolExecutor(max_workers=2) as pool:
            saidas = list(pool.map(lambda _: _aplicada(r.confirmar(lista)), range(2)))
        assert sorted(s.repetido for s in saidas) == [False, True]
        assert saidas[0].recibo == saidas[1].recibo and r.versao() == 1

    @caso("lista montada antes de outra mudança é obsoleta")
    def _(r: _Roteiro) -> None:
        minha = r.propor()
        dele = r.propor(itens=(dois,), pessoa=c.outro_gerente)
        _aplicada(r.confirmar(dele))
        assert _motivo(r.confirmar(minha)) is _M.VERSAO_OBSOLETA
        assert r.pausados() == [dois]
        _aplicada(r.confirmar(r.propor()))
        assert r.pausados() == sorted((um, dois))

    @caso("item desconhecido nega a lista inteira")
    def _(r: _Roteiro) -> None:
        resposta = r.impl.comandos.propor(r.pedido(itens=(um, "nao-existe")))
        assert isinstance(resposta, AlteracaoNegada)
        assert resposta.motivo is _M.ITEM_DESCONHECIDO and resposta.itens == ("nao-existe",)
        assert r.pendentes() == []

    @caso("sem configuração publicada nada se propõe")
    def _(r: _Roteiro) -> None:
        r.impl.despublicar_configuracao()
        assert _motivo(r.impl.comandos.propor(r.pedido())) is _M.CONFIGURACAO_AUSENTE

    @caso("o crachá vale por loja")
    def _(r: _Roteiro) -> None:
        for escopo in (c.outra_loja, c.outra_conta):
            pedido = r.pedido(pessoa=c.gerente_local, escopo=escopo)
            assert _motivo(r.impl.comandos.propor(pedido)) is _M.NAO_AUTORIZADO, escopo
        lista = r.propor(pessoa=c.gerente_local)
        comando = ComandoDeDisponibilidade.da_revisao(lista, ViaDaConfirmacao.BOTAO)
        alheio = comando.model_copy(update={"escopo": c.outra_loja})
        assert _motivo(r.impl.comandos.confirmar(alheio)) is _M.NAO_AUTORIZADO
        _aplicada(r.confirmar(lista))
        # O crachá de loja vale para todas as marcas dela.
        r.propor(pessoa=c.gerente_local, escopo=c.outra_marca)

    @caso("o crachá de uma marca não pausa nem volta a outra")
    def _(r: _Roteiro) -> None:
        alheio = r.pedido(pessoa=c.gerente_de_marca, escopo=c.outra_marca)
        assert _motivo(r.impl.comandos.propor(alheio)) is _M.NAO_AUTORIZADO
        _aplicada(r.confirmar(r.propor(pessoa=c.gerente_de_marca)))
        _aplicada(r.confirmar(r.propor(escopo=c.outra_marca)))
        volta = r.pedido(_A.VOLTAR, pessoa=c.gerente_de_marca, escopo=c.outra_marca)
        assert _motivo(r.impl.comandos.propor(volta)) is _M.NAO_AUTORIZADO
        assert r.pausados(c.outra_marca) == [um]
        # A marca dele vale em todas as lojas que a operam.
        r.propor(pessoa=c.gerente_de_marca, escopo=c.outra_loja)

    @caso("crachá restrito a uma marca depois da lista não confirma a de outra")
    def _(r: _Roteiro) -> None:
        lista = r.propor(escopo=c.outra_marca)
        r.impl.restringir_a_marca(c.gerente, c.escopo.marca)
        assert _motivo(r.confirmar(lista)) is _M.NAO_AUTORIZADO
        assert r.pausados(c.outra_marca) == []
        _aplicada(r.confirmar(r.propor()))

    @caso("crachá restrito a uma marca não confirma a volta nem repete na outra")
    def _(r: _Roteiro) -> None:
        pausa = r.pedido(escopo=c.outra_marca)
        resposta = r.impl.comandos.propor(pausa)
        assert isinstance(resposta, RevisaoProposta), resposta
        _aplicada(r.confirmar(resposta.revisao))
        volta = r.propor(_A.VOLTAR, escopo=c.outra_marca)
        r.impl.restringir_a_marca(c.gerente, c.escopo.marca)
        assert _motivo(r.confirmar(volta)) is _M.NAO_AUTORIZADO
        assert _motivo(r.confirmar(resposta.revisao)) is _M.NAO_AUTORIZADO
        assert _motivo(r.impl.comandos.propor(pausa)) is _M.NAO_AUTORIZADO
        assert r.pausados(c.outra_marca) == [um]

    @caso("quem perdeu o crachá não propõe nem repete")
    def _(r: _Roteiro) -> None:
        pedido = r.pedido()
        assert isinstance(r.impl.comandos.propor(pedido), RevisaoProposta)
        r.impl.revogar(c.gerente)
        assert _motivo(r.impl.comandos.propor(pedido)) is _M.NAO_AUTORIZADO
        assert _motivo(r.impl.comandos.propor(r.pedido())) is _M.NAO_AUTORIZADO

    @caso("gerente rebaixado não confirma a lista antiga")
    def _(r: _Roteiro) -> None:
        lista = r.propor()
        r.impl.rebaixar(c.gerente)
        assert _motivo(r.confirmar(lista)) is _M.NAO_AUTORIZADO
        assert r.pausados() == []

    @caso("a pausa de uma marca não vale para a outra")
    def _(r: _Roteiro) -> None:
        lista = r.propor()
        comando = ComandoDeDisponibilidade.da_revisao(lista, ViaDaConfirmacao.BOTAO)
        alheio = comando.model_copy(update={"escopo": c.outra_marca})
        assert _motivo(r.impl.comandos.confirmar(alheio)) is _M.NAO_ENCONTRADA
        da_outra = r.propor(escopo=c.outra_marca)
        _aplicada(r.confirmar(lista))
        assert r.pausados(c.outra_marca) == []
        assert r.no_catalogo(um, c.outra_marca) is Disponibilidade.DISPONIVEL
        # A versão das pausas também é por marca: a lista da outra continua valendo.
        _aplicada(r.confirmar(da_outra))

    @caso("voltar só volta o que a lista mostrou")
    def _(r: _Roteiro) -> None:
        _aplicada(r.confirmar(r.propor(itens=(um, dois))))
        _aplicada(r.confirmar(r.propor(_A.VOLTAR, (um,))))
        assert r.pausados() == [dois]

    @caso("voltar sobre pausas que mudaram é obsoleto")
    def _(r: _Roteiro) -> None:
        _aplicada(r.confirmar(r.propor(itens=(um,))))
        volta = r.propor(_A.VOLTAR)
        _aplicada(r.confirmar(r.propor(itens=(dois,), pessoa=c.outro_gerente)))
        assert _motivo(r.confirmar(volta)) is _M.VERSAO_OBSOLETA
        assert r.pausados() == sorted((um, dois))

    @caso("a reentrega não ressuscita a lista substituída")
    def _(r: _Roteiro) -> None:
        pedido = r.pedido()
        primeira = r.impl.comandos.propor(pedido)
        assert isinstance(primeira, RevisaoProposta)
        nova = r.propor(itens=(dois,))
        repetida = r.impl.comandos.propor(pedido)
        assert isinstance(repetida, RevisaoProposta) and repetida.revisao == primeira.revisao
        assert r.pendentes() == [nova.revisao]
        assert _motivo(r.confirmar(primeira.revisao)) is _M.REVISAO_OBSOLETA

    @caso("o sim só vale para a lista que já tinha chegado")
    def _(r: _Roteiro) -> None:
        lista = r.propor()

        def sim(dita_em: datetime) -> AlteracaoAplicada | AlteracaoNegada:
            return r.impl.comandos.confirmar(
                ComandoDeDisponibilidade.da_revisao(lista, ViaDaConfirmacao.SIM, dita_em)
            )

        antes_do_envio = c.inicio + timedelta(minutes=1)
        assert _motivo(sim(antes_do_envio)) is _M.LISTA_NAO_MOSTRADA
        r.impl.ir_para(c.inicio + timedelta(minutes=2))
        r.impl.mostrar(lista)
        assert _motivo(sim(antes_do_envio)) is _M.LISTA_NAO_MOSTRADA
        assert _motivo(sim(c.inicio + timedelta(minutes=2))) is _M.LISTA_NAO_MOSTRADA
        assert r.pausados() == []
        _aplicada(sim(c.inicio + timedelta(minutes=3)))

    @caso("validade menor vale até ela, e não além da lista")
    def _(r: _Roteiro) -> None:
        lista = r.propor()
        comando = ComandoDeDisponibilidade.da_revisao(lista, ViaDaConfirmacao.BOTAO)
        curto = comando.model_copy(update={"valida_ate": c.inicio + timedelta(minutes=1)})
        r.impl.ir_para(c.inicio + timedelta(minutes=1))
        assert _motivo(r.impl.comandos.confirmar(curto)) is _M.VENCIDA
        antes = comando.model_copy(update={"valida_ate": c.inicio + timedelta(minutes=2)})
        _aplicada(r.impl.comandos.confirmar(antes))

    @caso("comando divergente não recebe o recibo")
    def _(r: _Roteiro) -> None:
        lista = r.propor()
        _aplicada(r.confirmar(lista))
        comando = ComandoDeDisponibilidade.da_revisao(lista, ViaDaConfirmacao.BOTAO)
        errado = comando.model_copy(update={"itens": (dois,)})
        assert _motivo(r.impl.comandos.confirmar(errado)) is _M.COMANDO_DIVERGENTE

    @caso("sim repetido sobre lista já aplicada recebe o recibo")
    def _(r: _Roteiro) -> None:
        lista = r.propor()
        feito = _aplicada(r.confirmar(lista))
        # A lista nunca foi enviada: a repetição não volta a conferir o envio.
        sim = ComandoDeDisponibilidade.da_revisao(lista, ViaDaConfirmacao.SIM, c.inicio)
        repetido = _aplicada(r.impl.comandos.confirmar(sim))
        assert repetido.repetido and repetido.recibo == feito.recibo

    @caso("cada pessoa vê as próprias listas e o próprio recibo")
    def _(r: _Roteiro) -> None:
        dele = r.propor(itens=(dois,), pessoa=c.outro_gerente)
        assert r.pendentes() == []
        _aplicada(r.confirmar(dele))
        assert r.ultima() is None
        primeira = _aplicada(r.confirmar(r.propor()))
        segunda = _aplicada(r.confirmar(r.propor(_A.VOLTAR)))
        assert primeira.recibo != segunda.recibo and r.ultima() == segunda.recibo

    @caso("lista de outra loja não derruba a pendente")
    def _(r: _Roteiro) -> None:
        r.propor()
        r.propor(escopo=c.outra_loja)
        assert len(r.pendentes()) == 2

    @caso("a chave de uma conta não trava a outra")
    def _(r: _Roteiro) -> None:
        r.propor(chave="mensagem-igual")
        r.propor(itens=(dois,), chave="mensagem-igual", escopo=c.outra_conta)

    @caso("pausar de novo não troca quem pausou")
    def _(r: _Roteiro) -> None:
        _aplicada(r.confirmar(r.propor()))
        antes = r.impl.consulta.pausas(c.escopo).itens
        r.impl.ir_para(c.inicio + timedelta(minutes=1))
        _aplicada(r.confirmar(r.propor(pessoa=c.outro_gerente)))
        assert r.impl.consulta.pausas(c.escopo).itens == antes
        assert antes[0].pausado_por == c.gerente

    @caso("pausado sai como esgotado no catálogo")
    def _(r: _Roteiro) -> None:
        assert r.no_catalogo(um) is Disponibilidade.DISPONIVEL
        _aplicada(r.confirmar(r.propor()))
        assert r.no_catalogo(um) is Disponibilidade.ESGOTADO
        r.impl.publicar_de_novo()
        assert r.no_catalogo(um) is Disponibilidade.ESGOTADO
        _aplicada(r.confirmar(r.propor(_A.VOLTAR)))
        assert r.no_catalogo(um) is Disponibilidade.DISPONIVEL

    @caso("sem catálogo publicado nada se propõe")
    def _(r: _Roteiro) -> None:
        pedido = r.pedido(escopo=c.sem_catalogo)
        assert _motivo(r.impl.comandos.propor(pedido)) is _M.SEM_CATALOGO

    @caso("item pausado que saiu do catálogo ainda volta")
    def _(r: _Roteiro) -> None:
        _aplicada(r.confirmar(r.propor()))
        r.impl.retirar(um)
        volta = _aplicada(r.confirmar(r.propor(_A.VOLTAR)))
        assert _situacoes(volta) == {um: _S.FORA_DO_CATALOGO}
        assert volta.ajustes_a_mao == () and r.pausados() == []
        assert _motivo(r.impl.comandos.propor(r.pedido())) is _M.ITEM_DESCONHECIDO

    @caso("os ajustes são nos apps da lista confirmada")
    def _(r: _Roteiro) -> None:
        lista = r.propor()
        r.impl.mudar_apps(c.apps[:1])
        feito = _aplicada(r.confirmar(lista))
        assert [a.app.id for a in feito.ajustes_a_mao] == apps

    return casos
