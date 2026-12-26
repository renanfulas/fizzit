"""Contrato de reconciliação de envio v1: modelos, classes de dado e exemplos."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from contracts import canal, reconciliacao
from contracts.canal import CanalRef, ChannelTransport, ConversaNoCanal
from contracts.classificacao import CHAVE_JSON_SCHEMA, ClasseDeDado, classe_do_campo
from contracts.examples import reconciliacao as exemplos
from contracts.reconciliacao import (
    CLASSES_DA_RECONCILIACAO,
    ClasseDoEfeito,
    ConsultaDeReconciliacao,
    ReconciliadorDeEnvio,
    ResultadoDaReconciliacao,
    SituacaoDoEnvio,
)

MODELOS: list[type[BaseModel]] = [ConsultaDeReconciliacao, ResultadoDaReconciliacao]


def test_modelos_do_modulo_sao_os_esperados() -> None:
    publicados = {
        nome
        for nome, objeto in vars(reconciliacao).items()
        if isinstance(objeto, type)
        and issubclass(objeto, BaseModel)
        and objeto.__module__ == reconciliacao.__name__
    }
    assert publicados == {m.__name__ for m in MODELOS}


@pytest.mark.parametrize("modelo", MODELOS, ids=lambda m: m.__name__)
def test_so_dado_publico_ou_interno(modelo: type[BaseModel]) -> None:
    """A consulta e o resultado não têm dado pessoal: podem ir para log e trace."""
    pendentes = [modelo]
    while pendentes:
        atual = pendentes.pop()
        for nome, campo in atual.model_fields.items():
            assert classe_do_campo(atual, nome) in CLASSES_DA_RECONCILIACAO, (atual, nome)
            tipo = campo.annotation
            if isinstance(tipo, type) and issubclass(tipo, BaseModel):
                pendentes.append(tipo)


def test_classes_excluem_dado_de_cliente() -> None:
    assert {ClasseDeDado.PUBLICA, ClasseDeDado.INTERNA} == CLASSES_DA_RECONCILIACAO


def test_consulta_nao_tem_campo_de_conteudo_nem_de_contato() -> None:
    assert set(ConsultaDeReconciliacao.model_fields) == {
        "tenant_id",
        "canal",
        "chave_idempotencia",
        "destinatario",
        "classe_do_efeito",
        "id_externo",
        "conversa",
    }


def test_conversa_tem_so_canal_e_id_internos() -> None:
    """ADR-108: a referência da conversa não traz contato, telefone, ``wa_id`` nem conteúdo."""
    assert set(ConversaNoCanal.model_fields) == {"canal", "id"}
    for nome in ConversaNoCanal.model_fields:
        assert classe_do_campo(ConversaNoCanal, nome) is ClasseDeDado.INTERNA
    assert classe_do_campo(ConsultaDeReconciliacao, "conversa") is ClasseDeDado.INTERNA
    propriedades = ConsultaDeReconciliacao.model_json_schema()["properties"]
    assert propriedades["conversa"][CHAVE_JSON_SCHEMA] == "interna"


def test_conversa_e_opcional_e_compativel_com_v1() -> None:
    """Consulta do v1 sem conversa continua válida e igual; o campo novo vale ``None``."""
    sem = ConsultaDeReconciliacao.model_validate(exemplos.CONSULTA_SEM_CONVERSA)
    assert sem.conversa is None
    com = ConsultaDeReconciliacao.model_validate(exemplos.CONSULTA_COM_CONVERSA)
    assert com.conversa == ConversaNoCanal.model_validate(exemplos.CONVERSA)
    assert com.conversa.canal == com.canal
    assert com != sem


def test_conversa_sobrevive_ao_registro_e_ao_reinicio() -> None:
    """A outbox grava e relê a consulta (ou o envio) em JSON: a conversa volta igual."""
    consulta = ConsultaDeReconciliacao.model_validate(exemplos.CONSULTA_COM_CONVERSA)
    relida = ConsultaDeReconciliacao.model_validate_json(consulta.model_dump_json())
    assert relida == consulta
    assert relida.conversa is not None
    assert relida.conversa.id == "4217"


def test_resultado_de_duplicata_ou_marcador_sobrescrito_e_indeterminado() -> None:
    resultado = ResultadoDaReconciliacao.model_validate(exemplos.DUPLICATA_OU_MARCADOR_SOBRESCRITO)
    assert resultado.situacao is SituacaoDoEnvio.INDETERMINADO


def test_classe_aparece_no_json_schema() -> None:
    propriedades = ConsultaDeReconciliacao.model_json_schema()["properties"]
    assert propriedades["destinatario"][CHAVE_JSON_SCHEMA] == "interna"
    assert propriedades["chave_idempotencia"][CHAVE_JSON_SCHEMA] == "interna"
    resultado = ResultadoDaReconciliacao.model_json_schema()["properties"]
    assert resultado["situacao"][CHAVE_JSON_SCHEMA] == "interna"


def test_situacao_e_conjunto_fechado() -> None:
    assert {s.value for s in SituacaoDoEnvio} == {"efetivado", "nao_efetivado", "indeterminado"}
    assert {c.value for c in ClasseDoEfeito} == {"conversacional", "transacional"}


def test_consulta_do_exemplo_e_valida() -> None:
    consulta = ConsultaDeReconciliacao.model_validate(exemplos.CONSULTA)
    assert consulta.canal == CanalRef.model_validate(exemplos.CANAL)
    assert consulta.classe_do_efeito is ClasseDoEfeito.TRANSACIONAL
    assert consulta.id_externo is None
    assert ConsultaDeReconciliacao.model_validate_json(consulta.model_dump_json()) == consulta
    com_id = ConsultaDeReconciliacao.model_validate(exemplos.CONSULTA_COM_ID_EXTERNO)
    assert com_id.id_externo == "mensagem-0042"


@pytest.mark.parametrize(
    ("dados", "situacao"),
    [
        (exemplos.EFETIVADO, SituacaoDoEnvio.EFETIVADO),
        (exemplos.NAO_EFETIVADO, SituacaoDoEnvio.NAO_EFETIVADO),
        (exemplos.INDETERMINADO, SituacaoDoEnvio.INDETERMINADO),
    ],
)
def test_resultados_do_exemplo_sao_validos(
    dados: dict[str, Any], situacao: SituacaoDoEnvio
) -> None:
    resultado = ResultadoDaReconciliacao.model_validate(dados)
    assert resultado.situacao is situacao


def test_construtores_do_resultado() -> None:
    assert ResultadoDaReconciliacao.indeterminado() == ResultadoDaReconciliacao.model_validate(
        exemplos.INDETERMINADO
    )
    assert ResultadoDaReconciliacao.nao_efetivado() == ResultadoDaReconciliacao.model_validate(
        exemplos.NAO_EFETIVADO
    )
    assert ResultadoDaReconciliacao.efetivado(
        "mensagem-0042"
    ) == ResultadoDaReconciliacao.model_validate(exemplos.EFETIVADO)


@pytest.mark.parametrize("nome", list(exemplos.CONSULTAS_INVALIDAS))
def test_consultas_invalidas(nome: str) -> None:
    with pytest.raises(ValidationError):
        ConsultaDeReconciliacao.model_validate(exemplos.CONSULTAS_INVALIDAS[nome])


@pytest.mark.parametrize("nome", list(exemplos.RESULTADOS_INVALIDOS))
def test_resultados_invalidos(nome: str) -> None:
    with pytest.raises(ValidationError):
        ResultadoDaReconciliacao.model_validate(exemplos.RESULTADOS_INVALIDOS[nome])


@pytest.mark.parametrize("destinatario", ["0000000", "00000000000000000000"])
def test_destinatario_so_com_digitos_e_recusado(destinatario: str) -> None:
    with pytest.raises(ValidationError):
        ConsultaDeReconciliacao.model_validate(exemplos.CONSULTA | {"destinatario": destinatario})


@pytest.mark.parametrize(
    "destinatario", ["identidade-0001", "000000", "7c9e6679-7425-40de-944b-e07fc1f90ae7"]
)
def test_destinatario_opaco_aceito(destinatario: str) -> None:
    consulta = ConsultaDeReconciliacao.model_validate(
        exemplos.CONSULTA | {"destinatario": destinatario}
    )
    assert consulta.destinatario == destinatario


@pytest.mark.parametrize(
    ("modelo", "valores"),
    [
        (ConsultaDeReconciliacao, exemplos.CONSULTA | {"chave_idempotencia": "x y-segredo"}),
        (ConsultaDeReconciliacao, exemplos.CONSULTA | {"destinatario": "00000000000"}),
        (ResultadoDaReconciliacao, {"situacao": "talvez-segredo"}),
        (
            ConsultaDeReconciliacao,
            exemplos.CONSULTA | {"conversa": exemplos.CONVERSA | {"id": "00000000000"}},
        ),
        (
            ConsultaDeReconciliacao,
            exemplos.CONSULTA
            | {"conversa": exemplos.CONVERSA | {"canal": exemplos.CANAL | {"id": "segredo"}}},
        ),
    ],
    ids=["chave", "destinatario", "situacao", "conversa", "canal_da_conversa"],
)
def test_erro_de_validacao_nao_repete_a_entrada(
    modelo: type[BaseModel], valores: dict[str, Any]
) -> None:
    with pytest.raises(ValidationError) as erro:
        modelo.model_validate(valores)
    texto = str(erro.value)
    assert "segredo" not in texto
    assert "00000000000" not in texto


def test_modelos_sao_imutaveis_e_revalidam() -> None:
    consulta = ConsultaDeReconciliacao.model_validate(exemplos.CONSULTA)
    campo = "chave_idempotencia"
    with pytest.raises(ValidationError):
        setattr(consulta, campo, "outra")
    with pytest.raises(ValidationError):
        consulta.model_copy(update={"tenant_id": "conta-bbbbbbbbbbbbbbbbr"})
    with pytest.raises(ValidationError):
        consulta.model_copy(update={"destinatario": "0000000000000"})
    alheia = ConversaNoCanal(
        canal=CanalRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="canal-0002"), id="4217"
    )
    with pytest.raises(ValidationError):
        consulta.model_copy(update={"conversa": alheia})
    resultado = ResultadoDaReconciliacao.indeterminado()
    with pytest.raises(ValidationError):
        resultado.model_copy(update={"situacao": SituacaoDoEnvio.EFETIVADO})
    with pytest.raises(ValidationError):
        ResultadoDaReconciliacao.model_construct(situacao="nao_efetivado", id_externo="x")


def test_porta_e_protocolo_separado_do_transporte() -> None:
    """O ``ChannelTransport`` v1 não muda: a reconciliação é outra porta (menor impacto)."""

    class SoLeitura:
        def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
            return ResultadoDaReconciliacao.indeterminado()

    assert isinstance(SoLeitura(), ReconciliadorDeEnvio)
    assert not isinstance(SoLeitura(), ChannelTransport)
    assert {n for n in vars(ReconciliadorDeEnvio) if not n.startswith("_")} == {"reconciliar"}
    assert {n for n in vars(canal.ChannelTransport) if not n.startswith("_")} == {
        "descrever",
        "enviar",
    }
