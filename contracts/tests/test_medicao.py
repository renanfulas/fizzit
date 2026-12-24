"""Fatos de medição v1: modelos, exemplos, fake e os casos contra implementações erradas."""

from __future__ import annotations

from typing import Any, get_args

import pytest
from pydantic import ConfigDict, TypeAdapter, ValidationError

from contracts.classificacao import ClasseDeDado, classe_do_campo
from contracts.conta import TenantContext
from contracts.examples import medicao as exemplos
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.medicao import RegistroDeFatosFalso, casos_de_contrato
from contracts.medicao import (
    FatoDeMedicao,
    RegistroDeFatos,
    ResultadoDoRegistro,
    VersoesDoCopiloto,
)

FATO: TypeAdapter[FatoDeMedicao] = TypeAdapter(
    FatoDeMedicao, config=ConfigDict(hide_input_in_errors=True)
)
TIPOS = get_args(get_args(FatoDeMedicao)[0])
CASOS = casos_de_contrato()


@pytest.mark.parametrize(
    "dados", [*exemplos.FATOS, exemplos.ELEGIVEL_SEM_EXIBIR], ids=lambda d: d["tipo"]
)
def test_exemplos_validos(dados: dict[str, Any]) -> None:
    fato = FATO.validate_python(dados)
    assert FATO.validate_json(FATO.dump_json(fato)) == fato


@pytest.mark.parametrize("nome", exemplos.FATOS_INVALIDOS)
def test_exemplos_invalidos(nome: str) -> None:
    with pytest.raises(ValidationError) as erro:
        FATO.validate_python(exemplos.FATOS_INVALIDOS[nome])
    for valor in ("5511999990000", "wamid.ficticio-0001", "Cliente Teste", "quero dois"):
        assert valor not in str(erro.value)


def test_exemplos_cobrem_todos_os_tipos() -> None:
    assert {type(FATO.validate_python(dados)) for dados in exemplos.FATOS} == set(TIPOS)


@pytest.mark.parametrize("modelo", [*TIPOS, VersoesDoCopiloto])
def test_nenhum_campo_e_dado_pessoal(modelo: Any) -> None:
    classes = {classe_do_campo(modelo, nome) for nome in modelo.model_fields}
    assert classes <= {ClasseDeDado.PUBLICA, ClasseDeDado.INTERNA}


@pytest.mark.parametrize("modelo", TIPOS)
def test_todo_fato_exige_conta_origem_e_versao(modelo: Any) -> None:
    for nome in ("tenant_id", "origem", "conversa", "grupo", "versoes", "ocorrido_em"):
        assert modelo.model_fields[nome].is_required()


@pytest.mark.parametrize("caso", CASOS, ids=lambda caso: caso.nome)
def test_fake_cumpre_o_contrato(caso: CasoDeContrato) -> None:
    impl = RegistroDeFatosFalso()
    assert isinstance(impl, RegistroDeFatos)
    caso.verificar(caso.executar(impl))


class _ContaTudo(RegistroDeFatosFalso):
    """Errada: sem deduplicação, conta ou grupo."""

    def __init__(self) -> None:
        super().__init__()
        self._lista: list[FatoDeMedicao] = []

    def registrar(self, contexto: TenantContext, fato: FatoDeMedicao) -> ResultadoDoRegistro:
        self._lista.append(fato)
        return ResultadoDoRegistro.REGISTRADO

    def total(self, contexto: TenantContext) -> int:
        return sum(fato.tenant_id == contexto.tenant_id for fato in self._lista)


class _SoPelaOrigem(RegistroDeFatosFalso):
    """Errada: a origem vale para todas as contas e todos os tipos."""

    def __init__(self) -> None:
        super().__init__()
        self._origens: set[str] = set()

    def registrar(self, contexto: TenantContext, fato: FatoDeMedicao) -> ResultadoDoRegistro:
        if fato.origem in self._origens:
            return ResultadoDoRegistro.REPETIDO
        self._origens.add(fato.origem)
        return super().registrar(contexto, fato)


@pytest.mark.parametrize(
    ("nome", "errada"),
    [
        ("repetição não conta de novo", _ContaTudo),
        ("origem reutilizada é recusada", _ContaTudo),
        ("conversa não muda de grupo", _ContaTudo),
        ("fato de outra conta é recusado", _ContaTudo),
        ("concorrência grava um só", _ContaTudo),
        ("origem é por tipo de fato", _SoPelaOrigem),
        ("contas são independentes", _SoPelaOrigem),
    ],
)
def test_casos_reprovam_implementacao_errada(nome: str, errada: Any) -> None:
    caso = next(caso for caso in CASOS if caso.nome == nome)
    with pytest.raises(AssertionError):
        caso.verificar(caso.executar(errada()))
