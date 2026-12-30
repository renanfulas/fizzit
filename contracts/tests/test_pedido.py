"""Contrato de pedido v1: modelos, exemplos, fake e os casos contra implementações erradas."""

from __future__ import annotations

import dataclasses
import json
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from functools import partial
from typing import Any

import pytest
from pydantic import ValidationError

from contracts.conta import LojaRef
from contracts.dinheiro import Money
from contracts.examples import pedido as exemplos
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.pedido import (
    IMPEDEM_O_PREPARO,
    EnvioDoDestino,
    ImplementacaoDePedido,
    PedidoFalso,
    Roteiro,
    casos_de_contrato,
    casos_do_link,
    cenario_ficticio,
    pedido_falso,
)
from contracts.pagador import Pagador
from contracts.pedido import (
    ACOES_COM_ORIGEM,
    ESTADOS_COM_PRAZO,
    TRANSICOES,
    AcaoDoPedido,
    ChaveDeComandoReutilizada,
    ComandoAplicado,
    ComandoDoPedido,
    ComandoNegado,
    ComandosDoPedido,
    ConsultaDePedido,
    EstadoDoPedido,
    LinhaDePreco,
    MotivoDaNegativa,
    OrigemDoComando,
    PedidoDeRevisao,
    PedidoRef,
    PrecoDecomposto,
    RevisaoCriada,
    RevisaoDoPedido,
    SituacaoDoPedido,
)

CASOS_V1 = casos_de_contrato()
CASOS_DO_LINK = casos_do_link()
CASOS = [*CASOS_V1, *CASOS_DO_LINK]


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
    assert repeticao.recibo.origem is None
    assert ComandoDoPedido.model_validate(exemplos.CORRIGIR_EMAIL).pagador is not None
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


def _falso_do_link() -> PedidoFalso:
    """O fake como quem testa o link o monta: cobrando o destino mostrado."""
    fake = pedido_falso()
    fake.exigir_destino_mostrado()
    return fake


@pytest.mark.parametrize("caso", CASOS, ids=lambda c: c.nome)
def test_fake_cumpre_o_contrato(caso: CasoDeContrato) -> None:
    caso.verificar(caso.executar(_falso_do_link()))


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
        self._falso = _falso_do_link()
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
    for caso in CASOS_V1:
        try:
            caso.verificar(caso.executar(nova()))
        except AssertionError:
            falharam.add(caso.nome)
    assert falharam == reprovados


def test_fake_exige_os_prazos() -> None:
    with pytest.raises(TypeError):
        PedidoFalso()  # type: ignore[call-arg]


# Link de pagamento (ADR-136).


@pytest.mark.parametrize(
    ("mudanca", "campo"),
    [
        ({"pagador": {"email": "cliente@example.com "}}, ("pagador", "email")),
        ({"pagador": "cliente@example.com"}, ("pagador",)),
        ({"origem": "conversa"}, ()),
        ({"revisao": 0}, ("revisao",)),
        ({"chave": None}, ("chave",)),
    ],
)
def test_erro_do_comando_nao_guarda_o_email(
    mudanca: dict[str, Any], campo: tuple[str, ...]
) -> None:
    dados = {**exemplos.CONFIRMAR_PELO_LINK, **mudanca}
    caminhos: list[Callable[[], Any]] = [
        lambda: ComandoDoPedido.model_validate(dados),
        lambda: ComandoDoPedido(**dados),
        lambda: ComandoDoPedido.model_validate_json(json.dumps(dados)),
        lambda: ComandoDoPedido.model_validate_json(json.dumps(dados)[:-1]),
    ]
    for validar in caminhos:
        with pytest.raises(ValidationError) as pego:
            validar()
        erro = pego.value
        assert "example.com" not in f"{erro!r}{erro}{erro.errors()}{erro.json()}"
        assert erro.__cause__ is None
        assert erro.__context__ is None
    with pytest.raises(ValidationError) as pego:
        caminhos[0]()
    assert campo in [linha["loc"] for linha in pego.value.errors()]


