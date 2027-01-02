"""Interface pública do módulo `kernel`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Registro de decisão do copiloto, cifrado e com retenção (ADR-34), e o pedido: revisão, comandos,
e-mail do pagador, destino mostrado e link de pagamento (ADR-122, ADR-136). Toda função recebe a
transação do ponto de entrada e nunca confirma nem desfaz (ADR-82). `agora` é o relógio de quem
chama, com fuso.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import Connection

from contracts.catalogo import EscopoDoCatalogo
from contracts.conta import LojaRef, MarcaRef
from core.base.api import (
    ChaveDaConta,
    cifrar,
    conta_da_transacao,
    decifrar,
    exigir_chave_da_transacao,
)
from core.configuracao import api as configuracao
from core.kernel.dominio.decisao import (
    ConfiguracaoNaoPublicada,
    DecisaoDivergente,
    DecisaoDoCopiloto,
    DecisaoRegistrada,
    sem_cartao,
)
from core.kernel.dominio.link import (
    Atendimento,
    AvisoDoLink,
    EstadoDoPagamentoNaPagina,
    LinhaNaPagina,
    LinkEnviado,
    LinkNegado,
    MotivoDoLinkNegado,
    PagamentoNaPagina,
    PaginaAberta,
    PaginaDoPedido,
    PoliticaDoLink,
    ReferenciasDoLink,
    RespostaDaConfirmacao,
    RespostaDoToque,
    Retorno,
    ValorNaPagina,
    chave_da_confirmacao,
)
from core.kernel.dominio.pedido import CobrancasDoPedido, DadosDaVenda, LeituraDaCobrancaPaga
from core.kernel.infra import decisao as repositorio
from core.kernel.servicos.link import (
    PortasDoLink,
    apagar_links_vencidos,
    atender_confirmacao,
    conferir_envio_do_link,
    enviar_link,
    ha_confirmacao_parada,
    ler_pagina,
    listar_confirmacoes,
    pedir_confirmacao,
    revogar_link,
    revogar_links_da_conta,
)
from core.kernel.servicos.pagina import atualizar_pagina
from core.kernel.servicos.pedido import (
    AutorizacaoDoPedido,
    EfeitosDoPedido,
    LeituraDasCobrancas,
    LeituraDaVenda,
    LeituraDoPagamento,
    PortasDoPedido,
    alertar_pedido,
    apagar_email_do_pagador,
    conferir_envio_do_destino,
    executar_comando_do_pedido,
    ler_email_do_pagador,
    ler_revisao_do_pedido,
    ler_situacao_do_pedido,
    listar_pedidos_sem_aceite,
    referencia_do_pedido,
    registrar_email_recusado,
    registrar_envio_do_destino,
    revisar_pedido,
    travar_situacao_do_pedido,
)
from core.observabilidade.api import iniciar_span

__all__ = [
    "Atendimento",
    "AutorizacaoDoPedido",
    "AvisoDoLink",
    "CobrancasDoPedido",
    "ConfiguracaoNaoPublicada",
    "DadosDaVenda",
    "DecisaoDivergente",
    "DecisaoDoCopiloto",
    "DecisaoRegistrada",
    "EfeitosDoPedido",
    "EstadoDoPagamentoNaPagina",
    "LeituraDaCobrancaPaga",
    "LeituraDaVenda",
    "LeituraDasCobrancas",
    "LeituraDoPagamento",
    "LinhaNaPagina",
    "LinkEnviado",
    "LinkNegado",
    "MotivoDoLinkNegado",
    "PagamentoNaPagina",
    "PaginaAberta",
    "PaginaDoPedido",
    "PoliticaDoLink",
    "PortasDoLink",
    "PortasDoPedido",
    "ReferenciasDoLink",
    "RespostaDaConfirmacao",
    "RespostaDoToque",
    "Retorno",
    "ValorNaPagina",
    "alertar_pedido",
    "apagar_decisoes_vencidas",
    "apagar_email_do_pagador",
    "apagar_links_vencidos",
    "atender_confirmacao",
    "atualizar_pagina",
    "chave_da_confirmacao",
    "conferir_envio_do_destino",
    "conferir_envio_do_link",
    "enviar_link",
    "executar_comando_do_pedido",
    "ha_confirmacao_parada",
    "ha_decisao_vencida",
    "ler_decisao",
    "ler_email_do_pagador",
    "ler_pagina",
    "ler_revisao_do_pedido",
    "ler_situacao_do_pedido",
    "listar_confirmacoes",
    "listar_pedidos_sem_aceite",
    "pedir_confirmacao",
    "referencia_do_pedido",
    "registrar_decisao",
    "registrar_email_recusado",
    "registrar_envio_do_destino",
    "revisar_pedido",
    "revogar_link",
    "revogar_links_da_conta",
    "travar_situacao_do_pedido",
]


def registrar_decisao(
    tx: Connection,
    chave: ChaveDaConta,
    *,
    turno: UUID,
    conversa: UUID,
    escopo: EscopoDoCatalogo,
    configuracao_versao: int,
    decisao: DecisaoDoCopiloto,
    agora: datetime,
) -> bool:
    """Grava a decisão do turno; `False` se ela já estava gravada igual.

    A retenção é a da versão publicada que valeu no turno, fixada aqui: publicar outro prazo não
    muda registro antigo. Levanta `ConfiguracaoNaoPublicada` se a versão não existe no escopo,
    `configuracao.ConfiguracaoRecusada` se ela não passa no validador atual e `DecisaoDivergente` se
    o turno já tem outro registro.
    """
    conta = exigir_chave_da_transacao(tx, chave)
    agora = _utc(agora)
    with iniciar_span(
        "kernel.registrar_decisao",
        {
            "fizzit.modulo": "kernel",
            "fizzit.operacao": "gravar",
            "fizzit.tenant": conta,
            "fizzit.turno_id": str(turno),
            "fizzit.versao": configuracao_versao,
        },
    ):
        publicada = configuracao.obter(tx, escopo, configuracao_versao)
        if publicada is None:
            raise ConfiguracaoNaoPublicada("versão de configuração não publicada neste escopo")
        decisao = sem_cartao(decisao)
        nova = repositorio.inserir(
            tx,
            conta,
            turno=turno,
            conversa=conversa,
            marca=UUID(escopo.marca.id),
            loja=UUID(escopo.loja.id),
            versao=configuracao_versao,
            conteudo=cifrar(chave, decisao.model_dump_json().encode(), associado=_associado(turno)),
            registrada_em=agora,
            expira_em=agora + timedelta(days=publicada.conteudo.retencao_da_decisao_em_dias),
        )
        if nova:
            return True
        gravada = _ler(tx, chave, conta, turno)
        if gravada is None or (
            gravada.conversa,
            gravada.escopo,
            gravada.configuracao_versao,
            gravada.conteudo,
        ) != (conversa, escopo, configuracao_versao, decisao):
            raise DecisaoDivergente("o turno já tem outro registro de decisão")
        return False


def ler_decisao(
    tx: Connection, chave: ChaveDaConta, turno: UUID, *, agora: datetime
) -> DecisaoRegistrada | None:
    """A decisão do turno, ou `None` se não há ou se venceu, mesmo antes de ser apagada.

    Autorizar quem lê é de quem chama, antes.
    """
    conta = exigir_chave_da_transacao(tx, chave)
    agora = _utc(agora)
    achada = _ler(tx, chave, conta, turno)
    return None if achada is None or achada.expira_em <= agora else achada


def apagar_decisoes_vencidas(tx: Connection, *, agora: datetime, lote: int) -> int:
    """Apaga até `lote` registros vencidos da conta e diz quantos; repita até devolver zero."""
    if lote < 1:
        raise ValueError("lote precisa ser positivo")
    return repositorio.apagar_vencidas(tx, conta_da_transacao(tx), _utc(agora), lote)


def ha_decisao_vencida(tx: Connection, *, antes: datetime) -> bool:
    """`True` se a conta ainda guarda registro que venceu antes de `antes`: a limpeza atrasou."""
    return repositorio.ha_vencida(tx, conta_da_transacao(tx), _utc(antes))


def _ler(tx: Connection, chave: ChaveDaConta, conta: str, turno: UUID) -> DecisaoRegistrada | None:
    linha = repositorio.ler(tx, conta, turno)
    if linha is None:
        return None
    claro = decifrar(chave, linha.conteudo, associado=_associado(turno))
    return DecisaoRegistrada(
        turno=turno,
        conversa=linha.conversa_id,
        escopo=EscopoDoCatalogo(
            marca=MarcaRef(tenant_id=conta, id=str(linha.marca_id)),
            loja=LojaRef(tenant_id=conta, id=str(linha.loja_id)),
        ),
        configuracao_versao=int(linha.configuracao_versao),
        conteudo=DecisaoDoCopiloto.model_validate_json(claro),
        registrada_em=linha.registrada_em.astimezone(UTC),
        expira_em=linha.expira_em.astimezone(UTC),
    )


def _associado(turno: UUID) -> bytes:
    return b"\x1f".join((b"core.kernel_decisao", str(turno).encode(), b"conteudo"))


def _utc(agora: datetime) -> datetime:
    if agora.tzinfo is None:
        raise ValueError("data sem fuso")
    return agora.astimezone(UTC)
