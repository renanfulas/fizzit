"""Os templates de equipe de cada pack passam pelo validador do core (ADR-74).

O core não importa packs, então a conferência entre os dois mora aqui.
"""

from __future__ import annotations

import pytest

from contracts.canal import Template
from contracts.classificacao import ClasseDeDado, classe_do_campo
from core.autorizacao.api import validar_template_da_equipe
from packs.restaurante.templates import (
    TEMPLATES_DE_SERVICO,
    AudienciaDoTemplate,
    DefinicaoDeTemplateDeServico,
)

DA_EQUIPE = [
    definicao
    for definicao in TEMPLATES_DE_SERVICO.values()
    if definicao.audiencia is AudienciaDoTemplate.EQUIPE
]


def test_o_pack_tem_template_de_equipe_para_conferir() -> None:
    assert DA_EQUIPE


@pytest.mark.parametrize("definicao", DA_EQUIPE, ids=lambda d: d.tipo.value)
def test_template_de_equipe_do_pack_passa_no_validador_do_core(
    definicao: DefinicaoDeTemplateDeServico,
) -> None:
    campos: dict[str, ClasseDeDado | None] = {
        campo.value: campo.classe_de_dado for campo in definicao.campos
    }
    if definicao.botoes:
        campos["botoes"] = classe_do_campo(Template, "botoes")
    validar_template_da_equipe(campos)
