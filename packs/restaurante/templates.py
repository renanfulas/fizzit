"""Conteúdo dos templates de serviço do restaurante, independente do canal.

Os nomes aqui são identificadores semânticos do pack. A instalação associa cada um ao nome
aprovado no provedor. Parâmetros e ações são campos estruturados que o servidor fornece.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from contracts.pedido import AcaoDoPedido


class AudienciaDoTemplate(StrEnum):
    EQUIPE = "equipe"
    CLIENTE = "cliente"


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
    PEDIDO_EXPIRADO_DO_CLIENTE = "pedido_expirado_do_cliente"
    PEDIDO_RECUSADO_DO_CLIENTE = "pedido_recusado_do_cliente"


class CampoDoTemplate(StrEnum):
    """Campos do servidor; ``ITENS_APROVADOS`` vem da revisão, não de texto livre do cliente."""

    NUMERO_PEDIDO = "numero_pedido"
    LOJA = "loja"
    ITENS_APROVADOS = "itens_aprovados"
    TOTAL = "total"
    CODIGO_PIX = "codigo_pix"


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
            "Novo pedido {{numero_pedido}} para {{loja}}. Itens: {{itens_aprovados}}. "
            "Total: {{total}}. Aguarda aceite."
        ),
        campos=(
            CampoDoTemplate.NUMERO_PEDIDO,
            CampoDoTemplate.LOJA,
            CampoDoTemplate.ITENS_APROVADOS,
            CampoDoTemplate.TOTAL,
        ),
        botoes=(AcaoDoPedido.ACEITAR, AcaoDoPedido.RECUSAR),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.PEDIDO_ACEITO,
        audiencia=AudienciaDoTemplate.EQUIPE,
        texto=(
            "Pedido {{numero_pedido}} de {{loja}} aceito. Aguarda pagamento. Não inicie o preparo."
        ),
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
            "Solicitação {{numero_pedido}} de {{loja}} expirada ou cancelada. Não inicie o preparo."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO, CampoDoTemplate.LOJA),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.PEDIDO_ATRASADO,
        audiencia=AudienciaDoTemplate.EQUIPE,
        texto=(
            "Pedido {{numero_pedido}} de {{loja}} continua aguardando aceite. "
            "Confira o estado atual no Fizzit."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO, CampoDoTemplate.LOJA),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.ALERTA_OPERACIONAL,
        audiencia=AudienciaDoTemplate.EQUIPE,
        texto=(
            "O estado do pedido {{numero_pedido}} de {{loja}} precisa de atenção. "
            "Confira os detalhes no Fizzit antes de agir."
        ),
        campos=(CampoDoTemplate.NUMERO_PEDIDO, CampoDoTemplate.LOJA),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.RESUMO_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto=(
            "Confira o pedido {{numero_pedido}} de {{loja}}: {{itens_aprovados}}. Total: {{total}}."
        ),
        campos=(
            CampoDoTemplate.NUMERO_PEDIDO,
            CampoDoTemplate.LOJA,
            CampoDoTemplate.ITENS_APROVADOS,
            CampoDoTemplate.TOTAL,
        ),
        botoes=(AcaoDoPedido.CONFIRMAR, AcaoDoPedido.CANCELAR),
    ),
    DefinicaoDeTemplateDeServico(
        tipo=TipoDeTemplateDeServico.PIX_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto=(
            "Pagamento Pix do pedido {{numero_pedido}}: {{total}}. "
            "Código para pagar: {{codigo_pix}}."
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
        tipo=TipoDeTemplateDeServico.PEDIDO_EXPIRADO_DO_CLIENTE,
        audiencia=AudienciaDoTemplate.CLIENTE,
        texto=(
            "O prazo do pedido {{numero_pedido}} expirou. A reserva foi liberada "
            "e nenhuma cobrança foi feita."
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
)

TEMPLATES_DE_SERVICO: Mapping[TipoDeTemplateDeServico, DefinicaoDeTemplateDeServico] = (
    MappingProxyType({definicao.tipo: definicao for definicao in _DEFINICOES})
)


def obter_template_de_servico(
    tipo: TipoDeTemplateDeServico,
) -> DefinicaoDeTemplateDeServico:
    """Busca uma definição imutável do pack, sem escolher conector nem destinatário."""

    return TEMPLATES_DE_SERVICO[tipo]
