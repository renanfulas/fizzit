"""Status de entrega: ler no provedor o que houve com uma mensagem já aceita. Versão: v1.

Decisões: ADR-116 (issue #204), ADR-32 (status de toda mensagem de saída), ADR-88 (consulta separada
de comando), ADR-89 (rede fora da transação), ADR-98 (id de mensagem é dado pessoal) e ADR-110 (o
aviso não é verdade; o que vale é o que se lê).

O provedor pode aceitar a mensagem (``Recibo`` ``enviada``) e o canal recusá-la depois: janela
vencida, número inválido, limite do provedor. No Chatwoot, o ``status`` da mensagem vira ``failed``,
a conversa não muda de hora nem volta à lista de espera, e o aviso disso pode se perder. Só se sabe
perguntando de novo pela mensagem.

O ``LeitorDeStatusDeEntrega`` é a porta que o conector de canal implementa ao lado do
``ChannelTransport`` v1 (``contracts/canal.py``), num Protocol separado, como o
``ReconciliadorDeEnvio``: os contratos publicados não mudam, e o conector que não sabe ler o
status não oferece a porta. Quem a chama é o core, pelo ``bootstrap/``.

Quem oferece a porta declara em ``CapacidadesDoCanal.status_informados`` o que ela pode responder
além de ``enviada``, sempre com ``falhou``.

O que quem chama garante:

- Aceite do provedor não é entrega: depois do recibo, lê de novo mais tarde, até a confirmação ou
  o fim do prazo configurado.
- O primeiro ``falhou`` gera alerta durável (critério 6) e vale: uma pessoa pode mandar tentar de
  novo no painel do provedor, e a mensagem sai de ``falhou``. Por isso nada é reenviado sozinho por
  causa dele, o que duplicaria a mensagem.
- Vencido o prazo só com respostas indeterminadas, também alerta: leitura quebrada não esconde
  falha.
- O aviso de status do provedor (``message_updated``) só antecipa a leitura; não é prova.

Regras do v1:

- A resposta é um ``DeliveryStatus`` ou ``None`` (indeterminado). ``None`` é o padrão seguro.
- ``falhou`` só sai do provedor dizendo que **esta** mensagem falhou; nunca de ausência, erro ou
  tempo esgotado.
- ``entregue`` e ``lida`` falsos são o erro perigoso: encerram a conferência e o cliente fica sem a
  mensagem e sem alerta. Só saem de confirmação do provedor.
- O código de erro é só um código; o texto do provedor nunca sai do conector.
"""

from __future__ import annotations

from typing import Annotated, Protocol, Self, runtime_checkable

from pydantic import AfterValidator, ConfigDict, Field, model_validator

from contracts.canal import CanalRef, ConversaNoCanal, DeliveryStatus
from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import IdExterno, TenantId
from contracts.modelo import ModeloImutavel

MAX_DIGITOS_DO_CODIGO = 6
"""Os códigos de erro da Meta têm 6 dígitos; um telefone tem mais."""


def _sem_forma_de_telefone(valor: str) -> str:
    if sum(caractere.isdigit() for caractere in valor) > MAX_DIGITOS_DO_CODIGO:
        raise ValueError("código de falha com dígitos demais")
    return valor


CodigoDeFalha = Annotated[
    str,
    Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_.-]{1,32}$"),
    AfterValidator(_sem_forma_de_telefone),
]
"""Código de erro do provedor. Versão: v1.

Letras ASCII, dígitos e ``_ . -``, até 32 caracteres e no máximo 6 dígitos: sem espaço, não leva
frase; com o limite de dígitos, não leva telefone. Serve como ``Recibo.codigo_erro``.
"""

