"""A restauração suspende todas as contas do diretório, e o worker só sobe com conta dele (#137).

Sem banco: a transação e o kernel são trocados; o efeito no Postgres está em
`test_restauracao.py`.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

import pytest

from bootstrap import restauracao
from bootstrap.atendimento import servir
from core.efeitos.api import LimitesDoDespacho


def _diretorio(*contas: str) -> Any:
    diretorio = MagicMock()
    diretorio.contas.return_value = list(contas)
    return diretorio


def _iniciar(
    monkeypatch: pytest.MonkeyPatch, diretorio: Any, tentadas: list[str], falhas: list[str]
) -> dict[str, int]:
    """`falhas` é a fila das contas que falham, uma falha por entrada."""

    @contextmanager
    def transacao(engine: object, conta: str) -> Iterator[str]:
        tentadas.append(conta)
        if conta in falhas:
            falhas.remove(conta)
            raise RuntimeError(conta)
        yield conta

    monkeypatch.setattr(restauracao, "transacao", transacao)
    monkeypatch.setattr("bootstrap.restauracao.efeitos.iniciar_restauracao", lambda tx, **_: 1)
    return restauracao.iniciar(
        MagicMock(),
        diretorio,
        relogio=lambda: datetime(2027, 1, 5, 12, tzinfo=UTC),
        limites=MagicMock(spec=LimitesDoDespacho),
    )


TRES = ("conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr", "conta-cccccccccccccccc0")


def test_suspende_todas_as_contas_do_diretorio(monkeypatch: pytest.MonkeyPatch) -> None:
    tentadas: list[str] = []

    feitas = _iniciar(monkeypatch, _diretorio(*TRES), tentadas, [])

    assert tentadas == list(TRES)
    assert feitas == dict.fromkeys(TRES, 1)


def test_falha_que_persiste_sobe_depois_de_todas_serem_tentadas_de_novo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tentadas: list[str] = []
    falhas = ["conta-aaaaaaaaaaaaaaaag"] * 3 + ["conta-bbbbbbbbbbbbbbbbr"]

    with pytest.raises(RuntimeError, match="conta-aaaaaaaaaaaaaaaag"):
        _iniciar(monkeypatch, _diretorio(*TRES), tentadas, falhas)

    # A falha persistente da primeira não impede a repetição da segunda.
    assert tentadas == [
        *TRES,
        "conta-aaaaaaaaaaaaaaaag",
        "conta-bbbbbbbbbbbbbbbbr",
        "conta-aaaaaaaaaaaaaaaag",
    ]


def test_falha_passageira_se_resolve_na_segunda_passada(monkeypatch: pytest.MonkeyPatch) -> None:
    tentadas: list[str] = []

    feitas = _iniciar(monkeypatch, _diretorio(*TRES), tentadas, ["conta-bbbbbbbbbbbbbbbbr"])

    assert tentadas == [*TRES, "conta-bbbbbbbbbbbbbbbbr"]
    assert feitas == dict.fromkeys(TRES, 1)


def test_diretorio_vazio_nao_passa_por_restauracao_feita(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValueError):
        _iniciar(monkeypatch, _diretorio(), [], [])


def test_worker_nao_sobe_com_conta_fora_do_diretorio() -> None:
    servir._exigir_contas_no_diretorio(
        ["conta-aaaaaaaaaaaaaaaag"],
        _diretorio("conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"),
    )

    with pytest.raises(SystemExit, match="conta-cccccccccccccccc0"):
        servir._exigir_contas_no_diretorio(
            ["conta-aaaaaaaaaaaaaaaag", "conta-cccccccccccccccc0"],
            _diretorio("conta-aaaaaaaaaaaaaaaag"),
        )


def test_montar_recusa_conta_fora_do_diretorio(monkeypatch: pytest.MonkeyPatch) -> None:
    configuracao = MagicMock(
        contas=[MagicMock(conta="conta-cccccccccccccccc0", copiloto=None)], celula="celula-0001"
    )
    monkeypatch.setattr(servir, "_configuracao", lambda ambiente: configuracao)
    for nome in (
        "_cofre",
        "_mestra",
        "chave_da_conta",
        "segredos_da_conta",
        "ligar_canal",
        "_url",
        "_texto_da_url",
        "_motor_do_processo",
        "_conferir_papel_da_aplicacao",
    ):
        monkeypatch.setattr(f"bootstrap.atendimento.servir.{nome}", MagicMock())
    monkeypatch.setattr(
        "bootstrap.atendimento.servir.Diretorio",
        lambda *_, **__: _diretorio("conta-aaaaaaaaaaaaaaaag"),
    )

    with pytest.raises(SystemExit, match="conta-cccccccccccccccc0"):
        servir.montar({})
