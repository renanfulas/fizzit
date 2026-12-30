"""Contratos de conteúdo para os templates de serviço do restaurante."""

from __future__ import annotations

import re

from contracts.classificacao import ClasseDeDado
from contracts.pedido import AcaoDoPedido
from packs.restaurante.templates import (
    CLASSES_DOS_CAMPOS,
    TEMPLATES_DE_SERVICO,
    AudienciaDoTemplate,
    CampoDoTemplate,
    TipoDeTemplateDeServico,
    obter_template_de_servico,
)


def test_catalogo_declara_templates_de_servico_das_tres_audiencias() -> None:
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
        TipoDeTemplateDeServico.PEDIDO_EXPIRADO_SEM_ACEITE_DO_CLIENTE,
        TipoDeTemplateDeServico.PEDIDO_EXPIRADO_SEM_PAGAMENTO_DO_CLIENTE,
        TipoDeTemplateDeServico.PEDIDO_RECUSADO_DO_CLIENTE,
        TipoDeTemplateDeServico.PEDIDO_CANCELADO_ANTES_DO_PAGAMENTO_DO_CLIENTE,
        TipoDeTemplateDeServico.PEDIDO_CANCELADO_APOS_PAGAMENTO_DO_CLIENTE,
        TipoDeTemplateDeServico.DEVOLUCAO_PEDIDA_PAGAMENTO_TARDIO_SEM_RECURSO_DO_CLIENTE,
        TipoDeTemplateDeServico.DEVOLUCAO_PEDIDA_COBRANCA_DUPLICADA_DO_CLIENTE,
        TipoDeTemplateDeServico.DEVOLUCAO_CONFIRMADA_NA_COBRANCA_DO_CLIENTE,
        TipoDeTemplateDeServico.ESTORNO_PAGAMENTO_TARDIO_SEM_RECURSO_DO_CLIENTE,
        TipoDeTemplateDeServico.ESTORNO_COBRANCA_DUPLICADA_DO_CLIENTE,
    }
    assert {
        spec.tipo
        for spec in TEMPLATES_DE_SERVICO.values()
        if spec.audiencia is AudienciaDoTemplate.TITULAR_DA_CONTA
    } == {
        TipoDeTemplateDeServico.DEVOLUCAO_PEDIDA_PAGAMENTO_TARDIO_SEM_RECURSO_DO_TITULAR,
        TipoDeTemplateDeServico.DEVOLUCAO_PEDIDA_COBRANCA_DUPLICADA_DO_TITULAR,
        TipoDeTemplateDeServico.ESTORNO_PAGAMENTO_TARDIO_SEM_RECURSO_DO_TITULAR,
        TipoDeTemplateDeServico.ESTORNO_COBRANCA_DUPLICADA_DO_TITULAR,
    }


def test_templates_da_equipe_nao_declaram_campo_pessoal_ou_texto_livre() -> None:
    permitidos = {
        "numero_pedido",
        "loja",
        "itens",
        "total",
    }
    proibidos = {"telefone", "endereco", "documento", "texto_livre", "cliente", "destino"}

    for spec in TEMPLATES_DE_SERVICO.values():
        placeholders = tuple(re.findall(r"\{\{([a-z_]+)\}\}", spec.texto))
        assert placeholders == tuple(campo.value for campo in spec.campos)
        assert len(spec.campos) == len(set(spec.campos))
        if spec.audiencia is AudienciaDoTemplate.EQUIPE:
            assert {campo.value for campo in spec.campos} <= permitidos
            assert not (set(placeholders) & proibidos)
            assert CampoDoTemplate.NUMERO_PEDIDO in spec.campos
            assert CampoDoTemplate.REVISAO not in spec.campos
            assert all(isinstance(acao, AcaoDoPedido) for acao in spec.botoes)


