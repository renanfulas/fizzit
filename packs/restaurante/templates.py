"""Conteúdo dos templates de serviço do restaurante, independente do canal.

Os nomes aqui são identificadores semânticos do pack. A instalação associa cada um ao nome
aprovado no provedor. Parâmetros e ações são campos estruturados que o servidor fornece.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from contracts.classificacao import ClasseDeDado
from contracts.pedido import AcaoDoPedido


class AudienciaDoTemplate(StrEnum):
    EQUIPE = "equipe"
    CLIENTE = "cliente"
    TITULAR_DA_CONTA = "titular_da_conta"


class TipoDeTemplateDeServico(StrEnum):
    NOVO_PEDIDO = "novo_pedido"
    PEDIDO_ACEITO = "pedido_aceito"
    PAGAMENTO_CONFIRMADO = "pagamento_confirmado"
    PEDIDO_ENCERRADO = "pedido_encerrado"
    PEDIDO_ATRASADO = "pedido_atrasado"
    ALERTA_OPERACIONAL = "alerta_operacional"
    RESUMO_DO_CLIENTE = "resumo_do_cliente"
    PIX_DO_CLIENTE = "pix_do_cliente"
    CONFIRMACAO_DO_CLIENTE = "confirmacao_do_cliente"
    AVISO_ATRASO_DO_CLIENTE = "aviso_atraso_do_cliente"
    PEDIDO_EXPIRADO_SEM_ACEITE_DO_CLIENTE = "pedido_expirado_sem_aceite_do_cliente"
    PEDIDO_EXPIRADO_SEM_PAGAMENTO_DO_CLIENTE = "pedido_expirado_sem_pagamento_do_cliente"
    PEDIDO_RECUSADO_DO_CLIENTE = "pedido_recusado_do_cliente"
    PEDIDO_CANCELADO_ANTES_DO_PAGAMENTO_DO_CLIENTE = (
        "pedido_cancelado_antes_do_pagamento_do_cliente"
    )
    PEDIDO_CANCELADO_APOS_PAGAMENTO_DO_CLIENTE = "pedido_cancelado_apos_pagamento_do_cliente"
    DEVOLUCAO_PEDIDA_PAGAMENTO_TARDIO_SEM_RECURSO_DO_CLIENTE = (
        "devolucao_pedida_pagamento_tardio_sem_recurso_do_cliente"
    )
    DEVOLUCAO_PEDIDA_COBRANCA_DUPLICADA_DO_CLIENTE = (
        "devolucao_pedida_cobranca_duplicada_do_cliente"
    )
    DEVOLUCAO_PEDIDA_PAGAMENTO_TARDIO_SEM_RECURSO_DO_TITULAR = (
        "devolucao_pedida_pagamento_tardio_sem_recurso_do_titular"
    )
    DEVOLUCAO_PEDIDA_COBRANCA_DUPLICADA_DO_TITULAR = (
        "devolucao_pedida_cobranca_duplicada_do_titular"
    )
    DEVOLUCAO_CONFIRMADA_NA_COBRANCA_DO_CLIENTE = "devolucao_confirmada_na_cobranca_do_cliente"
    ESTORNO_PAGAMENTO_TARDIO_SEM_RECURSO_DO_CLIENTE = (
        "estorno_pagamento_tardio_sem_recurso_do_cliente"
    )
    ESTORNO_COBRANCA_DUPLICADA_DO_CLIENTE = "estorno_cobranca_duplicada_do_cliente"
    ESTORNO_PAGAMENTO_TARDIO_SEM_RECURSO_DO_TITULAR = (
        "estorno_pagamento_tardio_sem_recurso_do_titular"
    )
    ESTORNO_COBRANCA_DUPLICADA_DO_TITULAR = "estorno_cobranca_duplicada_do_titular"


class CampoDoTemplate(StrEnum):
    """Campos estruturados do servidor e sua classificação de dado."""

    NUMERO_PEDIDO = "numero_pedido"
    LOJA = "loja"
    ITENS = "itens"
    REVISAO = "revisao"
    MODALIDADE = "modalidade"
    AJUSTES = "ajustes"
    TAXAS = "taxas"
    TOTAL = "total"
    VALOR_ESTORNADO = "valor_estornado"  # Estorno.valor efetivado, nunca o acumulado da cobrança.
    CODIGO_PIX = "codigo_pix"

    @property
    def classe_de_dado(self) -> ClasseDeDado:
        return CLASSES_DOS_CAMPOS[self]


CLASSES_DOS_CAMPOS: Mapping[CampoDoTemplate, ClasseDeDado] = MappingProxyType(
    {
        CampoDoTemplate.NUMERO_PEDIDO: ClasseDeDado.INTERNA,
        CampoDoTemplate.LOJA: ClasseDeDado.PUBLICA,
        CampoDoTemplate.ITENS: ClasseDeDado.FINANCEIRA_FISCAL,
        CampoDoTemplate.REVISAO: ClasseDeDado.INTERNA,
        CampoDoTemplate.MODALIDADE: ClasseDeDado.INTERNA,
        CampoDoTemplate.AJUSTES: ClasseDeDado.FINANCEIRA_FISCAL,
        CampoDoTemplate.TAXAS: ClasseDeDado.FINANCEIRA_FISCAL,
        CampoDoTemplate.TOTAL: ClasseDeDado.FINANCEIRA_FISCAL,
        CampoDoTemplate.VALOR_ESTORNADO: ClasseDeDado.FINANCEIRA_FISCAL,
        CampoDoTemplate.CODIGO_PIX: ClasseDeDado.FINANCEIRA_FISCAL,
    }
)


@dataclass(frozen=True, slots=True)
class DefinicaoDeTemplateDeServico:
    """Texto aprovado e nomes dos valores que o servidor precisa fornecer."""

    tipo: TipoDeTemplateDeServico
    audiencia: AudienciaDoTemplate
    texto: str
    campos: tuple[CampoDoTemplate, ...]
    botoes: tuple[AcaoDoPedido, ...] = ()


_DEFINICOES = (
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.NOVO_PEDIDO,
        audiencia=AudienciaDoTemplate.EQUIPE,
        texto=(
            "Novo pedido {{numero_pedido}} para {{loja}}. Itens: {{itens}}. "
            "Total: {{total}}. Aguarda aceite."
        ),
        campos=(
            CampoDoTemplate.NUMERO_PEDIDO,
            CampoDoTemplate.LOJA,
            CampoDoTemplate.ITENS,
            CampoDoTemplate.TOTAL,
        ),
        botoes=(AcaoDoPedido.ACEITAR, AcaoDoPedido.RECUSAR),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.PEDIDO_ACEITO,
        audiencia=AudienciaDoTemplate.EQUIPE,
        texto="Pedido {{numero_pedido}} de {{loja}} aceito. Aguardando pagamento, não prepare.",
        campos=(CampoDoTemplate.NUMERO_PEDIDO, CampoDoTemplate.LOJA),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.PAGAMENTO_CONFIRMADO,
        audiencia=AudienciaDoTemplate.EQUIPE,
        texto=(
            "Pagamento do pedido {{numero_pedido}} de {{loja}} confirmado. "
            "Para começar, confira o estado atual e use Iniciar preparo."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO, CampoDoTemplate.LOJA),
        botoes=(AcaoDoPedido.INICIAR_PREPARO,),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.PEDIDO_ENCERRADO,
        audiencia=AudienciaDoTemplate.EQUIPE,
        texto=(
            "Solicitação {{numero_pedido}} de {{loja}} encerrada ou cancelada. "
            "Não inicie o preparo. Se já começou, interrompa e consulte o responsável da loja."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO, CampoDoTemplate.LOJA),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.PEDIDO_ATRASADO,
        audiencia=AudienciaDoTemplate.EQUIPE,
        texto=(
            "Pedido {{numero_pedido}} de {{loja}} ainda aguarda aceite. "
            "Itens: {{itens}}. Total: {{total}}. Use os botões para aceitar ou recusar."
        ),
        campos=(
            CampoDoTemplate.NUMERO_PEDIDO,
            CampoDoTemplate.LOJA,
            CampoDoTemplate.ITENS,
            CampoDoTemplate.TOTAL,
        ),
        botoes=(AcaoDoPedido.ACEITAR, AcaoDoPedido.RECUSAR),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.ALERTA_OPERACIONAL,
        audiencia=AudienciaDoTemplate.EQUIPE,
        texto=(
            "O estado do pedido {{numero_pedido}} de {{loja}} precisa de atenção. "
            "Consulte o responsável da loja antes de agir."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO, CampoDoTemplate.LOJA),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.RESUMO_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto=(
            "Confira o pedido {{numero_pedido}} (revisão {{revisao}}) de {{loja}}. "
            "Itens: {{itens}}. Modalidade: {{modalidade}}. Ajustes: {{ajustes}}. "
            "Taxas: {{taxas}}. Total: {{total}}."
        ),
        campos=(
            CampoDoTemplate.NUMERO_PEDIDO,
            CampoDoTemplate.REVISAO,
            CampoDoTemplate.LOJA,
            CampoDoTemplate.ITENS,
            CampoDoTemplate.MODALIDADE,
            CampoDoTemplate.AJUSTES,
            CampoDoTemplate.TAXAS,
            CampoDoTemplate.TOTAL,
        ),
        botoes=(AcaoDoPedido.CONFIRMAR, AcaoDoPedido.CANCELAR),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.PIX_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto=(
            "Pagamento Pix do pedido {{numero_pedido}}: {{total}}. "
            "Código para pagar:\n{{codigo_pix}}\n"
            "Copie o código acima e cole no Pix Copia e Cola do seu banco."
        ),
        campos=(
            CampoDoTemplate.NUMERO_PEDIDO,
            CampoDoTemplate.TOTAL,
            CampoDoTemplate.CODIGO_PIX,
        ),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.CONFIRMACAO_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto=(
            "Pagamento do pedido {{numero_pedido}} de {{loja}} confirmado. "
            "Acompanhe o andamento no atendimento."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO, CampoDoTemplate.LOJA),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.AVISO_ATRASO_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto="O pedido {{numero_pedido}} ainda aguarda o aceite da loja.",
        campos=(CampoDoTemplate.NUMERO_PEDIDO,),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.PEDIDO_EXPIRADO_SEM_ACEITE_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto=(
            "O prazo para aceite do pedido {{numero_pedido}} expirou. A reserva foi liberada "
            "e nenhuma cobrança foi feita."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO,),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.PEDIDO_EXPIRADO_SEM_PAGAMENTO_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto=(
            "O prazo para pagar o pedido {{numero_pedido}} expirou. Não use mais o código Pix. "
            "Se você já pagou, fale com a equipe pelo atendimento para conferirmos."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO,),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.PEDIDO_RECUSADO_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto=(
            "A loja não aceitou o pedido {{numero_pedido}}. A reserva foi liberada "
            "e nenhuma cobrança foi feita."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO,),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.PEDIDO_CANCELADO_ANTES_DO_PAGAMENTO_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto=(
            "O pedido {{numero_pedido}} foi cancelado antes do pagamento. "
            "Se você recebeu um código Pix, não use. "
            "Se já pagou, fale com a loja por este atendimento para conferirmos."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO,),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.PEDIDO_CANCELADO_APOS_PAGAMENTO_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto=(
            "O pedido {{numero_pedido}} foi cancelado após o pagamento. Para informações sobre a "
            "compensação, fale com a equipe da loja por este atendimento."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO,),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.DEVOLUCAO_PEDIDA_PAGAMENTO_TARDIO_SEM_RECURSO_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto=(
            "Registramos a solicitação de devolução do pagamento tardio. "
            "A devolução ainda não foi confirmada. "
            "O pedido {{numero_pedido}} continua encerrado. "
            "Se precisar de ajuda, fale com a loja por este atendimento."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO,),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.DEVOLUCAO_PEDIDA_COBRANCA_DUPLICADA_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto=(
            "Registramos a solicitação de devolução apenas da cobrança duplicada. "
            "A devolução ainda não foi confirmada. "
            "O pedido {{numero_pedido}} continua pago. "
            "Se precisar de ajuda, fale com a loja por este atendimento."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO,),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.DEVOLUCAO_PEDIDA_PAGAMENTO_TARDIO_SEM_RECURSO_DO_TITULAR,
        audiencia=AudienciaDoTemplate.TITULAR_DA_CONTA,
        texto=(
            "Registramos a solicitação de devolução do pagamento tardio. "
            "A devolução ainda não foi confirmada. "
            "O pedido {{numero_pedido}} de {{loja}} continua encerrado."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO, CampoDoTemplate.LOJA),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.DEVOLUCAO_PEDIDA_COBRANCA_DUPLICADA_DO_TITULAR,
        audiencia=AudienciaDoTemplate.TITULAR_DA_CONTA,
        texto=(
            "Registramos a solicitação de devolução apenas da cobrança duplicada. "
            "A devolução ainda não foi confirmada. "
            "O pedido {{numero_pedido}} de {{loja}} continua pago."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO, CampoDoTemplate.LOJA),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.DEVOLUCAO_CONFIRMADA_NA_COBRANCA_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto=(
            "O provedor de pagamento confirmou a devolução integral de uma cobrança do pedido "
            "{{numero_pedido}}. Esta mensagem trata apenas do pagamento. Para saber como está "
            "o pedido, fale com a loja por este atendimento."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO,),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.ESTORNO_PAGAMENTO_TARDIO_SEM_RECURSO_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto=(
            "O provedor de pagamento confirmou o estorno de {{valor_estornado}} "
            "pelo pagamento tardio. O pedido {{numero_pedido}} continua encerrado. "
            "Se precisar de ajuda, fale com a loja por este atendimento."
        ),
        campos=(CampoDoTemplate.VALOR_ESTORNADO, CampoDoTemplate.NUMERO_PEDIDO),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.ESTORNO_COBRANCA_DUPLICADA_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto=(
            "O provedor de pagamento confirmou o estorno de {{valor_estornado}} "
            "da cobrança duplicada do pedido {{numero_pedido}}. Esse estorno se refere apenas "
            "à cobrança duplicada. Se precisar de ajuda sobre o pedido, fale com a loja por "
            "este atendimento."
        ),
        campos=(CampoDoTemplate.VALOR_ESTORNADO, CampoDoTemplate.NUMERO_PEDIDO),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.ESTORNO_PAGAMENTO_TARDIO_SEM_RECURSO_DO_TITULAR,
        audiencia=AudienciaDoTemplate.TITULAR_DA_CONTA,
        texto=(
            "O provedor de pagamento confirmou o estorno automático de {{valor_estornado}} "
            "pelo pagamento tardio. O pedido {{numero_pedido}} de {{loja}} continua encerrado."
        ),
        campos=(
            CampoDoTemplate.VALOR_ESTORNADO,
            CampoDoTemplate.NUMERO_PEDIDO,
            CampoDoTemplate.LOJA,
        ),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.ESTORNO_COBRANCA_DUPLICADA_DO_TITULAR,
        audiencia=AudienciaDoTemplate.TITULAR_DA_CONTA,
        texto=(
            "O provedor de pagamento confirmou o estorno automático de {{valor_estornado}} "
            "da cobrança duplicada do pedido {{numero_pedido}} de {{loja}}. O estorno se "
            "refere apenas à cobrança duplicada."
        ),
        campos=(
            CampoDoTemplate.VALOR_ESTORNADO,
            CampoDoTemplate.NUMERO_PEDIDO,
            CampoDoTemplate.LOJA,
        ),
    ),
)

TEMPLATES_DE_SERVICO: Mapping[TipoDeTemplateDeServico, DefinicaoDeTemplateDeServico] = (
    MappingProxyType({definicao.tipo: definicao for definicao in _DEFINICOES})
)


def obter_template_de_servico(
    tipo: TipoDeTemplateDeServico,
) -> DefinicaoDeTemplateDeServico:
    """Busca uma definição imutável do pack, sem escolher conector nem destinatário."""

    return TEMPLATES_DE_SERVICO[tipo]
