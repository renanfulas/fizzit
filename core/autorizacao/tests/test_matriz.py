"""Aceite da C0.11: matriz mínima, herança de escopo, derivados e template (sem banco)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from contracts.classificacao import ClasseDeDado
from core.autorizacao.dominio.derivados import RelacaoDaAgencia, crachas_da_agencia
from core.autorizacao.dominio.escopo import Escopo, EscopoInvalido, Hierarquia, cobre
from core.autorizacao.dominio.matriz import MATRIZ, Acao, Nivel, Papel, exige_auditoria
from core.autorizacao.dominio.template import (
    TemplateDaEquipeReprovado,
    validar_template_da_equipe,
)

C, S, A, N = Nivel.COMPLETO, Nivel.SEM_PESSOAIS, Nivel.AGREGADO, Nivel.NENHUM

# Uma linha por papel e ação: o que a matriz mínima promete (ADR-21).
ESPERADO = [
    (Papel.TITULAR, Acao.LER_CONVERSAS, C),
    (Papel.TITULAR, Acao.LER_PEDIDOS, C),
    (Papel.TITULAR, Acao.LER_ESTOQUE, C),
    (Papel.TITULAR, Acao.LER_CATALOGO, C),
    (Papel.TITULAR, Acao.LER_FINANCEIRO, C),
    (Papel.TITULAR, Acao.LER_CONFIGURACAO, C),
    (Papel.TITULAR, Acao.LER_RELATORIOS, C),
    (Papel.TITULAR, Acao.EXPORTAR, C),
    (Papel.TITULAR, Acao.GERIR_CRACHAS, C),
    (Papel.TITULAR, Acao.REENVIAR_ENVIO, N),
    (Papel.TITULAR, Acao.DESCARTAR_ENVIO, N),
    (Papel.TITULAR, Acao.ALTERAR_DISPONIBILIDADE, C),
    (Papel.GERENTE, Acao.LER_CONVERSAS, C),
    (Papel.GERENTE, Acao.LER_PEDIDOS, C),
    (Papel.GERENTE, Acao.LER_ESTOQUE, C),
    (Papel.GERENTE, Acao.LER_CATALOGO, C),
    (Papel.GERENTE, Acao.LER_FINANCEIRO, A),
    (Papel.GERENTE, Acao.LER_CONFIGURACAO, N),
    (Papel.GERENTE, Acao.LER_RELATORIOS, C),
    (Papel.GERENTE, Acao.EXPORTAR, N),
    (Papel.GERENTE, Acao.GERIR_CRACHAS, N),
    (Papel.GERENTE, Acao.REENVIAR_ENVIO, C),
    (Papel.GERENTE, Acao.DESCARTAR_ENVIO, C),
    (Papel.GERENTE, Acao.ALTERAR_DISPONIBILIDADE, C),
    (Papel.ATENDENTE, Acao.LER_CONVERSAS, C),
    (Papel.ATENDENTE, Acao.LER_PEDIDOS, C),
    (Papel.ATENDENTE, Acao.LER_ESTOQUE, A),
    (Papel.ATENDENTE, Acao.LER_CATALOGO, C),
    (Papel.ATENDENTE, Acao.LER_FINANCEIRO, N),
    (Papel.ATENDENTE, Acao.LER_CONFIGURACAO, N),
    (Papel.ATENDENTE, Acao.LER_RELATORIOS, N),
    (Papel.ATENDENTE, Acao.EXPORTAR, N),
    (Papel.ATENDENTE, Acao.GERIR_CRACHAS, N),
    (Papel.ATENDENTE, Acao.REENVIAR_ENVIO, N),
    (Papel.ATENDENTE, Acao.DESCARTAR_ENVIO, N),
    (Papel.ATENDENTE, Acao.ALTERAR_DISPONIBILIDADE, N),
    (Papel.BOT, Acao.LER_CONVERSAS, C),
    (Papel.BOT, Acao.LER_PEDIDOS, S),
    (Papel.BOT, Acao.LER_ESTOQUE, C),
    (Papel.BOT, Acao.LER_CATALOGO, C),
    (Papel.BOT, Acao.LER_FINANCEIRO, N),
    (Papel.BOT, Acao.LER_CONFIGURACAO, N),
    (Papel.BOT, Acao.LER_RELATORIOS, N),
    (Papel.BOT, Acao.EXPORTAR, N),
    (Papel.BOT, Acao.GERIR_CRACHAS, N),
    (Papel.BOT, Acao.REENVIAR_ENVIO, N),
    (Papel.BOT, Acao.DESCARTAR_ENVIO, N),
    (Papel.BOT, Acao.ALTERAR_DISPONIBILIDADE, N),
]


@pytest.mark.parametrize(("papel", "acao", "nivel"), ESPERADO)
def test_matriz_minima(papel: Papel, acao: Acao, nivel: Nivel) -> None:
    assert MATRIZ[papel][acao] is nivel


def test_matriz_cobre_todo_papel_e_toda_acao() -> None:
    assert len(ESPERADO) == len(Papel) * len(Acao)
    assert {(p, a) for p, a, _ in ESPERADO} == {(p, a) for p in Papel for a in Acao}


def test_so_o_titular_exporta_e_gere_crachas() -> None:
    for papel in Papel:
        for acao in (Acao.EXPORTAR, Acao.GERIR_CRACHAS):
            assert (MATRIZ[papel][acao] is not N) == (papel is Papel.TITULAR)


def test_so_o_gerente_decide_o_envio_escalado() -> None:
    for papel in Papel:
        for acao in (Acao.REENVIAR_ENVIO, Acao.DESCARTAR_ENVIO):
            assert (MATRIZ[papel][acao] is not N) == (papel is Papel.GERENTE)


def test_auditoria_de_dado_pessoal_financeiro_e_exportacao() -> None:
    assert exige_auditoria(Acao.LER_CONVERSAS, C)
    assert exige_auditoria(Acao.LER_FINANCEIRO, A)
    assert exige_auditoria(Acao.EXPORTAR, C)
    assert exige_auditoria(Acao.REENVIAR_ENVIO, C)
    assert exige_auditoria(Acao.DESCARTAR_ENVIO, C)
    assert exige_auditoria(Acao.LER_PEDIDOS, C)
    assert not exige_auditoria(Acao.LER_PEDIDOS, S)
    assert not exige_auditoria(Acao.LER_CATALOGO, C)


def test_heranca_do_escopo_para_baixo() -> None:
    e1, e2, m1, m2, l1, l2 = (uuid.uuid4() for _ in range(6))
    h = Hierarquia(empresa_id=e1, marcas=frozenset({m1}))
    loja = Escopo.loja(l1)
    assert cobre(Escopo.conta(), loja, h)
    assert cobre(Escopo.empresa(e1), loja, h) and not cobre(Escopo.empresa(e2), loja, h)
    assert cobre(Escopo.marca(m1), loja, h) and not cobre(Escopo.marca(m2), loja, h)
    assert cobre(Escopo.loja(l1), loja, h) and not cobre(Escopo.loja(l2), loja, h)
    # Para cima não herda: crachá de loja não cobre a empresa nem a conta.
    assert not cobre(Escopo.loja(l1), Escopo.empresa(e1), h)
    assert not cobre(Escopo.empresa(e1), Escopo.conta(), h)
    # Sem hierarquia conhecida, só a conta cobre a loja.
    assert not cobre(Escopo.empresa(e1), loja, None)


def test_escopo_invalido() -> None:
    with pytest.raises(EscopoInvalido):
        Escopo(Escopo.conta().tipo, uuid.uuid4())
    with pytest.raises(EscopoInvalido):
        Escopo(Escopo.loja(uuid.uuid4()).tipo, None)


def test_derivados_da_agencia_vigencia_e_titular() -> None:
    agora = datetime(2027, 1, 1, tzinfo=UTC)
    pessoa = uuid.uuid4()
    loja = Escopo.loja(uuid.uuid4())
    relacoes = [
        RelacaoDaAgencia(pessoa, Papel.GERENTE, loja),
        RelacaoDaAgencia(pessoa, Papel.ATENDENTE, loja, revogada=True),
        RelacaoDaAgencia(pessoa, Papel.ATENDENTE, loja, vigente_ate=agora - timedelta(seconds=1)),
    ]
    derivados = crachas_da_agencia(relacoes, agora, pessoa)
    assert [c.papel for c in derivados] == [Papel.GERENTE]
    with pytest.raises(ValueError):
        crachas_da_agencia(relacoes, datetime(2027, 1, 1), pessoa)


@pytest.mark.parametrize(
    "classe",
    [ClasseDeDado.PESSOAL, ClasseDeDado.SENSIVEL, None],
    ids=["pessoal", "sensivel", "sem"],
)
def test_template_da_equipe_com_campo_pessoal_reprova(classe: ClasseDeDado | None) -> None:
    with pytest.raises(TemplateDaEquipeReprovado, match="telefone"):
        validar_template_da_equipe({"numero_pedido": ClasseDeDado.INTERNA, "telefone": classe})


def test_template_da_equipe_so_com_campos_permitidos_passa() -> None:
    validar_template_da_equipe(
        {
            "numero_pedido": ClasseDeDado.INTERNA,
            "loja": ClasseDeDado.PUBLICA,
            "total": ClasseDeDado.FINANCEIRA_FISCAL,
        }
    )


@pytest.mark.parametrize(
    "campo,classe",
    [("observacao", ClasseDeDado.INTERNA), ("custo", ClasseDeDado.FINANCEIRA_FISCAL)],
    ids=["texto_livre_como_interna", "financeiro_que_nao_e_o_total"],
)
def test_template_da_equipe_com_campo_fora_da_lista_reprova(
    campo: str, classe: ClasseDeDado
) -> None:
    with pytest.raises(TemplateDaEquipeReprovado, match=campo):
        validar_template_da_equipe({"numero_pedido": ClasseDeDado.INTERNA, campo: classe})


def test_template_a_partir_de_modelo_pydantic() -> None:
    from typing import Annotated

    from pydantic import BaseModel

    from contracts.classificacao import classe
    from core.autorizacao.api import validar_modelo_da_equipe

    class Bom(BaseModel):
        numero_pedido: Annotated[int, classe(ClasseDeDado.INTERNA)]

    class Ruim(BaseModel):
        numero_pedido: Annotated[int, classe(ClasseDeDado.INTERNA)]
        endereco: Annotated[str, classe(ClasseDeDado.PESSOAL)]

    validar_modelo_da_equipe(Bom)
    with pytest.raises(TemplateDaEquipeReprovado, match="endereco"):
        validar_modelo_da_equipe(Ruim)


def test_template_da_equipe_confere_os_campos_de_dentro() -> None:
    from typing import Annotated

    from pydantic import BaseModel

    from contracts.classificacao import classe
    from core.autorizacao.api import validar_modelo_da_equipe

    class ItemLimpo(BaseModel):
        nome: Annotated[str, classe(ClasseDeDado.INTERNA)]

    class ItemComTextoDoCliente(BaseModel):
        nome: Annotated[str, classe(ClasseDeDado.INTERNA)]
        observacao: Annotated[str, classe(ClasseDeDado.PESSOAL)]

    class Limpa(BaseModel):
        itens: Annotated[list[ItemLimpo], classe(ClasseDeDado.INTERNA)]

    class Suja(BaseModel):
        itens: Annotated[list[ItemComTextoDoCliente] | None, classe(ClasseDeDado.INTERNA)]

    validar_modelo_da_equipe(Limpa)
    with pytest.raises(TemplateDaEquipeReprovado, match="itens.observacao"):
        validar_modelo_da_equipe(Suja)


def test_relacao_de_outra_pessoa_e_ignorada_e_valida_papel_e_escopo() -> None:
    agora = datetime(2027, 1, 1, tzinfo=UTC)
    loja = Escopo.loja(uuid.uuid4())
    outra = RelacaoDaAgencia(uuid.uuid4(), Papel.GERENTE, loja)
    assert crachas_da_agencia([outra], agora, uuid.uuid4()) == []
    with pytest.raises(EscopoInvalido):
        RelacaoDaAgencia(uuid.uuid4(), Papel.BOT, Escopo.conta())
    with pytest.raises(EscopoInvalido):
        RelacaoDaAgencia(uuid.uuid4(), Papel.TITULAR, loja)


def test_relacao_normaliza_tipos_e_recusa_titular_e_bot_em_conta() -> None:
    pessoa = uuid.uuid4()
    loja = Escopo.loja(uuid.uuid4())
    r = RelacaoDaAgencia(str(pessoa), "gerente", loja)  # type: ignore[arg-type]
    assert r.papel is Papel.GERENTE and r.pessoa_id == pessoa
    agora = datetime(2027, 1, 1, tzinfo=UTC)
    assert [c.papel for c in crachas_da_agencia([r], agora, pessoa)] == [Papel.GERENTE]
    for escopo in (Escopo.conta(), loja):
        with pytest.raises(EscopoInvalido):
            RelacaoDaAgencia(pessoa, "titular", escopo)  # type: ignore[arg-type]
    with pytest.raises(EscopoInvalido):
        RelacaoDaAgencia(pessoa, "bot", Escopo.conta())  # type: ignore[arg-type]
    with pytest.raises(EscopoInvalido):
        RelacaoDaAgencia(pessoa, Papel.GERENTE, "loja")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        RelacaoDaAgencia(pessoa, "agencia", loja)  # type: ignore[arg-type]


def test_lista_de_acoes_do_banco_acompanha_a_matriz() -> None:
    import re
    from pathlib import Path

    from core.autorizacao.dominio.matriz import Acao

    raiz = Path(__file__).resolve().parents[3]
    # A última migration que define a lista é a que vale no banco.
    definicoes = [
        sql.split("CHECK (acao IN (")[1]
        for sql in (p.read_text("utf-8") for p in sorted((raiz / "migrations/core").glob("*.sql")))
        if "ADD CONSTRAINT autorizacao_auditoria_acao_conhecida" in sql
    ]
    lista = definicoes[-1]
    assert set(re.findall(r"'([a-z_]+)'", lista)) == {acao.value for acao in Acao}


def test_mudar_o_que_a_loja_vende_e_auditado() -> None:
    assert exige_auditoria(Acao.ALTERAR_DISPONIBILIDADE, C)
