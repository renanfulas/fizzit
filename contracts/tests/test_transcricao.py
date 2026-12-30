"""Transcrição de áudio v1: modelos, exemplos, fakes e os casos contra implementações erradas."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from pydantic import ValidationError

from contracts.canal import ConversaNoCanal
from contracts.examples import transcricao as exemplos
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.provedor_de_modelo import RoteiroEsgotado
from contracts.fakes.transcricao import (
    AUDIO_FICTICIO,
    CONVERSA_FICTICIA,
    TRANSCRICAO_FICTICIA,
    BaixadorFalso,
    TranscritorFalso,
    casos_do_baixador,
    casos_do_transcritor,
    cenario_do_baixador_falso,
    cenario_do_transcritor_falso,
)
from contracts.privacidade import contem_cartao
from contracts.transcricao import (
    MAXIMO_DA_TRANSCRICAO,
    MAXIMO_DO_AUDIO,
    ArquivoDeAudio,
    BaixadorDeAudio,
    CodigoDaFalhaDeMidia,
    CodigoDaFalhaDeTranscricao,
    FalhaDeMidia,
    FalhaDeTranscricao,
    FormatoDeAudio,
    Transcricao,
    Transcritor,
)

DO_BAIXADOR = casos_do_baixador()
DO_TRANSCRITOR = casos_do_transcritor()


def _caso(casos: list[CasoDeContrato], nome: str) -> CasoDeContrato:
    return next(caso for caso in casos if caso.nome == nome)


@pytest.mark.parametrize("caso", DO_BAIXADOR, ids=lambda c: c.nome)
def test_baixador_falso_cumpre_o_contrato(caso: CasoDeContrato) -> None:
    caso.verificar(caso.executar(cenario_do_baixador_falso()))


@pytest.mark.parametrize("caso", DO_TRANSCRITOR, ids=lambda c: c.nome)
def test_transcritor_falso_cumpre_o_contrato(caso: CasoDeContrato) -> None:
    caso.verificar(caso.executar(cenario_do_transcritor_falso()))


def test_conteudo_fora_do_repr() -> None:
    assert "ficticio" not in repr(AUDIO_FICTICIO)
    assert "torta" not in repr(TRANSCRICAO_FICTICIA)


@pytest.mark.parametrize("nome", exemplos.AUDIOS_INVALIDOS)
def test_audio_invalido_nao_vaza_no_erro(nome: str) -> None:
    with pytest.raises(ValidationError) as erro:
        ArquivoDeAudio.model_validate(exemplos.AUDIOS_INVALIDOS[nome])
    assert "fala-secreta" not in str(erro.value.errors())


@pytest.mark.parametrize("nome", exemplos.TRANSCRICOES_INVALIDAS)
def test_transcricao_invalida(nome: str) -> None:
    with pytest.raises(ValidationError):
        Transcricao.model_validate(exemplos.TRANSCRICOES_INVALIDAS[nome])


def test_tetos() -> None:
    no_teto = ArquivoDeAudio(formato=FormatoDeAudio.OGG, conteudo=bytes(MAXIMO_DO_AUDIO))
    assert len(no_teto.conteudo) == MAXIMO_DO_AUDIO
    with pytest.raises(ValidationError):
        ArquivoDeAudio(formato=FormatoDeAudio.OGG, conteudo=bytes(MAXIMO_DO_AUDIO + 1))
    assert len(Transcricao(texto="a" * MAXIMO_DA_TRANSCRICAO).texto) == MAXIMO_DA_TRANSCRICAO


def test_transcricao_sai_crua_e_sem_espaco_nas_pontas() -> None:
    assert Transcricao(texto="  oi \n").texto == "oi"
    assert contem_cartao(Transcricao.model_validate(exemplos.TRANSCRICAO_COM_CARTAO).texto)


def test_so_recusa_de_credencial_ou_de_pedido_precisa_do_operador() -> None:
    precisam = {c for c in CodigoDaFalhaDeTranscricao if FalhaDeTranscricao(c).precisa_do_operador}
    assert precisam == {
        CodigoDaFalhaDeTranscricao.CREDENCIAL_RECUSADA,
        CodigoDaFalhaDeTranscricao.PEDIDO_RECUSADO,
    }


def test_baixador_falso_por_anexo() -> None:
    falso = BaixadorFalso({"1-1": AUDIO_FICTICIO, "1-2": None})
    assert isinstance(falso, BaixadorDeAudio)
    assert falso.baixar(CONVERSA_FICTICIA, "1-1", prazo_em_segundos=3) == AUDIO_FICTICIO
    assert falso.baixar(CONVERSA_FICTICIA, "1-2", prazo_em_segundos=3) is None
    with pytest.raises(FalhaDeMidia) as erro:
        falso.baixar(CONVERSA_FICTICIA, "1-3", prazo_em_segundos=3)
    assert erro.value.codigo is CodigoDaFalhaDeMidia.INEXISTENTE
    assert [midia for _, midia, _ in falso.pedidos] == ["1-1", "1-2", "1-3"]


def test_transcritor_falso_em_ordem() -> None:
    falso = TranscritorFalso("oi", " ", "a" * (MAXIMO_DA_TRANSCRICAO + 1))
    assert isinstance(falso, Transcritor)
    assert falso.transcrever(AUDIO_FICTICIO, prazo_em_segundos=3).texto == "oi"
    for codigo in ("sem_fala", "resposta_ilegivel"):
        with pytest.raises(FalhaDeTranscricao) as erro:
            falso.transcrever(AUDIO_FICTICIO, prazo_em_segundos=3)
        assert erro.value.codigo == codigo
        assert erro.value.__context__ is None
    with pytest.raises(RoteiroEsgotado):
        falso.transcrever(AUDIO_FICTICIO, prazo_em_segundos=3)


class _IgnoraAConversa(BaixadorFalso):
    """Errado: acha o anexo pelo id, sem conferir de que conversa, canal ou conta ele é."""

    def baixar(
        self, conversa: ConversaNoCanal, midia: str, *, prazo_em_segundos: float
    ) -> ArquivoDeAudio | None:
        return super().baixar(CONVERSA_FICTICIA, midia, prazo_em_segundos=prazo_em_segundos)


@pytest.mark.parametrize(
    "nome",
    [
        "anexo de outra conversa é inexistente",
        "conversa de outro canal é recusada",
        "conversa de outra conta é recusada",
    ],
)
def test_casos_reprovam_quem_ignora_a_conversa(nome: str) -> None:
    caso = _caso(DO_BAIXADOR, nome)
    cenario = replace(
        cenario_do_baixador_falso(), com_audio=_IgnoraAConversa({exemplos.MIDIA: AUDIO_FICTICIO})
    )
    with pytest.raises(AssertionError):
        caso.verificar(caso.executar(cenario))


def test_casos_reprovam_falha_que_vira_sem_audio() -> None:
    codigo = CodigoDaFalhaDeMidia.INDISPONIVEL
    cenario = replace(
        cenario_do_baixador_falso(), falhas={codigo: BaixadorFalso({exemplos.MIDIA: None})}
    )
    caso = _caso(DO_BAIXADOR, f"falha tipada: {codigo}")
    with pytest.raises(AssertionError):
        caso.verificar(caso.executar(cenario))


def test_casos_reprovam_arquivo_invalido_tratado_como_pedido_recusado() -> None:
    codigo = CodigoDaFalhaDeTranscricao.ARQUIVO_INVALIDO
    errado = TranscritorFalso(CodigoDaFalhaDeTranscricao.PEDIDO_RECUSADO)
    caso = _caso(DO_TRANSCRITOR, f"falha tipada: {codigo}")
    with pytest.raises(AssertionError, match="código errado"):
        caso.verificar(
            caso.executar(replace(cenario_do_transcritor_falso(), falhas={codigo: errado}))
        )


def test_casos_reprovam_recusa_ambigua_tratada_como_arquivo_invalido() -> None:
    errado = TranscritorFalso(CodigoDaFalhaDeTranscricao.ARQUIVO_INVALIDO)
    caso = _caso(DO_TRANSCRITOR, "recusa ambígua é pedido recusado")
    with pytest.raises(AssertionError, match="código errado"):
        caso.verificar(
            caso.executar(replace(cenario_do_transcritor_falso(), recusa_ambigua=errado))
        )


@pytest.mark.parametrize("codigo", CodigoDaFalhaDeTranscricao)
def test_casos_reprovam_alerta_trocado(codigo: CodigoDaFalhaDeTranscricao) -> None:
    class AlertaTrocado(FalhaDeTranscricao):
        @property
        def precisa_do_operador(self) -> bool:
            return not super().precisa_do_operador

    class Errado:
        def transcrever(self, audio: ArquivoDeAudio, *, prazo_em_segundos: float) -> Transcricao:
            raise AlertaTrocado(codigo)

    caso = _caso(DO_TRANSCRITOR, f"falha tipada: {codigo}")
    with pytest.raises(AssertionError, match="alerta ao operador"):
        caso.verificar(
            caso.executar(replace(cenario_do_transcritor_falso(), falhas={codigo: Errado()}))
        )


def test_casos_reprovam_erro_com_a_cadeia_original() -> None:
    class ComCadeia:
        def transcrever(self, audio: ArquivoDeAudio, *, prazo_em_segundos: float) -> Transcricao:
            try:
                raise TimeoutError("corpo do pedido")
            except TimeoutError:
                raise FalhaDeTranscricao(CodigoDaFalhaDeTranscricao.PRAZO_ESGOTADO) from None

    codigo = CodigoDaFalhaDeTranscricao.PRAZO_ESGOTADO
    falhas: dict[CodigoDaFalhaDeTranscricao, Any] = {codigo: ComCadeia()}
    caso = _caso(DO_TRANSCRITOR, f"falha tipada: {codigo}")
    with pytest.raises(AssertionError):
        caso.verificar(caso.executar(replace(cenario_do_transcritor_falso(), falhas=falhas)))
