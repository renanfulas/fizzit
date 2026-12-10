"""Fake da reconciliação de envio v1 e casos de contrato compartilhados."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

import pytest

from contracts.canal import (
    CanalDivergente,
    CanalRef,
    ChannelTransport,
    Envio,
    IdentidadeNoCanal,
    ResultadoDesconhecido,
    Texto,
)
from contracts.fakes.canal import INSTANTE_PADRAO, CasoDeContrato
from contracts.fakes.reconciliacao import (
    TransporteReconciliavelFalso,
    casos_de_contrato,
    consulta_ficticia,
)
from contracts.reconciliacao import (
    ConsultaDeReconciliacao,
    ReconciliadorDeEnvio,
    ResultadoDaReconciliacao,
    SituacaoDoEnvio,
)

CONTATO = "contato-ficticio-0001"


def verificar(factory: Callable[[], Any], casos: Iterable[CasoDeContrato]) -> None:
    """Mesmo laço de ``verificar_contrato`` do kit X0.3, que ``contracts`` não pode importar."""
    for caso in casos:
        resultado = caso.executar(factory())
        try:
            caso.verificar(resultado)
        except AssertionError as erro:
            raise AssertionError(f"contrato falhou em {caso.nome}: {erro}") from erro


def _armar(impl: Any) -> None:
    impl.programar_falha_de_leitura(TimeoutError("tempo esgotado lendo o provedor"))


def _casos() -> list[CasoDeContrato]:
    return casos_de_contrato(CONTATO, lambda: INSTANTE_PADRAO, _armar)


def _envio(impl: TransporteReconciliavelFalso, chave: str) -> Envio:
    return Envio(
        destinatario=IdentidadeNoCanal(canal=impl.descrever().canal, id_no_canal=CONTATO),
        conteudo=Texto(corpo="Mensagem de teste."),
        chave_idempotencia=chave,
        ultima_entrada_em=INSTANTE_PADRAO,
    )


def _consulta(impl: TransporteReconciliavelFalso, chave: str, **campos: Any) -> Any:
    return consulta_ficticia(impl.descrever().canal, chave, **campos)


def test_fake_cumpre_as_duas_portas() -> None:
    fake = TransporteReconciliavelFalso()
    assert isinstance(fake, ReconciliadorDeEnvio)
    assert isinstance(fake, ChannelTransport)


@pytest.mark.parametrize("confiavel", [False, True], ids=["padrao", "leitura_confiavel"])
def test_fake_passa_nos_casos_de_contrato(confiavel: bool) -> None:
    verificar(lambda: TransporteReconciliavelFalso(leitura_confiavel=confiavel), _casos())


def test_casos_cobrem_as_regras_do_contrato() -> None:
    nomes = {caso.nome for caso in _casos()}
    assert {
        "chave nunca enviada não é efetivada",
        "envio com recibo nunca é não efetivado",
        "leitura é estável e sem efeito",
        "recusa consulta de outro canal ou conta",
        "consulta sem dado pessoal",
        "falha de leitura vira indeterminado",
    } == nomes
    assert "falha de leitura vira indeterminado" not in {c.nome for c in casos_de_contrato()}


# ---------------------------------------------------------------------------------------------
# Comportamento do fake
# ---------------------------------------------------------------------------------------------


def test_indeterminado_por_padrao_mesmo_com_envio() -> None:
    fake = TransporteReconciliavelFalso()
    fake.enviar(_envio(fake, "chave-0001"))
    assert (
        fake.reconciliar(_consulta(fake, "chave-0001")) == ResultadoDaReconciliacao.indeterminado()
    )
    assert (
        fake.reconciliar(_consulta(fake, "chave-0002")) == ResultadoDaReconciliacao.indeterminado()
    )


def test_timeout_que_saiu_e_efetivado_e_nao_reenvia() -> None:
    fake = TransporteReconciliavelFalso(leitura_confiavel=True)
    fake.programar_falha(ResultadoDesconhecido("tempo esgotado"), saiu_mesmo_assim=True)
    with pytest.raises(ResultadoDesconhecido):
        fake.enviar(_envio(fake, "chave-0001"))
    lida = fake.reconciliar(_consulta(fake, "chave-0001"))
    assert lida.situacao is SituacaoDoEnvio.EFETIVADO
    assert lida.id_externo == fake.enviadas[0].id_externo
    assert len(fake.enviadas) == 1


def test_timeout_que_nao_saiu_e_nao_efetivado_e_reenvio_sai_uma_vez() -> None:
    fake = TransporteReconciliavelFalso(leitura_confiavel=True)
    fake.programar_falha(ResultadoDesconhecido("tempo esgotado"))
    with pytest.raises(ResultadoDesconhecido):
        fake.enviar(_envio(fake, "chave-0001"))
    assert (
        fake.reconciliar(_consulta(fake, "chave-0001")) == ResultadoDaReconciliacao.nao_efetivado()
    )
    recibo = fake.enviar(_envio(fake, "chave-0001"))
    assert len(fake.enviadas) == 1
    assert fake.reconciliar(_consulta(fake, "chave-0001")) == ResultadoDaReconciliacao.efetivado(
        recibo.id_externo
    )


@pytest.mark.parametrize(
    "erro",
    [TimeoutError("x"), ConnectionError("x"), ValueError("resposta ilegível"), RuntimeError("500")],
    ids=lambda e: type(e).__name__,
)
def test_erro_de_leitura_vira_indeterminado(erro: Exception) -> None:
    fake = TransporteReconciliavelFalso(leitura_confiavel=True)
    fake.enviar(_envio(fake, "chave-0001"))
    fake.programar_falha_de_leitura(erro)
    assert (
        fake.reconciliar(_consulta(fake, "chave-0001")) == ResultadoDaReconciliacao.indeterminado()
    )
    # a falha vale só para a próxima leitura
    assert fake.reconciliar(_consulta(fake, "chave-0001")).situacao is SituacaoDoEnvio.EFETIVADO


def test_id_externo_que_nao_bate_e_indeterminado() -> None:
    fake = TransporteReconciliavelFalso(leitura_confiavel=True)
    recibo = fake.enviar(_envio(fake, "chave-0001"))
    bate = _consulta(fake, "chave-0001", id_externo=recibo.id_externo)
    assert fake.reconciliar(bate) == ResultadoDaReconciliacao.efetivado(recibo.id_externo)
    nao_bate = _consulta(fake, "chave-0001", id_externo="mensagem-de-outra")
    assert fake.reconciliar(nao_bate) == ResultadoDaReconciliacao.indeterminado()
    sem_envio = _consulta(fake, "chave-0002", id_externo=recibo.id_externo)
    assert fake.reconciliar(sem_envio) == ResultadoDaReconciliacao.indeterminado()


def test_leitura_nao_muda_nada() -> None:
    fake = TransporteReconciliavelFalso(leitura_confiavel=True)
    fake.programar_falha(ResultadoDesconhecido("tempo esgotado"), saiu_mesmo_assim=True)
    with pytest.raises(ResultadoDesconhecido):
        fake.enviar(_envio(fake, "chave-0001"))
    fake.enviar(_envio(fake, "chave-0002"))
    enviadas = list(fake.enviadas)
    recibos = dict(fake._recibos)
    for chave in ("chave-0001", "chave-0002", "chave-0003"):
        for _ in range(3):
            fake.reconciliar(_consulta(fake, chave))
    assert fake.enviadas == enviadas
    assert fake._recibos == recibos
    assert len(fake.consultas) == 9


def test_consulta_de_outro_canal_e_recusada_sem_ler() -> None:
    fake = TransporteReconciliavelFalso(leitura_confiavel=True)
    for alheio in (
        CanalRef(tenant_id="empresa-aaaa", id="canal-0002"),
        CanalRef(tenant_id="empresa-bbbb", id="canal-0001"),
    ):
        with pytest.raises(CanalDivergente) as erro:
            fake.reconciliar(consulta_ficticia(alheio))
        assert "empresa" not in str(erro.value)
    assert fake.consultas == []


# ---------------------------------------------------------------------------------------------
# Implementações erradas são reprovadas pelos casos
# ---------------------------------------------------------------------------------------------


@dataclass
class _SempreNaoEfetivado(TransporteReconciliavelFalso):
    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        return ResultadoDaReconciliacao.nao_efetivado()


@dataclass
class _SempreEfetivado(TransporteReconciliavelFalso):
    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        return ResultadoDaReconciliacao.efetivado("mensagem-inventada")


@dataclass
class _EnviaAoReconciliar(TransporteReconciliavelFalso):
    """Retry cego disfarçado: se não acha, envia e diz que saiu."""

    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        envio = Envio(
            destinatario=IdentidadeNoCanal(canal=consulta.canal, id_no_canal=CONTATO),
            conteudo=Texto(corpo="Mensagem de teste."),
            chave_idempotencia=consulta.chave_idempotencia,
            ultima_entrada_em=INSTANTE_PADRAO,
        )
        return ResultadoDaReconciliacao.efetivado(self.enviar(envio).id_externo)


@dataclass
class _PropagaErroDeLeitura(TransporteReconciliavelFalso):
    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        if consulta.canal != self.descricao.canal:
            raise CanalDivergente("consulta de outro canal ou conta")
        return self._ler(consulta)


@dataclass
class _ErroViraNaoEfetivado(TransporteReconciliavelFalso):
    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        if self._falhas_de_leitura:
            self._falhas_de_leitura.pop(0)
            return ResultadoDaReconciliacao.nao_efetivado()
        return super().reconciliar(consulta)


@dataclass
class _IgnoraOCanal(TransporteReconciliavelFalso):
    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        return self._ler(consulta)


@pytest.mark.parametrize(
    ("errada", "caso"),
    [
        (_SempreNaoEfetivado, "envio com recibo nunca é não efetivado"),
        (_SempreEfetivado, "chave nunca enviada não é efetivada"),
        (_EnviaAoReconciliar, "chave nunca enviada não é efetivada"),
        (_PropagaErroDeLeitura, "falha de leitura vira indeterminado"),
        (_ErroViraNaoEfetivado, "falha de leitura vira indeterminado"),
        (_IgnoraOCanal, "recusa consulta de outro canal ou conta"),
    ],
    ids=lambda v: v.__name__ if isinstance(v, type) else v,
)
def test_casos_reprovam_implementacao_errada(
    errada: type[TransporteReconciliavelFalso], caso: str
) -> None:
    with pytest.raises(AssertionError, match=f"contrato falhou em {caso}"):
        verificar(lambda: errada(leitura_confiavel=True), _casos())
