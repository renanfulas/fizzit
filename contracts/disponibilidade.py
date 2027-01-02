"""Disponibilidade pela equipe: pausar e voltar item, com confirmação. Versão: v1.

Decisões: ADR-86 (o modelo só propõe), ADR-88 (consulta separada de comando), ADR-90 (repetição),
ADR-91 (referência do comando), ADR-128 e ADR-143 (pausa pela conversa do gerente), ADR-145 (as
regras deste contrato) e ADR-146 (crachá de uma marca).

- **Nada muda antes da confirmação.** ``propor`` só grava a lista que a pessoa vai ver, com os
  nomes do catálogo. ``confirmar`` aplica aquela lista, e só ela.
- **A pausa é guardada à parte do catálogo publicado** e vence a disponibilidade dele: publicar ou
  voltar versão não a desfaz. Voltar não torna disponível o que o catálogo marca como esgotado.
- **Nada é enviado a app de venda.** O resultado separa o que vale aqui (``agora``) do que a pessoa
  faz à mão em cada app (``ajustes_a_mao``). O app é um id e um nome de configuração: o contrato
  não descreve nenhum.
- **Recibo não é autorização.** Repetir devolve o recibo antigo e o estado de agora, sem executar.
- **Quem pode.** Titular e gerente com acesso atual à loja, conferido em cada comando. Crachá dado
  a uma só marca vale para as listas dessa marca, mesmo na loja que também vende outra.
- **Sem prazo no contrato.** A validade da lista é configuração publicada da loja (ADR-119).
- **Resultado esperado é valor de retorno;** exceção (``ErroDeDisponibilidade``) é uso errado.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, Protocol, Self, runtime_checkable

from pydantic import AwareDatetime, ConfigDict, Field, model_validator

from contracts.catalogo import LIMITE_DE_IDS, LIMITE_DE_ITENS, EscopoDoCatalogo, NomeDeCatalogo
from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import IdOpaco, TenantContext
from contracts.modelo import ModeloImutavel

LIMITE_DE_APPS = 10
"""Apps de venda de uma loja. Versão: v1."""

_SEM_ENTRADA_NO_ERRO = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

NumeroDaProposta = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
"""Revisão da lista proposta: começa em 1 e só cresce em cada escopo. Versão: v1."""

VersaoDasPausas = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]
"""Versão das pausas de um escopo: 0 antes da primeira; soma um a cada confirmação. Versão: v1."""

IdsDaAlteracao = Annotated[tuple[IdOpaco, ...], Field(min_length=1, max_length=LIMITE_DE_IDS)]


class ErroDeDisponibilidade(Exception):
    """Base dos erros do contrato de disponibilidade v1. A mensagem nunca carrega conteúdo."""


class ChaveDePropostaReutilizada(ErroDeDisponibilidade):
    """A chave já foi usada nesta conta com outro pedido. Nada mudou."""


class AcaoDeDisponibilidade(StrEnum):
    """O que a pessoa quer. Consultar não é ação: é a porta de consulta. Versão: v1."""

    PAUSAR = "pausar"
    VOLTAR = "voltar"


class ViaDaConfirmacao(StrEnum):
    """Como a pessoa confirmou. Versão: v1.

    ``sim`` é a afirmação limpa reconhecida por código, sobre o texto ou a transcrição (ADR-128);
    uma transcrição errada pode parecer um sim, por isso o recibo diz qual foi. Ele não diz a que
    responde: só vale para a lista cujo envio foi efetivado antes de a pessoa responder (ADR-145).
    O botão carrega a revisão e não precisa disso.
    """

    BOTAO = "botao"
    SIM = "sim"


class SituacaoAqui(StrEnum):
    """Como o item está no Fizzit agora. Versão: v1. Nada diz sobre os apps de venda.

    Item pausado e esgotado ao mesmo tempo é ``pausado``.
    """

    DISPONIVEL = "disponivel"
    PAUSADO = "pausado"
    ESGOTADO_NO_CATALOGO = "esgotado_no_catalogo"
    FORA_DO_CATALOGO = "fora_do_catalogo"


def _sem_repetir(ids: Sequence[str]) -> None:
    if len(set(ids)) != len(ids):
        raise ValueError("item repetido")


# ---------------------------------------------------------------------------------------------
# Proposta e revisão
# ---------------------------------------------------------------------------------------------


class ItemDaRevisao(ModeloImutavel):
    """Um item como a lista o mostra; os textos vêm do catálogo, nunca do modelo. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    item: Annotated[IdOpaco, classe(ClasseDeDado.PUBLICA)]
    nome: Annotated[NomeDeCatalogo, classe(ClasseDeDado.PUBLICA)]
    grupo: Annotated[NomeDeCatalogo | None, classe(ClasseDeDado.PUBLICA)] = None
    variacao: Annotated[NomeDeCatalogo | None, classe(ClasseDeDado.PUBLICA)] = None


