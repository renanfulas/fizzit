"""O fake do status de entrega v1 passa nos casos, e os casos reprovam o conector errado."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import timedelta
from typing import Any

import pytest

from contracts.canal import CanalDivergente, DeliveryStatus, Envio, IdentidadeNoCanal, Texto
from contracts.fakes.canal import (
    CONVERSA_DE_OUTRA_INBOX,
    CONVERSA_FICTICIA,
    INSTANTE_PADRAO,
    CasoDeContrato,
    descricao_ficticia,
)
from contracts.fakes.status_de_entrega import (
    CASO_ACEITA_NAO_E_ENTREGA,
    CASO_APAGADA,
    CASO_CONFIRMACAO,
    CASO_DECLARA_FALHOU,
    CASO_FALHA_DEPOIS_DO_RECIBO,
    CASO_FALHA_E_SO_DA_MENSAGEM,
    CASO_LEITURA_QUEBRADA,
    CASO_SEM_CONVERSA,
    CASO_SEM_EFEITO,
    TransporteComStatusFalso,
    casos_de_contrato,
    consulta_de_status_ficticia,
)
from contracts.status_de_entrega import ConsultaDeStatus, LeitorDeStatusDeEntrega, StatusLido

CONTATO = "contato-ficticio-0001"


def verificar(factory: Callable[[], Any], casos: Iterable[CasoDeContrato]) -> list[str]:
    """Nomes dos casos que reprovam a implementação."""
    reprovados = []
    for caso in casos:
        try:
            caso.verificar(caso.executar(factory()))
        except AssertionError:
            reprovados.append(caso.nome)
    return reprovados


def _falhar(impl: Any, id_externo: str) -> None:
    impl.mudar_status(id_externo, DeliveryStatus.FALHOU, "131047")


def _falhar_leitura(impl: Any) -> None:
    impl.programar_falha_ao_ler_status(TimeoutError("tempo esgotado"))


def _entregar(impl: Any, id_externo: str) -> None:
    impl.mudar_status(id_externo, DeliveryStatus.ENTREGUE)


def _falhar_sem_codigo(impl: Any, id_externo: str) -> None:
    impl.mudar_status(id_externo, DeliveryStatus.FALHOU)


def _casos(**mudancas: Any) -> list[CasoDeContrato]:
    opcoes: dict[str, Any] = {
        "provocar_falha_de_entrega": _falhar,
        "codigo_da_falha": "131047",
        "provocar_falha_sem_codigo": _falhar_sem_codigo,
        "provocar_falha_de_leitura": _falhar_leitura,
        "provocar_exclusao": lambda impl, id_externo: impl.apagar_mensagem(id_externo),
        "contar_enviadas": lambda impl: len(impl.enviadas),
        "provocar_entrega": _entregar,
    } | mudancas
    relogio = opcoes.pop("relogio", lambda: INSTANTE_PADRAO)
    return casos_de_contrato(CONTATO, relogio, **opcoes)


def _com_conversa() -> list[CasoDeContrato]:
    return _casos(conversa=CONVERSA_FICTICIA, conversas_de_outra_inbox=(CONVERSA_DE_OUTRA_INBOX,))


def _declarando(status: frozenset[DeliveryStatus]) -> Callable[[], TransporteComStatusFalso]:
    descricao = descricao_ficticia()
    capacidades = descricao.capacidades.model_copy(update={"status_informados": status})
    descricao = descricao.model_copy(update={"capacidades": capacidades})
    return lambda: TransporteComStatusFalso(descricao=descricao)


def test_cumpre_o_protocolo() -> None:
    assert isinstance(TransporteComStatusFalso(), LeitorDeStatusDeEntrega)


@pytest.mark.parametrize("por_conversa", [False, True], ids=["qualquer", "por_conversa"])
@pytest.mark.parametrize(
    "declarados",
    [
        frozenset({DeliveryStatus.FALHOU}),
        frozenset({DeliveryStatus.ENTREGUE, DeliveryStatus.LIDA, DeliveryStatus.FALHOU}),
    ],
    ids=["so_falhou", "todos"],
)
def test_fake_passa_nos_casos(declarados: frozenset[DeliveryStatus], por_conversa: bool) -> None:
    def novo() -> TransporteComStatusFalso:
        impl = _declarando(declarados)()
        impl.leitura_por_conversa = por_conversa
        return impl

    assert verificar(novo, _com_conversa() if por_conversa else _casos()) == []


class _NuncaVeFalha(TransporteComStatusFalso):
    """O conector de antes do #204: o que foi aceito está ``enviada`` para sempre."""

    def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido:
        lido = super().ler_status(consulta)
        if lido.status is DeliveryStatus.FALHOU:
            return StatusLido(status=DeliveryStatus.ENVIADA)
        return lido


