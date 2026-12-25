"""A marca do banco fora dele: o arquivo, e o worker que só envia depois de gravar (#137, B2).

Sem banco: a transação e o kernel são trocados; o efeito no Postgres está em
`core/efeitos/tests/test_restauracao.py`.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from bootstrap.atendimento import ciclo
from bootstrap.atendimento.marcas import MarcasEmArquivo, MarcasEmMemoria, RegistroDaMarca
from core.efeitos import api as efeitos

CONTA = "conta-aaaaaaaaaaaaaaaag"
AGORA = datetime(2027, 1, 5, 12, tzinfo=UTC)


def test_arquivo_guarda_entre_processos_e_nunca_diminui(tmp_path: Path) -> None:
    pasta = tmp_path / "marcas"
    assert MarcasEmArquivo(pasta).ler(CONTA) is None

    MarcasEmArquivo(pasta).avancar(CONTA, 7)
    MarcasEmArquivo(pasta).avancar(CONTA, 3)

    assert MarcasEmArquivo(pasta).ler(CONTA) == 7
    assert MarcasEmArquivo(pasta).ler("conta-bbbbbbbbbbbbbbbbr") is None
    with pytest.raises(ValueError):
        MarcasEmArquivo(pasta).ler("../fora")


def _atendimento(monkeypatch: pytest.MonkeyPatch, marcas: RegistroDaMarca) -> Any:
    @contextmanager
    def transacao(*_: object, **__: object) -> Iterator[MagicMock]:
        yield MagicMock()

    monkeypatch.setattr(ciclo, "transacao", transacao)
    atendimento: Any = ciclo.Atendimento(
        MagicMock(),
        [],
        chaves={},
        coletor=MagicMock(),
        relogio=lambda: AGORA,
        marcas=marcas,
    )
    atendimento._despachante = MagicMock()
    atendimento._reler = MagicMock()
    return atendimento


def _envio(marca: int) -> MagicMock:
    return MagicMock(
        modo=efeitos.ModoDaTentativa.ENVIAR, marca=marca, prazo=AGORA + timedelta(hours=1)
    )


def test_a_marca_e_gravada_antes_da_chamada_ao_provedor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marcas = MarcasEmMemoria()
    marcas.avancar(CONTA, 3)
    atendimento = _atendimento(monkeypatch, marcas)
    atendimento._despachante.admitir.return_value = [_envio(4), _envio(4)]
    vistas: list[int | None] = []
    atendimento._despachante.executar.side_effect = lambda t: vistas.append(marcas.ler(CONTA))

    atendimento.despachar(CONTA)

    assert vistas == [4, 4]
    assert atendimento._despachante.admitir.call_args.kwargs == {"marca_externa": 3}


def test_sem_gravar_a_marca_nada_sai_e_ha_alerta(monkeypatch: pytest.MonkeyPatch) -> None:
    class Cheio(MarcasEmMemoria):
        def avancar(self, conta: str, marca: int) -> None:
            raise OSError("disco cheio")

    marcas = Cheio()
    marcas.marcas[CONTA] = 3
    atendimento = _atendimento(monkeypatch, marcas)
    atendimento._despachante.admitir.return_value = [_envio(4)]
    alerta = MagicMock()
    monkeypatch.setattr("bootstrap.atendimento.ciclo.efeitos.registrar_alerta", alerta)

    with pytest.raises(RuntimeError, match="envio adiado"):
        atendimento.despachar(CONTA)

    atendimento._despachante.executar.assert_not_called()
    desfecho = atendimento._despachante.concluir.call_args.args[2]
    assert desfecho.tipo is efeitos.TipoDeDesfecho.NAO_TENTADO
    assert alerta.call_args.kwargs["motivo"] == "marca_indisponivel"


@pytest.mark.parametrize(
    ("no_banco", "externa", "registro"),
    [(0, 0, 0), (2, efeitos.SEM_REGISTRO_DA_MARCA, None)],
)
def test_sem_registro_ele_nasce_so_para_quem_nunca_enviou(
    monkeypatch: pytest.MonkeyPatch, no_banco: int, externa: int, registro: int | None
) -> None:
    marcas = MarcasEmMemoria()
    atendimento = _atendimento(monkeypatch, marcas)
    monkeypatch.setattr("bootstrap.atendimento.ciclo.efeitos.marca_do_banco", lambda tx: no_banco)

    assert atendimento._marca_externa(CONTA) == externa
    assert marcas.ler(CONTA) == registro


def test_registro_ilegivel_nao_vale_como_ausente(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for conteudo in ("lixo", "-5", ""):
        (tmp_path / f"{CONTA}.marca").write_text(conteudo, encoding="ascii")
        atendimento = _atendimento(monkeypatch, MarcasEmArquivo(tmp_path))
        alerta = MagicMock()
        monkeypatch.setattr("bootstrap.atendimento.ciclo.efeitos.registrar_alerta", alerta)

        assert atendimento._marca_externa(CONTA) == efeitos.REGISTRO_DA_MARCA_ILEGIVEL
        assert alerta.call_args.kwargs["motivo"] == "marca_indisponivel"


def test_sem_conseguir_criar_o_registro_nada_sai(monkeypatch: pytest.MonkeyPatch) -> None:
    class Cheio(MarcasEmMemoria):
        def avancar(self, conta: str, marca: int) -> None:
            raise OSError("disco cheio")

    atendimento = _atendimento(monkeypatch, Cheio())
    monkeypatch.setattr("bootstrap.atendimento.ciclo.efeitos.marca_do_banco", lambda tx: 0)
    monkeypatch.setattr("bootstrap.atendimento.ciclo.efeitos.registrar_alerta", MagicMock())

    assert atendimento._marca_externa(CONTA) == efeitos.REGISTRO_DA_MARCA_ILEGIVEL


def test_marca_que_ja_esta_no_registro_nao_envia(monkeypatch: pytest.MonkeyPatch) -> None:
    """A leitura do começo da volta falhou ou enganou: o registro ainda barra o envio."""
    marcas = MarcasEmMemoria()
    marcas.avancar(CONTA, 500)
    atendimento = _atendimento(monkeypatch, marcas)
    atendimento._despachante.admitir.return_value = [_envio(1)]
    monkeypatch.setattr("bootstrap.atendimento.ciclo.efeitos.registrar_alerta", MagicMock())

    with pytest.raises(RuntimeError, match="envio adiado"):
        atendimento.despachar(CONTA)

    atendimento._despachante.executar.assert_not_called()
    assert marcas.ler(CONTA) == 500