class AppDeVenda(ModeloImutavel):
    """Um app em que a loja vende, como a configuração dela o nomeia. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    id: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    nome: Annotated[NomeDeCatalogo, classe(ClasseDeDado.PUBLICA)]


class PedidoDeAlteracao(ModeloImutavel):
    """A intenção já resolvida em ids, ainda sem efeito. Versão: v1.

    - ``chave``: idempotência, única por conta e fixa entre as repetições da mesma mensagem. Id
      nosso, nunca telefone nem o WAMID, que embute o telefone (ADR-98).
    - ``pessoa``: id opaco da identidade já autenticada por quem recebeu a mensagem; nunca
      telefone.
    - Não há nome, prazo nem lista de apps: tudo isso vem do servidor.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    chave: Annotated[IdOpaco, Field(repr=False), classe(ClasseDeDado.INTERNA)]
    acao: Annotated[AcaoDeDisponibilidade, classe(ClasseDeDado.INTERNA)]
    escopo: Annotated[EscopoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    pessoa: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    itens: Annotated[IdsDaAlteracao, classe(ClasseDeDado.PUBLICA)]

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        _sem_repetir(self.itens)
        return self


class RevisaoDaAlteracao(ModeloImutavel):
    """A lista que a pessoa vê e confirma. Imutável. Versão: v1.

    ``versao_esperada`` é a versão das pausas do escopo quando a lista foi montada.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    escopo: Annotated[EscopoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    pessoa: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    revisao: Annotated[NumeroDaProposta, classe(ClasseDeDado.INTERNA)]
    acao: Annotated[AcaoDeDisponibilidade, classe(ClasseDeDado.INTERNA)]
    itens: Annotated[
        tuple[ItemDaRevisao, ...],
        Field(min_length=1, max_length=LIMITE_DE_IDS),
        classe(ClasseDeDado.PUBLICA),
    ]
    apps: Annotated[
        tuple[AppDeVenda, ...], Field(max_length=LIMITE_DE_APPS), classe(ClasseDeDado.PUBLICA)
    ]
    versao_esperada: Annotated[VersaoDasPausas, classe(ClasseDeDado.INTERNA)]
    criada_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]
    valida_ate: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        _sem_repetir([i.item for i in self.itens])
        _sem_repetir([a.id for a in self.apps])
        if self.valida_ate <= self.criada_em:
            raise ValueError("a lista vence antes de nascer")
        return self


class ComandoDeDisponibilidade(ModeloImutavel):
    """A confirmação de uma lista, com tudo o que ela pressupõe. Versão: v1.

    A revisão é a unidade de idempotência: ela se aplica no máximo uma vez, qualquer que seja a
    ``via``. Quem monta o comando já autenticou a pessoa e verificou a referência (ADR-91).
    ``dita_em`` só existe com ``sim``: é a hora da mensagem no canal, vinda da origem autenticada,
    e não a do recebimento, porque um "sim" atrasado não responde à lista enviada depois dele. Se
    o canal não a informa, ou ela é posterior ao recebimento, vale a do recebimento.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    acao: Annotated[AcaoDeDisponibilidade, classe(ClasseDeDado.INTERNA)]
    escopo: Annotated[EscopoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    pessoa: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    revisao: Annotated[NumeroDaProposta, classe(ClasseDeDado.INTERNA)]
    itens: Annotated[IdsDaAlteracao, classe(ClasseDeDado.PUBLICA)]
    versao_esperada: Annotated[VersaoDasPausas, classe(ClasseDeDado.INTERNA)]
    valida_ate: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]
    via: Annotated[ViaDaConfirmacao, classe(ClasseDeDado.INTERNA)]
    dita_em: Annotated[AwareDatetime | None, classe(ClasseDeDado.INTERNA)] = None

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        _sem_repetir(self.itens)
        if (self.via is ViaDaConfirmacao.SIM) != (self.dita_em is not None):
            raise ValueError("dita_em existe se e só se a via é sim")
        return self

    @classmethod
    def da_revisao(
        cls,
        revisao: RevisaoDaAlteracao,
        via: ViaDaConfirmacao,
        dita_em: datetime | None = None,
    ) -> Self:
        """O comando que confirma exatamente o que a lista mostrou."""
        return cls(
            acao=revisao.acao,
            escopo=revisao.escopo,
            pessoa=revisao.pessoa,
            revisao=revisao.revisao,
            itens=tuple(i.item for i in revisao.itens),
            versao_esperada=revisao.versao_esperada,
            valida_ate=revisao.valida_ate,
            via=via,
            dita_em=dita_em,
        )


# ---------------------------------------------------------------------------------------------
# Estado e resultados
# ---------------------------------------------------------------------------------------------


class ItemPausado(ModeloImutavel):
    """Um item pausado, com os textos de quando foi pausado. Versão: v1.

    Pausar de novo o que já está pausado não troca quem pausou nem quando.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    item: Annotated[IdOpaco, classe(ClasseDeDado.PUBLICA)]
    nome: Annotated[NomeDeCatalogo, classe(ClasseDeDado.PUBLICA)]
    grupo: Annotated[NomeDeCatalogo | None, classe(ClasseDeDado.PUBLICA)] = None
    variacao: Annotated[NomeDeCatalogo | None, classe(ClasseDeDado.PUBLICA)] = None
    pausado_por: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    pausado_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]


class PausasDaLoja(ModeloImutavel):
    """O que está pausado agora num escopo. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    escopo: Annotated[EscopoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    versao: Annotated[VersaoDasPausas, classe(ClasseDeDado.INTERNA)]
    itens: Annotated[
        tuple[ItemPausado, ...], Field(max_length=LIMITE_DE_ITENS), classe(ClasseDeDado.PUBLICA)
    ]

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        _sem_repetir([i.item for i in self.itens])
        return self


class ReciboDaAlteracao(ModeloImutavel):
    """O que uma confirmação fez, uma vez, naquela hora. É história. Versão: v1.

    ``versao`` é a das pausas logo depois de aplicar.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    escopo: Annotated[EscopoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    pessoa: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    revisao: Annotated[NumeroDaProposta, classe(ClasseDeDado.INTERNA)]
    acao: Annotated[AcaoDeDisponibilidade, classe(ClasseDeDado.INTERNA)]
    itens: Annotated[IdsDaAlteracao, classe(ClasseDeDado.PUBLICA)]
    via: Annotated[ViaDaConfirmacao, classe(ClasseDeDado.INTERNA)]
    versao: Annotated[int, Field(strict=True, ge=1, le=2**63 - 1), classe(ClasseDeDado.INTERNA)]
    aplicado_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]


class ItemAgora(ModeloImutavel):
    """Um item da alteração e como ele está agora no Fizzit. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    item: Annotated[IdOpaco, classe(ClasseDeDado.PUBLICA)]
    nome: Annotated[NomeDeCatalogo, classe(ClasseDeDado.PUBLICA)]
    grupo: Annotated[NomeDeCatalogo | None, classe(ClasseDeDado.PUBLICA)] = None
    variacao: Annotated[NomeDeCatalogo | None, classe(ClasseDeDado.PUBLICA)] = None
    situacao: Annotated[SituacaoAqui, classe(ClasseDeDado.PUBLICA)]


class AjusteAMao(ModeloImutavel):
    """O que a pessoa ainda precisa fazer num app, porque o Fizzit não fala com ele. Versão: v1.

    A ação é a do recibo: pausar esses itens no app, ou voltá-los.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    app: Annotated[AppDeVenda, classe(ClasseDeDado.PUBLICA)]
    itens: Annotated[IdsDaAlteracao, classe(ClasseDeDado.PUBLICA)]


class RevisaoProposta(ModeloImutavel):
    """A lista gravada. ``repetido``: a chave já a tinha criado, e ela pode já não valer. v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["revisao_proposta"], classe(ClasseDeDado.PUBLICA)] = "revisao_proposta"
    revisao: Annotated[RevisaoDaAlteracao, classe(ClasseDeDado.INTERNA)]
    repetido: Annotated[bool, classe(ClasseDeDado.INTERNA)]


class AlteracaoAplicada(ModeloImutavel):
    """A confirmação valeu, agora ou antes. Versão: v1.

    O que mostrar sai de ``agora``, não do recibo. ``ajustes_a_mao`` só traz o que ainda vale: numa
    pausa, os itens pausados agora; numa volta, os disponíveis agora. Cada app da lista confirmada
    recebe os mesmos itens; sem app ou sem item, a tupla é vazia.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["aplicado"], classe(ClasseDeDado.PUBLICA)] = "aplicado"
    recibo: Annotated[ReciboDaAlteracao, classe(ClasseDeDado.INTERNA)]
    agora: Annotated[
        tuple[ItemAgora, ...],
        Field(min_length=1, max_length=LIMITE_DE_IDS),
        classe(ClasseDeDado.PUBLICA),
    ]
    ajustes_a_mao: Annotated[
        tuple[AjusteAMao, ...], Field(max_length=LIMITE_DE_APPS), classe(ClasseDeDado.PUBLICA)
    ]
    repetido: Annotated[bool, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        ids = [i.item for i in self.agora]
        _sem_repetir(ids)
        _sem_repetir([a.app.id for a in self.ajustes_a_mao])
        if set(ids) != set(self.recibo.itens):
            raise ValueError("o estado não é o dos itens do recibo")
        pausar = self.recibo.acao is AcaoDeDisponibilidade.PAUSAR
        alvo = SituacaoAqui.PAUSADO if pausar else SituacaoAqui.DISPONIVEL
        pendentes = {i.item for i in self.agora if i.situacao is alvo}
        if any(set(a.itens) != pendentes for a in self.ajustes_a_mao):
            raise ValueError("ajuste no app que não corresponde ao que vale aqui")
        if not self.repetido:
            pausados = {i.item for i in self.agora if i.situacao is SituacaoAqui.PAUSADO}
            if pausados != (set(ids) if pausar else set()):
                raise ValueError("estado incompatível com o que acabou de ser aplicado")
        return self


class MotivoDaRecusaDaAlteracao(StrEnum):
    """Por que nada mudou. Versão: v1. Conferidos nesta ordem.

    - ``nao_autorizado``: a pessoa não é titular nem gerente com acesso atual à loja, ou o crachá
      dela é só de outra marca. Conta e loja
      alheias dão a mesma resposta.
    - ``nao_encontrada``: não há essa lista neste escopo, ou ela é de outra pessoa.
    - ``comando_divergente``: ação, itens ou versão diferentes dos da lista, ou validade maior.
    - ``revisao_obsoleta``: a pessoa já recebeu outra lista neste escopo.
    - ``lista_nao_mostrada``: "sim" para uma lista cujo envio não estava efetivado quando a pessoa
      respondeu. Enfileirado, recusado ou de resultado desconhecido não conta.
    - ``vencida``: passou de ``valida_ate``.
    - ``versao_obsoleta``: as pausas do escopo mudaram desde que a lista foi montada.
    - ``configuracao_ausente``: a loja não publicou a validade da lista ou os apps em que vende.
    - ``sem_catalogo``: o escopo não tem catálogo publicado.
    - ``item_desconhecido``: id que não está no catálogo, nem pausado.

    Os três últimos são de ``propor``; os seis do meio, de ``confirmar``.
    """

    NAO_AUTORIZADO = "nao_autorizado"
    NAO_ENCONTRADA = "nao_encontrada"
    COMANDO_DIVERGENTE = "comando_divergente"
    REVISAO_OBSOLETA = "revisao_obsoleta"
    LISTA_NAO_MOSTRADA = "lista_nao_mostrada"
    VENCIDA = "vencida"
    VERSAO_OBSOLETA = "versao_obsoleta"
    CONFIGURACAO_AUSENTE = "configuracao_ausente"
    SEM_CATALOGO = "sem_catalogo"
    ITEM_DESCONHECIDO = "item_desconhecido"


class AlteracaoNegada(ModeloImutavel):
    """Nada mudou. Versão: v1. ``itens``: os desconhecidos, só com ``item_desconhecido``."""

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["negado"], classe(ClasseDeDado.PUBLICA)] = "negado"
    motivo: Annotated[MotivoDaRecusaDaAlteracao, classe(ClasseDeDado.INTERNA)]
    itens: Annotated[
        tuple[IdOpaco, ...],
        Field(max_length=LIMITE_DE_IDS, repr=False),  # id proposto pelo modelo
        classe(ClasseDeDado.INTERNA),
    ] = ()

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        if self.itens and self.motivo is not MotivoDaRecusaDaAlteracao.ITEM_DESCONHECIDO:
            raise ValueError("itens só existem com item_desconhecido")
        return self


# ---------------------------------------------------------------------------------------------
# Portas
# ---------------------------------------------------------------------------------------------


@runtime_checkable
class ComandosDeDisponibilidade(Protocol):
    """Mudanças nas pausas. Nunca é entregue ao agente (ADR-88). Versão: v1.

    Quem implementa a porta abre e confirma a transação curta de cada chamada (ADR-82): pausas,
    lista, recibo e auditoria entram juntos, ou nada entra.
    """

    def propor(self, pedido: PedidoDeAlteracao) -> RevisaoProposta | AlteracaoNegada:
        """Monta e grava a lista a confirmar. Não muda disponibilidade.

        1. A lista nova substitui a pendente da mesma pessoa no mesmo escopo: há no máximo uma.
        2. A mesma chave com o mesmo pedido devolve a mesma lista, com ``repetido``, sem criar nem
           ressuscitar outra. O acesso atual é conferido antes.
        3. Item pausado que saiu do catálogo ainda se pode voltar.

        Levanta ``ChaveDePropostaReutilizada``.
        """
        ...

    def confirmar(self, comando: ComandoDeDisponibilidade) -> AlteracaoAplicada | AlteracaoNegada:
        """Confere tudo no estado atual e aplica a lista inteira, ou nada.

        1. **Atômico.** Só aplica se a versão das pausas ainda é ``versao_esperada``.
        2. **Repetição.** Lista já aplicada devolve o recibo original e o estado de agora, com
           ``repetido``, mesmo depois da validade e por qualquer ``via``; nada é reaplicado. O
           acesso atual é conferido antes.
        3. Negativa não muda nada; os motivos seguem a ordem de ``MotivoDaRecusaDaAlteracao``.
        4. Pausado sai como esgotado em toda consulta do catálogo, e continua assim depois de nova
           publicação ou de voltar versão. Só ``voltar`` remove a pausa, e só dos itens da lista.
        5. Com ``via`` ``sim``, o envio da lista tem de estar efetivado antes de ``dita_em``. Como
           a implementação sabe do envio é problema dela.
        """
        ...


@runtime_checkable
class ConsultaDeDisponibilidade(Protocol):
    """Leitura das pausas e das listas. Só leitura (ADR-88). Versão: v1.

    Quem chama já conferiu a identidade; conta e escopo vêm do servidor.
    """

    def pausas(self, escopo: EscopoDoCatalogo) -> PausasDaLoja:
        """O que está pausado agora. Escopo sem pausa nenhuma tem versão 0 e lista vazia."""
        ...

    def pendentes(self, conta: TenantContext, pessoa: str) -> Sequence[RevisaoDaAlteracao]:
        """As listas da pessoa não aplicadas, não substituídas e não vencidas: uma por escopo.

        ``confirmar`` ainda pode negá-las (acesso, versão das pausas, envio não efetivado). O "sim"
        só se tenta quando há exatamente uma; com duas ou nenhuma, pergunta-se (ADR-128).
        """
        ...

    def ultima_aplicada(self, conta: TenantContext, pessoa: str) -> ReciboDaAlteracao | None:
        """O recibo mais recente da pessoa: é o que um "sim" repetido mostra, sem reenviar."""
        ...