def test_email_nao_aparece_no_comando_nem_no_que_se_guarda_para_comparar() -> None:
    comando = ComandoDoPedido.model_validate(exemplos.CONFIRMAR_PELO_LINK)
    assert "example.com" not in f"{comando!r}{comando}{comando.para_comparar()}"


def test_acoes_antigas_se_comparam_pelo_json_do_v1() -> None:
    # Congelado: é o que um kernel do v1 guardou. Mudar aqui faria a repetição antiga virar erro.
    v1 = {
        "acao": "iniciar_preparo",
        "chave": "toque-0001",
        "pedido": {
            "tenant_id": "conta-aaaaaaaaaaaaaaaag",
            "id": "pedido-0001",
            "tipo": "pedido",
        },
        "loja": {"tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "loja-norte", "tipo": "loja"},
        "revisao": 2,
        "versao_esperada": 5,
        "valida_ate": "2027-01-15T18:00:00Z",
        "ator": {"tipo": "equipe", "id": "pessoa-0001"},
        "pagamento": None,
    }
    preparo = ComandoDoPedido.model_validate(exemplos.INICIAR_PREPARO)
    assert preparo.para_comparar() == v1
    pagamento = {"cobranca": "cobranca-0001", "valor": {"centavos": 4800, "moeda": "BRL"}}
    rotina = {"tipo": "rotina", "id": "rotina-pagamento"}
    registro = v1 | {"acao": "registrar_pagamento", "ator": rotina, "pagamento": pagamento}
    assert ComandoDoPedido.model_validate(registro).para_comparar() == registro
    for acao in set(AcaoDoPedido) - ACOES_COM_ORIGEM - {AcaoDoPedido.REGISTRAR_PAGAMENTO}:
        ator = rotina if acao is AcaoDoPedido.EXPIRAR else v1["ator"]
        dados = v1 | {"acao": acao.value, "ator": ator}
        assert ComandoDoPedido.model_validate(dados).para_comparar() == dados


def test_o_que_conta_como_o_mesmo_comando() -> None:
    comando = ComandoDoPedido.model_validate(exemplos.CONFIRMAR_PELO_LINK)
    outro = ComandoDoPedido.model_validate(exemplos.CONFIRMAR_DE_NOVO)
    assert outro != comando
    assert outro.para_comparar() == comando.para_comparar()
    da_conversa = {"origem": OrigemDoComando.CONVERSA, "pagador": None}
    assert comando.model_copy(update=da_conversa).para_comparar() == comando.para_comparar()
    for mudanca in ({"revisao": 3}, {"versao_esperada": 3}):
        assert comando.model_copy(update=mudanca).para_comparar() != comando.para_comparar()
    # Fora da confirmação, a validade segue fazendo parte do comando, como antes.
    preparo = ComandoDoPedido.model_validate(exemplos.INICIAR_PREPARO)
    tarde = {**exemplos.INICIAR_PREPARO, "valida_ate": "2027-01-15T19:00:00Z"}
    assert ComandoDoPedido.model_validate(tarde).para_comparar() != preparo.para_comparar()


@pytest.mark.parametrize("caso", CASOS_V1, ids=lambda c: c.nome)
def test_implementacao_do_v1_anterior_continua_passando(caso: CasoDeContrato) -> None:
    """Só os ganchos de antes do link, sem conferir destino nem saber de origem e pagador."""

    class SoV1:
        def __init__(self) -> None:
            self._falso = pedido_falso()
            self.comandos = self

        def __getattr__(self, nome: str) -> Any:
            if nome not in dir(ImplementacaoDePedido):
                raise AttributeError(nome)
            return getattr(self._falso, nome)

        def revisar(self, pedido: PedidoDeRevisao) -> RevisaoCriada | ComandoNegado:
            return self._falso.comandos.revisar(pedido)

        def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
            assert comando.origem is None
            assert comando.pagador is None
            self._falso.mostrar_destino(comando.pedido, comando.revisao)
            return self._falso.comandos.executar(comando)

    caso.verificar(caso.executar(SoV1()))


def test_cenario_sem_variacao_nao_serve() -> None:
    cenario = cenario_ficticio()
    simples = cenario.itens[1]
    with pytest.raises(ValueError, match="variação"):
        casos_de_contrato(dataclasses.replace(cenario, itens=(simples, simples)))


@pytest.mark.parametrize("campo", ["nome", "variacao", "unitario"])
def test_casos_reprovam_linha_que_nao_copia_o_catalogo(campo: str) -> None:
    trocas = {"nome": "Outro nome", "variacao": None, "unitario": None}

    def estragar(revisao: RevisaoDoPedido) -> RevisaoDoPedido:
        linhas = list(revisao.preco.linhas)
        if campo == "unitario":
            # Troca os preços entre si, com as quantidades que mantêm o total.
            a, b = linhas[0], linhas[1]
            total = a.total.somar(b.total)
            um = a.unitario.model_copy(update={"centavos": 1})
            resto = total.model_copy(update={"centavos": total.centavos - a.quantidade})
            linhas = [
                a.model_copy(update={"unitario": um}),
                b.model_copy(update={"unitario": resto, "quantidade": 1}),
            ]
        else:
            linhas[0] = linhas[0].model_copy(update={campo: trocas[campo]})
        preco = PrecoDecomposto.compor(tuple(linhas), taxas=revisao.preco.taxas)
        return revisao.model_copy(update={"preco": preco})

    class Estraga(_Embrulho):
        def __init__(self) -> None:
            super().__init__()
            consulta = self._falso.consulta

            class Consulta:
                situacao = staticmethod(consulta.situacao)

                def revisao(self, loja: Any, pedido: Any, numero: int | None = None) -> Any:
                    lida = consulta.revisao(loja, pedido, numero)
                    return estragar(lida) if lida else None

            self.consulta = Consulta()

        def revisar(self, pedido: PedidoDeRevisao) -> RevisaoCriada | ComandoNegado:
            saida = super().revisar(pedido)
            if isinstance(saida, RevisaoCriada):
                return saida.model_copy(update={"revisao": estragar(saida.revisao)})
            return saida

    _reprova("revisão com preço do catálogo e taxa", Estraga())


class _ComparaTudo(_Embrulho):
    """A regra de antes: outro e-mail na mesma chave seria outro comando."""

    def __init__(self) -> None:
        super().__init__()
        self._vistos: dict[str, ComandoDoPedido] = {}

    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        if self._vistos.get(comando.chave, comando) != comando:
            raise ChaveDeComandoReutilizada("chave já usada com outro comando")
        saida = super().executar(comando)
        if isinstance(saida, ComandoAplicado):
            self._vistos[comando.chave] = comando
        return saida


class _GuardaOEmailAntes(_Embrulho):
    """Grava o e-mail fora da transação, antes de saber se a confirmação valeu."""

    def __init__(self) -> None:
        super().__init__()
        self._soltos: dict[PedidoRef, str] = {}

    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        if comando.pagador is not None:
            self._soltos[comando.pedido] = comando.pagador.email
        return super().executar(comando)

    def email_gravado(self, pedido: PedidoRef) -> str | None:
        return self._soltos.get(pedido)


class _SemAOrigem(_Embrulho):
    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        saida = super().executar(comando)
        if isinstance(saida, ComandoAplicado):
            recibo = saida.recibo.model_copy(update={"origem": None})
            return saida.model_copy(update={"recibo": recibo})
        return saida


class _SemRegra(_Embrulho):
    """Kernel que esqueceu uma regra: antes de cada comando, o ensaio a satisfaz por ele."""

    def __init__(self, satisfazer: Callable[[PedidoFalso, ComandoDoPedido], None]) -> None:
        super().__init__()
        self._satisfazer = satisfazer

    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        self._satisfazer(self._falso, comando)
        return super().executar(comando)


class _NaoExigeOEmail(_Embrulho):
    """Aceita a confirmação sem o e-mail que o provedor exige."""

    def exigir_email(self) -> None:
        return None


class _SemOLimite(_Embrulho):
    def __init__(self, esquecido: str) -> None:
        super().__init__()
        self._esquecido = esquecido

    def limitar(self, **limites: int) -> None:
        limites.pop(self._esquecido, None)
        self._falso.limitar(**limites)


class _MostraQualquerRevisao(_Embrulho):
    """Guarda que mostrou o destino do pedido, sem guardar de qual revisão."""

    def mostrar_destino(
        self, pedido: PedidoRef, revisao: int, envio: EnvioDoDestino = EnvioDoDestino.EFETIVADO
    ) -> None:
        for numero in range(1, 5):
            self._falso.mostrar_destino(pedido, numero, envio)


class _DaPorMostrado(_Embrulho):
    """Toma este fim do envio por destino mostrado."""

    def __init__(self, tomado: EnvioDoDestino) -> None:
        super().__init__()
        self._tomado = tomado

    def mostrar_destino(
        self, pedido: PedidoRef, revisao: int, envio: EnvioDoDestino = EnvioDoDestino.EFETIVADO
    ) -> None:
        certo = EnvioDoDestino.EFETIVADO if envio is self._tomado else envio
        self._falso.mostrar_destino(pedido, revisao, certo)


class _CorrigeSemConferir(_Embrulho):
    """Kernel que não confere um dado da correção: negada por ele, o ensaio o acerta."""

    def __init__(self, esquecido: str, motivo: MotivoDaNegativa) -> None:
        super().__init__()
        self._esquecido = esquecido
        self._motivo = motivo

    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        saida = super().executar(comando)
        atual = self._falso.consulta.situacao(comando.loja, comando.pedido)
        negada = isinstance(saida, ComandoNegado) and saida.motivo is self._motivo
        if comando.acao is AcaoDoPedido.CORRIGIR_EMAIL and negada and atual is not None:
            certo: dict[str, object] = {
                "ator": cenario_ficticio().cliente,
                "valida_ate": self._falso.agora() + timedelta(days=1),
                "versao_esperada": atual.versao,
            }
            certa = comando.model_copy(update={self._esquecido: certo[self._esquecido]})
            return super().executar(certa)
        return saida


class _CorrigeSemConfiguracao(_Embrulho):
    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        if comando.acao is AcaoDoPedido.CORRIGIR_EMAIL:
            self._falso._estado.configurada = True
        return super().executar(comando)


class _EmailFicaDepoisDeCobrar(_Embrulho):
    def emitir_cobranca(self, cobranca: str, pedido: PedidoRef, revisao: int) -> None:
        email = self._falso.email_gravado(pedido)
        self._falso.emitir_cobranca(cobranca, pedido, revisao)
        if email is not None:
            self._falso._estado.emails[pedido] = email


class _RepeticaoRegrava(_Embrulho):
    """Só regrava o que falta: a troca do primeiro e-mail já é outro erro."""

    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        saida = super().executar(comando)
        if isinstance(saida, ComandoAplicado) and saida.repetido and comando.pagador is not None:
            self._falso._estado.emails.setdefault(comando.pedido, comando.pagador.email)
        return saida


class _ContaErrado(_Embrulho):
    """Conta os pedidos abertos com outra regra."""

    def __init__(self, *, todas_as_lojas: bool, estados: set[EstadoDoPedido]) -> None:
        super().__init__()
        estado = self._falso._estado

        def abertos(loja: LojaRef) -> list[str]:
            return [
                r.revisoes[0].cliente
                for r in estado.pedidos.values()
                if (todas_as_lojas or r.atual.loja == loja) and r.atual.estado in estados
            ]

        setattr(estado, "abertos", abertos)  # noqa: B010


class _ContaAntesDeConfirmar(_Embrulho):
    """Conta numa transação e confirma em outra: as simultâneas veem a mesma vaga."""

    def __init__(self) -> None:
        super().__init__()
        self._limites = {"loja": 10, "cliente": 10}

    def limitar(self, **limites: int) -> None:
        self._limites = {"loja": 10, "cliente": 10} | limites
        self._falso.limitar(correcoes=limites.get("correcoes", 10))

    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        estado, m = self._falso._estado, MotivoDaNegativa
        registro = estado.pedidos.get(comando.pedido)
        rascunho = registro is not None and registro.atual.estado is EstadoDoPedido.RASCUNHO
        if comando.acao is AcaoDoPedido.CONFIRMAR and registro is not None and rascunho:
            abertos = estado.abertos(comando.loja)
            time.sleep(0.1)
            if abertos.count(registro.revisoes[0].cliente) >= self._limites["cliente"]:
                return ComandoNegado(motivo=m.LIMITE_DO_CLIENTE, atual=registro.atual)
            if len(abertos) >= self._limites["loja"]:
                return ComandoNegado(motivo=m.LIMITE_DA_LOJA, atual=registro.atual)
        return super().executar(comando)


class _RessalvaTravaOCancelamento(_Embrulho):
    def __init__(self, motivo: MotivoDaNegativa) -> None:
        super().__init__()
        self._motivo = motivo

    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        leitura = self._falso._estado.leituras.get(comando.pedido)
        if comando.acao is AcaoDoPedido.CANCELAR and leitura is self._motivo:
            atual = self._falso.consulta.situacao(comando.loja, comando.pedido)
            return ComandoNegado(motivo=leitura, atual=atual)
        return super().executar(comando)


CONFIRMA = "o link grava o primeiro e-mail e a origem"
NEGADA = "confirmação negada não grava o e-mail"
DESFEITA = "o e-mail sai com a confirmação desfeita"
DESTINO = "entrega exige o destino da revisão mostrado"
CORRIGE = "corrige o e-mail só depois da recusa"
TETO = "teto e prazo da correção"
ENVIO = "só o envio efetivado mostra o destino"
NASCE = "o e-mail sai quando a cobrança nasce"
DO_CLIENTE = "limite de pedidos abertos do cliente"
DA_LOJA = "limite de pedidos abertos da loja"
SIMULTANEAS = "confirmações simultâneas respeitam o limite"
CONFERE = "a correção confere cliente, validade, versão e configuração"
CANCELA = "a equipe cancela cobrança com ressalva"
AGUARDANDO, ACEITO = EstadoDoPedido.AGUARDANDO_ACEITE, EstadoDoPedido.ACEITO


@pytest.mark.parametrize(
    ("nova", "reprovados"),
    [
        pytest.param(_ComparaTudo, {CONFIRMA, CORRIGE}, id="outro e-mail é outro comando"),
        pytest.param(
            _GuardaOEmailAntes,
            {
                CONFIRMA,
                NEGADA,
                DESFEITA,
                DESTINO,
                CORRIGE,
                DA_LOJA,
                ENVIO,
                NASCE,
                SIMULTANEAS,
                CONFERE,
            },
            id="e-mail fora da transação",
        ),
        pytest.param(
            _SemAOrigem, {CONFIRMA, "o recibo não inventa a origem", CORRIGE}, id="origem"
        ),
        pytest.param(
            lambda: _SemRegra(lambda falso, c: falso.mostrar_destino(c.pedido, c.revisao)),
            {DESTINO, ENVIO},
            id="destino",
        ),
        pytest.param(
            lambda: _SemOLimite("cliente"),
            {DO_CLIENTE, SIMULTANEAS},
            id="sem limite do cliente",
        ),
        pytest.param(
            lambda: _SemOLimite("loja"),
            {DA_LOJA, SIMULTANEAS},
            id="sem limite da loja",
        ),
        pytest.param(lambda: _SemOLimite("correcoes"), {TETO}, id="sem teto de correções"),
        pytest.param(_MostraQualquerRevisao, {DESTINO}, id="destino de outra revisão"),
        pytest.param(
            lambda: _SemRegra(lambda falso, c: falso.recusar_email(c.pedido)),
            {CORRIGE},
            id="corrige sem recusa",
        ),
        pytest.param(
            lambda: _SemRegra(lambda falso, c: falso.ler_cobranca(c.pedido, None)),
            {"cobrança com ressalva impede o preparo"},
            id="preparo sem ver a cobrança",
        ),
        pytest.param(
            _NaoExigeOEmail, {"e-mail exigido e ausente nega"}, id="confirma sem o e-mail"
        ),
        *(
            pytest.param(partial(_DaPorMostrado, envio), {ENVIO}, id=f"destino {envio.value}")
            for envio in EnvioDoDestino
            if envio is not EnvioDoDestino.EFETIVADO
        ),
        *(
            pytest.param(
                partial(_CorrigeSemConferir, campo, motivo), {CONFERE}, id=f"corrige sem {campo}"
            )
            for campo, motivo in (
                ("ator", MotivoDaNegativa.NAO_ENCONTRADO),
                ("valida_ate", MotivoDaNegativa.COMANDO_VENCIDO),
                ("versao_esperada", MotivoDaNegativa.VERSAO_OBSOLETA),
            )
        ),
        pytest.param(_CorrigeSemConfiguracao, {CONFERE}, id="corrige sem configuração"),
        pytest.param(_EmailFicaDepoisDeCobrar, {NASCE}, id="e-mail fica depois de cobrar"),
        pytest.param(_RepeticaoRegrava, {NASCE}, id="repetição regrava o e-mail"),
        pytest.param(
            lambda: _ContaErrado(todas_as_lojas=True, estados={AGUARDANDO, ACEITO}),
            {DO_CLIENTE, DA_LOJA},
            id="limite soma as lojas",
        ),
        pytest.param(
            lambda: _ContaErrado(todas_as_lojas=False, estados={AGUARDANDO}),
            {DO_CLIENTE, DA_LOJA},
            id="aceito fora do limite",
        ),
        pytest.param(_ContaAntesDeConfirmar, {SIMULTANEAS}, id="conta antes de confirmar"),
        *(
            pytest.param(
                partial(_RessalvaTravaOCancelamento, motivo), {CANCELA}, id=f"trava {motivo.value}"
            )
            for motivo in IMPEDEM_O_PREPARO
        ),
    ],
)
def test_casos_do_link_reprovam_quem_erra_a_regra(
    nova: Callable[[], object], reprovados: set[str]
) -> None:
    falharam = set()
    for caso in CASOS_DO_LINK:
        try:
            caso.verificar(caso.executar(nova()))
        except AssertionError:
            falharam.add(caso.nome)
    assert falharam == reprovados


def test_confirmacoes_simultaneas_nao_passam_do_limite_nem_trocam_o_email() -> None:
    falso = pedido_falso()
    falso.limitar(loja=1)
    comandos = []
    for numero in (1, 2):
        roteiro = Roteiro(falso, cenario_ficticio(), numero)
        roteiro.levar_a(EstadoDoPedido.RASCUNHO)
        roteiro.mostrar_destino()
        comandos += [
            roteiro.comando(
                AcaoDoPedido.CONFIRMAR,
                origem=OrigemDoComando.LINK,
                pagador=Pagador(email=f"pessoa{n}@example.com"),
            )
            for n in range(6)
        ]
    with ThreadPoolExecutor(8) as executor:
        saidas = list(executor.map(falso.comandos.executar, comandos))
    novas = [s for s in saidas if isinstance(s, ComandoAplicado) and not s.repetido]
    negadas = [s for s in saidas if isinstance(s, ComandoNegado)]
    assert len(novas) == 1
    assert len(negadas) == 6
    assert {negada.motivo for negada in negadas} == {MotivoDaNegativa.LIMITE_DA_LOJA}


def test_fake_so_cobra_o_destino_mostrado_quando_o_teste_pede() -> None:
    """Quem usa o fake como no v1 confirma entrega sem mostrar o endereço."""
    c = cenario_ficticio()
    saidas = []
    for cobra in (False, True):
        fake = pedido_falso(c)
        if cobra:
            fake.exigir_destino_mostrado()
        r = Roteiro(fake, c)
        r.levar_a(EstadoDoPedido.RASCUNHO)
        saidas.append(fake.comandos.executar(r.comando(AcaoDoPedido.CONFIRMAR)))
    assert isinstance(saidas[0], ComandoAplicado)
    assert isinstance(saidas[1], ComandoNegado)
    assert saidas[1].motivo is MotivoDaNegativa.DESTINO_NAO_MOSTRADO


def test_casos_do_link_reprovam_a_regra_do_destino_desligada() -> None:
    """Ter o gancho que liga a regra não basta: o kit não o chama."""
    falharam = set()
    for caso in CASOS_DO_LINK:
        try:
            caso.verificar(caso.executar(pedido_falso()))
        except AssertionError:
            falharam.add(caso.nome)
    assert falharam == {DESTINO, ENVIO}
