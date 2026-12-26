"""Contrato de rotas v1: modelos, classes de dado e exemplos."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from contracts import rotas
from contracts.canal import CanalRef
from contracts.classificacao import CHAVE_JSON_SCHEMA, ClasseDeDado, classe_do_campo
from contracts.examples import rotas as exemplos
from contracts.rotas import (
    CLASSES_DO_DIRETORIO,
    CadastroDeVinculos,
    CanalInvalido,
    ContaDesconhecida,
    DiretorioDeRotas,
    ErroDeRota,
    OrigemAutenticada,
    OrigemNaoAutenticada,
    ReatribuicaoDesabilitada,
    ResultadoDaRota,
    RotaResolvida,
)

MODELOS_DO_DIRETORIO: list[type[BaseModel]] = [OrigemAutenticada, RotaResolvida, ContaDesconhecida]
RESULTADO = TypeAdapter[RotaResolvida | ContaDesconhecida](ResultadoDaRota)


def _modelos_aninhados(modelo: type[BaseModel]) -> list[type[BaseModel]]:
    """O modelo e os modelos dos seus campos, em qualquer profundidade."""
    vistos: list[type[BaseModel]] = []
    pendentes = [modelo]
    while pendentes:
        atual = pendentes.pop()
        if atual in vistos:
            continue
        vistos.append(atual)
        for campo in atual.model_fields.values():
            tipo = campo.annotation
            if isinstance(tipo, type) and issubclass(tipo, BaseModel):
                pendentes.append(tipo)
    return vistos


def test_modelos_do_modulo_sao_os_esperados() -> None:
    publicados = {
        nome
        for nome, objeto in vars(rotas).items()
        if isinstance(objeto, type)
        and issubclass(objeto, BaseModel)
        and objeto.__module__ == rotas.__name__
    }
    assert publicados == {m.__name__ for m in MODELOS_DO_DIRETORIO}


@pytest.mark.parametrize("modelo", MODELOS_DO_DIRETORIO, ids=lambda m: m.__name__)
def test_diretorio_so_tem_dado_publico_ou_interno(modelo: type[BaseModel]) -> None:
    """O diretório não guarda conversa, pedido nem cliente: nenhuma classe pessoal (ADR-81)."""
    for aninhado in _modelos_aninhados(modelo):
        for nome in aninhado.model_fields:
            assert classe_do_campo(aninhado, nome) in CLASSES_DO_DIRETORIO, (aninhado, nome)


def test_classes_do_diretorio_excluem_dado_de_cliente() -> None:
    assert {ClasseDeDado.PUBLICA, ClasseDeDado.INTERNA} == CLASSES_DO_DIRETORIO


def test_classe_aparece_no_json_schema() -> None:
    propriedades = RotaResolvida.model_json_schema()["properties"]
    assert propriedades["tenant_id"][CHAVE_JSON_SCHEMA] == "interna"
    assert propriedades["geracao"][CHAVE_JSON_SCHEMA] == "interna"
    origem = OrigemAutenticada.model_json_schema()["properties"]
    assert origem["conexao"][CHAVE_JSON_SCHEMA] == "interna"


def test_rota_do_exemplo_e_valida() -> None:
    rota = RotaResolvida.model_validate(exemplos.ROTA)
    assert rota.origem == OrigemAutenticada.model_validate(exemplos.ORIGEM)
    assert rota.canal == CanalRef.model_validate(exemplos.CANAL)
    assert rota.tenant_id == "conta-aaaaaaaaaaaaaaaag"
    assert rota.geracao == 1
    assert RotaResolvida.model_validate(rota.model_dump()) == rota
    assert RotaResolvida.model_validate_json(rota.model_dump_json()) == rota


def test_resultado_distingue_rota_e_conta_desconhecida() -> None:
    assert isinstance(RESULTADO.validate_python(exemplos.ROTA), RotaResolvida)
    desconhecida = RESULTADO.validate_python(exemplos.CONTA_DESCONHECIDA)
    assert isinstance(desconhecida, ContaDesconhecida)
    assert desconhecida.origem == OrigemAutenticada.model_validate(exemplos.ORIGEM_SEM_VINCULO)
    with pytest.raises(ValidationError):
        RESULTADO.validate_python({"tipo": "conta_padrao", "origem": exemplos.ORIGEM})


def test_conta_desconhecida_nao_traz_conta_nem_canal() -> None:
    assert set(ContaDesconhecida.model_fields) == {"tipo", "origem"}
    with pytest.raises(ValidationError):
        ContaDesconhecida.model_validate(
            exemplos.CONTA_DESCONHECIDA | {"tenant_id": "conta-aaaaaaaaaaaaaaaag"}
        )


def test_origem_compara_por_valor_e_namespace_separa() -> None:
    a = OrigemAutenticada.model_validate(exemplos.ORIGEM)
    assert a == OrigemAutenticada.model_validate(dict(exemplos.ORIGEM))
    assert hash(a) == hash(OrigemAutenticada.model_validate(dict(exemplos.ORIGEM)))
    assert a != OrigemAutenticada.model_validate(exemplos.ORIGEM_DE_OUTRO_NAMESPACE)


@pytest.mark.parametrize("conexao", exemplos.CONEXOES_VALIDAS)
def test_conexoes_validas(conexao: str) -> None:
    origem = OrigemAutenticada(namespace="chatwoot:instalacao-0001", conexao=conexao)
    assert origem.conexao == conexao


@pytest.mark.parametrize("nome", list(exemplos.ORIGENS_INVALIDAS))
def test_origens_invalidas(nome: str) -> None:
    with pytest.raises(ValidationError):
        OrigemAutenticada.model_validate(exemplos.ORIGENS_INVALIDAS[nome])


@pytest.mark.parametrize("nome", list(exemplos.ROTAS_INVALIDAS))
def test_rotas_invalidas(nome: str) -> None:
    with pytest.raises(ValidationError):
        RotaResolvida.model_validate(exemplos.ROTAS_INVALIDAS[nome])


def test_geracao_aceita_o_limite_de_bigint_e_recusa_acima() -> None:
    assert RotaResolvida.model_validate(exemplos.ROTA | {"geracao": 2**63 - 1}).geracao == 2**63 - 1
    with pytest.raises(ValidationError):
        RotaResolvida.model_validate(exemplos.ROTA | {"geracao": 2**63})
    with pytest.raises(ValidationError):
        RotaResolvida.model_validate(exemplos.ROTA | {"geracao": True})


@pytest.mark.parametrize("modelo", MODELOS_DO_DIRETORIO, ids=lambda m: m.__name__)
def test_modelos_sao_imutaveis(modelo: type[BaseModel]) -> None:
    valores: dict[type[BaseModel], dict[str, Any]] = {
        OrigemAutenticada: exemplos.ORIGEM,
        RotaResolvida: exemplos.ROTA,
        ContaDesconhecida: exemplos.CONTA_DESCONHECIDA,
    }
    instancia = modelo.model_validate(valores[modelo])
    campo = next(iter(modelo.model_fields))
    with pytest.raises(ValidationError):
        setattr(instancia, campo, getattr(instancia, campo))


def test_copia_e_construcao_revalidam() -> None:
    rota = RotaResolvida.model_validate(exemplos.ROTA)
    with pytest.raises(ValidationError):
        rota.model_copy(update={"tenant_id": "conta-bbbbbbbbbbbbbbbbr"})
    with pytest.raises(ValidationError):
        rota.model_copy(update={"geracao": 0})
    with pytest.raises(ValidationError):
        outro_canal = exemplos.ROTA | {"canal": exemplos.CANAL_DE_OUTRA_CONTA}
        RotaResolvida.model_construct(None, **outro_canal)
    origem = OrigemAutenticada.model_validate(exemplos.ORIGEM)
    with pytest.raises(ValidationError):
        origem.model_copy(update={"conexao": "inbox 0001"})
    with pytest.raises(ValidationError):
        OrigemAutenticada.model_construct(namespace="x y", conexao="inbox-0001")


def test_canal_de_outra_conta_e_recusado_sem_vazar_dado() -> None:
    with pytest.raises(ValidationError) as erro:
        RotaResolvida.model_validate(exemplos.ROTAS_INVALIDAS["canal de outra conta"])
    assert "canal pertence a outra conta" in str(erro.value)


@pytest.mark.parametrize(
    ("modelo", "valores"),
    [
        (OrigemAutenticada, {"namespace": "chatwoot:instalacao-0001", "conexao": "x y-segredo"}),
        (
            RotaResolvida,
            exemplos.ROTA | {"canal": exemplos.CANAL | {"id": "canal x-segredo"}},
        ),
        (ContaDesconhecida, {"origem": {"namespace": "ns x-segredo", "conexao": "inbox-0001"}}),
    ],
    ids=["origem", "rota", "conta_desconhecida"],
)
def test_erro_de_validacao_nao_repete_a_entrada(
    modelo: type[BaseModel], valores: dict[str, Any]
) -> None:
    """Quem loga ``str(ValidationError)`` não vaza o valor recebido (ADR-85)."""
    with pytest.raises(ValidationError) as erro:
        modelo.model_validate(valores)
    assert "segredo" not in str(erro.value)


def test_erros_sao_da_mesma_familia_e_sem_dado() -> None:
    for tipo in (OrigemNaoAutenticada, ReatribuicaoDesabilitada, CanalInvalido):
        assert issubclass(tipo, ErroDeRota)
    assert not issubclass(ErroDeRota, ValueError)


def test_portas_sao_protocolos_verificaveis() -> None:
    class SoConsulta:
        def resolver(self, origem: OrigemAutenticada) -> RotaResolvida | ContaDesconhecida:
            return ContaDesconhecida(origem=origem)

    assert isinstance(SoConsulta(), DiretorioDeRotas)
    assert not isinstance(SoConsulta(), CadastroDeVinculos)


def test_consulta_nao_expoe_metodo_com_efeito() -> None:
    """A porta do core só lê (ADR-88): nenhum método além de ``resolver``."""
    publicos = {n for n in vars(DiretorioDeRotas) if not n.startswith("_")}
    assert publicos == {"resolver"}
