"""Nota privada do copiloto: escrever para o atendente, nunca para o cliente. Versão: v1.

Decisões: ADR-125 (a nota é sugestão), ADR-58 (sugestão para sob controle humano), ADR-96, ADR-108
(leitura pela conversa) e ADR-123 (resultado desconhecido não se repete).

É uma porta separada do ``ChannelTransport``: quem publica nota não tem como enviar ao cliente, e
não há campo que escolha a visibilidade.

- **Quem admite é a outbox.** A nota é efeito ``conversacional`` e leva a versão de controle da
  conversa no item da outbox, não aqui: a porta não sabe quem controla a conversa. Se uma ADR nova
  mudar essa regra, muda a admissão no core, e este contrato continua o mesmo.
- **Conversa do grupo sem sugestão** (ADR-76) não recebe sugestão. Só o chamado de áudio ou imagem
  chega aqui, igual nos dois grupos (ADR-133).
- **Falha nunca vira mensagem pública.** Não há alternativa por outro caminho; sem nota, o atendente
  responde sem sugestão.
- As falhas são as de ``contracts.provedor``, levantadas fora do ``except``.
"""

from __future__ import annotations

from typing import Annotated, Protocol, runtime_checkable

from pydantic import ConfigDict

from contracts.canal import ConversaNoCanal
from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import IdExterno, IdOpaco
from contracts.modelo import ModeloImutavel, SemEntradaNoErro
from contracts.pack import TextoAoAtendente
from contracts.provedor import ErroDeProvedor, NaoLocalizado

_SEM_ENTRADA_NO_ERRO = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class NotaExposta(ErroDeProvedor):
    """O provedor diz que a mensagem desta chave não é privada: o cliente pode tê-la visto.

    Não é resultado desconhecido: não se repete nem se consulta de novo. Quem chama alerta na hora
    e para de publicar notas nesse canal até uma pessoa conferir.
    """

    def __init__(self) -> None:
        super().__init__("a nota não saiu privada")


class PedidoDeNota(SemEntradaNoErro, ModeloImutavel):
    """Uma nota a publicar. Versão: v1.

    - ``chave``: a chave de idempotência do efeito, a mesma em toda tentativa.
    - ``conversa``: a de ``MensagemRecebida.conversa``, fixada com o efeito.
    - ``texto``: o que o pack montou, para o atendente ler. Fica fora de ``repr`` e erro.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    chave: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    conversa: Annotated[ConversaNoCanal, classe(ClasseDeDado.INTERNA)]
    texto: Annotated[TextoAoAtendente, classe(ClasseDeDado.PESSOAL)]


class NotaPublicada(ModeloImutavel):
    """Recibo: a nota existe e o provedor confirmou que é privada. Versão: v1.

    Só se constrói com essa confirmação lida do provedor, nunca pelo que foi pedido.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    chave: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    conversa: Annotated[ConversaNoCanal, classe(ClasseDeDado.INTERNA)]
    id_externo: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]


@runtime_checkable
class PublicadorDeNota(Protocol):
    """Publica nota privada num canal. Uma instância por canal da conta. Versão: v1."""

    def publicar(self, pedido: PedidoDeNota) -> NotaPublicada:
        """Cria a nota na conversa do pedido, sempre privada, sem transação de banco aberta.

        1. Conversa de outro canal ou conta: ``contracts.canal.CanalDivergente``, nada criado.
        2. Provado que nada foi criado: ``OperacaoRecusada``.
        3. Tempo esgotado, conexão caída, resposta ilegível ou que não diz se é privada:
           ``OperacaoDesconhecida``. Quem chama consulta por chave e só publica de novo com
           ``NaoLocalizado(conclusiva=True)``; sem essa prova, alerta e não repete.
        4. A resposta diz que não é privada: ``NotaExposta``.
        5. Antes de criar, lê a conversa. Se a chave já está lá, devolve o mesmo recibo e não cria
           outra; com outro texto, ``ChaveDeOperacaoReutilizada``. Se a leitura falha,
           ``OperacaoRecusada`` não definitiva. Isso não substitui o item 3: a nota de uma
           tentativa perdida pode ainda não aparecer.
        6. Nunca repete por conta própria nem usa o envio ao cliente como alternativa.
        """
        ...


@runtime_checkable
class ConsultaDeNota(Protocol):
    """Só leitura (ADR-88). Uma instância por canal da conta. Versão: v1."""

    def consultar_por_chave(
        self, conversa: ConversaNoCanal, chave: str
    ) -> NotaPublicada | NaoLocalizado:
        """Procura a nota pela chave que o conector marcou nela, só nesta conversa.

        1. Conversa de outro canal ou conta: ``CanalDivergente``, sem ler nada.
        2. Achada e privada: ``NotaPublicada``. Achada e não privada: ``NotaExposta``.
        3. ``NaoLocalizado(conclusiva=True)`` só com leitura completa e prova de que a tentativa
           original não pode mais criar a nota; na dúvida, ``conclusiva=False``. Nunca casa por
           texto.
        4. Leitura que falha ou vem truncada, ou mais de uma nota com a chave:
           ``ConsultaIndisponivel``.
        """
        ...
