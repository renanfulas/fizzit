"""Áudio em texto pelas portas falsas (C1.8, ADR-138): redação, prazo, alternativa e silêncio."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

import pytest

from contracts.canal import CanalRef, ConversaNoCanal
from contracts.fakes.conta import outra_conta_ficticia
from contracts.fakes.transcricao import (
    AUDIO_FICTICIO,
    CONVERSA_FICTICIA,
    BaixadorFalso,
    TranscritorFalso,
)
from contracts.privacidade import MARCADOR_CARTAO
from contracts.provedor_de_modelo import FalaDoCliente
from contracts.transcricao import (
    ArquivoDeAudio,
    CodigoDaFalhaDeMidia,
    CodigoDaFalhaDeTranscricao,
)
from core.midia.api import (
    MAXIMO_POR_TURNO,
    MotivoSemTexto,
    SemTexto,
    _redigir_falado,
    transcrever,
)

SEGREDO = "fala-secreta-do-cliente"


class Tempo:
    def __init__(self) -> None:
        self.agora = 0.0

    def __call__(self) -> float:
        return self.agora


def ouvir(
    anexos: Mapping[str, ArquivoDeAudio | CodigoDaFalhaDeMidia | None],
    transcritor: Any,
    *,
    conversa: ConversaNoCanal = CONVERSA_FICTICIA,
    relogio: Callable[[], float] | None = None,
) -> tuple[FalaDoCliente, ...] | SemTexto:
    return transcrever(
        BaixadorFalso(anexos),
        transcritor,
        conversa,
        tuple(anexos),
        prazo_em_segundos=20,
        relogio=relogio or Tempo(),
    )


def test_cada_anexo_vira_uma_fala_transcrita_na_ordem() -> None:
    falas = ouvir(
        {"1-1": AUDIO_FICTICIO, "2-1": AUDIO_FICTICIO},
        TranscritorFalso("quero uma torta", "de morango"),
    )
    assert falas == (
        FalaDoCliente(texto="quero uma torta", transcrita=True),
        FalaDoCliente(texto="de morango", transcrita=True),
    )


def test_cartao_falado_sai_redigido() -> None:
    falas = ouvir({"1-1": AUDIO_FICTICIO}, TranscritorFalso("é o 4111 1111 1111 1111, passou?"))
    assert isinstance(falas, tuple)
    assert falas[0].texto == f"é o {MARCADOR_CARTAO}, passou?"


def test_um_anexo_que_nao_e_audio_nao_paga_transcricao() -> None:
    transcritor = TranscritorFalso()
    assert ouvir({"1-1": AUDIO_FICTICIO, "1-2": None}, transcritor) == SemTexto(
        MotivoSemTexto.NAO_E_AUDIO
    )
    assert transcritor.pedidos == []


@pytest.mark.parametrize("codigo", list(CodigoDaFalhaDeMidia))
def test_falha_do_download_nao_transcreve_nem_repete(codigo: CodigoDaFalhaDeMidia) -> None:
    baixador, transcritor = BaixadorFalso({"1-1": codigo}), TranscritorFalso()
    saida = transcrever(
        baixador, transcritor, CONVERSA_FICTICIA, ("1-1",), prazo_em_segundos=20, relogio=Tempo()
    )
    do_operador = codigo is CodigoDaFalhaDeMidia.RECUSADA
    assert saida == SemTexto(MotivoSemTexto.DOWNLOAD_FALHOU, codigo, do_operador)
    assert len(baixador.pedidos) == 1 and transcritor.pedidos == []


@pytest.mark.parametrize("codigo", list(CodigoDaFalhaDeTranscricao))
def test_falha_da_transcricao_descarta_as_outras_falas(codigo: CodigoDaFalhaDeTranscricao) -> None:
    transcritor = TranscritorFalso("primeiro áudio", codigo)
    saida = ouvir({"1-1": AUDIO_FICTICIO, "2-1": AUDIO_FICTICIO}, transcritor)
    do_operador = codigo in {
        CodigoDaFalhaDeTranscricao.CREDENCIAL_RECUSADA,
        CodigoDaFalhaDeTranscricao.PEDIDO_RECUSADO,
    }
    assert saida == SemTexto(MotivoSemTexto.TRANSCRICAO_FALHOU, codigo, do_operador)
    assert len(transcritor.pedidos) == 2


def test_o_prazo_e_um_so_para_todos_os_anexos() -> None:
    tempo = Tempo()

    class Lento(TranscritorFalso):
        def transcrever(self, audio: ArquivoDeAudio, *, prazo_em_segundos: float) -> Any:
            tempo.agora += 12
            return super().transcrever(audio, prazo_em_segundos=prazo_em_segundos)

    transcritor = Lento("um", "dois", "três")
    anexos = dict.fromkeys(("1-1", "2-1", "3-1"), AUDIO_FICTICIO)
    assert ouvir(anexos, transcritor, relogio=tempo) == SemTexto(MotivoSemTexto.PRAZO_VENCIDO)
    assert [prazo for _, prazo in transcritor.pedidos] == [20, 8]


def test_audios_que_somados_passam_do_teto_nao_sao_transcritos() -> None:
    metade = ArquivoDeAudio(formato=AUDIO_FICTICIO.formato, conteudo=b"a" * (MAXIMO_POR_TURNO // 2))
    transcritor = TranscritorFalso("um", "dois")
    assert isinstance(ouvir({"1-1": metade, "2-1": metade}, transcritor), tuple)
    transcritor = TranscritorFalso()
    saida = ouvir({"1-1": metade, "2-1": metade, "3-1": AUDIO_FICTICIO}, transcritor)
    assert saida == SemTexto(MotivoSemTexto.AUDIO_LONGO) and transcritor.pedidos == []


@pytest.mark.parametrize(("tamanho", "cabe"), [(10_000, True), (10_001, False)])
def test_texto_maior_que_uma_fala_nao_e_cortado(tamanho: int, cabe: bool) -> None:
    saida = ouvir({"1-1": AUDIO_FICTICIO}, TranscritorFalso("a" * tamanho))
    assert isinstance(saida, tuple) is cabe
    assert cabe or saida == SemTexto(MotivoSemTexto.TEXTO_LONGO)


def test_conversa_de_outra_conta_nao_baixa_nada() -> None:
    alheia = ConversaNoCanal(
        canal=CanalRef(
            tenant_id=outra_conta_ficticia(CONVERSA_FICTICIA.canal.tenant_id),
            id=CONVERSA_FICTICIA.canal.id,
        ),
        id=CONVERSA_FICTICIA.id,
    )
    transcritor = TranscritorFalso()
    saida = ouvir({"1-1": AUDIO_FICTICIO}, transcritor, conversa=alheia)
    assert isinstance(saida, SemTexto) and saida.precisa_do_operador
    assert transcritor.pedidos == []


@pytest.mark.parametrize("erro", [RuntimeError(SEGREDO), TimeoutError(SEGREDO)])
def test_porta_com_defeito_vira_falha_e_nada_aparece_em_log(
    erro: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    class Quebrado:
        def baixar(self, *_: Any, **__: Any) -> Any:
            raise erro

        def transcrever(self, *_: Any, **__: Any) -> Any:
            raise erro

    caplog.set_level(logging.DEBUG)
    quebrado = Quebrado()
    do_download = transcrever(quebrado, quebrado, CONVERSA_FICTICIA, ("1-1",), prazo_em_segundos=20)
    da_transcricao = ouvir({"1-1": AUDIO_FICTICIO}, quebrado)
    assert isinstance(do_download, SemTexto) and isinstance(da_transcricao, SemTexto)
    assert str(do_download) == "download_falhou:indisponivel"
    assert str(da_transcricao) == "transcricao_falhou:indisponivel"
    assert SEGREDO not in caplog.text + repr((do_download, da_transcricao))
    assert SEGREDO not in repr(ouvir({"1-1": AUDIO_FICTICIO}, TranscritorFalso(SEGREDO)))


@pytest.mark.parametrize(
    ("dito", "esperado"),
    [
        ("4, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1", MARCADOR_CARTAO),
        ("o cartão é 4111 1111, 1111 1111.", f"o cartão é {MARCADOR_CARTAO}."),
        (
            "quero 2, pago no 4,1,1,1,1,1,1,1,1,1,1,1,1,1,1,1, ok",
            f"quero 2, pago no {MARCADOR_CARTAO}, ok",
        ),
        ("4, 1, 1, 1, 1, 1, 1, 1: 1, 1, 1, 1, 1, 1, 1, 1", MARCADOR_CARTAO),
        ('4! 1? 1/1 (1) 1 | 1 * 1: 1 — 1 _ 1 + 1 = 1 # 1 "1" 1', MARCADOR_CARTAO),
        (
            "é 4 e 1 e 1 e 1 e 1 e 1 e 1 e 1 e 1 e 1 e 1 e 1 e 1 e 1 e 1 e 1.",
            f"é {MARCADOR_CARTAO}.",
        ),
        ("4111 x 1111 X 1111 É 1111", MARCADOR_CARTAO),
        ("4111º 1111ª 1111 1111", MARCADOR_CARTAO),
        # CVV e validade colados ao último algarismo, passando de 19 no total.
        ("4, " + "1, " * 14 + "11231227.", f"{MARCADOR_CARTAO}."),
        # Outra letra sozinha e palavra continuam separando.
        ("4111 1111 a 1111 1111", "4111 1111 a 1111 1111"),
        ("4111 1111 ex 1111 1111", "4111 1111 ex 1111 1111"),
        ("R$ 41,11, R$ 11,11, R$ 11,11 e R$ 11,11", "R$ 41,11, R$ 11,11, R$ 11,11 e R$ 11,11"),
        ("quero 2, 3 e 4 unidades do item 15", "quero 2, 3 e 4 unidades do item 15"),
        ("às 10:30, mesa 4: 2 sucos", "às 10:30, mesa 4: 2 sucos"),
        ("rua 12, número 34, apto 56", "rua 12, número 34, apto 56"),
    ],
)
def test_cartao_ditado_digito_a_digito_sai_redigido(dito: str, esperado: str) -> None:
    saida = ouvir({"1-1": AUDIO_FICTICIO}, TranscritorFalso(dito))
    assert not isinstance(saida, SemTexto)
    assert saida[0].texto == esperado


def test_milhares_de_cartoes_num_texto_nao_estouram_a_pilha() -> None:
    """Só a busca do ditado acha estes, e ela era recursiva. O contrato da transcrição corta o texto
    antes disso, então o teste chama a função."""
    cartao = "4," + "1," * 14 + "1"
    redigido = _redigir_falado(" ok ".join([cartao] * 3000))
    assert redigido == " ok ".join([MARCADOR_CARTAO] * 3000)


@pytest.mark.parametrize(
    ("anexo", "resposta", "falha", "respondeu"),
    [
        # O download e a transcrição têm códigos de mesmo valor: só o do provedor conta.
        (CodigoDaFalhaDeMidia.INDISPONIVEL, "nada", False, False),
        (AUDIO_FICTICIO, CodigoDaFalhaDeTranscricao.INDISPONIVEL, True, False),
        (AUDIO_FICTICIO, CodigoDaFalhaDeTranscricao.PRAZO_ESGOTADO, True, False),
        (AUDIO_FICTICIO, CodigoDaFalhaDeTranscricao.SEM_FALA, False, True),
        (AUDIO_FICTICIO, CodigoDaFalhaDeTranscricao.PEDIDO_RECUSADO, False, True),
        (AUDIO_FICTICIO, CodigoDaFalhaDeTranscricao.ARQUIVO_INVALIDO, False, True),
    ],
)
def test_o_que_conta_no_disjuntor_do_provedor(
    anexo: ArquivoDeAudio | CodigoDaFalhaDeMidia,
    resposta: str | CodigoDaFalhaDeTranscricao,
    falha: bool,
    respondeu: bool,
) -> None:
    saida = ouvir({"1-1": anexo}, TranscritorFalso(resposta))
    assert isinstance(saida, SemTexto)
    assert (saida.falha_do_provedor, saida.provedor_respondeu) == (falha, respondeu)
