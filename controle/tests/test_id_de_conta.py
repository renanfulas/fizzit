"""O plano de controle gera o id da conta (ADR-105); o nome legível fica no apelido."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from contracts.conta import id_de_conta_valido
from controle.api import Diretorio, gerar_id_de_conta


def test_id_gerado_e_valido_e_nao_se_repete() -> None:
    ids = {gerar_id_de_conta() for _ in range(200)}
    assert len(ids) == 200
    assert all(id_de_conta_valido(i) and i.startswith("conta-") for i in ids)


@pytest.mark.banco
def test_conta_criada_recebe_id_novo_e_guarda_o_apelido(
    novo_diretorio: Callable[[], Diretorio],
) -> None:
    diretorio = novo_diretorio()
    conta = diretorio.criar_conta(apelido="empresa XXXX, segmento alimentício")

    assert id_de_conta_valido(conta)
    assert diretorio.contas() == [conta]
    assert diretorio.apelido(conta) == "empresa XXXX, segmento alimentício"
    assert diretorio.apelido(diretorio.criar_conta()) is None


@pytest.mark.banco
@pytest.mark.parametrize("apelido", ["", " com espaço", "duas\nlinhas", "a" * 81])
def test_apelido_invalido_nao_cria_conta(
    novo_diretorio: Callable[[], Diretorio], apelido: str
) -> None:
    diretorio = novo_diretorio()
    with pytest.raises(ValueError, match="apelido"):
        diretorio.criar_conta(apelido=apelido)
    assert diretorio.contas() == []
