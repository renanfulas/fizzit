"""Entrada por leitura (C0.20; ADR-110). Regra pura, sem banco nem rede.

O canal é lido pela porta `contracts.leitura.LeitorDeConversas`; aqui ficam os limites, os tipos
que passam de uma etapa para a outra (`Varredura`, `Listagem`, `PlanoDeLeitura`, `LeituraFeita`) e
as regras que decidem o que uma mensagem lida vira. Nenhum `repr` mostra id de mensagem, conversa
nem conteúdo.
"""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from contracts.canal import CanalRef, ConversaNoCanal
from contracts.leitura import AutorDaMensagem, ConversaLida, Encerramento, MensagemLida
from core.entrada.dominio.envelope import MAXIMO_NAMESPACE
from core.entrada.dominio.retencao import RETENCAO_MINIMA_DAS_TRILHAS

_SEPARADOR = b"\x1f"
_VERSAO_DO_CORPO = b"fizzit/entrada/leitura/v1"


@dataclass(frozen=True)
class LimitesDaLeitura:
    """Limites da leitura de um canal. Os padrões servem a uma varredura por minuto.

    - `folga`: quanto cada varredura volta atrás da marca. Uma alteração pode ficar visível com
      hora anterior à marca; a repetição é absorvida pela deduplicação.
    - `prazo_da_varredura`: sem rodada completa há mais que isso, alerta `varredura_parada`.
    - `prazo_de_espera`: cliente que espera resposta há mais que isso gera `espera_vencida`, uma
      vez por espera.
    - `repetir_alerta`: intervalo mínimo para repetir `varredura_parada` e `relogio_adiantado`
      (por canal) e `colisao` (por conversa).
    - `frescor`: mensagem escrita há mais que isso entra marcada como atrasada.
    - `idade_maxima`: mensagem escrita há mais que isso e ainda sem registro é histórico, e não vira
      envelope. É o que deixa a retenção apagar o registro de mensagem antiga (ADR-129): por isso
      fica abaixo do prazo mínimo dela.
    - `adiantamento_tolerado`: mensagem de cliente com hora à nossa frente por mais que isso gera
      `relogio_adiantado`; o envio trata entrada no futuro como janela fechada.
    - `falhas_da_conversa`: leituras seguidas com falha até o alerta `leitura_falhou`.
    - `conversas_por_rodada` e `duracao_da_rodada`: no primeiro que vencer, a rodada para de ler; o
      que faltou fica devido e é lido antes de tudo na rodada seguinte.
    - `repescagem_por_rodada`: conversas que já alertaram `leitura_falhou` relidas por rodada, em
      rodízio, depois das outras.
    - `paginas_por_listagem`: acima disso a listagem conta como falha (a marca não avança).
    - `paginas_por_conversa`: acima disso a leitura para, com alerta: o que está mais atrás não é
      lido.
    """

    folga: timedelta = timedelta(minutes=5)
    prazo_da_varredura: timedelta = timedelta(minutes=5)
    prazo_de_espera: timedelta = timedelta(minutes=5)
    repetir_alerta: timedelta = timedelta(hours=1)
    frescor: timedelta = timedelta(minutes=10)
    idade_maxima: timedelta = timedelta(days=30)
    adiantamento_tolerado: timedelta = timedelta(seconds=5)
    duracao_da_rodada: timedelta = timedelta(seconds=45)
    falhas_da_conversa: int = 3
    conversas_por_rodada: int = 200
    repescagem_por_rodada: int = 20
    paginas_por_listagem: int = 200
    paginas_por_conversa: int = 10

    def __post_init__(self) -> None:
        for nome, valor in vars(self).items():
            if isinstance(valor, timedelta):
                if valor <= timedelta(0):
                    raise ValueError(f"{nome} precisa ser uma duração positiva")
            elif isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
                raise ValueError(f"{nome} precisa ser inteiro ou duração positiva")
        if self.idade_maxima > RETENCAO_MINIMA_DAS_TRILHAS / 2:
            raise ValueError("idade_maxima precisa ficar bem abaixo da retenção mínima do evento")


