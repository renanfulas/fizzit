"""Leitura de conversas de um canal: só consulta. Versão: v1.

Decisões: ADR-110 (o aviso só acorda a leitura; a mensagem lida é que vale), ADR-88 (consulta
separada de comando), ADR-07 (canais por contrato) e ADR-98 (id de mensagem é dado pessoal).

O conector de canal implementa ``LeitorDeConversas``; o core o recebe pelo ``bootstrap/``, um por
canal da conta, e lê fora da transação de banco (ADR-89). O envio é outra porta
(``ChannelTransport``).

Regras do v1:

- **Falha nunca vira silêncio.** Erro do provedor, página truncada, resposta ilegível ou acima do
  limite é ``FalhaDeLeitura``, nunca página vazia nem mais curta. Quem lê trata a página como a
  verdade: uma página vazia por engano é um cliente sem resposta e sem alerta.
- **Sem efeito.** Ler não marca como lida, não muda a conversa e não consome nada: a mesma
  consulta, sem mudança no provedor, dá o mesmo resultado.
- **Fim da listagem.** A última página é a que tem ``proxima`` igual a ``None``; página vazia com
  ``proxima`` não é o fim. O cursor é opaco, vale só para a mesma consulta no mesmo canal e não vai
  a log.
- **Log.** ``repr`` e ``str`` dos modelos não mostram id de mensagem, cursor nem conteúdo, e nenhum
  erro os repete.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Protocol, Self, runtime_checkable

from pydantic import AwareDatetime, ConfigDict, Field, model_validator

from contracts.canal import ConversaNoCanal, ErroDeCanal
from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import IdExterno
from contracts.interpretacao import MensagemRecebida
from contracts.modelo import ModeloImutavel

CursorDePagina = Annotated[str, Field(min_length=1, max_length=1024, pattern=r"^[!-~]+$")]
"""Cursor opaco da página seguinte: ASCII imprimível sem espaço, até 1024. Versão: v1."""


class FalhaDeLeitura(ErroDeCanal):
    """A leitura não pôde ser feita ou não é confiável. Nada se conclui sobre a conversa.

    ``codigo`` é do conector ou do provedor, sem dado pessoal. ``definitiva=True`` quando só o
    operador resolve (credencial recusada, por exemplo); ``False`` quando a próxima rodada pode
    dar certo ou não há o que o operador fazer.
    """

    def __init__(self, codigo: str, *, definitiva: bool) -> None:
        super().__init__(f"falha de leitura: {codigo}")
        self.codigo = codigo
        self.definitiva = definitiva


class AutorDaMensagem(StrEnum):
    """Quem escreveu a mensagem. Versão: v1.

    - ``cliente``: o contato.
    - ``humano``: pessoa da equipe, por qualquer aplicativo.
    - ``bot``: o próprio Fizzit, por este canal.
    - ``automatica``: o provedor, sem pessoa (saudação, aviso de fora do horário, pesquisa).

    Mensagem de saída que o conector não consegue provar que é do bot nem automática é ``humano``:
    na dúvida, o bot não fala por cima.
    """

    CLIENTE = "cliente"
    HUMANO = "humano"
    BOT = "bot"
    AUTOMATICA = "automatica"


class MensagemLida(ModeloImutavel):
    """Uma mensagem da conversa, como está no provedor. Versão: v1.

    - ``id``: id da mensagem no provedor da leitura. Estável entre leituras: é por ele que se
      reconhece a mensagem já lida, e é ele que vai em ``Envio.ultima_vista``. Dado pessoal
      (ADR-98); pode ser diferente de ``recebida.id_mensagem``, que é o id no canal de origem.
    - ``escrita_em``: quando a mensagem foi escrita, com fuso; nunca a hora da leitura.
    - ``recebida``: o conteúdo, presente se e só se o autor é ``cliente``, com ``conversa`` igual à
      conversa lida. Mensagem do cliente que não tem texto nem mídia que o contrato represente
      (localização, por exemplo) vem com ``texto`` ``None`` e sem mídias; nunca é omitida.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    id: Annotated[IdExterno, Field(repr=False), classe(ClasseDeDado.PESSOAL)]
    autor: Annotated[AutorDaMensagem, classe(ClasseDeDado.INTERNA)]
    escrita_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]
    recebida: Annotated[MensagemRecebida | None, classe(ClasseDeDado.PESSOAL)] = None

    @model_validator(mode="after")
    def _conteudo_so_do_cliente(self) -> Self:
        if (self.autor is AutorDaMensagem.CLIENTE) != (self.recebida is not None):
            raise ValueError("recebida existe se e só se o autor é cliente")
        return self


