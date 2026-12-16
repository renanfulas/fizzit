from __future__ import annotations

import warnings
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from contracts.canal import (
    CanalDivergente,
    CapacidadesDoCanal,
    ChannelTransport,
    ChaveDeIdempotenciaReutilizada,
    DeliveryStatus,
    DescricaoDoCanal,
    Envio,
    ForaDaJanela,
    ModoDeEnvio,
    PoliticaDeEnvio,
    Recibo,
    RecusadoPeloProvedor,
    ResultadoDesconhecido,
    TipoDeIdentidade,
)
from contracts.examples import canal as exemplos
from contracts.fakes.canal import (
    CASO_DEPOIS_DA_RECUSA,
    CASO_DEPOIS_DO_DESCONHECIDO,
    INSTANTE_PADRAO,
    CasoDeContrato,
    CasosDeNovaTentativaNaoExercitados,
    TransporteFalso,
    casos_de_contrato,
    descricao_ficticia,
)

AGORA = datetime.fromisoformat(exemplos.INSTANTE_DO_ENVIO)
assert AGORA == INSTANTE_PADRAO


def relogio() -> datetime:
    return AGORA


def verificar(factory: Callable[[], Any], casos: Iterable[CasoDeContrato]) -> None:
    """Mesmo laço de ``verificar_contrato`` do kit X0.3, que ``contracts`` não pode importar."""
    for caso in casos:
        resultado = caso.executar(factory())
        try:
            caso.verificar(resultado)
        except AssertionError as erro:
            raise AssertionError(f"contrato falhou em {caso.nome}: {erro}") from erro


CAPACIDADES = {
    "completas": None,
    "whatsapp": exemplos.CAPACIDADES_WHATSAPP,
    "api_generica": exemplos.CAPACIDADES_API_GENERICA,
    "instagram": exemplos.CAPACIDADES_INSTAGRAM,
    # Canal sem janela que só admite template: os casos de chave usam template.
    "so_template": {
        "identidade": "telefone",
        "templates": True,
        "politica": {"fora_da_janela": "so_template", "envio_proativo": "so_template"},
    },
}

CASOS_DE_CHAVE = {
    "repetição devolve o mesmo recibo",
    "recusa chave reutilizada com outro envio",
    CASO_DEPOIS_DO_DESCONHECIDO,
    CASO_DEPOIS_DA_RECUSA,
}

CASOS_DE_NOVA = {CASO_DEPOIS_DO_DESCONHECIDO, CASO_DEPOIS_DA_RECUSA}


def _armar_desconhecido(impl: TransporteFalso) -> None:
    impl.programar_falha(ResultadoDesconhecido("tempo esgotado"))


def _armar_recusa(impl: TransporteFalso) -> None:
    impl.programar_falha(RecusadoPeloProvedor("429", definitivo=False))


def casos_completos() -> list[CasoDeContrato]:
    return casos_de_contrato(
        relogio=relogio,
        provocar_resultado_desconhecido=_armar_desconhecido,
        provocar_recusa_transitoria=_armar_recusa,
    )


def _fabrica(payload: dict[str, Any] | None) -> Callable[[], TransporteFalso]:
    capacidades = None if payload is None else CapacidadesDoCanal.model_validate(payload)
    descricao = descricao_ficticia(capacidades=capacidades)
    return lambda: TransporteFalso(descricao=descricao, relogio=relogio)


@pytest.mark.parametrize("nome", list(CAPACIDADES))
def test_fake_passa_nos_casos_de_contrato(nome: str) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        casos = casos_completos()
    verificar(_fabrica(CAPACIDADES[nome]), casos)


def test_casos_de_chave_usam_template_quando_o_canal_so_admite_template() -> None:
    fabrica = _fabrica(CAPACIDADES["so_template"])
    for caso in casos_completos():
        if caso.nome in CASOS_DE_CHAVE:
            resultado = caso.executar(fabrica())
            caso.verificar(resultado)
            recibos = [r for r in resultado if isinstance(r, Recibo)]
            assert recibos and all(r.chave_idempotencia.endswith("-t") for r in recibos)


def test_canal_que_nao_envia_reprova_os_casos_de_chave() -> None:
    fabrica = _fabrica(exemplos.CAPACIDADES_SITE)
    reprovados = set()
    for caso in casos_completos():
        try:
            caso.verificar(caso.executar(fabrica()))
        except AssertionError as erro:
            assert "caso de chave não exercitado" in str(erro)
            reprovados.add(caso.nome)
    assert reprovados == CASOS_DE_CHAVE


