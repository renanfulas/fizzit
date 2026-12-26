"""O texto que chama o atendente (ADR-133)."""

from __future__ import annotations

import pytest

from bootstrap.atendimento import chamado
from contracts.pack import Encaminhamento
from contracts.proposta import MotivoDePessoa


def test_cada_motivo_tem_um_texto_proprio() -> None:
    textos = {chamado.texto_do_chamado(Encaminhamento(motivo=m)) for m in MotivoDePessoa}
    assert len(textos | {chamado.SEM_SUGESTAO, chamado.SEM_TEXTO}) == len(MotivoDePessoa) + 2


@pytest.mark.parametrize("motivo", [*MotivoDePessoa, None])
def test_o_texto_nunca_parece_resposta_pronta(motivo: MotivoDePessoa | None) -> None:
    resposta = None if motivo is None else Encaminhamento(motivo=motivo)
    assert chamado.texto_do_chamado(resposta).startswith("Responda você: ")