class _AceiteViraEntrega(TransporteComStatusFalso):
    def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido:
        lido = super().ler_status(consulta)
        if lido.status is DeliveryStatus.ENVIADA:
            return StatusLido(status=DeliveryStatus.ENTREGUE)
        return lido


class _FalhaDeQualquerUma(TransporteComStatusFalso):
    """Olha a conversa, não a mensagem: uma falha marca todas."""

    def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido:
        lido = super().ler_status(consulta)
        falhas = [s for s in self._status.values() if s.status is DeliveryStatus.FALHOU]
        return falhas[0] if falhas else lido


class _ErroViraFalha(TransporteComStatusFalso):
    def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido:
        lido = super().ler_status(consulta)
        return StatusLido.falhou() if lido.status is None else lido


class _GuardaAPrimeiraLeitura(TransporteComStatusFalso):
    """Lê uma vez por mensagem: o ``enviada`` do começo vale para sempre."""

    def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido:
        guardadas: dict[str, StatusLido] = self.__dict__.setdefault("_guardadas", {})
        if consulta.id_externo not in guardadas:
            guardadas[consulta.id_externo] = super().ler_status(consulta)
        return guardadas[consulta.id_externo]


class _ConfirmacaoDeQualquerUma(TransporteComStatusFalso):
    def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido:
        lido = super().ler_status(consulta)
        entregues = [s for s in self._status.values() if s.status is DeliveryStatus.ENTREGUE]
        return entregues[0] if entregues else lido


class _LeituraReenvia(TransporteComStatusFalso):
    def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido:
        lido = super().ler_status(consulta)
        self.enviadas.extend(self.enviadas[-1:])
        return lido


class _ReenviaAoVerFalha(TransporteComStatusFalso):
    def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido:
        lido = super().ler_status(consulta)
        if lido.status is DeliveryStatus.FALHOU:
            self.enviadas.extend(self.enviadas[-1:])
        return lido


class _DescartaOCodigo(TransporteComStatusFalso):
    def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido:
        lido = super().ler_status(consulta)
        return StatusLido.falhou() if lido.status is DeliveryStatus.FALHOU else lido


class _ApagadaViraEntregue(TransporteComStatusFalso):
    def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido:
        if consulta.id_externo in self._apagadas:
            return StatusLido(status=DeliveryStatus.ENTREGUE)
        return super().ler_status(consulta)


@pytest.mark.parametrize(
    ("errado", "caso"),
    [
        (_NuncaVeFalha, CASO_FALHA_DEPOIS_DO_RECIBO),
        (_AceiteViraEntrega, CASO_ACEITA_NAO_E_ENTREGA),
        (_FalhaDeQualquerUma, CASO_FALHA_E_SO_DA_MENSAGEM),
        (_ErroViraFalha, CASO_LEITURA_QUEBRADA),
        (_GuardaAPrimeiraLeitura, CASO_FALHA_DEPOIS_DO_RECIBO),
        (_ConfirmacaoDeQualquerUma, CASO_CONFIRMACAO),
        (_LeituraReenvia, CASO_SEM_EFEITO),
        (_DescartaOCodigo, CASO_FALHA_DEPOIS_DO_RECIBO),
        (_ReenviaAoVerFalha, CASO_FALHA_DEPOIS_DO_RECIBO),
        (_ApagadaViraEntregue, CASO_APAGADA),
    ],
)
def test_casos_reprovam_o_conector_errado(
    errado: type[TransporteComStatusFalso], caso: str
) -> None:
    assert caso in verificar(errado, _casos())