@pytest.mark.parametrize(
    ("ganchos", "faltando"),
    [
        ({}, "provocar_resultado_desconhecido e provocar_recusa_transitoria"),
        ({"provocar_resultado_desconhecido": _armar_desconhecido}, "provocar_recusa_transitoria"),
        ({"provocar_recusa_transitoria": _armar_recusa}, "provocar_resultado_desconhecido"),
    ],
)
def test_sem_ganchos_avisa_e_nao_acrescenta_os_casos(
    ganchos: dict[str, Callable[[TransporteFalso], None]], faltando: str
) -> None:
    with pytest.warns(CasosDeNovaTentativaNaoExercitados, match=faltando):
        casos = casos_de_contrato(
            relogio=relogio,
            provocar_resultado_desconhecido=ganchos.get("provocar_resultado_desconhecido"),
            provocar_recusa_transitoria=ganchos.get("provocar_recusa_transitoria"),
        )
    nomes = {c.nome for c in casos}
    assert (CASO_DEPOIS_DO_DESCONHECIDO in nomes) == ("provocar_resultado_desconhecido" in ganchos)
    assert (CASO_DEPOIS_DA_RECUSA in nomes) == ("provocar_recusa_transitoria" in ganchos)


@dataclass
class TransporteQueIgnoraJanela(TransporteFalso):
    """Implementação quebrada: envia texto fora da janela."""

    def enviar(self, envio: Envio) -> Recibo:
        return super().enviar(envio.model_copy(update={"ultima_entrada_em": self.relogio()}))


@dataclass
class TransporteSemIdempotencia(TransporteFalso):
    """Implementação quebrada: reenvia a cada chamada."""

    def enviar(self, envio: Envio) -> Recibo:
        self._recibos.clear()
        return super().enviar(envio)


@dataclass
class TransporteQueReservaAntes(TransporteFalso):
    """Implementação quebrada: reserva a chave antes do POST e recusa a nova tentativa."""

    _reservadas: set[str] | None = None

    def enviar(self, envio: Envio) -> Recibo:
        reservadas = self._reservadas = self._reservadas or set()
        chave = envio.chave_idempotencia
        if chave in reservadas and chave not in self._recibos:
            raise ChaveDeIdempotenciaReutilizada("chave reservada")
        reservadas.add(chave)
        return super().enviar(envio)


@dataclass
class TransporteQueRepeteSozinho(TransporteFalso):
    """Implementação quebrada: depois do desconhecido devolve o erro guardado, sem tentar."""

    _desconhecidas: set[str] | None = None

    def enviar(self, envio: Envio) -> Recibo:
        desconhecidas = self._desconhecidas = self._desconhecidas or set()
        if envio.chave_idempotencia in desconhecidas:
            raise ResultadoDesconhecido("ainda desconhecido")
        try:
            return super().enviar(envio)
        except ResultadoDesconhecido:
            desconhecidas.add(envio.chave_idempotencia)
            raise


@pytest.mark.parametrize(
    ("quebrado", "caso"),
    [
        (TransporteQueIgnoraJanela, "texto fora da janela"),
        (TransporteSemIdempotencia, "repetição devolve o mesmo recibo"),
        (TransporteQueReservaAntes, CASO_DEPOIS_DO_DESCONHECIDO),
        (TransporteQueReservaAntes, CASO_DEPOIS_DA_RECUSA),
        (TransporteQueRepeteSozinho, CASO_DEPOIS_DO_DESCONHECIDO),
    ],
)
def test_casos_reprovam_implementacao_quebrada(
    quebrado: Callable[..., TransporteFalso], caso: str
) -> None:
    casos = [c for c in casos_completos() if c.nome == caso or c.nome not in CASOS_DE_NOVA]
    with pytest.raises(AssertionError, match=caso):
        verificar(lambda: quebrado(relogio=relogio), casos)


def test_fake_guarda_impressao_e_nao_o_envio() -> None:
    fake = TransporteFalso()
    envio = Envio.model_validate(exemplos.ENVIO_TEXTO)
    fake.enviar(envio)
    guardados = repr(fake._recibos)
    assert envio.destinatario.id_no_canal not in guardados
    assert all(isinstance(impressao, str) for impressao, _ in fake._recibos.values())