def test_todos_os_campos_declaram_classe_de_dado_nao_pessoal() -> None:
    assert set(CLASSES_DOS_CAMPOS) == set(CampoDoTemplate)
    assert all(campo.classe_de_dado is CLASSES_DOS_CAMPOS[campo] for campo in CampoDoTemplate)
    assert set(CLASSES_DOS_CAMPOS.values()) <= {
        ClasseDeDado.PUBLICA,
        ClasseDeDado.INTERNA,
        ClasseDeDado.FINANCEIRA_FISCAL,
    }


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
        CampoDoTemplate.REVISAO,
        CampoDoTemplate.LOJA,
        CampoDoTemplate.ITENS,
        CampoDoTemplate.MODALIDADE,
        CampoDoTemplate.AJUSTES,
        CampoDoTemplate.TAXAS,
        CampoDoTemplate.TOTAL,
    )
    assert spec.botoes == (AcaoDoPedido.CONFIRMAR, AcaoDoPedido.CANCELAR)
    assert all(f"{{{{{campo.value}}}}}" in spec.texto for campo in spec.campos)


def test_pix_e_cliente_recebem_somente_valores_do_pedido_e_do_pagamento() -> None:
    spec = obter_template_de_servico(TipoDeTemplateDeServico.PIX_DO_CLIENTE)

    assert spec.audiencia is AudienciaDoTemplate.CLIENTE
    assert spec.campos == (
        CampoDoTemplate.NUMERO_PEDIDO,
        CampoDoTemplate.TOTAL,
        CampoDoTemplate.CODIGO_PIX,
    )
    assert spec.texto.endswith(
        "\n{{codigo_pix}}\nCopie o código acima e cole no Pix Copia e Cola do seu banco."
    )
    assert "telefone" not in spec.texto.casefold()
    assert "endereço" not in spec.texto.casefold()


def test_cliente_recebe_aviso_de_atraso_rejeicao_e_fins_de_pedido() -> None:
    atraso = obter_template_de_servico(TipoDeTemplateDeServico.AVISO_ATRASO_DO_CLIENTE)
    expirada_sem_aceite = obter_template_de_servico(
        TipoDeTemplateDeServico.PEDIDO_EXPIRADO_SEM_ACEITE_DO_CLIENTE
    )
    expirada_sem_pagamento = obter_template_de_servico(
        TipoDeTemplateDeServico.PEDIDO_EXPIRADO_SEM_PAGAMENTO_DO_CLIENTE
    )
    recusada = obter_template_de_servico(TipoDeTemplateDeServico.PEDIDO_RECUSADO_DO_CLIENTE)
    cancelada_antes_do_pagamento = obter_template_de_servico(
        TipoDeTemplateDeServico.PEDIDO_CANCELADO_ANTES_DO_PAGAMENTO_DO_CLIENTE
    )
    cancelada_apos_pagamento = obter_template_de_servico(
        TipoDeTemplateDeServico.PEDIDO_CANCELADO_APOS_PAGAMENTO_DO_CLIENTE
    )

    assert atraso.audiencia is AudienciaDoTemplate.CLIENTE
    assert atraso.campos == (CampoDoTemplate.NUMERO_PEDIDO,)
    assert "aguarda o aceite da loja" in atraso.texto
    assert expirada_sem_aceite.audiencia is AudienciaDoTemplate.CLIENTE
    assert expirada_sem_aceite.campos == (CampoDoTemplate.NUMERO_PEDIDO,)
    assert "a reserva foi liberada" in expirada_sem_aceite.texto.casefold()
    assert "nenhuma cobrança foi feita" in expirada_sem_aceite.texto.casefold()
    assert expirada_sem_pagamento.audiencia is AudienciaDoTemplate.CLIENTE
    assert "não use mais o código pix" in expirada_sem_pagamento.texto.casefold()
    assert "se você já pagou" in expirada_sem_pagamento.texto.casefold()
    assert "nenhuma cobrança foi feita" not in expirada_sem_pagamento.texto.casefold()
    assert "a reserva foi liberada" not in expirada_sem_pagamento.texto.casefold()
    assert recusada.audiencia is AudienciaDoTemplate.CLIENTE
    assert recusada.campos == (CampoDoTemplate.NUMERO_PEDIDO,)
    assert "a loja não aceitou" in recusada.texto.casefold()
    assert "nenhuma cobrança foi feita" in recusada.texto.casefold()
    assert cancelada_antes_do_pagamento.audiencia is AudienciaDoTemplate.CLIENTE
    assert cancelada_antes_do_pagamento.texto.startswith(
        "O pedido {{numero_pedido}} foi cancelado antes do pagamento."
    )
    assert "Se você recebeu um código Pix, não use." in cancelada_antes_do_pagamento.texto
    assert "se já pagou" in cancelada_antes_do_pagamento.texto.casefold()
    assert "nenhuma cobrança foi feita" not in cancelada_antes_do_pagamento.texto.casefold()
    assert "a reserva foi liberada" not in cancelada_antes_do_pagamento.texto.casefold()
    assert cancelada_apos_pagamento.audiencia is AudienciaDoTemplate.CLIENTE
    assert "cancelado após o pagamento" in cancelada_apos_pagamento.texto.casefold()
    assert "compensação" in cancelada_apos_pagamento.texto.casefold()


