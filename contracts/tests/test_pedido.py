"""Contrato de pedido v1: modelos, exemplos, fake e os casos contra implementações erradas."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from pydantic import ValidationError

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


def test_exemplos_validos() -> None:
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


class _AceitaCobrancaAlheia(_Embrulho):
    """Registra também a cobrança que ``aceita`` deixa passar.

    ``aceita`` recebe para quem ela foi emitida (``None`` se ninguém emitiu) e o comando.
    """

    def __init__(
        self, aceita: Callable[[tuple[PedidoRef, int] | None, ComandoDoPedido], bool]
    ) -> None:
        super().__init__()
        self._aceita = aceita
        self._emitidas: dict[str, tuple[PedidoRef, int]] = {}

    def emitir_cobranca(self, cobranca: str, pedido: PedidoRef, revisao: int) -> None:
        self._emitidas[cobranca] = (pedido, revisao)
        self._falso.emitir_cobranca(cobranca, pedido, revisao)

    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        pago = comando.pagamento
        if pago is not None and self._aceita(self._emitidas.get(pago.cobranca), comando):
            # Aceitar é passar ao fake uma cobrança certa no lugar da que veio.
            certa = f"certa-{comando.pedido.id}"
            self._falso.emitir_cobranca(certa, comando.pedido, comando.revisao)
            pago = pago.model_copy(update={"cobranca": certa})
            comando = comando.model_copy(update={"pagamento": pago})
        return super().executar(comando)


@pytest.mark.parametrize(
    ("aceita", "reprovados"),
    [
        pytest.param(
            lambda emitida, comando: emitida is not None and emitida[0] != comando.pedido,
            {"uma cobrança não quita dois pedidos", "cobrança de outro pedido não quita"},
            id="outro pedido",
        ),
        pytest.param(
            lambda emitida, comando: emitida is not None and emitida[0] == comando.pedido,
            {"cobrança de outra revisão não quita"},
            id="outra revisão",
        ),
        pytest.param(
            lambda emitida, comando: emitida is None,
            {"cobrança que ninguém emitiu não quita"},
            id="ninguém emitiu",
        ),
    ],
)
def test_casos_reprovam_cobranca_emitida_para_outro(aceita: Any, reprovados: set[str]) -> None:
    falharam = set()
    for caso in CASOS:
        try:
            caso.verificar(caso.executar(_AceitaCobrancaAlheia(aceita)))
        except AssertionError:
            falharam.add(caso.nome)
    assert falharam == reprovados


def test_fake_exige_os_prazos() -> None:
    with pytest.raises(TypeError):
        PedidoFalso()  # type: ignore[call-arg]
