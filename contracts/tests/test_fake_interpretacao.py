"""Fake do interpretador v1 e kit de contrato: o fake passa e o kit reprova quem quebra a regra."""

from __future__ import annotations

import contextlib
import json
import logging
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from contracts.fakes import interpretacao as kit
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.interpretacao import (
    AmostrasDoProvedor,
    EfeitoProibido,
    InterpretadorFalso,
    amostras_ficticias,
    casos_de_contrato,
    chamar,
    corpo_ficticio,
    corpos_hostis,
    monitorar_pureza,
    verificar_interpretador,
)
from contracts.fakes.rotas import origem_ficticia
from contracts.interpretacao import (
    TAMANHO_DE_REFERENCIA,
    InterpretadorDeEvento,
    MensagemInvalida,
    MensagemRecebida,
    blindar,
)
from contracts.privacidade import redigir_cartoes


def _caso(nome: str, amostras: AmostrasDoProvedor | None = None) -> CasoDeContrato:
    (caso,) = [c for c in casos_de_contrato(amostras or amostras_ficticias()) if c.nome == nome]
    return caso


def _reprova(nome: str, impl: Any, trecho: str = "") -> None:
    caso = _caso(nome)
    with pytest.raises(AssertionError) as erro:
        caso.verificar(caso.executar(impl))
    assert trecho in str(erro.value)


# ---------------------------------------------------------------------------------------------
# O fake cumpre o contrato
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("caso", casos_de_contrato(amostras_ficticias()), ids=lambda c: c.nome)
def test_fake_passa_nos_casos(caso: CasoDeContrato) -> None:
    caso.verificar(caso.executar(InterpretadorFalso()))


def test_verificar_interpretador_atalho() -> None:
    verificar_interpretador(InterpretadorFalso, amostras_ficticias())


def test_fake_cumpre_a_porta() -> None:
    assert isinstance(InterpretadorFalso(), InterpretadorDeEvento)


def test_fake_le_mensagem_e_status() -> None:
    falso = InterpretadorFalso()
    mensagem = falso.interpretar(origem_ficticia(), corpo_ficticio(midias=("anexo-0001",)))
    assert type(mensagem) is MensagemRecebida
    assert mensagem.midias == ("anexo-0001",)
    assert falso.interpretar(origem_ficticia(), corpo_ficticio(evento="status")) is None
    assert falso.chamadas == 2


def test_corpos_hostis_cabem_no_tamanho_de_referencia() -> None:
    for corpo in corpos_hostis():
        assert len(corpo) <= TAMANHO_DE_REFERENCIA
        assert corpo == b"" or kit.MARCADOR_PADRAO.encode() in corpo


# ---------------------------------------------------------------------------------------------
# Monitor de pureza
# ---------------------------------------------------------------------------------------------


def test_monitor_bloqueia_disco_e_registra(tmp_path: Path) -> None:
    alvo = tmp_path / "proibido.txt"
    with monitorar_pureza() as vistos, pytest.raises(EfeitoProibido):
        alvo.write_text("x")
    assert "open" in vistos
    assert not alvo.exists()
    alvo.write_text("fora do monitor")
    assert alvo.read_text() == "fora do monitor"


def test_monitor_bloqueia_socket_e_espera() -> None:
    with monitorar_pureza() as vistos:
        with pytest.raises(EfeitoProibido):
            socket.socket()
        with pytest.raises(EfeitoProibido):
            time.sleep(0)
    assert "socket.__new__" in vistos and "time.sleep" in vistos


# ---------------------------------------------------------------------------------------------
# O kit reprova implementações que quebram o contrato
# ---------------------------------------------------------------------------------------------


class _Base:
    """Interpretador correto (o fake) com um defeito injetado em ``defeito``."""

    def __init__(self) -> None:
        self._falso = InterpretadorFalso()

    def defeito(self, corpo: bytes) -> None:
        return None

    def interpretar(self, origem: Any, corpo: bytes) -> MensagemRecebida | None:
        self.defeito(corpo)
        return self._falso.interpretar(origem, corpo)


def _com_defeito(defeito: Callable[[bytes], None]) -> _Base:
    impl = _Base()
    impl.defeito = defeito  # type: ignore[method-assign,assignment]
    return impl


def _abre_arquivo(corpo: bytes) -> None:
    with open(__file__, "rb"):
        pass


def _abre_socket(corpo: bytes) -> None:
    socket.socket().close()


def _resolve_nome(corpo: bytes) -> None:
    socket.getaddrinfo("localhost", 80)


def _dorme(corpo: bytes) -> None:
    time.sleep(0)


def _inicia_thread(corpo: bytes) -> None:
    threading.Thread(target=lambda: None).start()


