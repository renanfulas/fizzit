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


TRES = ("empresa-aaaa", "empresa-bbbb", "empresa-cccc")


def test_suspende_todas_as_contas_do_diretorio(monkeypatch: pytest.MonkeyPatch) -> None:
    tentadas: list[str] = []

    feitas = _iniciar(monkeypatch, _diretorio(*TRES), tentadas, [])

    assert tentadas == list(TRES)
    assert feitas == dict.fromkeys(TRES, 1)


def test_falha_que_persiste_sobe_depois_de_as_outras_serem_suspensas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tentadas: list[str] = []

    with pytest.raises(RuntimeError, match="empresa-aaaa"):
        _iniciar(monkeypatch, _diretorio(*TRES), tentadas, ["empresa-aaaa", "empresa-aaaa"])

    assert tentadas == [*TRES, "empresa-aaaa"]


def test_falha_passageira_se_resolve_na_segunda_passada(monkeypatch: pytest.MonkeyPatch) -> None:
    tentadas: list[str] = []

    feitas = _iniciar(monkeypatch, _diretorio(*TRES), tentadas, ["empresa-bbbb"])

    assert tentadas == [*TRES, "empresa-bbbb"]
    assert feitas == dict.fromkeys(TRES, 1)


def test_diretorio_vazio_nao_passa_por_restauracao_feita(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValueError):
        _iniciar(monkeypatch, _diretorio(), [], [])


def test_worker_nao_sobe_com_conta_fora_do_diretorio() -> None:
    servir._exigir_contas_no_diretorio(["empresa-aaaa"], _diretorio("empresa-aaaa", "empresa-bbbb"))

    with pytest.raises(SystemExit, match="empresa-cccc"):
        servir._exigir_contas_no_diretorio(
            ["empresa-aaaa", "empresa-cccc"], _diretorio("empresa-aaaa")
        )
