"""Contrato de entrega v1: modelos, exemplos, fake e os casos contra implementações erradas."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from contracts.entrega import (
    AvisoDeEntrega,
    ConsultaDeEntrega,
    Cotacao,
    CotacaoVencida,
    Entrega,
    EstadoDaEntrega,
    LeitorDeAvisoDeEntrega,
    LeituraDeEntregaDivergente,
    PedidoDeDespacho,
    ProvedorDeEntrega,
    ResultadoDoCancelamento,
)
from contracts.examples import entrega as exemplos
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.entrega import EntregaFalsa, casos_de_contrato
from contracts.fakes.pagamento import AvisoRecebido
from contracts.provedor import OperacaoDesconhecida

CASOS = casos_de_contrato()


def _reprova(nome: str, impl: object) -> None:
    caso = next(caso for caso in CASOS if caso.nome == nome)
    with pytest.raises(AssertionError):
        caso.verificar(caso.executar(impl))


def test_exemplos_validos() -> None:
    PedidoDeDespacho.model_validate(exemplos.DESPACHO)
    assert Entrega.model_validate(exemplos.ENTREGUE).terminou
    negado = ResultadoDoCancelamento.model_validate(exemplos.CANCELAMENTO_NEGADO)
    assert not negado.entrega.terminou
    assert negado.custo is None


@pytest.mark.parametrize(
    ("modelo", "dados"),
    [
        pytest.param(modelo, dados, id=nome)
        for modelo, invalidos in (
            (PedidoDeDespacho, exemplos.DESPACHOS_INVALIDOS),
            (Entrega, exemplos.ENTREGAS_INVALIDAS),
            (ResultadoDoCancelamento, exemplos.CANCELAMENTOS_INVALIDOS),
        )
        for nome, dados in invalidos.items()
    ],
)
def test_exemplos_invalidos(modelo: Any, dados: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        modelo.model_validate(dados)


def test_dado_pessoal_fora_do_repr_e_do_erro() -> None:
    pessoais = ("Cliente Teste", "999990000", "Rua Exemplo", "Bairro Exemplo", "00000000")
    texto = repr(PedidoDeDespacho.model_validate(exemplos.DESPACHO))
    destino = {**exemplos.DESPACHO["destino"], "telefone": "999990000 Cliente Teste"}
    with pytest.raises(ValidationError) as erro:
        PedidoDeDespacho.model_validate({**exemplos.DESPACHO, "destino": destino})
    for pessoal in pessoais:
        assert pessoal not in texto
        assert pessoal not in str(erro.value)
    assert "rastreio.example.com" not in repr(Entrega.model_validate(exemplos.COLETADA))


def test_leitura_atrasada_nao_volta_e_a_mais_nova_atualiza() -> None:
    solicitada, coletada, entregue = (
        Entrega.model_validate(d)
        for d in (exemplos.SOLICITADA, exemplos.COLETADA, exemplos.ENTREGUE)
    )
    assert solicitada.avancar(entregue).avancar(coletada) == entregue
    nova = coletada.model_copy(update={"previsao": entregue.lida_em, "lida_em": entregue.lida_em})
    assert coletada.avancar(nova) == nova
    assert nova.avancar(coletada) == nova


def test_dois_fins_ou_outra_entrega_e_alerta() -> None:
    entregue = Entrega.model_validate(exemplos.ENTREGUE)
    sem_ninguem = entregue.model_copy(update={"estado": EstadoDaEntrega.SEM_ENTREGADOR})
    outra = entregue.model_copy(update={"id_externo": "ent-0002"})
    for leitura in (sem_ninguem, outra):
        with pytest.raises(LeituraDeEntregaDivergente):
            entregue.avancar(leitura)


def test_aviso_nao_tem_onde_por_estado() -> None:
    with pytest.raises(ValidationError):
        AvisoDeEntrega.model_validate({"entrega": "ent-0001", "estado": "entregue"})


VARIANTES: dict[str, dict[str, bool]] = {
    "padrao": {},
    "nao localiza": {"localiza_por_chave": False},
    "assina a query": {"aviso_assina_consulta": True},
}


@pytest.mark.parametrize("opcoes", VARIANTES.values(), ids=VARIANTES.keys())
@pytest.mark.parametrize("caso", CASOS, ids=lambda c: c.nome)
def test_fake_cumpre_o_contrato(caso: CasoDeContrato, opcoes: dict[str, Any]) -> None:
    caso.verificar(caso.executar(EntregaFalsa(**opcoes)))


def test_casos_aceitam_provedor_sem_webhook() -> None:
    falsa = EntregaFalsa()
    falsa.avisos = None
    for caso in CASOS[-1:]:
        caso.verificar(caso.executar(falsa))


def test_portas_separadas() -> None:
    falsa = EntregaFalsa()
    assert isinstance(falsa.provedor, ProvedorDeEntrega)
    assert isinstance(falsa.consulta, ConsultaDeEntrega)
    assert isinstance(falsa.avisos, LeitorDeAvisoDeEntrega)
    assert not isinstance(falsa.consulta, ProvedorDeEntrega)


# Os casos precisam reprovar quem quebra o contrato.


class _Embrulho:
    """``EntregaFalsa`` em que cada teste troca uma porta."""

    provedor: Any
    consulta: Any
    avisos: Any

    def __init__(self, **opcoes: Any) -> None:
        self._falsa = EntregaFalsa(**opcoes)
        self.provedor = self._falsa.provedor
        self.consulta = self._falsa.consulta
        self.avisos = self._falsa.avisos

    def __getattr__(self, nome: str) -> Any:
        return getattr(self._falsa, nome)


class _ProvedorTrocado:
    def __init__(self, falsa: EntregaFalsa) -> None:
        self._falsa = falsa

    def __getattr__(self, nome: str) -> Any:
        return getattr(self._falsa.provedor, nome)


def test_casos_reprovam_segundo_entregador_depois_do_tempo_esgotado() -> None:
    class ChamaOutro(_ProvedorTrocado):
        def despachar(self, pedido: PedidoDeDespacho) -> Entrega:
            try:
                return self._falsa.provedor.despachar(pedido)
            except OperacaoDesconhecida:
                outro = pedido.model_copy(update={"chave": f"{pedido.chave}-2"})
                return self._falsa.provedor.despachar(outro)

    impl = _Embrulho()
    impl.provedor = ChamaOutro(impl._falsa)
    _reprova("tempo esgotado é desconhecido e se consulta", impl)


def test_casos_reprovam_quem_ignora_a_validade_da_cotacao() -> None:
    class Renova(_ProvedorTrocado):
        def despachar(self, pedido: PedidoDeDespacho) -> Entrega:
            try:
                return self._falsa.provedor.despachar(pedido)
            except CotacaoVencida:
                eterna = Cotacao.model_validate(
                    {**exemplos.COTACAO, "expira_em": "2099-01-01T00:00:00Z"}
                )
                return self._falsa.provedor.despachar(pedido.model_copy(update={"cotacao": eterna}))

    impl = _Embrulho()
    impl.provedor = Renova(impl._falsa)
    _reprova("cotação vencida não despacha", impl)


def test_casos_reprovam_estado_que_volta() -> None:
    class SemprePrimeira:
        def __init__(self, falsa: EntregaFalsa) -> None:
            self._falsa = falsa

        def __getattr__(self, nome: str) -> Any:
            return getattr(self._falsa.consulta, nome)

        def consultar(self, entrega: str) -> Entrega | None:
            lida = self._falsa.consulta.consultar(entrega)
            return lida and lida.model_copy(update={"estado": EstadoDaEntrega.SOLICITADA})

    impl = _Embrulho()
    impl.consulta = SemprePrimeira(impl._falsa)
    _reprova("o estado avança e não volta", impl)


def test_casos_reprovam_aviso_sem_autenticacao() -> None:
    class ConfiaNoCorpo:
        def ler(self, cabecalhos: object, corpo: bytes, consulta: object) -> AvisoDeEntrega:
            return AvisoDeEntrega(entrega="ent-0001")

    impl = _Embrulho()
    impl.avisos = ConfiaNoCorpo()
    _reprova("aviso só aponta a entrega", impl)


@pytest.mark.parametrize("assina_consulta", [True, False], ids=["query", "corpo"])
def test_casos_reprovam_id_tirado_do_que_a_assinatura_nao_cobre(assina_consulta: bool) -> None:
    class UsaAOutraParte:
        def __init__(self, falsa: EntregaFalsa) -> None:
            self._falsa = falsa

        def ler(self, cabecalhos: Any, corpo: bytes, consulta: Any) -> AvisoDeEntrega:
            assert self._falsa.avisos is not None
            self._falsa.avisos.ler(cabecalhos, corpo, consulta)
            solta = json.loads(corpo) if assina_consulta else consulta
            return AvisoDeEntrega(entrega=solta["entrega"])

    impl = _Embrulho(aviso_assina_consulta=assina_consulta)
    impl.avisos = UsaAOutraParte(impl._falsa)
    _reprova("aviso só aponta a entrega", impl)


def test_casos_reprovam_ensaio_que_nao_adultera_o_aviso() -> None:
    class NaoAdultera(_Embrulho):
        def aviso_adulterado(self, entrega: str) -> AvisoRecebido:
            return self._falsa.aviso(entrega)

    _reprova("aviso só aponta a entrega", NaoAdultera())


@pytest.mark.parametrize(
    "fim",
    [
        EstadoDaEntrega.SEM_ENTREGADOR,
        EstadoDaEntrega.CANCELADA,
        EstadoDaEntrega.DEVOLVIDA,
    ],
)
def test_entrega_viva_lida_depois_do_fim_e_alerta(fim: EstadoDaEntrega) -> None:
    entregue, coletada = (Entrega.model_validate(d) for d in (exemplos.ENTREGUE, exemplos.COLETADA))
    terminada = entregue.model_copy(update={"estado": fim})
    mais_nova = coletada.model_copy(update={"lida_em": terminada.lida_em + timedelta(minutes=5)})
    with pytest.raises(LeituraDeEntregaDivergente):
        terminada.avancar(mais_nova)
    assert terminada.avancar(coletada) == terminada  # leitura atrasada continua sem efeito