@dataclass(frozen=True)
class Varredura:
    """Uma rodada que começa: o canal, o ponto de partida dele, de quando listar e a rodada que ela
    pretende gravar."""

    canal: CanalRef
    partida: datetime
    desde: datetime
    rodada: int


@dataclass(frozen=True, repr=False)
class Listagem:
    """O que as duas listagens do canal devolveram.

    - `topo`: o maior `alterada_em` da primeira página de alteradas, a marca seguinte; `None` se
      nada mudou ou se ela falhou.
    - `alteradas_completas` e `espera_completa`: a listagem chegou ao fim sem falha. Sem a primeira
      a marca não avança; sem uma das duas a rodada não conta como completa. As conversas que
      vieram antes da falha são lidas do mesmo jeito.
    """

    varredura: Varredura
    alteradas: tuple[ConversaLida, ...] = ()
    em_espera: tuple[ConversaLida, ...] = ()
    topo: datetime | None = None
    alteradas_completas: bool = False
    espera_completa: bool = False

    @property
    def completa(self) -> bool:
        return self.alteradas_completas and self.espera_completa

    def __repr__(self) -> str:
        return (
            f"Listagem(alteradas={len(self.alteradas)}, em_espera={len(self.em_espera)}, "
            f"completa={self.completa})"
        )

    __str__ = __repr__


@dataclass(frozen=True, repr=False)
class Alvo:
    """Conversa a ler. `ate`: id da última mensagem já tratada; a leitura volta até a página que a
    contém. `None` na conversa que nunca foi lida: volta até o ponto de partida. `releitura`: a
    exigência de releitura que já existia no plano, a única que esta leitura cumpre. `sinal` é o
    último `SinalDoAtendente` já aplicado, e `sinal_cifrado`, como ele estava gravado no plano."""

    conversa: ConversaNoCanal
    ate: str | None = None
    releitura: datetime | None = None
    sinal: str | None = None
    sinal_cifrado: bytes | None = None

    def __repr__(self) -> str:
        return "Alvo(<oculto>)"

    __str__ = __repr__


@dataclass(frozen=True, repr=False)
class PlanoDeLeitura:
    """Quais conversas ler, em ordem. `partida`: mensagem escrita antes dela é histórico.
    `planejado_em` é a hora do banco antes da leitura.

    `listagem` é a da varredura; `None` na leitura acordada por um aviso, que não mexe na marca nem
    no que está devido. `sobras` não cabem na rodada. `recusadas`: ids gravados que o contrato hoje
    recusa, que podem ter dado pessoal; não se leem, e `gravar` anota a falha de cada um."""

    canal: CanalRef
    partida: datetime
    planejado_em: datetime
    alvos: tuple[Alvo, ...]
    sobras: tuple[Alvo, ...] = ()
    listagem: Listagem | None = None
    recusadas: tuple[str, ...] = ()

    def __repr__(self) -> str:
        return (
            f"PlanoDeLeitura(alvos={len(self.alvos)}, sobras={len(self.sobras)}, "
            f"varredura={self.listagem is not None})"
        )

    __str__ = __repr__


class Desfecho(StrEnum):
    """Como terminou a leitura de uma conversa.

    - `lida`: contínua da mais nova até a última já tratada, ou até onde a conta é atendida. A
      conversa nunca lida segue até achar quem a atende ou até o começo (`mostra_quem_atende`).
    - `truncada`: passou de `paginas_por_conversa` sem chegar lá. O que veio vale, com alerta.
    - `falhou`: nada dela vale; fica devida. Nada se grava de uma leitura com buraco: o envio seria
      recusado de qualquer jeito, porque a última vista não teria avançado.
    - `inexistente`: o provedor diz que ela não existe neste canal. Não há o que reler; se um
      cliente esperar nela, quem alerta é a lista de espera.
    """

    LIDA = "lida"
    TRUNCADA = "truncada"
    FALHOU = "falhou"
    INEXISTENTE = "inexistente"


