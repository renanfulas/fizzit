"""Contratos de conteúdo para os templates de serviço do restaurante."""

from __future__ import annotations

import re

from contracts.pedido import AcaoDoPedido
from packs.restaurante.templates import (
    TEMPLATES_DE_SERVICO,
    AudienciaDoTemplate,
    CampoDoTemplate,
    TipoDeTemplateDeServico,
    obter_template_de_servico,
)


def test_catalogo_declara_templates_de_servico_das_duas_audiencias() -> None:
    assert set(TEMPLATES_DE_SERVICO) == set(TipoDeTemplateDeServico)
    assert {
        spec.tipo
        for spec in TEMPLATES_DE_SERVICO.values()
        if spec.audiencia is AudienciaDoTemplate.EQUIPE
    } == {
        TipoDeTemplateDeServico.NOVO_PEDIDO,
        TipoDeTemplateDeServico.PEDIDO_ACEITO,
        TipoDeTemplateDeServico.PAGAMENTO_CONFIRMADO,
        TipoDeTemplateDeServico.PEDIDO_ENCERRADO,
        TipoDeTemplateDeServico.PEDIDO_ATRASADO,
        TipoDeTemplateDeServico.ALERTA_OPERACIONAL,
    }
    assert {
        spec.tipo
        for spec in TEMPLATES_DE_SERVICO.values()
        if spec.audiencia is AudienciaDoTemplate.CLIENTE
    } == {
        TipoDeTemplateDeServico.RESUMO_DO_CLIENTE,
        TipoDeTemplateDeServico.PIX_DO_CLIENTE,
        TipoDeTemplateDeServico.CONFIRMACAO_DO_CLIENTE,
        TipoDeTemplateDeServico.AVISO_ATRASO_DO_CLIENTE,
        TipoDeTemplateDeServico.PEDIDO_EXPIRADO_DO_CLIENTE,
        TipoDeTemplateDeServico.PEDIDO_RECUSADO_DO_CLIENTE,
    }


def test_campos_dos_templates_da_equipe_nao_admitem_dado_pessoal_ou_texto_livre() -> None:
    permitidos = {
        CampoDoTemplate.NUMERO_PEDIDO,
        CampoDoTemplate.LOJA,
        CampoDoTemplate.ITENS_APROVADOS,
        CampoDoTemplate.TOTAL,
    }
    proibidos = {"telefone", "endereco", "documento", "texto_livre", "cliente", "destino"}

    for spec in TEMPLATES_DE_SERVICO.values():
        placeholders = tuple(re.findall(r"\{\{([a-z_]+)\}\}", spec.texto))
        assert placeholders == tuple(campo.value for campo in spec.campos)
        assert len(spec.campos) == len(set(spec.campos))
        if spec.audiencia is AudienciaDoTemplate.EQUIPE:
            assert set(spec.campos) <= permitidos
            assert not (set(placeholders) & proibidos)
            assert all(isinstance(acao, AcaoDoPedido) for acao in spec.botoes)


def test_aceite_e_preparo_aparecem_so_nos_templates_correspondentes() -> None:
    assert obter_template_de_servico(TipoDeTemplateDeServico.NOVO_PEDIDO).botoes == (
        AcaoDoPedido.ACEITAR,
        AcaoDoPedido.RECUSAR,
    )
    assert obter_template_de_servico(TipoDeTemplateDeServico.PAGAMENTO_CONFIRMADO).botoes == (
        AcaoDoPedido.INICIAR_PREPARO,
    )
    assert all(
        AcaoDoPedido.INICIAR_PREPARO not in spec.botoes
        for tipo, spec in TEMPLATES_DE_SERVICO.items()
        if tipo is not TipoDeTemplateDeServico.PAGAMENTO_CONFIRMADO
    )


def test_resumo_do_cliente_confirma_ou_cancela_a_revisao_exibida() -> None:
    spec = obter_template_de_servico(TipoDeTemplateDeServico.RESUMO_DO_CLIENTE)

    assert spec.audiencia is AudienciaDoTemplate.CLIENTE
    assert spec.campos == (
        CampoDoTemplate.NUMERO_PEDIDO,
        CampoDoTemplate.LOJA,
        CampoDoTemplate.ITENS_APROVADOS,
        CampoDoTemplate.TOTAL,
    )
    assert spec.botoes == (AcaoDoPedido.CONFIRMAR, AcaoDoPedido.CANCELAR)


def test_pix_e_cliente_recebem_somente_valores_do_pedido_e_do_pagamento() -> None:
    spec = obter_template_de_servico(TipoDeTemplateDeServico.PIX_DO_CLIENTE)

    assert spec.audiencia is AudienciaDoTemplate.CLIENTE
    assert spec.campos == (
        CampoDoTemplate.NUMERO_PEDIDO,
        CampoDoTemplate.TOTAL,
        CampoDoTemplate.CODIGO_PIX,
    )
    assert "telefone" not in spec.texto.casefold()
    assert "endereço" not in spec.texto.casefold()


def test_cliente_recebe_aviso_de_atraso_rejeicao_e_expiracao_sem_cobranca() -> None:
    atraso = obter_template_de_servico(TipoDeTemplateDeServico.AVISO_ATRASO_DO_CLIENTE)
    expirada = obter_template_de_servico(TipoDeTemplateDeServico.PEDIDO_EXPIRADO_DO_CLIENTE)
    recusada = obter_template_de_servico(TipoDeTemplateDeServico.PEDIDO_RECUSADO_DO_CLIENTE)

    assert atraso.audiencia is AudienciaDoTemplate.CLIENTE
    assert atraso.campos == (CampoDoTemplate.NUMERO_PEDIDO,)
    assert "aguarda o aceite da loja" in atraso.texto
    assert expirada.audiencia is AudienciaDoTemplate.CLIENTE
    assert expirada.campos == (CampoDoTemplate.NUMERO_PEDIDO,)
    assert "a reserva foi liberada" in expirada.texto.casefold()
    assert "nenhuma cobrança foi feita" in expirada.texto.casefold()
    assert recusada.audiencia is AudienciaDoTemplate.CLIENTE
    assert recusada.campos == (CampoDoTemplate.NUMERO_PEDIDO,)
    assert "a loja não aceitou" in recusada.texto.casefold()
    assert "nenhuma cobrança foi feita" in recusada.texto.casefold()


def test_templates_do_cliente_nao_declaram_dados_pessoais() -> None:
    permitidos = {
        CampoDoTemplate.NUMERO_PEDIDO,
        CampoDoTemplate.LOJA,
        CampoDoTemplate.ITENS_APROVADOS,
        CampoDoTemplate.TOTAL,
        CampoDoTemplate.CODIGO_PIX,
    }

    for spec in TEMPLATES_DE_SERVICO.values():
        if spec.audiencia is AudienciaDoTemplate.CLIENTE:
            assert set(spec.campos) <= permitidos
            assert not {"telefone", "endereço", "documento", "texto_livre"} & set(
                re.findall(r"\{\{([a-z_]+)\}\}", spec.texto)
            )