def test_devolucao_pedida_distingue_motivo_sem_antecipar_confirmacao() -> None:
    casos = (
        (
            TipoDeTemplateDeServico.DEVOLUCAO_PEDIDA_PAGAMENTO_TARDIO_SEM_RECURSO_DO_CLIENTE,
            TipoDeTemplateDeServico.DEVOLUCAO_PEDIDA_PAGAMENTO_TARDIO_SEM_RECURSO_DO_TITULAR,
            "do pagamento tardio",
            "continua encerrado.",
        ),
        (
            TipoDeTemplateDeServico.DEVOLUCAO_PEDIDA_COBRANCA_DUPLICADA_DO_CLIENTE,
            TipoDeTemplateDeServico.DEVOLUCAO_PEDIDA_COBRANCA_DUPLICADA_DO_TITULAR,
            "apenas da cobrança duplicada",
            "continua pago.",
        ),
    )
    for tipo_cliente, tipo_titular, motivo, estado in casos:
        cliente = obter_template_de_servico(tipo_cliente)
        titular = obter_template_de_servico(tipo_titular)
        assert cliente.audiencia is AudienciaDoTemplate.CLIENTE
        assert cliente.campos == (CampoDoTemplate.NUMERO_PEDIDO,)
        assert titular.audiencia is AudienciaDoTemplate.TITULAR_DA_CONTA
        assert titular.campos == (CampoDoTemplate.NUMERO_PEDIDO, CampoDoTemplate.LOJA)
        registro = (
            f"Registramos a solicitação de devolução {motivo}. "
            "A devolução ainda não foi confirmada. "
        )
        assert cliente.texto == (
            registro
            + "O pedido {{numero_pedido}} "
            + estado
            + " Se precisar de ajuda, fale com a loja por este atendimento."
        )
        assert titular.texto == registro + "O pedido {{numero_pedido}} de {{loja}} " + estado
        assert cliente.botoes == titular.botoes == ()


def test_devolucao_confirmada_na_cobranca_esclarece_que_aviso_trata_do_pagamento() -> None:
    aviso = obter_template_de_servico(
        TipoDeTemplateDeServico.DEVOLUCAO_CONFIRMADA_NA_COBRANCA_DO_CLIENTE
    )
    assert aviso.audiencia is AudienciaDoTemplate.CLIENTE
    assert aviso.campos == (CampoDoTemplate.NUMERO_PEDIDO,)
    assert aviso.botoes == ()
    assert aviso.texto == (
        "O provedor de pagamento confirmou a devolução integral da cobrança do pedido "
        "{{numero_pedido}}. Esta mensagem trata apenas do pagamento; para saber como está "
        "o pedido, fale com a loja por este atendimento."
    )