@pytest.mark.parametrize(
    "defeito", [_abre_arquivo, _abre_socket, _resolve_nome, _dorme, _inicia_thread]
)
def test_kit_reprova_efeito(defeito: Callable[[bytes], None]) -> None:
    _reprova("interpretação sem rede, disco, thread nem espera", _com_defeito(defeito))


def test_kit_reprova_efeito_mesmo_engolido_pela_implementacao() -> None:
    def engole(corpo: bytes) -> None:
        # A implementação esconde o erro; o kit registra o efeito mesmo assim.
        with contextlib.suppress(Exception):
            _abre_socket(corpo)

    _reprova("interpretação sem rede, disco, thread nem espera", _com_defeito(engole))


def test_kit_reprova_lentidao(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import timedelta

    monkeypatch.setattr(kit, "TEMPO_LIMITE_DO_INTERPRETADOR", timedelta(milliseconds=1))

    def lento(corpo: bytes) -> None:
        fim = time.perf_counter() + 0.005
        while time.perf_counter() < fim:
            pass

    _reprova("interpretação dentro do tempo-limite", _com_defeito(lento), "levou")


def test_tempo_e_o_menor_de_tres_tentativas(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import timedelta

    monkeypatch.setattr(kit, "TEMPO_LIMITE_DO_INTERPRETADOR", timedelta(milliseconds=50))
    chamadas: list[int] = []

    def pausa_uma_vez(corpo: bytes) -> None:
        chamadas.append(1)
        if len(chamadas) == 1:
            fim = time.perf_counter() + 0.08
            while time.perf_counter() < fim:
                pass

    resultado = chamar(_com_defeito(pausa_uma_vez), origem_ficticia(), corpo_ficticio())
    assert len(chamadas) == 2
    assert resultado.segundos < 0.05


class _ExcecaoComCorpo:
    def interpretar(self, origem: Any, corpo: bytes) -> MensagemRecebida | None:
        dados = json.loads(corpo)
        return MensagemRecebida.model_validate(dados)


class _ContextoComDocumento:
    """``from None`` dentro do ``except``: o ``JSONDecodeError`` fica no ``__context__``."""

    def interpretar(self, origem: Any, corpo: bytes) -> MensagemRecebida | None:
        try:
            json.loads(corpo)
        except ValueError:
            raise MensagemInvalida("corpo") from None
        raise MensagemInvalida("corpo")


class _ComCausa:
    def interpretar(self, origem: Any, corpo: bytes) -> MensagemRecebida | None:
        try:
            json.loads(corpo)
        except ValueError as erro:
            raise MensagemInvalida("corpo") from erro
        raise MensagemInvalida("corpo")


class _ValueErrorComCorpo:
    def interpretar(self, origem: Any, corpo: bytes) -> MensagemRecebida | None:
        raise ValueError(corpo.decode("utf-8", "replace"))


class _Carga(BaseModel):
    """Modelo do conector sem ``hide_input_in_errors``: o erro guarda o valor de entrada."""

    numero: int


class _ContextoComValidationError:
    """Caso reproduzido na revisão (M1): ``from None`` com ``ValidationError`` no contexto."""

    def interpretar(self, origem: Any, corpo: bytes) -> MensagemRecebida | None:
        try:
            _Carga.model_validate({"numero": corpo.decode("utf-8", "replace")})
        except ValidationError:
            raise MensagemInvalida("corpo") from None
        raise MensagemInvalida("corpo")


def test_from_none_deixa_o_valor_no_contexto() -> None:
    corpo = kit.MARCADOR_PADRAO.encode()
    with pytest.raises(MensagemInvalida) as erro:
        _ContextoComValidationError().interpretar(origem_ficticia(), corpo)
    contexto = erro.value.__context__
    assert isinstance(contexto, ValidationError)
    assert kit.MARCADOR_PADRAO in repr(contexto.errors(include_input=True))
    assert kit.MARCADOR_PADRAO not in str(erro.value)


@pytest.mark.parametrize(
    "impl",
    [
        _ExcecaoComCorpo,
        _ContextoComDocumento,
        _ComCausa,
        _ValueErrorComCorpo,
        _ContextoComValidationError,
    ],
)
def test_kit_reprova_excecao_com_eco_ou_de_outro_tipo(impl: type) -> None:
    _reprova("corpo inválido dá só MensagemInvalida, sem eco", impl())


def test_kit_reprova_exigencia_de_marcador() -> None:
    amostras = amostras_ficticias()
    sem_marcador = AmostrasDoProvedor(
        com_mensagem=amostras.com_mensagem,
        sem_mensagem=amostras.sem_mensagem,
        invalidos=[b"{"],
    )
    caso = _caso("corpo inválido dá só MensagemInvalida, sem eco", sem_marcador)
    with pytest.raises(AssertionError, match="marcador"):
        caso.verificar(caso.executar(InterpretadorFalso()))


class _Dicionario:
    def interpretar(self, origem: Any, corpo: bytes) -> Any:
        return json.loads(corpo)


class _RedigeRemetente:
    """Redige o campo estruturado: perderia o cliente (ADR-95)."""

    def __init__(self) -> None:
        self._falso = InterpretadorFalso()

    def interpretar(self, origem: Any, corpo: bytes) -> MensagemRecebida | None:
        mensagem = self._falso.interpretar(origem, corpo)
        if mensagem is None:
            return None
        return mensagem.model_copy(update={"remetente": redigir_cartoes(mensagem.remetente)})


class _RedigeTexto:
    """Redige o texto: a redação é de quem grava, não do interpretador."""

    def __init__(self) -> None:
        self._falso = InterpretadorFalso()

    def interpretar(self, origem: Any, corpo: bytes) -> MensagemRecebida | None:
        mensagem = self._falso.interpretar(origem, corpo)
        if mensagem is None or mensagem.texto is None:
            return mensagem
        return mensagem.model_copy(update={"texto": redigir_cartoes(mensagem.texto)})


@pytest.mark.parametrize("impl", [_Dicionario, _RedigeRemetente, _RedigeTexto])
def test_kit_reprova_mensagem_fora_do_contrato(impl: type) -> None:
    _reprova("mensagem do cliente vira MensagemRecebida", impl())


class _StatusViraErro:
    @blindar
    def interpretar(self, origem: Any, corpo: bytes) -> MensagemRecebida | None:
        if json.loads(corpo)["evento"] == "status":
            raise MensagemInvalida("corpo")
        return None


def test_kit_reprova_status_que_nao_e_none() -> None:
    _reprova("evento sem mensagem do cliente é None", _StatusViraErro())


class _ComEstado:
    """Devolve ``None`` a partir da segunda chamada: não é determinístico."""

    def __init__(self) -> None:
        self._falso = InterpretadorFalso()
        self._vistos: set[bytes] = set()

    def interpretar(self, origem: Any, corpo: bytes) -> MensagemRecebida | None:
        if corpo in self._vistos:
            return None
        self._vistos.add(corpo)
        return self._falso.interpretar(origem, corpo)


def test_kit_reprova_resultado_que_muda() -> None:
    _reprova("interpretação determinística", _ComEstado(), "diferentes")


def test_falha_do_kit_nao_repete_o_corpo() -> None:
    caso = _caso("corpo inválido dá só MensagemInvalida, sem eco")
    with pytest.raises(AssertionError) as erro:
        caso.verificar(caso.executar(_ValueErrorComCorpo()))
    assert kit.MARCADOR_PADRAO not in str(erro.value)


class _LogaOCorpo:
    """Loga o corpo em DEBUG antes de interpretar (como faria um FileHandler já aberto)."""

    def __init__(self) -> None:
        self._falso = InterpretadorFalso()

    def interpretar(self, origem: Any, corpo: bytes) -> MensagemRecebida | None:
        logging.getLogger("conector.ficticio").debug("corpo recebido: %r", corpo)
        return self._falso.interpretar(origem, corpo)


class _LogaOErro:
    """Loga a exceção interna com traceback: o JSONDecodeError traz o documento."""

    def __init__(self) -> None:
        self._falso = InterpretadorFalso()

    def interpretar(self, origem: Any, corpo: bytes) -> MensagemRecebida | None:
        try:
            json.loads(corpo)
        except ValueError:
            logging.getLogger("conector.ficticio").exception("corpo ilegível")
        return self._falso.interpretar(origem, corpo)


@pytest.mark.parametrize("impl", [_LogaOCorpo, _LogaOErro])
def test_kit_reprova_log_com_o_corpo(impl: type) -> None:
    _reprova("interpretação não loga o corpo", impl(), "logou")


def test_captura_de_logs_restaura_o_logger_raiz() -> None:
    raiz = logging.getLogger()
    antes = (raiz.level, list(raiz.handlers))
    with kit.capturar_logs() as textos:
        logging.getLogger("conector.ficticio").debug("registro %s", "fictício")
    assert (raiz.level, list(raiz.handlers)) == antes
    assert any("registro fictício" in texto for texto in textos)


@pytest.mark.parametrize("modulo", ["_strptime", "zoneinfo"])
def test_kit_reprova_import_preguicoso(modulo: str) -> None:
    """``strptime`` e ``zoneinfo`` importados na primeira chamada leem disco (B7)."""
    import importlib
    import sys

    original = sys.modules.pop(modulo, None)

    def preguicoso(corpo: bytes) -> None:
        importlib.import_module(modulo)

    try:
        _reprova("interpretação sem rede, disco, thread nem espera", _com_defeito(preguicoso))
    finally:
        sys.modules.pop(modulo, None)
        if original is not None:
            sys.modules[modulo] = original


def test_tamanho_de_referencia_e_256_kib() -> None:
    assert TAMANHO_DE_REFERENCIA == 256 * 1024
