"""Reconciliação de envio: ler no provedor se um envio de resultado desconhecido saiu. Versão: v1.

Decisões: ADR-50 (timeout pode ser resultado desconhecido: consultar o provedor antes de repetir),
ADR-58 (classe do efeito), ADR-68 (tentativa submetida é rastreada e reconciliada), ADR-79 (o
resultado desconhecido segura a fila do destinatário até o prazo de reconciliação), ADR-89 (rede
fora da transação) e ADR-96, condição 1 (no modo transporte do Chatwoot criar a mensagem é enviar
ao cliente e o provedor não deduplica: depois de um timeout, o conector reconcilia por leitura
antes de reenviar e nunca faz retry cego).

O ``ReconciliadorDeEnvio`` é a porta de leitura que o conector de canal implementa ao lado do
``ChannelTransport`` v1 (``contracts/canal.py``), num Protocol separado: o ``ChannelTransport`` v1
já publicado não muda, e um conector que ainda não sabe ler o provedor simplesmente não oferece a
porta (o ``bootstrap/`` liga então um reconciliador que sempre responde ``indeterminado``). Quem
chama é a outbox do core (``core/efeitos``), pelo ``bootstrap/``, depois de um
``ResultadoDesconhecido`` do ``enviar`` ou de uma tentativa em voo cujo prazo venceu.

Regras do v1:

- A resposta é fechada: ``efetivado``, ``nao_efetivado`` ou ``indeterminado``. ``indeterminado``
  é resposta legítima e o padrão seguro: na dúvida, a leitura responde ``indeterminado``, e quem
  chama nunca reenvia por causa dele (lê de novo depois e, vencido o prazo, escala com alerta;
  daí em diante, reenviar é decisão registrada de uma pessoa, ADR-131).
- O erro perigoso é ``nao_efetivado`` falso, porque autoriza o reenvio e duplica a mensagem
  (critério 4). Ele só sai de leitura confiável e completa; ``efetivado`` falso deixa o cliente sem
  a mensagem, e por isso só sai quando a leitura acha a mensagem desta tentativa.
- A consulta não tem dado pessoal: todos os campos são ``publica`` ou ``interna``
  (``CLASSES_DA_RECONCILIACAO``). Não carrega telefone, ``wa_id``, texto nem resumo (hash) do texto
  da mensagem: hash de texto curto se reverte por dicionário e casar por conteúdo confundiria duas
  mensagens iguais legítimas ("ok"), devolvendo ``efetivado`` falso.
- Log: os modelos usam ``hide_input_in_errors``; o ``ValidationError`` não repete o valor recebido.

Conversa (ADR-108, issue #125): o Chatwoot só lista mensagens dentro de uma conversa, e a busca
global por marcador não existe (a lista de conversas filtra ``source_id`` do contato, não da
mensagem, e o ``q`` busca por conteúdo). Por isso a consulta leva, opcional e compatível com o v1,
a ``conversa`` do envio (``ConversaNoCanal``): a mesma do ``Envio.conversa`` registrado, que veio
de ``MensagemRecebida.conversa`` pelo core e pelo ``bootstrap/``. Sem ela, o conector que só lê
por conversa responde ``indeterminado``, nunca ``nao_efetivado``.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Annotated, Protocol, Self, runtime_checkable

from pydantic import AfterValidator, ConfigDict, model_validator

from contracts.canal import CanalRef, ConversaNoCanal
from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import IdExterno, IdOpaco, TenantId
from contracts.modelo import ModeloImutavel

CLASSES_DA_RECONCILIACAO: frozenset[ClasseDeDado] = frozenset(
    {ClasseDeDado.PUBLICA, ClasseDeDado.INTERNA}
)
"""Classes de dado que a consulta e o resultado da reconciliação podem ter. Versão: v1."""

# Configuração dos modelos deste módulo: a de ``ModeloImutavel`` sem repetir a entrada no erro.
_SEM_ENTRADA_NO_ERRO = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

_SO_DIGITOS = re.compile(r"[0-9]{7,}")


def _nao_parece_telefone(valor: str) -> str:
    if _SO_DIGITOS.fullmatch(valor):
        raise ValueError("destinatário só com dígitos parece telefone ou wa_id")
    return valor


IdDoDestinatario = Annotated[IdOpaco, AfterValidator(_nao_parece_telefone)]
"""Id opaco que o core dá à identidade do contato no canal (ADR-07). Versão: v1.