def test_estorno_confirmado_distingue_pedido_encerrado_de_pedido_pago() -> None:
    tardio = obter_template_de_servico(
        TipoDeTemplateDeServico.ESTORNO_PAGAMENTO_TARDIO_SEM_RECURSO_DO_CLIENTE
    )
    duplicada = obter_template_de_servico(
        TipoDeTemplateDeServico.ESTORNO_COBRANCA_DUPLICADA_DO_CLIENTE
    )
    for aviso in (tardio, duplicada):
        assert aviso.audiencia is AudienciaDoTemplate.CLIENTE
        assert aviso.campos == (CampoDoTemplate.VALOR_ESTORNADO, CampoDoTemplate.NUMERO_PEDIDO)
        assert aviso.botoes == ()
        assert "O provedor de pagamento confirmou o estorno de {{valor_estornado}}" in aviso.texto
        assert "Se precisar de ajuda, fale com a loja por este atendimento." in aviso.texto

    assert "pagamento tardio" in tardio.texto
    assert "O pedido {{numero_pedido}} continua encerrado." in tardio.texto
    assert "cobrança duplicada" in duplicada.texto
    assert "Esse estorno se refere apenas à cobrança duplicada." in duplicada.texto
    assert "continua pago" not in duplicada.texto


def test_estorno_confirmado_identifica_loja_motivo_e_estado_para_o_titular() -> None:
    tardio = obter_template_de_servico(
        TipoDeTemplateDeServico.ESTORNO_PAGAMENTO_TARDIO_SEM_RECURSO_DO_TITULAR
    )
    duplicada = obter_template_de_servico(
        TipoDeTemplateDeServico.ESTORNO_COBRANCA_DUPLICADA_DO_TITULAR
    )
    for aviso in (tardio, duplicada):
        assert aviso.audiencia is AudienciaDoTemplate.TITULAR_DA_CONTA
        assert aviso.campos == (
            CampoDoTemplate.VALOR_ESTORNADO,
            CampoDoTemplate.NUMERO_PEDIDO,
            CampoDoTemplate.LOJA,
        )
        assert aviso.botoes == ()
        assert "O provedor de pagamento confirmou o estorno automático" in aviso.texto
        assert "fale com a loja" not in aviso.texto
        assert "preparo" not in aviso.texto
    assert "pagamento tardio" in tardio.texto
    assert "O pedido {{numero_pedido}} de {{loja}} continua encerrado." in tardio.texto
    assert "cobrança duplicada" in duplicada.texto
    assert "O estorno se refere apenas à cobrança duplicada." in duplicada.texto
    assert "continua pago" not in duplicada.texto


def test_aceite_pendente_e_cancelamento_durante_preparo_sao_explicitos() -> None:
    novo_pedido = obter_template_de_servico(TipoDeTemplateDeServico.NOVO_PEDIDO)
    aceito = obter_template_de_servico(TipoDeTemplateDeServico.PEDIDO_ACEITO)
    encerrado = obter_template_de_servico(TipoDeTemplateDeServico.PEDIDO_ENCERRADO)
    atrasado = obter_template_de_servico(TipoDeTemplateDeServico.PEDIDO_ATRASADO)

    assert "aguardando pagamento, não prepare" in aceito.texto.casefold()
    assert "se já começou, interrompa" in encerrado.texto.casefold()
    assert "no fizzit" not in atrasado.texto.casefold()
    assert atrasado.campos == novo_pedido.campos
    assert novo_pedido.campos == (
        CampoDoTemplate.NUMERO_PEDIDO,
        CampoDoTemplate.LOJA,
        CampoDoTemplate.ITENS,
        CampoDoTemplate.TOTAL,
    )
    assert atrasado.botoes == (AcaoDoPedido.ACEITAR, AcaoDoPedido.RECUSAR)


def test_templates_do_cliente_nao_declaram_dados_pessoais() -> None:
    permitidos = {
        CampoDoTemplate.NUMERO_PEDIDO,
        CampoDoTemplate.LOJA,
        CampoDoTemplate.ITENS,
        CampoDoTemplate.REVISAO,
        CampoDoTemplate.MODALIDADE,
        CampoDoTemplate.AJUSTES,
        CampoDoTemplate.TAXAS,
        CampoDoTemplate.TOTAL,
        CampoDoTemplate.VALOR_ESTORNADO,
        CampoDoTemplate.CODIGO_PIX,
    }

    for spec in TEMPLATES_DE_SERVICO.values():
        if spec.audiencia is AudienciaDoTemplate.CLIENTE:
            assert set(spec.campos) <= permitidos
            assert not {"telefone", "endereço", "documento", "texto_livre"} & set(
                re.findall(r"\{\{([a-z_]+)\}\}", spec.texto)
            )