def test_mesmo_instante_em_outro_fuso_e_o_mesmo_envio() -> None:
    fake = TransporteFalso()
    envio = Envio.model_validate(exemplos.ENVIO_TEXTO)
    assert envio.ultima_entrada_em is not None
    outro_fuso = envio.model_copy(
        update={
            "ultima_entrada_em": envio.ultima_entrada_em.astimezone(timezone(timedelta(hours=-3)))
        }
    )
    assert fake.enviar(envio) == fake.enviar(outro_fuso)


def test_fake_cumpre_o_protocolo() -> None:
    assert isinstance(TransporteFalso(), ChannelTransport)


def test_envio_feliz_e_duplicata() -> None:
    fake = TransporteFalso()
    envio = Envio.model_validate(exemplos.ENVIO_TEXTO)
    recibo = fake.enviar(envio)
    assert recibo.status is DeliveryStatus.ENVIADA
    assert recibo.atualizado_em == AGORA
    assert fake.enviar(envio) == recibo
    assert len(fake.enviadas) == 1
    with pytest.raises(ChaveDeIdempotenciaReutilizada):
        fake.enviar(Envio.model_validate(exemplos.ENVIO_COM_CHAVE_REPETIDA))
    assert len(fake.enviadas) == 1


def test_repeticao_devolve_status_mais_recente() -> None:
    fake = TransporteFalso()
    envio = Envio.model_validate(exemplos.ENVIO_TEXTO)
    recibo = fake.enviar(envio)
    lida = fake.simular_status(recibo.id_externo, DeliveryStatus.LIDA, AGORA + timedelta(1))
    assert fake.enviar(envio) == lida
    atrasado = fake.simular_status(recibo.id_externo, DeliveryStatus.ENTREGUE, AGORA)
    assert atrasado.status is DeliveryStatus.LIDA
    with pytest.raises(KeyError):
        fake.simular_status("ext-inexistente", DeliveryStatus.LIDA, AGORA)


def test_janela_e_capacidade_antes_do_provedor() -> None:
    fake = TransporteFalso()
    fake.programar_falha(RecusadoPeloProvedor("limite", definitivo=False))
    with pytest.raises(ForaDaJanela):
        fake.enviar(Envio.model_validate(exemplos.ENVIO_NO_LIMITE_DA_JANELA))
    assert fake.enviadas == []
    # A falha programada continua esperando o próximo envio que passar das conferências.
    with pytest.raises(RecusadoPeloProvedor) as erro:
        fake.enviar(Envio.model_validate(exemplos.ENVIO_TEMPLATE_FORA_DA_JANELA))
    assert erro.value.definitivo is False
    assert fake.enviadas == []


def test_resultado_desconhecido_nao_registra_chave_e_pode_duplicar() -> None:
    fake = TransporteFalso()
    envio = Envio.model_validate(exemplos.ENVIO_TEXTO)
    fake.programar_falha(ResultadoDesconhecido("tempo esgotado"), saiu_mesmo_assim=True)
    with pytest.raises(ResultadoDesconhecido):
        fake.enviar(envio)
    recibo = fake.enviar(envio)
    assert [m.confirmada for m in fake.enviadas] == [False, True]
    assert fake.enviadas[0].id_externo != recibo.id_externo
    with pytest.raises(ValueError):
        fake.programar_falha(RecusadoPeloProvedor("x", definitivo=True), saiu_mesmo_assim=True)


def test_destinatario_de_outra_conta() -> None:
    fake = TransporteFalso(descricao=descricao_ficticia("empresa-bbbb"))
    with pytest.raises(CanalDivergente):
        fake.enviar(Envio.model_validate(exemplos.ENVIO_TEXTO))


def test_canal_sem_janela_envia_proativo() -> None:
    capacidades = CapacidadesDoCanal(
        identidade=TipoDeIdentidade.ID_ESCOPADO,
        politica=PoliticaDeEnvio(
            fora_da_janela=ModoDeEnvio.LIVRE, envio_proativo=ModoDeEnvio.LIVRE
        ),
    )
    fake = TransporteFalso(descricao=descricao_ficticia(capacidades=capacidades))
    envio = Envio.model_validate(exemplos.ENVIO_TEXTO | {"ultima_entrada_em": None})
    assert fake.enviar(envio).status is DeliveryStatus.ENVIADA


def test_descricao_do_fake_bate_com_o_exemplo() -> None:
    assert descricao_ficticia() == DescricaoDoCanal.model_validate(exemplos.DESCRICAO)