Mesmo formato de ``IdOpaco``, e recusa valor só com 7 ou mais dígitos (forma de telefone ou
``wa_id``). O tipo não recusa todo formato de telefone: quem monta a consulta passa o id da
identidade (no core, um UUID), nunca o ``id_no_canal``.
"""


class ClasseDoEfeito(StrEnum):
    """Classe do item da outbox (ADR-58). Versão: v1.

    ``conversacional``: resposta, sugestão ou oferta do bot, bloqueada pela versão de controle da
    conversa. ``transacional``: aviso de operação já confirmada, que segue durante o atendimento
    humano.
    """

    CONVERSACIONAL = "conversacional"
    TRANSACIONAL = "transacional"


class SituacaoDoEnvio(StrEnum):
    """O que a leitura no provedor diz sobre um envio. Versão: v1. Conjunto fechado.

    - ``efetivado``: a leitura achou a mensagem desta tentativa; ela saiu. Quem chama dá o envio
      por aceito com o id externo lido e não reenvia.
    - ``nao_efetivado``: a leitura é confiável e completa e a mensagem não saiu, nem pode mais
      sair pela tentativa original. Quem chama pode reenviar com a mesma chave.
    - ``indeterminado``: não dá para afirmar nenhum dos dois. Padrão seguro; sozinho, nunca vira
      reenvio.
    """

    EFETIVADO = "efetivado"
    NAO_EFETIVADO = "nao_efetivado"
    INDETERMINADO = "indeterminado"


class ConsultaDeReconciliacao(ModeloImutavel):
    """O que o conector precisa para ler se um envio saiu, sem dado pessoal. Versão: v1.

    - ``tenant_id``: a conta do envio; ``canal`` é da mesma conta (conta diferente levanta
      ``ValidationError``).
    - ``canal``: o canal configurado pelo qual o envio foi tentado.
    - ``chave_idempotencia``: a mesma chave do ``Envio`` original, fixa entre as tentativas da
      mesma operação. É ela que identifica a tentativa no provedor, quando o conector a marcou na
      mensagem ao enviar.
    - ``destinatario``: id opaco da identidade do contato no canal, dado pelo core (nunca o
      telefone nem o ``id_no_canal``). Serve para correlacionar e escopar a leitura; o conector
      não o converte em telefone.
    - ``classe_do_efeito``: classe do item da outbox (ADR-58).
    - ``id_externo``: id que o provedor deu à mensagem, quando quem chama já o conhece (por
      exemplo de um aviso de status); ``None`` no caso comum do timeout.
    - ``conversa``: a conversa do provedor em que o envio foi criado (ADR-108), exatamente a do
      ``Envio.conversa`` registrado; ``None`` se o envio não tinha. Conversa de outro canal que
      ``canal`` levanta ``ValidationError``. Opcional e compatível com o v1. Quem chama nunca a
      troca pela conversa atual do contato nem a deduz do destinatário: ler outra conversa da
      mesma inbox não acha a mensagem, e o conector não tem como perceber o erro (daria
      ``nao_efetivado`` falso e duplicaria a mensagem).

    Imutável, sem campos extras, comparável por valor; ``model_copy`` e ``model_construct``
    revalidam.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tenant_id: Annotated[TenantId, classe(ClasseDeDado.INTERNA)]
    canal: Annotated[CanalRef, classe(ClasseDeDado.INTERNA)]
    chave_idempotencia: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    destinatario: Annotated[IdDoDestinatario, classe(ClasseDeDado.INTERNA)]
    classe_do_efeito: Annotated[ClasseDoEfeito, classe(ClasseDeDado.INTERNA)]
    id_externo: Annotated[IdExterno | None, classe(ClasseDeDado.INTERNA)] = None
    conversa: Annotated[ConversaNoCanal | None, classe(ClasseDeDado.INTERNA)] = None

    @model_validator(mode="after")
    def _canal_da_conta(self) -> Self:
        if self.canal.tenant_id != self.tenant_id:
            raise ValueError("canal pertence a outra conta")
        if self.conversa is not None and self.conversa.canal != self.canal:
            raise ValueError("conversa de outro canal")
        return self