class _SemConversaViraEntregue(TransporteComStatusFalso):
    def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido:
        if consulta.conversa is None:
            return StatusLido(status=DeliveryStatus.ENTREGUE)
        return super().ler_status(consulta)


def test_casos_por_conversa_reprovam_quem_responde_sem_ela() -> None:
    def novo() -> TransporteComStatusFalso:
        return _SemConversaViraEntregue(leitura_por_conversa=True)

    assert CASO_SEM_CONVERSA in verificar(novo, _com_conversa())


def test_quem_so_declara_falhou_nao_passa_confirmacao_adiante() -> None:
    class _ConfirmaSemDeclarar(TransporteComStatusFalso):
        def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido:
            lido = super().ler_status(consulta)
            achado = self._status.get(consulta.id_externo)
            entregue = achado is not None and achado.status is DeliveryStatus.ENTREGUE
            return StatusLido(status=DeliveryStatus.ENTREGUE) if entregue else lido

    descricao = _declarando(frozenset({DeliveryStatus.FALHOU}))().descricao
    reprovados = verificar(lambda: _ConfirmaSemDeclarar(descricao=descricao), _casos())
    assert reprovados == [CASO_CONFIRMACAO]


def test_reprova_quem_nao_declara_falhou() -> None:
    assert CASO_DECLARA_FALHOU in verificar(_declarando(frozenset()), _casos())


def test_reprova_confirmacao_sem_gancho() -> None:
    assert verificar(TransporteComStatusFalso, _casos(provocar_entrega=None)) == [CASO_CONFIRMACAO]


def test_conversa_exige_as_conversas_de_outra_inbox() -> None:
    with pytest.raises(ValueError, match="conversas_de_outra_inbox"):
        _casos(conversa=CONVERSA_FICTICIA)


def _enviar(impl: TransporteComStatusFalso, chave: str) -> str:
    canal = impl.descrever().canal
    envio = Envio(
        destinatario=IdentidadeNoCanal(canal=canal, id_no_canal=CONTATO),
        conteudo=Texto(corpo="Mensagem de teste."),
        chave_idempotencia=chave,
        ultima_entrada_em=INSTANTE_PADRAO,
    )
    return impl.enviar(envio).id_externo


def test_nova_tentativa_no_provedor_tira_de_falhou() -> None:
    impl = TransporteComStatusFalso()
    id_externo = _enviar(impl, "chave-0001")
    consulta = consulta_de_status_ficticia(impl.descrever().canal, id_externo)
    _falhar(impl, id_externo)
    assert impl.ler_status(consulta).status is DeliveryStatus.FALHOU
    impl.mudar_status(id_externo, DeliveryStatus.ENVIADA)
    assert impl.ler_status(consulta).status is DeliveryStatus.ENVIADA


def test_mensagem_apagada_e_indeterminada() -> None:
    impl = TransporteComStatusFalso()
    id_externo = _enviar(impl, "chave-0001")
    impl.apagar_mensagem(id_externo)
    consulta = consulta_de_status_ficticia(impl.descrever().canal, id_externo)
    assert impl.ler_status(consulta) == StatusLido.indeterminado()


def test_confirmacao_nao_declarada_sai_como_enviada() -> None:
    impl = _declarando(frozenset({DeliveryStatus.FALHOU}))()
    id_externo = _enviar(impl, "chave-0001")
    _entregar(impl, id_externo)
    consulta = consulta_de_status_ficticia(impl.descrever().canal, id_externo)
    assert impl.ler_status(consulta).status is DeliveryStatus.ENVIADA


def test_consulta_de_outro_canal_nao_le() -> None:
    impl = TransporteComStatusFalso()
    outro = descricao_ficticia(canal_id="canal-0002").canal
    with pytest.raises(CanalDivergente):
        impl.ler_status(consulta_de_status_ficticia(outro, "90017"))
    assert impl.consultas_de_status == []


def test_repeticao_do_kit_e_o_mesmo_envio_com_a_mesma_hora() -> None:
    """Um conector real compara o envio inteiro: hora nova na repetição seria outro envio."""
    instantes = iter(INSTANTE_PADRAO + timedelta(seconds=n) for n in range(999))
    assert verificar(TransporteComStatusFalso, _casos(relogio=lambda: next(instantes))) == []