@dataclass(frozen=True, repr=False)
class LeituraDaConversa:
    """Uma conversa lida, da mensagem mais nova para a mais antiga; vazia se não foi lida.

    Nos `encerramentos`, `mais_novas` conta sobre `mensagens` inteira, não sobre uma página."""

    conversa: ConversaNoCanal
    desfecho: Desfecho
    mensagens: tuple[MensagemLida, ...] = ()
    encerramentos: tuple[Encerramento, ...] = ()

    def __repr__(self) -> str:
        return f"LeituraDaConversa({self.desfecho.value}, mensagens={len(self.mensagens)})"

    __str__ = __repr__


@dataclass(frozen=True, repr=False)
class LeituraFeita:
    """O que saiu da rede, pronto para gravar numa transação curta. `sobras`: não foram lidas."""

    plano: PlanoDeLeitura
    conversas: tuple[LeituraDaConversa, ...]
    sobras: tuple[Alvo, ...] = field(default=())

    def __repr__(self) -> str:
        return f"LeituraFeita(conversas={len(self.conversas)}, sobras={len(self.sobras)})"

    __str__ = __repr__


@dataclass(frozen=True)
class ResultadoDaLeitura:
    """O que a gravação fez, só com contagens (pode ir a métrica).

    - `mensagens`: mensagens de cliente que entraram agora.
    - `completa`: tudo foi lido e gravado. Num aviso, `False` não perde nada: a varredura relê.
    - `superada`: outra rodada do mesmo canal gravou antes; esta foi descartada inteira.
    """

    mensagens: int = 0
    completa: bool = False
    superada: bool = False


def namespace_da_leitura(canal_id: str) -> str:
    """Namespace da deduplicação das mensagens lidas do canal.

    O id da mensagem só é único dentro do canal lido."""
    return _namespace("leitura", canal_id)


def namespace_do_atendente(canal_id: str) -> str:
    """Namespace dos registros do atendente já vistos no canal (ADR-115), separado do das mensagens
    do cliente."""
    return _namespace("atendente", canal_id)


def _namespace(prefixo: str, canal_id: str) -> str:
    """Id de canal que não cabe com o prefixo entra pelo resumo, com outro prefixo, para nunca
    coincidir com o de outro canal."""
    direto = f"{prefixo}:{canal_id}"
    if len(direto) <= MAXIMO_NAMESPACE:
        return direto
    return f"{prefixo}-sha256:" + hashlib.sha256(canal_id.encode()).hexdigest()


def id_do_registro(conversa: str, marca: str) -> str:
    """Id de um registro do atendente na deduplicação. Leva a conversa: o provedor pode repetir o
    id de um registro em outra, e o da segunda não pode contar como já visto."""
    return _SEPARADOR.decode().join((conversa, marca))


def versao_do_registro(conversa: str, marca: str, escrita_em: datetime | None) -> str:
    """O registro com a hora em que a mensagem foi escrita, em segundos. O provedor reinstalado ou
    voltando a um backup reemite ids: o mesmo id com outra hora é outra mensagem. O encerramento não
    tem hora, e a versão é o próprio id."""
    ident = id_do_registro(conversa, marca)
    if escrita_em is None:
        return ident
    hora = escrita_em.astimezone(UTC).replace(microsecond=0).isoformat()
    return _SEPARADOR.decode().join((ident, hora))


def corpo_canonico(conversa: str, mensagem: MensagemLida) -> bytes:
    """O que identifica a mensagem lida, para notar um id reaproveitado (alerta `colisao`).

    Só campos que o provedor nunca muda: conversa, id e hora em que foi escrita, em segundos. Texto,
    mídia, contato e remetente ficam de fora: o provedor os altera sozinho (edição, contatos
    unidos), e cada releitura daria um alerta falso."""
    escrita_em = mensagem.escrita_em.astimezone(UTC).replace(microsecond=0)
    return _SEPARADOR.join(
        (
            _VERSAO_DO_CORPO,
            conversa.encode(),
            mensagem.id.encode(),
            escrita_em.isoformat().encode(),
        )
    )


def alcancou(pagina: Sequence[MensagemLida], alvo: Alvo, partida: datetime) -> bool:
    """A página já chegou ao que está tratado: não é preciso pedir a seguinte.

    Quem prova é a última mensagem tratada, nunca a hora: mensagem entregue com atraso tem hora
    antiga e pode estar na frente de outra ainda não lida. A hora só vale na conversa nunca lida,
    para não percorrer o histórico; a de humano não conta, porque a resposta dada pelo celular pode
    ser registrada bem depois de escrita (`contracts.leitura`, "Ordem")."""
    if alvo.ate is not None:
        return any(m.id == alvo.ate for m in pagina)
    return any(m.escrita_em < partida for m in pagina if m.autor is not AutorDaMensagem.HUMANO)