class PaginaDeMensagens(ModeloImutavel):
    """Página de ``ler_mensagens``. ``proxima`` pode conter id de mensagem: pessoal. Versão: v1."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    itens: Annotated[tuple[MensagemLida, ...], classe(ClasseDeDado.PESSOAL)]
    proxima: Annotated[CursorDePagina | None, Field(repr=False), classe(ClasseDeDado.PESSOAL)] = (
        None
    )


class ConversaLida(ModeloImutavel):
    """Uma conversa numa listagem. Versão: v1.

    - ``alterada_em``: última alteração, pelo relógio do provedor. Toda mensagem nova de cliente a
      altera; outras mudanças também podem.
    - ``esperando_desde``: desde quando o cliente espera resposta; ``None`` se ninguém espera.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    conversa: Annotated[ConversaNoCanal, classe(ClasseDeDado.INTERNA)]
    alterada_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]
    esperando_desde: Annotated[AwareDatetime | None, classe(ClasseDeDado.INTERNA)] = None


class PaginaDeConversas(ModeloImutavel):
    """Página de ``listar_alteradas`` ou de ``listar_em_espera``. Versão: v1."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    itens: Annotated[tuple[ConversaLida, ...], classe(ClasseDeDado.INTERNA)]
    proxima: Annotated[CursorDePagina | None, Field(repr=False), classe(ClasseDeDado.INTERNA)] = (
        None
    )


@runtime_checkable
class LeitorDeConversas(Protocol):
    """Porta de leitura de um canal configurado. Versão: v1.

    Só consulta (ADR-88) e síncrona; quem chama não tem transação de banco aberta (ADR-89). Só vê
    conversas do próprio canal, com a credencial da conta dele. Cada chamada lê uma página e
    termina dentro de um tempo-limite total configurado; vencido, ``FalhaDeLeitura``.
    """

    def listar_alteradas(self, desde: datetime, cursor: str | None = None) -> PaginaDeConversas:
        """Conversas com ``alterada_em >= desde``, da alterada mais recentemente para a mais antiga.

        O limite é inclusivo. Levanta ``ValueError`` se ``desde`` não tem fuso. As páginas
        seguintes pedem o mesmo ``desde``.

        Entre páginas pode repetir conversa, e nunca omite uma que não mudou durante a leitura.
        A que muda no meio vai para o topo, já lido, e pode faltar no resto: ela aparece na
        listagem seguinte, desde que o próximo ``desde`` não passe do maior ``alterada_em`` da
        **primeira** página desta. Por isso a marca de quem varre sai desse valor, nunca do
        relógio de quem lê. Em ordem crescente, a mudança puxaria as outras para trás e uma
        conversa parada seria pulada.

        Levanta ``FalhaDeLeitura``.
        """
        ...

    def listar_em_espera(self, cursor: str | None = None) -> PaginaDeConversas:
        """Conversas em que o cliente espera resposta, a que espera há mais tempo primeiro.

        Todo item tem ``esperando_desde``. Não depende de quando a conversa mudou nem de já ter
        sido lida. É uma foto: conversa deslocada entre páginas pode faltar nesta rodada e volta
        na seguinte.

        Levanta ``FalhaDeLeitura``.
        """
        ...

    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        """Mensagens da conversa, da mais nova para a mais antiga.

        Contínua entre páginas: nenhuma mensagem é pulada, mesmo que chegue outra durante a
        leitura. Mensagem pode ficar visível depois de outra mais nova; por isso quem lê relê a
        página inteira em vez de parar na primeira conhecida. Nota interna e registro de atividade
        não são mensagem da conversa e não aparecem.

        Levanta:
        - ``CanalDivergente`` se a conversa é de outro canal ou conta, sem ler nada.
        - ``FalhaDeLeitura``, com ``CODIGO_CONVERSA_INEXISTENTE`` e ``definitiva=False`` se o
          provedor diz que a conversa não existe (nunca página vazia).
        """
        ...