class ResultadoDaReconciliacao(ModeloImutavel):
    """Resposta da leitura: a situação fechada e, se ``efetivado``, o id lido. Versão: v1.

    Garantias:
    - ``situacao`` é um dos três valores de ``SituacaoDoEnvio``.
    - ``id_externo`` existe se e só se ``situacao`` é ``efetivado``; senão ``ValidationError``.
    - Sem destinatário nem conteúdo: pode ir para log e trace.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    situacao: Annotated[SituacaoDoEnvio, classe(ClasseDeDado.INTERNA)]
    id_externo: Annotated[IdExterno | None, classe(ClasseDeDado.INTERNA)] = None

    @model_validator(mode="after")
    def _id_so_quando_efetivado(self) -> Self:
        efetivado = self.situacao is SituacaoDoEnvio.EFETIVADO
        if efetivado and self.id_externo is None:
            raise ValueError("efetivado exige o id externo lido")
        if not efetivado and self.id_externo is not None:
            raise ValueError("id externo só existe com efetivado")
        return self

    @classmethod
    def efetivado(cls, id_externo: str) -> ResultadoDaReconciliacao:
        """A mensagem desta tentativa saiu, com este id no provedor."""
        return cls(situacao=SituacaoDoEnvio.EFETIVADO, id_externo=id_externo)

    @classmethod
    def nao_efetivado(cls) -> ResultadoDaReconciliacao:
        """Leitura confiável e completa: não saiu e não pode mais sair."""
        return cls(situacao=SituacaoDoEnvio.NAO_EFETIVADO)

    @classmethod
    def indeterminado(cls) -> ResultadoDaReconciliacao:
        """Não dá para afirmar; o padrão seguro."""
        return cls(situacao=SituacaoDoEnvio.INDETERMINADO)


@runtime_checkable
class ReconciliadorDeEnvio(Protocol):
    """Porta de leitura da reconciliação de envio de um canal configurado. Versão: v1.

    Implementada pelo conector de canal, ao lado do ``ChannelTransport`` do mesmo canal; o
    ``bootstrap/`` liga uma instância por canal da conta. Só leitura (ADR-88): sem sessão,
    transação ou efeito. Síncrona e chamada sem transação de banco aberta (ADR-89).
    """

    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        """Lê no provedor se o envio da ``consulta`` saiu.

        Garantias:
        1. Consulta de outro canal ou de outra conta: ``CanalDivergente`` (de
           ``contracts.canal``), sem ler nada. É o único erro; quem chama trata qualquer exceção
           como ``indeterminado``.
        2. Só leitura e idempotente: não cria, reenvia, edita nem apaga mensagem, não registra a
           chave (um ``enviar`` depois, com a mesma chave, se comporta como se a leitura não
           tivesse acontecido) e repetir a consulta não muda nada no provedor.
        3. ``efetivado`` só quando a leitura acha a mensagem desta tentativa, pela chave que o
           conector marcou nela ao enviar ou pelo ``id_externo`` da consulta, e devolve o id
           lido. Nunca casando por conteúdo. Mensagem que o ``enviar`` aceitou com recibo nunca é
           ``nao_efetivado``.
        4. ``nao_efetivado`` só quando o mecanismo de consulta foi ensaiado (ADR-96, condição 1),
           a leitura foi completa e a tentativa original não pode mais produzir efeito no
           provedor. Na dúvida, ``indeterminado``. O tempo se divide assim (ADR-108): o conector
           registra no README o atraso máximo com que o provedor ainda pode aplicar um pedido
           já recebido (tempo-limite do servidor, fila interna), e a outbox só aceita
           ``nao_efetivado`` depois da carência (``core/efeitos``), que o ``bootstrap/``
           configura acima do tempo-limite total do transporte mais esse atraso e a margem de
           relógio; antes dela, ``nao_efetivado`` vale como ``indeterminado``.
        5. Falha de leitura (tempo esgotado, erro do provedor, limite de taxa, credencial,
           resposta ilegível ou ambígua) devolve ``indeterminado``, nunca exceção que alguém
           possa tratar como ``nao_efetivado``.
        6. Nada da resposta lida do provedor (conteúdo, contato) sai do conector nem vai para
           log; a mensagem de erro nunca inclui destinatário nem conteúdo.
        7. Provedor que só lista mensagens por conversa (o Chatwoot, ADR-108) lê só
           ``consulta.conversa``, sem telefone, ``wa_id``, conteúdo nem busca global:
           a. ``conversa`` ``None``: ``indeterminado``, sem ler nada.
           b. Conversa que o provedor diz não existir, não ser da inbox deste canal ou não ser
              acessível: ``indeterminado``.
           c. Percorre todas as páginas, da mais recente até a primeira mensagem da conversa;
              página que falha, cursor que não avança ou repete, lista que muda durante a
              leitura sem fechar ou limite de páginas atingido é leitura truncada:
              ``indeterminado``.
           d. Exatamente uma mensagem com o marcador desta chave: ``efetivado`` com o id dela;
              duas ou mais: ``indeterminado`` (duplicata, que quem chama alerta).
           e. Mensagem de saída criada pela própria integração (mesmo remetente técnico) sem
              marcador legível, por exemplo com o ``source_id`` sobrescrito pelo id da Meta
              (ADR-98), torna a leitura ``indeterminado``: a mensagem desta tentativa pode ser
              ela. O valor sobrescrito é dado pessoal e não sai do conector.
           f. Só com a leitura completa (c), nenhuma mensagem com o marcador e nenhuma do caso
              (e), ``nao_efetivado``, sujeito ainda ao item 4.
        """
        ...