def mostra_quem_atende(
    mensagens: Sequence[MensagemLida], encerramentos: Sequence[Encerramento]
) -> bool:
    """A página tem um sinal do atendente. A conversa nunca lida é percorrida até ele: o atendente
    do histórico, atrás da primeira página, também cala o bot (ADR-115)."""
    return bool(encerramentos) or any(m.autor is AutorDaMensagem.HUMANO for m in mensagens)


@dataclass(frozen=True, repr=False)
class MensagemDoCliente:
    """Mensagem de cliente a gravar. `respondida`: depois dela um humano respondeu ou encerrou o
    atendimento, então ela entra no histórico e não na fila do bot."""

    lida: MensagemLida
    respondida: bool

    def __repr__(self) -> str:
        return f"MensagemDoCliente(respondida={self.respondida})"

    __str__ = __repr__


def do_cliente(
    mensagens: Sequence[MensagemLida],
    partida: datetime,
    encerramentos: Sequence[Encerramento] = (),
) -> list[MensagemDoCliente]:
    """As mensagens de cliente que contam, da mais antiga para a mais nova.

    `mensagens` vem da mais nova para a mais antiga, na ordem em que o provedor as registrou.
    Histórico (escrito antes de `partida`) e repetida entre páginas ficam de fora.

    Só responde a um cliente o humano que foi registrado **e** escreveu depois dele. A resposta dada
    pelo celular pode ser registrada atrasada, atrás de uma mensagem que ele não viu: tratá-la como
    resposta deixaria o cliente sem resposta e sem alerta. Mensagem do bot não conta: ela pode ter
    sido escrita sem ver a do cliente.

    O encerramento fecha tudo o que foi registrado antes dele, sem olhar a hora: quem encerrou via a
    conversa inteira no provedor."""
    encerrado_a_partir_de = min((e.mais_novas for e in encerramentos), default=len(mensagens))
    humano_ate: datetime | None = None
    vistas: set[str] = set()
    saida: list[MensagemDoCliente] = []
    for posicao, mensagem in enumerate(mensagens):
        if mensagem.autor is AutorDaMensagem.HUMANO:
            humano_ate = max(humano_ate or mensagem.escrita_em, mensagem.escrita_em)
        elif (
            mensagem.autor is AutorDaMensagem.CLIENTE
            and mensagem.escrita_em >= partida
            and mensagem.id not in vistas
        ):
            vistas.add(mensagem.id)
            respondida = posicao >= encerrado_a_partir_de or (
                humano_ate is not None and humano_ate >= mensagem.escrita_em
            )
            saida.append(MensagemDoCliente(mensagem, respondida))
    saida.reverse()
    return saida


def nao_vista_desde(
    leitura: LeituraDaConversa, lidas: Sequence[MensagemDoCliente]
) -> datetime | None:
    """Desde quando espera a mensagem de cliente que o último humano não viu, embora ele tenha sido
    registrado depois dela; `None` se não há.

    É a resposta do celular registrada atrasada. O provedor dá a espera por encerrada, então a lista
    dele não alerta. `lidas` é o que `do_cliente` devolve para a mesma leitura.

    A resposta do bot registrada depois da pergunta não a desconta, porque não prova que ele a viu:
    o turno responde um lote, a pergunta pode chegar entre a conferência e o envio, e a entrega pode
    falhar. O custo é um alerta à toa (#220)."""
    humana = next(
        (n for n, m in enumerate(leitura.mensagens) if m.autor is AutorDaMensagem.HUMANO), None
    )
    if humana is None:
        return None
    atras = {m.id for m in leitura.mensagens[humana:]}
    return min(
        (m.lida.escrita_em for m in lidas if not m.respondida and m.lida.id in atras),
        default=None,
    )


