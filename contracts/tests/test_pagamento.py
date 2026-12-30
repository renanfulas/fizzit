"""Contrato de pagamento v1: modelos, exemplos, fake e os casos contra implementações erradas."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import timedelta
from itertools import permutations
from typing import Any

import pytest
from pydantic import ValidationError

from contracts.examples import pagamento as exemplos
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.pagamento import (
    AvisoRecebido,
    ImplementacaoDePagamento,
    PagamentoFalso,
    casos_de_contrato,
    casos_do_link,
    cobranca_ficticia,
)
from contracts.pagamento import (
    EMAIL_DO_PAGADOR_INVALIDO,
    AvisoDePagamento,
    CapacidadesDePagamento,
    Cobranca,
    CobrancaIlegivel,
    ConsultaDePagamento,
    Estorno,
    LeitorDeAvisoDePagamento,
    LeituraDivergente,
    ListagemDeCobrancas,
    Pagador,
    PedidoDeCobranca,
    PedidoDeEstorno,
    PeriodoDeCobrancas,
    ProvedorDePagamento,
)
from contracts.provedor import (
    ConsultaIndisponivel,
    NaoLocalizado,
    OperacaoDesconhecida,
    OperacaoRecusada,
)

CASOS_V1 = casos_de_contrato()
CASOS = [*CASOS_V1, *casos_do_link()]


def _reprova(nome: str, impl: object) -> None:
    caso = next(caso for caso in CASOS if caso.nome == nome)
    with pytest.raises(AssertionError):
        caso.verificar(caso.executar(impl))


def test_exemplos_validos() -> None:
    PedidoDeCobranca.model_validate(exemplos.PEDIDO_DE_COBRANCA)
    PedidoDeCobranca.model_validate(exemplos.PEDIDO_COM_PAGADOR)
    PedidoDeEstorno.model_validate(exemplos.ESTORNO_AUTOMATICO)
    PeriodoDeCobrancas.model_validate(exemplos.PERIODO)
    CobrancaIlegivel.model_validate(exemplos.CONTESTADA_NA_LISTA)
    CobrancaIlegivel.model_validate(exemplos.ILEGIVEL_NA_LISTA)
    assert Cobranca.model_validate(exemplos.PAGA).quitada
    assert not Cobranca.model_validate(exemplos.ESTORNADA_EM_PARTE).quitada


@pytest.mark.parametrize(
    ("modelo", "dados"),
    [
        pytest.param(modelo, dados, id=nome)
        for modelo, invalidos in (
            (Cobranca, exemplos.COBRANCAS_INVALIDAS),
            (PedidoDeCobranca, exemplos.PEDIDOS_INVALIDOS),
            (PedidoDeEstorno, exemplos.ESTORNOS_INVALIDOS),
            (PeriodoDeCobrancas, exemplos.PERIODOS_INVALIDOS),
            (CobrancaIlegivel, exemplos.MARCAS_INVALIDAS),
        )
        for nome, dados in invalidos.items()
    ],
)
def test_exemplos_invalidos(modelo: Any, dados: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        modelo.model_validate(dados)


def test_estado_final_nao_depende_da_ordem_das_leituras() -> None:
    leituras = [
        Cobranca.model_validate(dados)
        for dados in (
            exemplos.ABERTA,
            exemplos.EXPIRADA,
            exemplos.PAGA,
            exemplos.ESTORNADA_EM_PARTE,
            {**exemplos.ESTORNADA_EM_PARTE, "valor_estornado": {"centavos": 2000, "moeda": "BRL"}},
        )
    ]
    for ordem in permutations(leituras):
        atual = ordem[0]
        for leitura in ordem[1:]:
            atual = atual.avancar(leitura)
        assert atual == leituras[-1]


@pytest.mark.parametrize(
    "mudanca",
    [
        {"id_externo": "prov-0002"},
        {"chave": "cobranca-0002"},
        {"valor": {"centavos": 1, "moeda": "BRL"}},
    ],
)
def test_leitura_de_outra_cobranca_nao_avanca(mudanca: dict[str, Any]) -> None:
    aberta = Cobranca.model_validate(exemplos.ABERTA)
    with pytest.raises(LeituraDivergente):
        aberta.avancar(Cobranca.model_validate({**exemplos.PAGA, **mudanca}))


def _estorno(estado: str, hora: str) -> Estorno:
    base = {k: v for k, v in exemplos.ESTORNO_AUTOMATICO.items() if k != "autorizacao"}
    lido_em = f"2027-01-15T{hora}:00Z"
    return Estorno.model_validate(
        {**base, "id_externo": "est-0001", "estado": estado, "lido_em": lido_em}
    )


@pytest.mark.parametrize("hora", ["12:59", "13:00", "13:01"])
@pytest.mark.parametrize(("fim", "outro"), [("efetivado", "recusado"), ("recusado", "efetivado")])
def test_estorno_terminado_nao_volta_e_a_contradicao_e_alerta(
    fim: str, outro: str, hora: str
) -> None:
    terminado = _estorno(fim, "13:00")
    assert _estorno("solicitado", hora).avancar(terminado) is terminado
    assert terminado.avancar(_estorno(fim, hora)) is terminado
    with pytest.raises(LeituraDivergente):
        terminado.avancar(_estorno(outro, hora))
    solicitado = _estorno("solicitado", hora)
    if hora == "13:01":
        with pytest.raises(LeituraDivergente):
            terminado.avancar(solicitado)
    else:
        assert terminado.avancar(solicitado) is terminado


def test_aviso_nao_tem_onde_por_estado_nem_valor() -> None:
    for campo in ("estado", "valor", "chave"):
        with pytest.raises(ValidationError):
            AvisoDePagamento.model_validate({"cobranca": "prov-0001", campo: "paga"})


def test_codigo_pix_nao_aparece_no_repr() -> None:
    assert "PIX-FICTICIO" not in repr(Cobranca.model_validate(exemplos.ABERTA))


def test_email_do_pagador_nao_aparece_no_repr() -> None:
    pedido = PedidoDeCobranca.model_validate(exemplos.PEDIDO_COM_PAGADOR)
    assert "example.com" not in repr(pedido) + str(pedido) + repr(pedido.pagador)


@pytest.mark.parametrize(
    ("modelo", "dados", "campo"),
    [
        (Pagador, {"email": "cliente@example.com "}, ("email",)),
        (Pagador, {"email": "cliente@example.com", "nome": "Cliente Teste"}, ("nome",)),
        (PedidoDeCobranca, {"pagador": {"email": "cliente@example.com "}}, ("pagador", "email")),
        (PedidoDeCobranca, {"pagador": "cliente@example.com"}, ("pagador",)),
        (PedidoDeCobranca, {"revisao": 0}, ("revisao",)),
        (PedidoDeCobranca, {"empresa": {"tenant_id": "conta-bbbbbbbbbbbbbbbbr", "id": "e-1"}}, ()),
        (PedidoDeCobranca, {"chave": None}, ("chave",)),
    ],
)
def test_erro_de_validacao_nao_guarda_o_email(
    modelo: Any, dados: dict[str, Any], campo: tuple[str, ...]
) -> None:
    if modelo is PedidoDeCobranca:
        dados = {**exemplos.PEDIDO_COM_PAGADOR, **dados}
    caminhos: list[Callable[[], Any]] = [
        lambda: modelo.model_validate(dados),
        lambda: modelo(**dados),
        lambda: modelo.model_validate_json(json.dumps(dados)),
    ]
    for validar in caminhos:
        with pytest.raises(ValidationError) as pego:
            validar()
        erro = pego.value
        assert campo in [linha["loc"] for linha in erro.errors()]
        assert "example.com" not in f"{erro!r}{erro}{erro.errors()}{erro.json()}"
        assert erro.__cause__ is None
        assert erro.__context__ is None


@pytest.mark.parametrize("modelo", [Pagador, PedidoDeCobranca])
@pytest.mark.parametrize(
    "corpo",
    [
        '{"email":"cliente@example.com", ',
        b'{"email":"cliente@example.com\xff"}',
        "[" * 1000 + "cliente@example.com",
        "\ud800cliente@example.com",
    ],
    ids=["cortado", "fora do utf-8", "aninhado demais", "surrogate"],
)
def test_json_malformado_nao_guarda_o_email(modelo: Any, corpo: str | bytes) -> None:
    with pytest.raises(ValidationError) as pego:
        modelo.model_validate_json(corpo)
    erro = pego.value
    assert [linha["input"] for linha in erro.errors()] == [None]
    assert "example.com" not in f"{erro!r}{erro}{erro.errors()}{erro.json()}"
    assert erro.__cause__ is None
    assert erro.__context__ is None


def test_falta_de_campo_com_pagador_nao_guarda_o_email() -> None:
    dados = {k: v for k, v in exemplos.PEDIDO_COM_PAGADOR.items() if k != "expira_em"}
    with pytest.raises(ValidationError) as pego:
        PedidoDeCobranca.model_validate(dados)
    assert [linha["type"] for linha in pego.value.errors()] == ["missing"]
    assert "example.com" not in str(pego.value.errors())


VARIANTES: dict[str, dict[str, bool]] = {
    "padrao": {},
    "nao localiza": {"localiza_cobranca_por_chave": False, "localiza_estorno_por_chave": False},
    "so localiza cobranca": {"localiza_estorno_por_chave": False},
    "so localiza estorno": {"localiza_cobranca_por_chave": False},
    "exige e-mail": {"exige_email_do_pagador": True},
    "assina a query": {"aviso_assina_consulta": True},
}


@pytest.mark.parametrize("opcoes", VARIANTES.values(), ids=VARIANTES.keys())
@pytest.mark.parametrize("caso", CASOS, ids=lambda c: c.nome)
def test_fake_cumpre_o_contrato(caso: CasoDeContrato, opcoes: dict[str, Any]) -> None:
    caso.verificar(caso.executar(PagamentoFalso(**opcoes)))


def test_portas_separadas() -> None:
    falso = PagamentoFalso()
    assert isinstance(falso.provedor, ProvedorDePagamento)
    assert isinstance(falso.consulta, ConsultaDePagamento)
    assert isinstance(falso.avisos, LeitorDeAvisoDePagamento)
    assert isinstance(falso.listagem, ListagemDeCobrancas)
    assert not isinstance(falso.consulta, ProvedorDePagamento)
    assert not isinstance(falso.consulta, ListagemDeCobrancas)


# Os casos precisam reprovar quem quebra o contrato.


class _Embrulho:
    """``PagamentoFalso`` em que cada teste troca uma porta."""

    provedor: Any
    consulta: Any
    avisos: Any

    def __init__(self, **opcoes: Any) -> None:
        self._falso = PagamentoFalso(**opcoes)
        self.provedor = self._falso.provedor
        self.consulta = self._falso.consulta
        self.avisos = self._falso.avisos
        self.listagem: Any = self._falso.listagem

    def __getattr__(self, nome: str) -> Any:
        return getattr(self._falso, nome)


class _ProvedorTrocado:
    def __init__(self, falso: PagamentoFalso) -> None:
        self._falso = falso

    def __getattr__(self, nome: str) -> Any:
        return getattr(self._falso.provedor, nome)


def test_casos_reprovam_cobranca_nova_depois_do_tempo_esgotado() -> None:
    class CobraDeNovo(_ProvedorTrocado):
        def cobrar(self, pedido: PedidoDeCobranca) -> Cobranca:
            try:
                return self._falso.provedor.cobrar(pedido)
            except OperacaoDesconhecida:
                outra = pedido.model_copy(update={"chave": f"{pedido.chave}-2"})
                return self._falso.provedor.cobrar(outra)

    impl = _Embrulho()
    impl.provedor = CobraDeNovo(impl._falso)
    _reprova("tempo esgotado é desconhecido e se consulta", impl)


def test_casos_reprovam_chave_nova_a_cada_chamada() -> None:
    class ChaveNova(_ProvedorTrocado):
        vezes = 0

        def cobrar(self, pedido: PedidoDeCobranca) -> Cobranca:
            self.vezes += 1
            chave = f"{pedido.chave}-{self.vezes}"
            criada = self._falso.provedor.cobrar(pedido.model_copy(update={"chave": chave}))
            return criada.model_copy(update={"chave": pedido.chave})

    impl = _Embrulho()
    impl.provedor = ChaveNova(impl._falso)
    _reprova("a mesma chave não cobra duas vezes", impl)


def test_casos_reprovam_falha_de_leitura_que_autoriza_cobrar() -> None:
    class SempreAusente:
        def consultar(self, cobranca: str) -> None:
            return None

        def consultar_por_chave(self, chave: str) -> NaoLocalizado:
            return NaoLocalizado(conclusiva=True)

    impl = _Embrulho()
    impl.consulta = SempreAusente()
    _reprova("ausência e falha de leitura", impl)


def test_casos_reprovam_aviso_sem_autenticacao() -> None:
    class ConfiaNoCorpo:
        def ler(self, cabecalhos: object, corpo: bytes, consulta: object) -> AvisoDePagamento:
            return AvisoDePagamento(cobranca="prov-0001")

    impl = _Embrulho()
    impl.avisos = ConfiaNoCorpo()
    _reprova("aviso só aponta a cobrança", impl)


@pytest.mark.parametrize("assina_consulta", [True, False], ids=["query", "corpo"])
def test_casos_reprovam_id_tirado_do_que_a_assinatura_nao_cobre(assina_consulta: bool) -> None:
    class UsaAOutraParte:
        def __init__(self, falso: PagamentoFalso) -> None:
            self._falso = falso

        def ler(self, cabecalhos: Any, corpo: bytes, consulta: Any) -> AvisoDePagamento:
            self._falso.avisos.ler(cabecalhos, corpo, consulta)
            solta = json.loads(corpo) if assina_consulta else consulta
            return AvisoDePagamento(cobranca=solta["cobranca"])

    impl = _Embrulho(aviso_assina_consulta=assina_consulta)
    impl.avisos = UsaAOutraParte(impl._falso)
    _reprova("aviso só aponta a cobrança", impl)


def test_casos_reprovam_ensaio_que_nao_adultera_o_aviso() -> None:
    class NaoAdultera(_Embrulho):
        def aviso_adulterado(self, cobranca: str) -> AvisoRecebido:
            return self._falso.aviso(cobranca)

    _reprova("aviso só aponta a cobrança", NaoAdultera())


def test_casos_reprovam_email_inventado() -> None:
    class Inventa(_ProvedorTrocado):
        def cobrar(self, pedido: PedidoDeCobranca) -> Cobranca:
            pagador = pedido.pagador or Pagador(email="loja@example.com")
            return self._falso.provedor.cobrar(pedido.model_copy(update={"pagador": pagador}))

    impl = _Embrulho(exige_email_do_pagador=True)
    impl.provedor = Inventa(impl._falso)
    _reprova("sem o e-mail exigido não envia", impl)


def test_casos_reprovam_quem_diz_localizar_estorno_e_nao_localiza() -> None:
    class DizQueLocaliza(_ProvedorTrocado):
        def descrever(self) -> CapacidadesDePagamento:
            atual = self._falso.provedor.descrever()
            return atual.model_copy(update={"localiza_estorno_por_chave": True})

    impl = _Embrulho(localiza_estorno_por_chave=False)
    impl.provedor = DizQueLocaliza(impl._falso)
    _reprova("estorno não se repete", impl)


def test_vencimento_no_passado_nao_cobra() -> None:
    falso = PagamentoFalso(agora=cobranca_ficticia().expira_em)
    with pytest.raises(Exception, match="vencimento_no_passado"):
        falso.provedor.cobrar(cobranca_ficticia())
    assert falso.cobrancas_criadas() == 0


def _estornada(centavos: int) -> dict[str, Any]:
    estado = "estornada" if centavos == 4800 else "estornada_em_parte"
    valor = {"centavos": centavos, "moeda": "BRL"}
    return {**exemplos.PAGA, "estado": estado, "valor_estornado": valor}


CANCELADA = {**exemplos.EXPIRADA, "estado": "cancelada"}
# Cada degrau é mais avançado que o anterior; dentro dele, uma leitura não muda a outra.
DEGRAUS: list[dict[str, dict[str, Any]]] = [
    {"aberta": exemplos.ABERTA},
    {"expirada": exemplos.EXPIRADA, "cancelada": CANCELADA},
    {"paga": exemplos.PAGA},
    {"estorno de 1000": _estornada(1000)},
    {"estorno de 2000": _estornada(2000)},
    {"estornada": _estornada(4800)},
]
LEITURAS = [
    pytest.param(degrau, dados, id=nome)
    for degrau, iguais in enumerate(DEGRAUS)
    for nome, dados in iguais.items()
]


@pytest.mark.parametrize(("degrau_lido", "lido"), LEITURAS)
@pytest.mark.parametrize(("degrau_sabido", "sabido"), LEITURAS)
def test_so_a_leitura_mais_nova_que_volta_atras_e_alerta(
    degrau_sabido: int, sabido: dict[str, Any], degrau_lido: int, lido: dict[str, Any]
) -> None:
    atual = Cobranca.model_validate({**sabido, "lida_em": "2027-01-15T13:00:00Z"})
    antiga, mesma_hora, mais_nova = (
        Cobranca.model_validate({**lido, "lida_em": f"2027-01-15T{hora}:00Z"})
        for hora in ("12:59", "13:00", "13:01")
    )
    avanca = degrau_lido > degrau_sabido
    for leitura in (antiga, mesma_hora):
        assert atual.avancar(leitura) is (leitura if avanca else atual)
    if degrau_lido < degrau_sabido:
        with pytest.raises(LeituraDivergente):
            atual.avancar(mais_nova)
    else:
        assert atual.avancar(mais_nova) is (mais_nova if avanca else atual)


@pytest.mark.parametrize("hora", ["12:59", "13:00", "13:01"])
@pytest.mark.parametrize("lido", [exemplos.PAGA, _estornada(1000)], ids=["paga", "estornada"])
@pytest.mark.parametrize("sabido", [exemplos.PAGA, _estornada(1000)], ids=["paga", "estornada"])
def test_outro_valor_pago_e_alerta_em_qualquer_ordem(
    sabido: dict[str, Any], lido: dict[str, Any], hora: str
) -> None:
    atual = Cobranca.model_validate({**sabido, "lida_em": "2027-01-15T13:00:00Z"})
    outro = {"valor_pago": {"centavos": 9600, "moeda": "BRL"}}
    leitura = Cobranca.model_validate({**lido, **outro, "lida_em": f"2027-01-15T{hora}:00Z"})
    with pytest.raises(LeituraDivergente):
        atual.avancar(leitura)


@pytest.mark.parametrize("caso", CASOS_V1, ids=lambda c: c.nome)
def test_implementacao_do_v1_anterior_continua_passando(caso: CasoDeContrato) -> None:
    """Só as portas e os ganchos de antes do link, e capacidades sem o campo novo."""

    class ProvedorV1(_ProvedorTrocado):
        def descrever(self) -> CapacidadesDePagamento:
            atual = self._falso.provedor.descrever().model_dump()
            del atual["lista_cobrancas_por_periodo"]
            return CapacidadesDePagamento.model_validate(atual)

    class SoV1:
        def __init__(self) -> None:
            self._falso = PagamentoFalso()
            self.provedor = ProvedorV1(self._falso)

        def __getattr__(self, nome: str) -> Any:
            if nome not in dir(ImplementacaoDePagamento):
                raise AttributeError(nome)
            return getattr(self._falso, nome)

    impl = SoV1()
    assert not impl.provedor.descrever().lista_cobrancas_por_periodo
    caso.verificar(caso.executar(impl))


def test_casos_reprovam_recusa_de_email_sem_o_codigo_neutro() -> None:
    class CodigoDoProvedor(_ProvedorTrocado):
        def cobrar(self, pedido: PedidoDeCobranca) -> Cobranca:
            try:
                return self._falso.provedor.cobrar(pedido)
            except OperacaoRecusada as erro:
                codigo = erro.codigo
            raise OperacaoRecusada(f"xx_{codigo}", definitiva=True)

    impl = _Embrulho(exige_email_do_pagador=True)
    impl.provedor = CodigoDoProvedor(impl._falso)
    _reprova("e-mail recusado é a recusa neutra", impl)


def test_casos_reprovam_toda_recusa_como_email_invalido() -> None:
    class SempreOEmail(_ProvedorTrocado):
        def cobrar(self, pedido: PedidoDeCobranca) -> Cobranca:
            try:
                return self._falso.provedor.cobrar(pedido)
            except OperacaoRecusada:
                pass
            raise OperacaoRecusada(EMAIL_DO_PAGADOR_INVALIDO, definitiva=True)

    impl = _Embrulho(exige_email_do_pagador=True)
    impl.provedor = SempreOEmail(impl._falso)
    _reprova("e-mail recusado é a recusa neutra", impl)


Lista = tuple[Cobranca | CobrancaIlegivel, ...]


def _engole_a_falha(falso: PagamentoFalso, periodo: PeriodoDeCobrancas) -> Lista:
    try:
        return falso.listagem.listar(periodo)
    except ConsultaIndisponivel:
        return ()


def _omite_o_ilegivel(falso: PagamentoFalso, periodo: PeriodoDeCobrancas) -> Lista:
    return tuple(i for i in falso.listagem.listar(periodo) if isinstance(i, Cobranca))


def _cai_com_o_ilegivel(falso: PagamentoFalso, periodo: PeriodoDeCobrancas) -> Lista:
    itens = falso.listagem.listar(periodo)
    if any(isinstance(i, CobrancaIlegivel) for i in itens):
        raise ConsultaIndisponivel("estado_sem_traducao")
    return itens


def _ignora_o_periodo(falso: PagamentoFalso, periodo: PeriodoDeCobrancas) -> Lista:
    agora = falso.agora()
    dia = PeriodoDeCobrancas(desde=agora - timedelta(days=1), ate=agora + timedelta(days=1))
    return falso.listagem.listar(dia)


def _marca_sem_dizer_disputa(falso: PagamentoFalso, periodo: PeriodoDeCobrancas) -> Lista:
    return tuple(
        i.model_copy(update={"codigo": "estado_sem_traducao"})
        if isinstance(i, CobrancaIlegivel)
        else i
        for i in falso.listagem.listar(periodo)
    )


def _agrupa_por_chave(falso: PagamentoFalso, periodo: PeriodoDeCobrancas) -> Lista:
    return tuple({i.chave: i for i in falso.listagem.listar(periodo)}.values())


def _troca_a_chave_da_duplicata(falso: PagamentoFalso, periodo: PeriodoDeCobrancas) -> Lista:
    primeiro, *outros = falso.listagem.listar(periodo)
    return (primeiro, *(i.model_copy(update={"chave": f"{i.chave}-x"}) for i in outros))


def _corte_sem_codigo(falso: PagamentoFalso, periodo: PeriodoDeCobrancas) -> Lista:
    try:
        return falso.listagem.listar(periodo)
    except ConsultaIndisponivel:
        raise ConsultaIndisponivel("fora_do_ar") from None


@pytest.mark.parametrize(
    ("listar", "caso"),
    [
        (_engole_a_falha, "lista incompleta é erro"),
        (_agrupa_por_chave, "lista as duas da mesma chave"),
        (_corte_sem_codigo, "lista incompleta é erro"),
        (_troca_a_chave_da_duplicata, "lista as duas da mesma chave"),
        (_omite_o_ilegivel, "item ilegível vem marcado"),
        (_cai_com_o_ilegivel, "item ilegível vem marcado"),
        (_ignora_o_periodo, "lista as nossas cobranças do período"),
        (_marca_sem_dizer_disputa, "cobrança contestada tem código próprio"),
    ],
)
def test_casos_reprovam_lista_errada(
    listar: Callable[[PagamentoFalso, PeriodoDeCobrancas], Lista], caso: str
) -> None:
    class Listagem:
        def __init__(self, falso: PagamentoFalso) -> None:
            self._falso = falso

        def listar(self, periodo: PeriodoDeCobrancas) -> Lista:
            return listar(self._falso, periodo)

    impl = _Embrulho()
    impl.listagem = Listagem(impl._falso)
    _reprova(caso, impl)


@pytest.mark.parametrize(
    "caso", ["item ilegível vem marcado", "cobrança contestada tem código próprio"]
)
@pytest.mark.parametrize("codigo", [None, "fora_do_ar"], ids=["conclusiva", "outro código"])
def test_casos_reprovam_chave_ilegivel_que_parece_ausente_ou_passageira(
    caso: str, codigo: str | None
) -> None:
    class PorChave:
        def __init__(self, falso: PagamentoFalso) -> None:
            self.consultar = falso.consulta.consultar
            self._falso = falso

        def consultar_por_chave(self, chave: str) -> Cobranca | NaoLocalizado:
            try:
                return self._falso.consulta.consultar_por_chave(chave)
            except ConsultaIndisponivel:
                pass
            if codigo is None:
                return NaoLocalizado(conclusiva=True)
            raise ConsultaIndisponivel(codigo)

    impl = _Embrulho()
    impl.consulta = PorChave(impl._falso)
    _reprova(caso, impl)


def test_casos_da_lista_reprovam_quem_nao_a_declara() -> None:
    _reprova("lista incompleta é erro", PagamentoFalso(lista_cobrancas_por_periodo=False))
