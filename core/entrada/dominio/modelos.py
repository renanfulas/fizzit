"""Tipos da admissão pré-conta e da quarentena (ADR-57, ADR-71). Regra pura, sem banco.

Nenhum `repr` mostra corpo, credencial ou cifrado: o objeto pode parar num log ou num traceback.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import ClassVar, Literal, Protocol

from contracts.rotas import OrigemAutenticada, RotaResolvida
from core.entrada.dominio.conta import PREFIXO_DA_QUARENTENA

MotivoDeRecusa = Literal[
    "tamanho",
    "invalida",
    "nao_autenticada",
    "taxa_origem",
    "taxa_celula",
    "backlog_origem",
    "backlog_celula",
    "interpretacao",
    "taxa_namespace",
    "taxa_conta",
    "backlog_namespace",
    "backlog_conta",
    "quarentena_indisponivel",
]
"""Por que a entrada não foi aceita; nada foi persistido e não há ACK.

`interpretacao`: o interpretador do conector falhou no **reprocesso** de um item `interpretacao`
(já na quarentena da conta); a cópia fica e nada mais é gravado. Na borda e no reprocesso de um
item `sem_rota` (issue #88, B1), a mensagem que a interpretação recusa vira item de quarentena na
própria conta (`EmQuarentena(motivo="interpretacao")`, ADR-100); só quando a cópia não persiste
ela é recusada, por um dos motivos abaixo, sempre com o alerta agregado `interpretacao`:

- `taxa_namespace` e `taxa_conta`: a taxa de itens de interpretação do namespace ou da conta, na
  janela da entrada, se esgotou (429);
- `backlog_namespace` (429) e `backlog_conta` (503): o backlog de itens de interpretação do
  namespace ou da conta está cheio;
- `quarentena_indisponivel` (503): a conta não tem limites de quarentena configurados ou a
  gravação da cópia falhou no banco.

Os cinco são por conta e por namespace, separados do orçamento da célula (ADR-06, ADR-71). A cota
da origem consumida na borda não é devolvida (a repetição do provedor conta contra ela).
"""

MotivoDeAlerta = Literal[
    "tamanho",
    "invalida",
    "nao_autenticada",
    "taxa_origem",
    "taxa_celula",
    "backlog_origem",
    "backlog_celula",
    "interpretacao",
    "interpretacao_lenta",
    "taxa_namespace",
    "taxa_conta",
    "backlog_namespace",
    "backlog_conta",
    "quarentena_indisponivel",
    "quarentena",
    "descarte",
    "colisao",
    "conteudo_divergente",
]
"""Motivos dos alertas agregados por `(motivo, origem)`.

`colisao`: o mesmo `(namespace, id_evento)` chegou de novo com conteúdo diferente (a premissa de
id único por namespace falhou ou a origem reusa ids); o repetido não entra. `conteudo_divergente`:
o cifrado da quarentena não abre ou não é da linha em que estava; o item não é reprocessado.
`interpretacao`: o interpretador falhou (cliente sem resposta, critério 6), tenha a cópia na
quarentena da conta persistido ou não; quando não persistiu, sai junto o motivo da recusa
(`taxa_*`, `backlog_*` ou `quarentena_indisponivel`). `interpretacao_lenta`:
com a transação aberta, a chamada ao interpretador passou de
`contracts.interpretacao.TEMPO_LIMITE_DO_INTERPRETADOR`, ou a entrega inteira à conta
(interpretador e gravação do envelope) passou de `LimitesDaEntrada.teto_da_interpretacao` (A4).
"""

_VERSAO_MAXIMA_DO_INDICE = 0xFFFF


@dataclass(frozen=True)
class VersoesDoIndice:
    """Versões vivas do índice cego do id do evento; a primeira é a de escrita (ADR-98).

    A deduplicação consulta todas. Rotação em dois passos: todos os processos com `(1, 2)`
    (escreve `v1`, consulta as duas), depois `(2, 1)`; a `1` só sai quando nenhuma linha a usa.
    """

    versoes: tuple[int, ...] = (1,)

    def __post_init__(self) -> None:
        if type(self.versoes) is not tuple or not self.versoes:
            raise ValueError("versoes precisa ser tupla não vazia")
        for versao in self.versoes:
            if isinstance(versao, bool) or not isinstance(versao, int):
                raise ValueError("versão do índice precisa ser inteiro")
            if not 1 <= versao <= _VERSAO_MAXIMA_DO_INDICE:
                raise ValueError(f"versão do índice vai de 1 a {_VERSAO_MAXIMA_DO_INDICE}")
        if len(set(self.versoes)) != len(self.versoes):
            raise ValueError("versão do índice repetida")

    @property
    def escrita(self) -> int:
        return self.versoes[0]


MotivoDaQuarentena = Literal["sem_rota", "interpretacao"]
"""De onde veio o item da quarentena (coluna `motivo`, ADR-100).

`sem_rota`: entrada sem conta conhecida, sob a pseudo-conta `quarentena-<celula>` (ADR-57, ADR-97).
`interpretacao`: mensagem com rota que o interpretador do conector recusou, guardada na própria
conta com a chave dela; só reaproveita a tabela e o serviço, não é a quarentena da ADR-57.
"""

MODULO_DO_ALERTA = "entrada"
"""Módulo dos alertas duráveis da entrada (`core.efeitos.api.registrar_alerta`, #72)."""


class MotivoDoAlertaDuravel(StrEnum):
    """Catálogo dos alertas duráveis da entrada (sem corpo nem id do evento; referência ao item).

    `interpretacao`: item de quarentena gravado na conta (cliente sem resposta, critério 6).
    `descarte`: item da quarentena da conta apagado no vencimento, sem conteúdo.
    `colisao`: o mesmo evento chegou de novo com outro conteúdo e o item guardado na quarentena da
    conta é o de referência; o corpo novo **não** é gravado (issue #88, B4). Na leitura, a
    referência é a conversa.

    Da entrada por leitura (ADR-110), com referência à conversa ou, em `varredura_parada`, ao canal:

    `varredura_parada`: nenhuma varredura completa dentro do prazo; mensagem nova pode não entrar.
    `leitura_falhou`: a conversa não se deixa ler, ou não foi lida até onde precisava.
    `espera_vencida`: cliente sem resposta há mais que o prazo, mesmo que nada dele tenha entrado.
    `relogio_adiantado`: o provedor marca mensagem no nosso futuro, e a resposta pode ser recusada
    como fora da janela; alerta da conta, sem referência.
    """

    INTERPRETACAO = "interpretacao"
    DESCARTE = "descarte"
    COLISAO = "colisao"
    VARREDURA_PARADA = "varredura_parada"
    LEITURA_FALHOU = "leitura_falhou"
    ESPERA_VENCIDA = "espera_vencida"
    RELOGIO_ADIANTADO = "relogio_adiantado"


MOTIVOS_DE_CELULA: frozenset[str] = frozenset(
    {"tamanho", "invalida", "nao_autenticada", "taxa_celula", "backlog_celula"}
)
"""Motivos cujo alerta não leva origem: da célula ou anteriores à autenticação."""


@dataclass(frozen=True, repr=False)
class RequisicaoDeEntrada:
    """O que chegou na borda, antes de qualquer conferência.

    `namespace` e `conexao` são o que a requisição alega; `id_evento` é o id que a origem dá ao
    evento (o id da mensagem no Chatwoot, por exemplo), nunca o id original da Meta (ADR-96).
    `repr` não mostra nenhum campo: nem corpo e credencial, nem os alegados, que podem ser enormes
    ou hostis.
    """

    namespace: str
    conexao: str
    id_evento: str
    corpo: bytes
    credencial: bytes

    def __post_init__(self) -> None:
        for nome in ("namespace", "conexao", "id_evento"):
            if not isinstance(getattr(self, nome), str):
                raise TypeError(f"{nome} precisa ser str")
        for nome in ("corpo", "credencial"):
            if not isinstance(getattr(self, nome), bytes):
                raise TypeError(f"{nome} precisa ser bytes")

    def __repr__(self) -> str:
        return "RequisicaoDeEntrada(<oculta>)"

    __str__ = __repr__


MAXIMO_CREDENCIAL = 4096
"""Bytes da credencial; acima disso, `Recusada("tamanho")` antes de autenticar."""


@dataclass(frozen=True, repr=False)
class EventoAutenticado:
    """O que o `Autenticador` garante: a origem e o id do evento cobertos pela credencial.

    `id_evento` é o único id que a deduplicação usa; o `RequisicaoDeEntrada.id_evento` alegado
    nunca é usado depois da autenticação. `repr` sem o id do evento.
    """

    origem: OrigemAutenticada
    id_evento: str

    def __repr__(self) -> str:
        return "EventoAutenticado(<oculto>)"

    __str__ = __repr__


class Autenticador(Protocol):
    """Confere a credencial da requisição com o segredo do namespace (ADR-71).

    Devolve `EventoAutenticado` ou `None`. Só o que voltar exatamente como `EventoAutenticado`, com
    `OrigemAutenticada` exata e id do evento no formato, é aceito.

    Premissas que a implementação garante:

    - O `id_evento` devolvido está coberto pela credencial: faz parte do que a assinatura cobre, ou
      é lido do corpo assinado. Um id alegado fora do que a credencial cobre (cabeçalho solto, por
      exemplo) não pode ser devolvido: senão, quem repete uma requisição válida trocando o id
      admite o mesmo evento outra vez.
    - O id do evento é único no namespace: o id da mensagem por instalação do Chatwoot, por
      exemplo (nunca o id original da Meta, ADR-96). A deduplicação é por `(namespace, id_evento)`;
      o mesmo par com conteúdo diferente não entra e gera o alerta agregado `colisao`.
    """

    def autenticar(self, requisicao: RequisicaoDeEntrada) -> EventoAutenticado | None: ...


class CifraDaQuarentena(Protocol):
    """Cifra com a chave dedicada da quarentena da célula (exceção restrita da ADR-57 à ADR-11)."""

    def cifrar(self, dado: bytes) -> bytes: ...

    def decifrar(self, dado: bytes) -> bytes: ...


def _inteiro_positivo(nome: str, valor: object) -> None:
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
        raise ValueError(f"{nome} precisa ser inteiro positivo")


def _duracao_positiva(nome: str, valor: object) -> None:
    if not isinstance(valor, timedelta) or valor <= timedelta(0):
        raise ValueError(f"{nome} precisa ser uma duração positiva")


@dataclass(frozen=True)
class LimitesDaQuarentenaDaConta:
    """Limites da quarentena de interpretação de uma conta (ADR-100, ADR-06, ADR-71, ADR-49).

    Configurados por conta, fora do orçamento da célula, para que uma conta não esgote a
    quarentena das outras:

    - `backlog_por_conta` e `backlog_por_namespace`: itens `interpretacao` guardados na conta, no
      todo e por namespace da origem;
    - `taxa_por_conta` e `taxa_por_namespace`: itens novos por janela da entrada
      (`LimitesDaEntrada.janela`), em memória por processo como as outras cotas;
    - `retencao`: prazo do item desde a chegada; precisa cobrir o tempo de corrigir o conector
      (ADR-49, ADR-39). O prazo curto da quarentena sem conta (`LimitesDaEntrada.retencao`, ADR-57
      e ADR-97) não vale aqui. O prazo é fixado na gravação: mudar a configuração não muda o
      `expira_em` de item já guardado.
    """

    backlog_por_conta: int
    backlog_por_namespace: int
    taxa_por_conta: int
    taxa_por_namespace: int
    retencao: timedelta

    def __post_init__(self) -> None:
        for nome in (
            "backlog_por_conta",
            "backlog_por_namespace",
            "taxa_por_conta",
            "taxa_por_namespace",
        ):
            _inteiro_positivo(nome, getattr(self, nome))
        _duracao_positiva("retencao", self.retencao)


@dataclass(frozen=True)
class LimitesDaEntrada:
    """Limites finitos da entrada antes da conta (ADR-71).

    - `tamanho_maximo`: bytes do corpo; acima disso, `Recusada("tamanho")` antes de autenticar.
    - `taxa_por_origem` e `taxa_por_celula`: eventos aceitos por `janela` (janela fixa, alinhada à
      época UTC); recusa não consome cota.
    - `backlog_por_origem` e `backlog_por_celula`: itens na quarentena.
    - `retencao`: prazo da quarentena desde a chegada.
    - `frescor`: acima disso, o evento reprocessado entra marcado como atrasado.
    - `teto_da_interpretacao`: duração máxima esperada da entrega à conta (interpretador do
      conector e gravação do envelope, com a transação aberta); acima dela, alerta
      `interpretacao_lenta` (A4). A chamada ao interpretador sozinha é comparada com
      `TEMPO_LIMITE_DO_INTERPRETADOR` (100 ms) pelas `Envelopes`. Nada interrompe a chamada.
    - `tamanho_maximo` precisa ficar em até `contracts.interpretacao.TAMANHO_DE_REFERENCIA`
      (256 KiB) na rota com interpretador, para o tempo-limite do conector valer; quem garante é
      o `bootstrap/`.
    """

    tamanho_maximo: int
    taxa_por_origem: int
    taxa_por_celula: int
    janela: timedelta
    backlog_por_origem: int
    backlog_por_celula: int
    retencao: timedelta
    frescor: timedelta
    teto_da_interpretacao: timedelta = timedelta(milliseconds=500)

    def __post_init__(self) -> None:
        for nome in (
            "tamanho_maximo",
            "taxa_por_origem",
            "taxa_por_celula",
            "backlog_por_origem",
            "backlog_por_celula",
        ):
            _inteiro_positivo(nome, getattr(self, nome))
        for nome in ("janela", "retencao", "frescor", "teto_da_interpretacao"):
            _duracao_positiva(nome, getattr(self, nome))


class MedidaDaInterpretacao:
    """Duração da interpretação de um evento, anotada pelo `entregar` mesmo quando ela falha.

    Um objeto por evento, criado pela `Entrada` (issue #81): a `MensagemInvalida` do contrato não
    leva a duração, e uma interpretação lenta que falha entre `TEMPO_LIMITE_DO_INTERPRETADOR` e o
    teto da entrega se perderia. Guarda só a duração: nem corpo, nem campo, nem mensagem de erro.
    Valor fora de `timedelta` não negativo é ignorado.
    """

    __slots__ = ("duracao",)

    def __init__(self) -> None:
        self.duracao: timedelta | None = None

    def registrar(self, duracao: object) -> None:
        if type(duracao) is timedelta and duracao >= timedelta(0):
            self.duracao = duracao

    def __repr__(self) -> str:
        return f"MedidaDaInterpretacao(duracao={self.duracao!r})"


@dataclass(frozen=True, repr=False)
class EventoAdmitido:
    """O evento que segue pela admissão normal da conta (o envelope da C0.6).

    `recebido_em` é o da primeira chegada (UTC); `atrasado` diz que passou do frescor e que o
    turno não executa intenção antiga (ADR-57). `medida` recebe a duração da interpretação,
    inclusive na falha (issue #81); fora da comparação.
    """

    rota: RotaResolvida
    id_evento: str
    corpo: bytes
    recebido_em: datetime
    atrasado: bool
    medida: MedidaDaInterpretacao = field(default_factory=MedidaDaInterpretacao, compare=False)

    def __repr__(self) -> str:
        return f"EventoAdmitido(atrasado={self.atrasado})"

    __str__ = __repr__


@dataclass(frozen=True, repr=False)
class Preparado:
    """Entrada já limitada, autenticada e roteada, pronta para `gravar` na transação de `conta`.

    `conta` é a da rota (`rota.tenant_id`) ou, sem rota, a pseudo-conta da quarentena; outra
    combinação levanta `ValueError`. `janela` identifica a cota consumida (para devolvê-la se o
    backlog recusar); `None` no reprocesso, que não passa pela taxa da borda. `expira_em` é o prazo
    do item da quarentena no reprocesso (`gravar` confere de novo); `None` na borda.
    `quarentena_id` é o id do item da quarentena que este reprocesso leva (issue #78): `gravar` o
    devolve no `Admitida` ou `Duplicada` (ou, no item `sem_rota` que a interpretação recusa, no
    `EmQuarentena(motivo="interpretacao")` da cópia gravada na conta, issue #88 B1), e
    `apagar_da_quarentena` só apaga esse item; `None` na borda. `motivo_da_quarentena` é o `motivo`
    desse item (`sem_rota` ou `interpretacao`), presente se e só se `quarentena_id` está.
    """

    conta: str
    origem: OrigemAutenticada
    id_evento: str
    corpo: bytes
    recebido_em: datetime
    rota: RotaResolvida | None
    janela: int | None
    expira_em: datetime | None = None
    quarentena_id: uuid.UUID | None = None
    motivo_da_quarentena: MotivoDaQuarentena | None = None

    def __post_init__(self) -> None:
        if self.quarentena_id is not None and type(self.quarentena_id) is not uuid.UUID:
            raise ValueError("quarentena_id precisa ser UUID ou None")
        if (self.quarentena_id is None) != (self.motivo_da_quarentena is None):
            raise ValueError("quarentena_id e motivo_da_quarentena vêm juntos")
        if self.motivo_da_quarentena not in (None, "sem_rota", "interpretacao"):
            raise ValueError("motivo_da_quarentena fora do catálogo")
        if self.rota is not None:
            if self.conta != self.rota.tenant_id:
                raise ValueError("a conta do preparado não é a da rota")
        elif not self.conta.startswith(PREFIXO_DA_QUARENTENA):
            raise ValueError("sem rota, o preparado só vai para a quarentena")

    def __repr__(self) -> str:
        return "Preparado(<oculto>)"

    __str__ = __repr__


class ContaDaTransacaoDivergente(Exception):
    """A transação recebida não é da conta esperada pela operação. Nada foi gravado."""


class QuarentenaVencida(Exception):
    """O item da quarentena passou de `expira_em`: não é reprocessado; o descarte o apaga."""


class ReprocessoNaoConfirmado(Exception):
    """`apagar_da_quarentena` recebeu resultado sem ACK ou de outro item: a cópia fica."""


@dataclass(frozen=True)
class Admitida:
    """Evento gravado e entregue à admissão normal da conta; ACK depois do commit.

    `quarentena_id` amarra o recibo ao item da quarentena reprocessado (issue #78); `None` na
    entrada pela borda. Fora da comparação e do `repr`: o recibo da borda e o do reprocesso são o
    mesmo resultado para quem responde ao provedor."""

    quarentena_id: uuid.UUID | None = field(default=None, compare=False, repr=False)
    ack: ClassVar[bool] = True


@dataclass(frozen=True)
class Duplicada:
    """Evento já durável (na conta ou na quarentena); ACK sem efeito novo.

    `quarentena_id`: como em `Admitida`."""

    quarentena_id: uuid.UUID | None = field(default=None, compare=False, repr=False)
    ack: ClassVar[bool] = True


@dataclass(frozen=True)
class EmQuarentena:
    """Evento gravado cifrado na quarentena; ACK depois do commit.

    `motivo` `sem_rota`: conta desconhecida, na pseudo-conta da célula. `interpretacao`: a
    interpretação recusou a mensagem com rota, e a cópia ficou na quarentena da própria conta
    (ADR-100).

    `quarentena_id`: no reprocesso de um item `sem_rota` cuja rota passou a existir mas que a
    interpretação recusa, a cópia vai para a quarentena da conta e este recibo leva o id do item
    da célula, que só então pode ser apagado (issue #88, B1). `None` na borda. Fora da comparação
    e do `repr`, como em `Admitida`.
    """

    motivo: MotivoDaQuarentena = "sem_rota"
    quarentena_id: uuid.UUID | None = field(default=None, compare=False, repr=False)
    ack: ClassVar[bool] = True


@dataclass(frozen=True)
class Recusada:
    """Nada foi persistido; o `bootstrap/` responde com o erro do contrato, nunca 200 (ADR-71)."""

    motivo: MotivoDeRecusa
    ack: ClassVar[bool] = False


ResultadoDaEntrada = Admitida | Duplicada | EmQuarentena | Recusada


@dataclass(frozen=True, repr=False)
class ItemDaQuarentena:
    """Item da quarentena lido para reprocesso; `repr` sem o cifrado.

    `motivo` `sem_rota`: item da pseudo-conta (`conta` é ela). `interpretacao`: item da conta
    `conta`, cifrado com a chave dela (ADR-100).
    """

    id: uuid.UUID
    origem: OrigemAutenticada
    id_evento: str
    recebido_em: datetime
    expira_em: datetime
    conteudo_cifrado: bytes = field(compare=False)
    motivo: MotivoDaQuarentena = "sem_rota"
    conta: str | None = None

    def __repr__(self) -> str:
        return "ItemDaQuarentena(<oculto>)"

    __str__ = __repr__


@dataclass(frozen=True, repr=False)
class RegistroDeDescarte:
    """Registro sem conteúdo de um item vencido e apagado da quarentena (ADR-57).

    `id_evento` é dado pessoal (pode ser o WAMID, ADR-98): `repr` e `str` não o mostram (M2 da
    revisão do gate), porque a lista devolvida pode parar num log ou num traceback.
    """

    origem: OrigemAutenticada
    id_evento: str
    recebido_em: datetime
    descartado_em: datetime

    def __repr__(self) -> str:
        return "RegistroDeDescarte(<oculto>)"

    __str__ = __repr__


@dataclass(frozen=True)
class AlertaAgregado:
    """Contagem por `(motivo, origem)` desde a drenagem anterior (ADR-71).

    Nunca corpo, credencial, `id_evento` nem dado do cliente; `origem` é `None` nos motivos de
    célula e nos anteriores à autenticação.
    """

    motivo: MotivoDeAlerta
    celula: str
    origem: OrigemAutenticada | None
    quantidade: int