_CONFIG = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class ConsultaDeStatus(ModeloImutavel):
    """De qual mensagem aceita se quer o status. Versão: v1.

    - ``tenant_id``: a conta do envio; ``canal`` é da mesma conta.
    - ``canal``: o canal configurado pelo qual a mensagem saiu.
    - ``id_externo``: o id que o provedor deu à mensagem, o do ``Recibo`` ou o de uma
      reconciliação ``efetivado``. Pode embutir o telefone (WAMID): dado pessoal (ADR-98), fora do
      ``repr``, de log e de trace.
    - ``conversa``: a do ``Envio.conversa`` registrado (ADR-108); ``None`` se o envio não tinha.
      Conversa de outro canal levanta ``ValidationError``. Quem chama nunca a troca pela conversa
      atual do contato.

    Imutável, sem campos extras; ``model_copy`` e ``model_construct`` revalidam, e o
    ``ValidationError`` não repete o valor recebido.
    """

    model_config = _CONFIG

    tenant_id: Annotated[TenantId, classe(ClasseDeDado.INTERNA)]
    canal: Annotated[CanalRef, classe(ClasseDeDado.INTERNA)]
    id_externo: Annotated[IdExterno, Field(repr=False), classe(ClasseDeDado.PESSOAL)]
    conversa: Annotated[ConversaNoCanal | None, classe(ClasseDeDado.INTERNA)] = None

    @model_validator(mode="after")
    def _canal_da_conta(self) -> Self:
        if self.canal.tenant_id != self.tenant_id:
            raise ValueError("canal pertence a outra conta")
        if self.conversa is not None and self.conversa.canal != self.canal:
            raise ValueError("conversa de outro canal")
        return self


class StatusLido(ModeloImutavel):
    """O que o provedor diz agora sobre a mensagem. Versão: v1.

    - ``status``: ``enviada`` é a mensagem achada sem falha nem confirmação, e não prova nem uma
      coisa nem outra (no Chatwoot, ``sent`` existe desde a criação). ``entregue`` e ``lida`` são
      confirmação do canal de destino. ``falhou`` é recusa desta mensagem. ``None``: não deu para
      saber.
    - ``codigo_erro``: só com ``falhou``; ``None`` se o provedor não deu um código que caiba em
      ``CodigoDeFalha``.

    Sem destinatário nem conteúdo: pode ir a log e trace.
    """

    model_config = _CONFIG

    status: Annotated[DeliveryStatus | None, classe(ClasseDeDado.INTERNA)]
    codigo_erro: Annotated[CodigoDeFalha | None, classe(ClasseDeDado.INTERNA)] = None

    @model_validator(mode="after")
    def _codigo_so_com_falha(self) -> Self:
        if self.codigo_erro is not None and self.status is not DeliveryStatus.FALHOU:
            raise ValueError("codigo_erro só existe com status falhou")
        return self

    @classmethod
    def falhou(cls, codigo_erro: str | None = None) -> StatusLido:
        """O provedor diz que esta mensagem falhou."""
        return cls(status=DeliveryStatus.FALHOU, codigo_erro=codigo_erro)

    @classmethod
    def indeterminado(cls) -> StatusLido:
        """Não dá para afirmar nada; o padrão seguro."""
        return cls(status=None)


@runtime_checkable
class LeitorDeStatusDeEntrega(Protocol):
    """Porta de leitura do status das mensagens enviadas por um canal. Versão: v1.

    Implementada pelo conector de canal, ao lado do ``ChannelTransport`` do mesmo canal; o
    ``bootstrap/`` liga uma instância por canal da conta. Só consulta (ADR-88), síncrona e chamada
    sem transação de banco aberta (ADR-89).
    """

    def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido:
        """Lê no provedor o status da mensagem da ``consulta``.

        Garantias:
        1. Consulta de outro canal ou de outra conta: ``CanalDivergente`` (de ``contracts.canal``),
           sem ler nada. É o único erro; quem chama trata qualquer exceção como indeterminado.
        2. Só leitura: não marca como lida, não reenvia, não muda nada no provedor nem a memória
           de chaves do transporte.
        3. A resposta é da mensagem ``consulta.id_externo`` e de nenhuma outra.
        4. ``falhou`` só quando o provedor diz que ela falhou. ``entregue`` e ``lida`` só quando ele
           confirma e o canal os declara em ``status_informados``.
        5. ``None`` quando não deu para saber: falha de leitura (tempo esgotado, erro, limite de
           taxa, credencial, resposta ilegível), mensagem não achada ou apagada, conversa de outra
           inbox, mensagem que não é de saída para o cliente (entrada, nota privada), situação que o
           conector não reconhece e, no provedor que só lista por conversa, ``conversa`` ``None``.
        6. Termina dentro de um tempo-limite total configurado; vencido, ``None``. Sem retry
           interno.
        7. Nada mais da resposta do provedor (conteúdo, contato, texto do erro) sai do conector nem
           vai a log.

        A resposta é o estado de agora, não um histórico: pode voltar de ``falhou`` para
        ``enviada`` se alguém mandar tentar de novo no provedor.
        """
        ...
