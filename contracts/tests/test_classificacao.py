"""Todo campo de modelo publicado em contracts/ declara classe de dado (ADR-37)."""

from __future__ import annotations

import json
import sys
import textwrap
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Annotated

import pytest
from pydantic import BaseModel, ValidationError

import contracts
from contracts.canal import Envio
from contracts.classificacao import (
    CHAVE_JSON_SCHEMA,
    ClasseDeDado,
    campos_sem_classe,
    classe,
    classe_do_campo,
    modelos_do_pacote,
    modelos_sem_classe,
)
from contracts.conta import LojaRef, TenantContext
from contracts.dinheiro import Money
from contracts.interpretacao import MensagemInvalida

FORA_DA_VARREDURA = {"tests", "examples", "fakes"}


def modelos_publicados() -> list[type[BaseModel]]:
    return modelos_do_pacote(contracts, ignorar=FORA_DA_VARREDURA)


def test_varredura_encontra_os_modelos() -> None:
    nomes = {m.__name__ for m in modelos_publicados()}
    assert {"Money", "TenantContext", "EmpresaRef", "MarcaRef", "LojaRef"} <= nomes
    assert "LocalEstoqueRef" in nomes


@pytest.mark.parametrize("modelo", modelos_publicados(), ids=lambda m: m.__name__)
def test_todo_campo_tem_classe(modelo: type[BaseModel]) -> None:
    assert campos_sem_classe(modelo) == []


def test_contracts_inteiro_sem_campo_sem_classe() -> None:
    assert modelos_sem_classe(contracts, ignorar=FORA_DA_VARREDURA) == {}


def _tem_dado_pessoal(modelo: type[BaseModel]) -> bool:
    classes = {classe_do_campo(modelo, nome) for nome in modelo.model_fields}
    return bool(classes & {ClasseDeDado.PESSOAL, ClasseDeDado.SENSIVEL})


MODELOS_COM_DADO_PESSOAL = [m for m in modelos_publicados() if _tem_dado_pessoal(m)]


@pytest.mark.parametrize("modelo", MODELOS_COM_DADO_PESSOAL, ids=lambda m: m.__name__)
def test_modelo_com_dado_pessoal_nao_guarda_a_entrada_no_erro(modelo: type[BaseModel]) -> None:
    """Dado inválido, JSON inválido e JSON malformado, em todo modelo com dado pessoal."""
    pessoal = "cliente@example.com"
    dados = dict.fromkeys(modelo.model_fields, [pessoal])
    caminhos: list[Callable[[], object]] = [
        lambda: modelo.model_validate(dados),
        lambda: modelo(**dados),
        lambda: modelo.model_validate_json(json.dumps(dados)),
        lambda: modelo.model_validate_json(json.dumps(dados)[:-1]),
    ]
    for validar in caminhos:
        with pytest.raises((ValidationError, MensagemInvalida)) as pego:
            validar()
        erro = pego.value
        assert pessoal not in f"{erro!r}{erro}"
        assert erro.__context__ is None
        if isinstance(erro, ValidationError):
            assert erro.errors()
            assert pessoal not in f"{erro.errors()}{erro.json()}"


def test_dado_pessoal_dentro_de_uniao_nao_fica_no_erro() -> None:
    destinatario = {"canal": {"tenant_id": "empresa-aaaa", "id": "canal-1"}, "id_no_canal": "c-1"}
    for conteudo in ({"tipo": "texto", "corpo": ["segredo"]}, {"corpo": "segredo"}, "segredo"):
        with pytest.raises(ValidationError) as pego:
            Envio.model_validate(
                {"destinatario": destinatario, "conteudo": conteudo, "chave_idempotencia": "k-1"}
            )
        assert "segredo" not in f"{pego.value}{pego.value.errors()}"


@pytest.fixture
def pacote_com_subpacotes(tmp_path: Path) -> Iterator[ModuleType]:
    """Pacote temporário: modelo com classe na raiz e modelo sem classe dois níveis abaixo."""
    nome = f"pacote_teste_{uuid.uuid4().hex}"
    raiz = tmp_path / nome
    profundo = raiz / "sub" / "profundo"
    ignorado = raiz / "tests"
    for pasta in (profundo, ignorado):
        pasta.mkdir(parents=True)
    for pasta in (raiz, raiz / "sub", profundo, ignorado):
        (pasta / "__init__.py").write_text("", encoding="utf-8")
    cabecalho = textwrap.dedent(
        """\
        from typing import Annotated
        from pydantic import BaseModel
        from contracts.classificacao import ClasseDeDado, classe
        """
    )
    (raiz / "raso.py").write_text(
        cabecalho
        + textwrap.dedent(
            """
            class Raso(BaseModel):
                a: Annotated[int, classe(ClasseDeDado.PUBLICA)]
            """
        ),
        encoding="utf-8",
    )
    (profundo / "escondido.py").write_text(
        cabecalho
        + textwrap.dedent(
            """
            class Escondido(BaseModel):
                a: Annotated[int, classe(ClasseDeDado.PUBLICA)]
                sem: str
            """
        ),
        encoding="utf-8",
    )
    (ignorado / "fixture.py").write_text(
        cabecalho
        + textwrap.dedent(
            """
            class DeTeste(BaseModel):
                sem: str
            """
        ),
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        yield __import__(nome)
    finally:
        sys.path.remove(str(tmp_path))
        for modulo in [m for m in sys.modules if m == nome or m.startswith(nome + ".")]:
            del sys.modules[modulo]


def test_varredura_desce_em_subpacotes(pacote_com_subpacotes: ModuleType) -> None:
    nome = pacote_com_subpacotes.__name__
    modelos = {m.__name__ for m in modelos_do_pacote(pacote_com_subpacotes, ignorar={"tests"})}
    assert modelos == {"Raso", "Escondido"}
    assert modelos_sem_classe(pacote_com_subpacotes, ignorar={"tests"}) == {
        f"{nome}.sub.profundo.escondido.Escondido": ["sem"]
    }
    assert f"{nome}.tests.fixture.DeTeste" in modelos_sem_classe(pacote_com_subpacotes)


def test_classe_aparece_no_json_schema() -> None:
    propriedades = Money.model_json_schema()["properties"]
    assert propriedades["centavos"][CHAVE_JSON_SCHEMA] == "financeira_fiscal"
    assert propriedades["moeda"][CHAVE_JSON_SCHEMA] == "publica"
    assert TenantContext.model_json_schema()["properties"]["tenant_id"][CHAVE_JSON_SCHEMA] == (
        "interna"
    )


def test_leitura_da_classe() -> None:
    assert classe_do_campo(LojaRef, "tenant_id") is ClasseDeDado.INTERNA
    with pytest.raises(KeyError):
        classe_do_campo(LojaRef, "inexistente")


def test_campo_sem_classe_e_detectado() -> None:
    class SemClasse(BaseModel):
        com: Annotated[str, classe(ClasseDeDado.PUBLICA)]
        sem: str

    assert campos_sem_classe(SemClasse) == ["sem"]