@dataclass(frozen=True, repr=False)
class SinalDoAtendente:
    """Um registro que diz quem atende a conversa (ADR-115): um humano escreveu, e ela é dele, ou
    encerrou o atendimento, e ela volta ao bot. `marca` reconhece o registro entre leituras; leva o
    id dele, que é dado pessoal."""

    encerrou: bool
    marca: str

    def __repr__(self) -> str:
        return f"SinalDoAtendente(encerrou={self.encerrou})"

    __str__ = __repr__


def _do_humano(mensagem: MensagemLida) -> SinalDoAtendente:
    return SinalDoAtendente(encerrou=False, marca=f"mensagem:{mensagem.id}")


def _do_encerramento(encerramento: Encerramento) -> SinalDoAtendente:
    return SinalDoAtendente(encerrou=True, marca=f"encerramento:{encerramento.id}")


def registros_do_atendente(leitura: LeituraDaConversa) -> dict[str, datetime | None]:
    """Cada mensagem de humano e cada encerramento do trecho lido, pela marca, com a hora em que a
    mensagem foi escrita (o encerramento não tem hora). O que vem em duas páginas conta uma vez."""
    registros: dict[str, datetime | None] = {
        _do_humano(m).marca: m.escrita_em
        for m in leitura.mensagens
        if m.autor is AutorDaMensagem.HUMANO
    }
    registros.update({_do_encerramento(e).marca: None for e in leitura.encerramentos})
    return registros


def troca_do_atendente(
    leitura: LeituraDaConversa, vistas: Collection[str]
) -> SinalDoAtendente | None:
    """A troca de controle que a leitura pede, ou `None`. `vistas`: marcas dos registros que o core
    já viu. Cada um vale uma vez: o provedor deixa de mostrar um encerramento (ou uma mensagem) e o
    registro anterior volta a ser o último, sem ter acontecido nada.

    A conversa passa ao humano por qualquer mensagem dele ainda não vista e que nenhum encerramento
    do trecho fecha, mesmo que não seja a mais nova: a resposta do celular chega fora de ordem.
    Volta ao bot só pelo encerramento ainda não visto que é o último sinal."""
    fechadas_de = min((e.mais_novas for e in leitura.encerramentos), default=len(leitura.mensagens))
    for mensagem in leitura.mensagens[:fechadas_de]:
        if mensagem.autor is AutorDaMensagem.HUMANO and _do_humano(mensagem).marca not in vistas:
            return _do_humano(mensagem)
    sinal = sinal_do_atendente(leitura)
    return None if sinal is None or sinal.marca in vistas else sinal


def sinal_do_atendente(leitura: LeituraDaConversa) -> SinalDoAtendente | None:
    """O último sinal do trecho lido, na ordem do provedor; `None` se não há nenhum.

    A mensagem do humano conta mesmo que tenha sido escrita antes do ponto de partida: na dúvida, o
    bot não fala por cima de quem já atendia. Pela mesma razão, a leitura truncada que não achou
    sinal deixa a conversa com o humano: ele pode estar no trecho não lido."""
    humana = next(
        (
            (posicao, m)
            for posicao, m in enumerate(leitura.mensagens)
            if m.autor is AutorDaMensagem.HUMANO
        ),
        None,
    )
    encerramento = min(leitura.encerramentos, key=lambda e: e.mais_novas, default=None)
    if encerramento is not None and (humana is None or encerramento.mais_novas <= humana[0]):
        return _do_encerramento(encerramento)
    if humana is not None:
        return _do_humano(humana[1])
    if leitura.desfecho is Desfecho.TRUNCADA:
        mais_nova = leitura.mensagens[0].id if leitura.mensagens else ""
        return SinalDoAtendente(encerrou=False, marca=f"truncada:{mais_nova}")
    return None


def espera_que_conta(conversa: ConversaLida, partida: datetime) -> datetime | None:
    """Desde quando o cliente espera, ou `None` se ninguém espera ou se é histórico.

    Conversa parada desde antes de `partida` é histórico. Se ela mudou depois, conta, mesmo que a
    espera tenha começado antes."""
    desde = conversa.esperando_desde
    if desde is None or max(desde, conversa.alterada_em) < partida:
        return None
    return desde
