"""Contrato de pedido v1: modelos, exemplos, fake e os casos contra implementações erradas."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from pydantic import ValidationError

from contracts.dinheiro import Money
from contracts.examples import pedido as exemplos
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.pedido import (
    PedidoFalso,
    Roteiro,
    casos_de_contrato,
    cenario_ficticio,
    pedido_falso,
)
from contracts.pedido import (
    ESTADOS_COM_PRAZO,
    TRANSICOES,
    AcaoDoPedido,
    ComandoAplicado,
    ComandoDoPedido,
    ComandoNegado,
    ComandosDoPedido,
    ConsultaDePedido,
    EstadoDoPedido,
    LinhaDePreco,
    MotivoDaNegativa,
    PedidoDeRevisao,
    PedidoRef,
    PrecoDecomposto,
    RevisaoCriada,
    RevisaoDoPedido,
    SituacaoDoPedido,
)

CASOS = casos_de_contrato()


def _caso(nome: str) -> CasoDeContrato:
    return next(caso for caso in CASOS if caso.nome == nome)


def _reprova(nome: str, impl: object) -> None:
    caso = _caso(nome)
    with pytest.raises(AssertionError):
        caso.verificar(caso.executar(impl))


def test_revisao_v1_sem_variacao_continua_legivel() -> None:
    # A revisão antiga já persistida não traz o campo acrescentado à linha.
    exemplo = RevisaoDoPedido.model_validate(exemplos.REVISAO)
    assert all(linha.variacao is None for linha in exemplo.preco.linhas)


def test_exemplos_validos() -> None:
    assert LinhaDePreco.model_validate(exemplos.LINHA_COM_VARIACAO).variacao == "Pequena"
    preco = PrecoDecomposto.model_validate(exemplos.PRECO)
    assert PrecoDecomposto.compor(preco.linhas, preco.ajustes, preco.taxas) == preco
    RevisaoDoPedido.model_validate(exemplos.REVISAO)
    ComandoDoPedido.model_validate(exemplos.INICIAR_PREPARO)
    repeticao = ComandoAplicado.model_validate(exemplos.REPETICAO)
    assert repeticao.recibo.para is EstadoDoPedido.EM_PREPARO
    assert repeticao.atual.estado is EstadoDoPedido.CANCELADO


@pytest.mark.parametrize(
    ("modelo", "dados"),
    [
        pytest.param(modelo, dados, id=nome)
        for modelo, invalidos in (
            (PrecoDecomposto, exemplos.PRECOS_INVALIDOS),
            (RevisaoDoPedido, exemplos.REVISOES_INVALIDAS),
            (ComandoDoPedido, exemplos.COMANDOS_INVALIDOS),
        )
        for nome, dados in invalidos.items()
    ],
)
def test_exemplos_invalidos(modelo: Any, dados: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        modelo.model_validate(dados)


def test_recibo_novo_nao_pode_divergir_do_estado() -> None:
    with pytest.raises(ValidationError):
        ComandoAplicado.model_validate({**exemplos.REPETICAO, "repetido": False})


def test_negativa_nao_mostra_estado_a_quem_nao_pode_ver() -> None:
    atual = SituacaoDoPedido.model_validate(exemplos.REPETICAO["atual"])
    for motivo in (MotivoDaNegativa.NAO_ENCONTRADO, MotivoDaNegativa.NAO_AUTORIZADO):
        with pytest.raises(ValidationError):
            ComandoNegado(motivo=motivo, atual=atual)


def test_pedido_de_revisao_nao_tem_onde_por_valor_nem_texto() -> None:
    pedido = Roteiro(pedido_falso(), cenario_ficticio()).pedir()
    for campo in ("preco", "desconto", "taxa", "prazo", "observacao"):
        with pytest.raises(ValidationError):
            PedidoDeRevisao.model_validate(pedido.model_dump() | {campo: 1})


def test_transicoes_nao_reabrem_nem_ficam_sem_saida() -> None:
    origens = {de for de, _ in TRANSICOES}
    fins = {EstadoDoPedido.RECUSADO, EstadoDoPedido.EXPIRADO, EstadoDoPedido.CANCELADO}
    assert set(EstadoDoPedido) - origens == fins
    assert EstadoDoPedido.RASCUNHO not in TRANSICOES.values()
    assert origens >= ESTADOS_COM_PRAZO


@pytest.mark.parametrize("caso", CASOS, ids=lambda c: c.nome)
def test_fake_cumpre_o_contrato(caso: CasoDeContrato) -> None:
    caso.verificar(caso.executar(pedido_falso()))


def test_portas_separadas() -> None:
    falso = pedido_falso()
    assert isinstance(falso.comandos, ComandosDoPedido)
    assert isinstance(falso.consulta, ConsultaDePedido)
    assert not isinstance(falso.consulta, ComandosDoPedido)


def test_preparo_e_cancelamento_concorrentes_tem_um_vencedor() -> None:
    falso = pedido_falso()
    roteiro = Roteiro(falso, cenario_ficticio())
    roteiro.levar_a(EstadoDoPedido.PAGO)
    comandos = [
        roteiro.comando(acao, chave=f"{acao.value}-{n}")
        for n in range(8)
        for acao in (AcaoDoPedido.INICIAR_PREPARO, AcaoDoPedido.CANCELAR)
    ]
    with ThreadPoolExecutor(8) as executor:
        saidas = list(executor.map(falso.comandos.executar, comandos))
    assert sum(isinstance(saida, ComandoAplicado) for saida in saidas) == 1


def test_fake_nao_quita_dois_pedidos_com_o_mesmo_id_de_cobranca() -> None:
    falso = pedido_falso()
    saidas = []
    for numero in (1, 2):
        roteiro = Roteiro(falso, cenario_ficticio(), numero)
        roteiro.cobranca = "cobranca-unica"
        roteiro.levar_a(EstadoDoPedido.ACEITO)
        roteiro.cobrar()
        saidas.append(roteiro.fazer(AcaoDoPedido.REGISTRAR_PAGAMENTO))
    primeira, segunda = saidas
    assert isinstance(primeira, ComandoAplicado)
    assert isinstance(segunda, ComandoNegado)
    assert segunda.motivo is MotivoDaNegativa.COBRANCA_DIVERGENTE


# Os casos precisam reprovar quem quebra o contrato.


class _Embrulho:
    """``PedidoFalso`` com ``executar`` trocado."""

    def __init__(self) -> None:
        self._falso = pedido_falso()
        self.comandos = self

    def __getattr__(self, nome: str) -> Any:
        return getattr(self._falso, nome)

    def revisar(self, pedido: PedidoDeRevisao) -> RevisaoCriada | ComandoNegado:
        return self._falso.comandos.revisar(pedido)

    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        return self._falso.comandos.executar(comando)


def test_casos_reprovam_versao_preenchida_com_a_atual() -> None:
    class LeAAtual(_Embrulho):
        def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
            atual = self._falso.consulta.situacao(comando.loja, comando.pedido)
            if atual is not None:
                comando = comando.model_copy(update={"versao_esperada": atual.versao})
            return super().executar(comando)

    _reprova("preparo e cancelamento: um vence", LeAAtual())


def test_casos_reprovam_repeticao_que_esconde_o_estado_atual() -> None:
    class SoORecibo(_Embrulho):
        def __init__(self) -> None:
            super().__init__()
            self._vistos: dict[str, ComandoAplicado] = {}

        def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
            if comando.chave in self._vistos:
                antigo = self._vistos[comando.chave]
                return antigo.model_copy(update={"repetido": True})
            saida = super().executar(comando)
            if isinstance(saida, ComandoAplicado):
                self._vistos[comando.chave] = saida
            return saida

    _reprova("repetição traz recibo antigo e estado atual", SoORecibo())


def test_casos_reprovam_quem_revela_pedido_de_outra_loja() -> None:
    class SemLoja(_Embrulho):
        def __init__(self) -> None:
            super().__init__()
            certa = cenario_ficticio().escopo.loja
            consulta = self._falso.consulta

            class Consulta:
                def situacao(self, loja: object, pedido: Any) -> SituacaoDoPedido | None:
                    return consulta.situacao(certa, pedido)

                def revisao(self, loja: object, pedido: Any, numero: int | None = None) -> Any:
                    return consulta.revisao(certa, pedido, numero)

            self.consulta = Consulta()

    _reprova("loja, conta e cliente isolados", SemLoja())


Emitidas = list[tuple[str, PedidoRef, int]]


class _OutraRegra(_Embrulho):
    """Decide com ``quita`` se a cobrança serve, no lugar da regra do fake.

    ``quita`` recebe as emissões ``(cobrança, pedido, revisão)``, em ordem, a cobrança paga e o
    comando.
    """

    def __init__(self, quita: Callable[[Emitidas, str, ComandoDoPedido], bool]) -> None:
        super().__init__()
        self._quita = quita
        self._emitidas: Emitidas = []

    def emitir_cobranca(self, cobranca: str, pedido: PedidoRef, revisao: int) -> None:
        self._emitidas.append((cobranca, pedido, revisao))
        self._falso.emitir_cobranca(cobranca, pedido, revisao)

    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        pago = comando.pagamento
        if pago is not None:
            # Leva a decisão ao fake: uma cobrança certa, ou uma que ninguém emitiu.
            trocada = "cobranca-recusada"
            if self._quita(self._emitidas, pago.cobranca, comando):
                trocada = f"cobranca-certa-{comando.pedido.id}"
                self._falso.emitir_cobranca(trocada, comando.pedido, comando.revisao)
            pago = pago.model_copy(update={"cobranca": trocada})
            comando = comando.model_copy(update={"pagamento": pago})
        return super().executar(comando)


class _NuncaExpiraAceito(_Embrulho):
    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        if comando.acao is AcaoDoPedido.EXPIRAR:
            atual = self._falso.consulta.situacao(comando.loja, comando.pedido)
            if atual is not None and atual.estado is EstadoDoPedido.ACEITO:
                self._falso.emitir_cobranca("cobranca-suposta", comando.pedido, comando.revisao)
        return super().executar(comando)


class _SoVeACobrancaDaVigente(_Embrulho):
    def emitir_cobranca(self, cobranca: str, pedido: PedidoRef, revisao: int) -> None:
        atual = self._falso.consulta.situacao(cenario_ficticio().escopo.loja, pedido)
        if atual is not None and atual.revisao == revisao:
            self._falso.emitir_cobranca(cobranca, pedido, revisao)


class _ConfereOValorAntes(_Embrulho):
    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        saida = super().executar(comando)
        revisao = self._falso.consulta.revisao(comando.loja, comando.pedido)
        if (
            isinstance(saida, ComandoNegado)
            and saida.motivo is MotivoDaNegativa.COBRANCA_DIVERGENTE
            and comando.pagamento is not None
            and revisao is not None
            and comando.pagamento.valor != revisao.preco.total
        ):
            return saida.model_copy(update={"motivo": MotivoDaNegativa.VALOR_DIVERGENTE})
        return saida


class _ComparaComAPrimeiraRevisao(_Embrulho):
    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        pago = comando.pagamento
        primeira = self._falso.consulta.revisao(comando.loja, comando.pedido, 1)
        if pago is not None and primeira is not None and pago.valor != primeira.preco.total:
            # Valor zero nunca é o total: o fake nega com ``valor_divergente``.
            pago = pago.model_copy(update={"valor": Money.zero(pago.valor.moeda)})
            comando = comando.model_copy(update={"pagamento": pago})
        return super().executar(comando)


class _UmaAbertaPorPedido(_Embrulho):
    """Certa: o banco tem índice único de cobrança aberta por pedido e de id por conta."""

    def __init__(self) -> None:
        super().__init__()
        self._gravadas: set[object] = set()

    def emitir_cobranca(self, cobranca: str, pedido: PedidoRef, revisao: int) -> None:
        novas = {pedido, (pedido.tenant_id, cobranca)}
        assert not novas & self._gravadas, "índice único"
        self._gravadas |= novas
        self._falso.emitir_cobranca(cobranca, pedido, revisao)


def _certa(emitidas: Emitidas, cobranca: str, comando: ComandoDoPedido) -> bool:
    return (cobranca, comando.pedido, comando.revisao) in emitidas


def _certa_so_na_primeira(emitidas: Emitidas, cobranca: str, comando: ComandoDoPedido) -> bool:
    return comando.revisao == 1 and _certa(emitidas, cobranca, comando)


def _de_qualquer_pedido(emitidas: Emitidas, cobranca: str, comando: ComandoDoPedido) -> bool:
    conta = comando.pedido.tenant_id
    return (cobranca, conta) in [(id_, pedido.tenant_id) for id_, pedido, _ in emitidas]


def _ultima_do_pedido(emitidas: Emitidas, cobranca: str, comando: ComandoDoPedido) -> bool:
    return [id_ for id_, pedido, _ in emitidas if pedido == comando.pedido][-1:] == [cobranca]


def _certa_ou_desconhecida(emitidas: Emitidas, cobranca: str, comando: ComandoDoPedido) -> bool:
    conhecida = cobranca in [id_ for id_, _, _ in emitidas]
    return not conhecida or _certa(emitidas, cobranca, comando)


def _sem_ver_a_conta(emitidas: Emitidas, cobranca: str, comando: ComandoDoPedido) -> bool:
    procurada = (cobranca, comando.pedido.id, comando.revisao)
    return procurada in [(id_, pedido.id, revisao) for id_, pedido, revisao in emitidas]


def _gravada_sem_a_conta(emitidas: Emitidas, cobranca: str, comando: ComandoDoPedido) -> bool:
    donos = {id_: (pedido, revisao) for id_, pedido, revisao in emitidas}
    return donos.get(cobranca) == (comando.pedido, comando.revisao)


DOIS_PEDIDOS = "uma cobrança não quita dois pedidos"
OUTRO_PEDIDO = "cobrança de outro pedido não quita"
EDITADO = "pedido editado é quitado pela revisão 2"
OUTRA_REVISAO = "cobrança de outra revisão não quita nem deixa expirar"
OUTRA_CONTA = "cobrança de outra conta não se mistura"
NINGUEM_EMITIU = "cobrança que ninguém emitiu não quita"


@pytest.mark.parametrize(
    ("nova", "reprovados"),
    [
        pytest.param(lambda: _OutraRegra(_certa), set(), id="certa"),
        pytest.param(_UmaAbertaPorPedido, set(), id="certa, uma aberta por pedido"),
        pytest.param(
            lambda: _OutraRegra(_de_qualquer_pedido),
            {DOIS_PEDIDOS, OUTRO_PEDIDO, OUTRA_REVISAO},
            id="de qualquer pedido",
        ),
        pytest.param(
            lambda: _OutraRegra(_certa_so_na_primeira), {EDITADO}, id="só quita a revisão 1"
        ),
        pytest.param(_ComparaComAPrimeiraRevisao, {EDITADO}, id="total da primeira revisão"),
        pytest.param(
            lambda: _OutraRegra(_ultima_do_pedido), {OUTRA_REVISAO}, id="a última do pedido"
        ),
        pytest.param(
            lambda: _OutraRegra(_certa_ou_desconhecida), {NINGUEM_EMITIU}, id="desconhecida"
        ),
        pytest.param(lambda: _OutraRegra(_sem_ver_a_conta), {OUTRA_CONTA}, id="sem ver a conta"),
        pytest.param(
            lambda: _OutraRegra(_gravada_sem_a_conta), {OUTRA_CONTA}, id="gravada sem a conta"
        ),
        pytest.param(_ConfereOValorAntes, {NINGUEM_EMITIU}, id="valor antes da cobrança"),
        pytest.param(_SoVeACobrancaDaVigente, {OUTRA_REVISAO}, id="expira com a de outra revisão"),
        pytest.param(_NuncaExpiraAceito, {"aceito sem cobrança expira"}, id="nunca expira aceito"),
    ],
)
def test_casos_reprovam_regra_errada_de_cobranca(
    nova: Callable[[], object], reprovados: set[str]
) -> None:
    falharam = set()
    for caso in CASOS:
        try:
            caso.verificar(caso.executar(nova()))
        except AssertionError:
            falharam.add(caso.nome)
    assert falharam == reprovados


def test_fake_exige_os_prazos() -> None:
    with pytest.raises(TypeError):
        PedidoFalso()  # type: ignore[call-arg]
