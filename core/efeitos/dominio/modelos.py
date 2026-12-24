"""Tipos de `efeitos` e a validação do pedido de operação (ADR-50, ADR-58, ADR-68, ADR-79).

Regra pura: sem banco, rede nem log. Nenhuma mensagem de exceção e nenhum `repr` daqui traz a
carga, o id externo nem dado do cliente; só o nome do campo ou um código curto.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType
from uuid import UUID

from contracts.canal import CODIGO_CONVERSA_MUDOU

ORIGEM = re.compile(r"[a-z0-9:._-]{1,256}")
ACAO = re.compile(r"[a-z_]{1,64}")
CODIGO = re.compile(r"[a-z_]{1,64}")
MODULO = re.compile(r"[a-z_]{1,32}")
CHAVE_DE_PRECONDICAO = re.compile(r"[a-z_][a-z0-9_]{0,63}")
VALOR_DE_PRECONDICAO = re.compile(r"[a-z0-9:._-]{0,128}")
MAXIMO_DE_PRECONDICOES = 32
MAXIMO_DE_USOS = 16
MAXIMO_DA_CARGA = 1024 * 1024
MAXIMO_ID_EXTERNO = 512
MAXIMO_BIGINT = 2**63 - 1

MOTIVO_CONVERSA_MUDOU = CODIGO_CONVERSA_MUDOU
"""Motivo da operação encerrada sem envio porque a conversa mudou (ADR-110)."""

AGREGADO_DA_CONVERSA = "conversa"
"""Único tipo de agregado de uma operação conversacional (ADR-54, ADR-58; achado A3 do #69): a
versão de controle é da conversa, e o conferente do controle é registrado para esse tipo."""

Precondicao = str | int | bool


class PedidoInvalido(ValueError):
    """Pedido fora do contrato; a mensagem cita só o campo, nunca a carga."""


class ConflitoDeOrigem(Exception):
    """A origem já registrou outro pedido; nada muda."""


class ClasseDoEfeito(StrEnum):
    """Só o conversacional carrega a versão de controle e cai na transferência (ADR-58)."""

    CONVERSACIONAL = "conversacional"
    TRANSACIONAL = "transacional"


class EstadoDaOperacao(StrEnum):
    PENDENTE = "pendente"
    EM_VOO = "em_voo"
    ACEITA = "aceita"
    DESCONHECIDA = "desconhecida"
    ESCALADA = "escalada"
    FALHOU = "falhou"
    BLOQUEADA = "bloqueada"


# Terminados: não seguram a fila do destinatário nem voltam a ser tentados sozinhos.
TERMINADOS = frozenset(
    {
        EstadoDaOperacao.ACEITA,
        EstadoDaOperacao.ESCALADA,
        EstadoDaOperacao.FALHOU,
        EstadoDaOperacao.BLOQUEADA,
    }
)


class ModoDaTentativa(StrEnum):
    ENVIAR = "enviar"
    RECONCILIAR = "reconciliar"


class Reconciliacao(StrEnum):
    EFETIVADO = "efetivado"
    NAO_EFETIVADO = "nao_efetivado"
    INDETERMINADO = "indeterminado"


class MotivoDoAlerta(StrEnum):
    PRECONDICAO_INVALIDA = "precondicao_invalida"
    RECUSADO = "recusado"
    # A conversa do envio é de outro contato ou de outra inbox: erro de montagem com risco de mandar
    # dado pessoal à pessoa errada, por isso separado de `recusado` (`ChannelTransport.enviar`, 7b).
    CONVERSA_DE_OUTRO_CONTATO = "conversa_de_outro_contato"
    RESULTADO_DESCONHECIDO = "resultado_desconhecido"
    PRAZO_DE_RECONCILIACAO = "prazo_de_reconciliacao"
    RECUSAS_ESGOTADAS = "recusas_esgotadas"
    # O envio passou `prazo_sem_vaga` sem conseguir vaga no pool (#158): escala, e a fila do
    # destinatário segue. Da operação, além do `pool_esgotado` da conta.
    SEM_VAGA_ESGOTADA = "sem_vaga_esgotada"
    CHAVE_INDISPONIVEL = "chave_indisponivel"  # da conta, sem operação
    CONFERENTE_INDISPONIVEL = "conferente_indisponivel"
    # O transporte devolveu id com WAMID real (issue #67, ADR-98) ou com forma de telefone
    # (ADR-100): o efeito saiu e a operação fica `aceita` sem `id_externo`; o alerta não traz o
    # valor.
    ID_EXTERNO_FORA_DO_CONTRATO = "id_externo_fora_do_contrato"
    # Item que a restauração pôs em resultado desconhecido: a leitura disse que nada saiu, e ele
    # escala para uma pessoa decidir, sem reenvio automático (ADR-60). Só o fato, sem a carga.
    RESTAURACAO_NAO_EFETIVADA = "restauracao_nao_efetivada"
    # Sem vaga no pool de chamadas ao provedor (teto da conta ou global, ADR-06): nada foi chamado,
    # a operação segue como estava e tenta de novo depois da espera. É da conta, sem operação, e
    # respeita a janela de silêncio. Só o fato, sem carga.
    POOL_ESGOTADO = "pool_esgotado"
    # O provedor aceitou a mensagem e depois a recusou (ADR-116). Nada é reenviado.
    FALHA_NA_ENTREGA = "falha_na_entrega"
    # O banco está atrás da marca guardada fora dele, ou a marca de fora sumiu: o banco pode ter
    # voltado no tempo. Nenhum envio sai até a restauração ser feita (#137, B2). Da conta.
    MARCA_DIVERGENTE = "marca_do_banco_divergente"
    # Venceu o prazo sem confirmação e a última leitura do status não disse nada: uma recusa pode
    # estar escondida.
    ENTREGA_SEM_LEITURA = "entrega_sem_leitura"
    # Linha gravada com motivo fora deste catálogo (motivo renomeado num deploy, linha antiga):
    # entregue assim, sem derrubar a entrega das outras.
    MOTIVO_DESCONHECIDO = "motivo_desconhecido"


class TipoDeDesfecho(StrEnum):
    ACEITO = "aceito"
    RECUSADO = "recusado"
    DESCONHECIDO = "desconhecido"
    EFETIVADO = "efetivado"
    NAO_EFETIVADO = "nao_efetivado"
    INDETERMINADO = "indeterminado"
    # Nada foi chamado e nada saiu (o prazo da tentativa venceu antes da chamada, ou o pool de
    # chamadas estava sem vaga): é seguro repetir, sem ler antes.
    NAO_TENTADO = "nao_tentado"


class EfeitoDesconhecido(Exception):
    """O provedor não sabe dizer se o efeito saiu (tempo esgotado): resultado desconhecido."""


class EfeitoRecusado(Exception):
    """O provedor recusou e nada saiu. `codigo` é curto, sem dado do cliente."""

    def __init__(self, codigo: str, *, definitivo: bool) -> None:
        super().__init__(codigo)
        self.codigo = codigo
        self.definitivo = definitivo


@dataclass(frozen=True)
class RefAgregado:
    tipo: str
    id: UUID


@dataclass(frozen=True)
class Uso:
    medida: str
    quantidade: int


def _inteiro(valor: object) -> bool:
    return type(valor) is int and 0 <= valor <= MAXIMO_BIGINT


def precondicoes_validas(valor: object) -> MappingProxyType[str, Precondicao]:
    """Cópia imutável das precondições, ou `PedidoInvalido`."""
    if not isinstance(valor, Mapping) or len(valor) > MAXIMO_DE_PRECONDICOES:
        raise PedidoInvalido("precondicoes fora do formato")
    copia: dict[str, Precondicao] = {}
    for chave, item in valor.items():
        if type(chave) is not str or not CHAVE_DE_PRECONDICAO.fullmatch(chave):
            raise PedidoInvalido("chave de precondicao fora do formato")
        if type(item) is bool:
            copia[chave] = item
        elif type(item) is int:
            if not -MAXIMO_BIGINT - 1 <= item <= MAXIMO_BIGINT:
                raise PedidoInvalido("precondicao inteira fora do intervalo")
            copia[chave] = item
        elif type(item) is str:
            if not VALOR_DE_PRECONDICAO.fullmatch(item):
                raise PedidoInvalido("precondicao de texto fora do formato")
            copia[chave] = item
        else:
            raise PedidoInvalido("precondicao so aceita str, int ou bool")
    return MappingProxyType(copia)


def assinatura_das_precondicoes(
    precondicoes: Mapping[str, Precondicao],
) -> tuple[tuple[str, str, Precondicao], ...]:
    """Forma comparável que distingue `True` de `1` (no Python, `True == 1`)."""
    return tuple(sorted((k, type(v).__name__, v) for k, v in precondicoes.items()))


@dataclass(frozen=True)
class PedidoDeOperacao:
    """Intenção de efeito externo, registrada na transação de quem muda o estado (ADR-50).

    `origem` e os valores de texto de `precondicoes` ficam em claro no banco e podem aparecer em
    alerta e diagnóstico: só levam ids opacos e códigos (`kernel:confirmacao:<uuid>`,
    `aguardando_resposta`), nunca telefone, nome, e-mail, documento nem texto do cliente. O
    formato restrito barra texto livre, mas não distingue um id opaco de um número pessoal
    escrito só com dígitos: quem monta o pedido garante. Dado do cliente só vai na `carga`, que é
    cifrada.
    """

    origem: str
    acao: str
    classe: ClasseDoEfeito
    agregado: RefAgregado
    revisao: int
    versao: int
    precondicoes: Mapping[str, Precondicao]
    versao_controle: int | None
    destinatario: UUID | None
    carga: bytes = field(repr=False)
    uso: tuple[Uso, ...] = ()

    def __post_init__(self) -> None:
        if type(self.origem) is not str or not ORIGEM.fullmatch(self.origem):
            raise PedidoInvalido("origem fora do formato [a-z0-9:._-]")
        if type(self.acao) is not str or not ACAO.fullmatch(self.acao):
            raise PedidoInvalido("acao fora do formato [a-z_]")
        if not isinstance(self.classe, ClasseDoEfeito):
            raise PedidoInvalido("classe desconhecida")
        if (
            not isinstance(self.agregado, RefAgregado)
            or type(self.agregado.tipo) is not str
            or not ACAO.fullmatch(self.agregado.tipo)
            or not isinstance(self.agregado.id, UUID)
        ):
            raise PedidoInvalido("agregado fora do formato")
        if not _inteiro(self.revisao):
            raise PedidoInvalido("revisao precisa ser inteiro nao negativo")
        if not _inteiro(self.versao):
            raise PedidoInvalido("versao precisa ser inteiro nao negativo")
        object.__setattr__(self, "precondicoes", precondicoes_validas(self.precondicoes))
        if self.classe is ClasseDoEfeito.CONVERSACIONAL:
            if not _inteiro(self.versao_controle):
                raise PedidoInvalido("conversacional exige versao_controle")
            # Operação conversacional de outro agregado escaparia do conferente do controle,
            # que o `bootstrap/` registra para a conversa (critério 5).
            if self.agregado.tipo != AGREGADO_DA_CONVERSA:
                raise PedidoInvalido("conversacional exige agregado conversa")
        elif self.versao_controle is not None:
            raise PedidoInvalido("transacional nao carrega versao_controle")
        if self.destinatario is not None and not isinstance(self.destinatario, UUID):
            raise PedidoInvalido("destinatario precisa ser id opaco (UUID)")
        if type(self.carga) is not bytes or len(self.carga) > MAXIMO_DA_CARGA:
            raise PedidoInvalido("carga precisa ser bytes dentro do limite")
        if type(self.uso) is not tuple or len(self.uso) > MAXIMO_DE_USOS:
            raise PedidoInvalido("uso precisa ser tupla dentro do limite")
        for item in self.uso:
            if (
                not isinstance(item, Uso)
                or type(item.medida) is not str
                or not CODIGO.fullmatch(item.medida)
                or not _inteiro(item.quantidade)
            ):
                raise PedidoInvalido("uso fora do formato")


@dataclass(frozen=True)
class SituacaoDaOperacao:
    operacao_id: UUID
    acao: str
    classe: ClasseDoEfeito
    agregado: RefAgregado
    revisao: int
    versao: int
    precondicoes: Mapping[str, Precondicao]
    versao_controle: int | None
    destinatario: UUID | None
    sequencia: int | None
    chave_idempotencia: str
    estado: EstadoDaOperacao
    id_externo: str | None = field(repr=False)
    motivo: str | None
    prazo_de_reconciliacao: datetime | None
    # Alertas gravados para esta operação e ainda não entregues ao coletor.
    alertas_pendentes: int = 0
    # Último status que o provedor informou depois do aceite, e o código se ele recusou (ADR-116).
    status_de_entrega: str | None = None
    codigo_da_falha: str | None = None


@dataclass(frozen=True)
class OperacaoRegistrada:
    operacao_id: UUID
    nova: bool
    estado: EstadoDaOperacao


@dataclass(frozen=True)
class Efeito:
    """O que o provedor recebe: a carga decifrada, fora do `repr`.

    `prazo` é o fim do prazo em voo da tentativa (UTC). O provedor não pode deixar a chamada de
    rede passar dele: o tempo-limite precisa acabar antes, com folga; se não couber, levanta
    `EfeitoDesconhecido` sem enviar. Depois do prazo outro despachante pode ler e reenviar.
    """

    conta: str
    operacao_id: UUID
    acao: str
    chave_idempotencia: str
    destinatario: UUID | None
    prazo: datetime
    carga: bytes = field(repr=False)


@dataclass(frozen=True)
class Reconciliado:
    """Leitura do provedor. `id_externo` fora do contrato (WAMID real, issue #67, ou forma de
    telefone, ADR-100) vira `None` já na construção: o valor não fica no objeto.
    `id_fora_do_contrato` marca que veio um desses (calculado, não recebido)."""

    situacao: Reconciliacao
    id_externo: str | None = field(default=None, repr=False)
    id_fora_do_contrato: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "id_fora_do_contrato", id_externo_fora_do_contrato(self.id_externo)
        )
        object.__setattr__(self, "id_externo", id_externo_valido(self.id_externo))


@dataclass(frozen=True)
class Conferencia:
    conta: str
    operacao_id: UUID
    acao: str
    classe: ClasseDoEfeito
    agregado: RefAgregado
    revisao: int
    versao: int
    precondicoes: Mapping[str, Precondicao]
    versao_controle: int | None


def _intervalos_da_releitura() -> tuple[timedelta, ...]:
    return tuple(timedelta(seconds=s) for s in (10, 30, 60, 120, 300))


@dataclass(frozen=True)
class LimitesDoAcompanhamento:
    """Releitura do status de entrega depois de um envio aceito (ADR-116).

    `acoes`: as que são mensagem num canal que sabe ler o status. `intervalos`: a espera antes de
    cada leitura, a partir do aceite; o último se repete. `prazo`: conta do aceite, com uma leitura
    no fim dele. `tolerancia`: quanto a vigia espera, depois de ver o acompanhamento vencido, antes
    de dá-lo por parado (`VencidosDaVigia`).
    """

    acoes: frozenset[str]
    intervalos: tuple[timedelta, ...] = field(default_factory=_intervalos_da_releitura)
    prazo: timedelta = timedelta(minutes=10)
    tolerancia: timedelta = timedelta(minutes=2)

    def __post_init__(self) -> None:
        if type(self.acoes) is not frozenset or not self.acoes:
            raise ValueError("acoes precisa ser conjunto nao vazio")
        if not all(type(acao) is str and ACAO.fullmatch(acao) for acao in self.acoes):
            raise ValueError("acao fora do formato [a-z_]")
        if type(self.intervalos) is not tuple or not self.intervalos:
            raise ValueError("intervalos precisa ser tupla nao vazia")
        for valor in (*self.intervalos, self.prazo, self.tolerancia):
            if not isinstance(valor, timedelta) or valor <= timedelta(0):
                raise ValueError("intervalos, prazo e tolerancia precisam ser positivos")


class VencidosDaVigia:
    """Guarda desde quando a vigia vê cada acompanhamento vencido e libera os que ela vê há
    `tolerancia`.

    A espera conta da primeira vez que este processo o viu vencido, não do prazo: o que venceu com o
    processo ou o banco parados ainda tem a `tolerancia` para a leitura final. O que já tinha sido
    visto antes de o banco cair não ganha outra: volta que falha ou demora não reinicia a conta. Em
    memória, por conta.
    """

    def __init__(self) -> None:
        self._da_conta: dict[str, dict[UUID, datetime]] = {}

    def liberados(
        self, conta: str, vencidos: Iterable[UUID], *, agora: datetime, tolerancia: timedelta
    ) -> list[UUID]:
        """`vencidos` são todos os da conta agora; quem saiu da lista é esquecido."""
        antes = self._da_conta.get(conta, {})
        vistos = {i: antes.get(i, agora) for i in vencidos}
        self._da_conta[conta] = vistos
        return [i for i, desde in vistos.items() if agora - desde >= tolerancia]


@dataclass(frozen=True)
class LimitesDoDespacho:
    em_voo: timedelta
    espera: timedelta
    prazo_de_reconciliacao: timedelta
    lote: int
    # Recusa transitória repetida escala depois de `maximo_de_recusas` recusas ou de
    # `prazo_de_recusas` desde a primeira (padrão: `prazo_de_reconciliacao`).
    maximo_de_recusas: int = 10
    prazo_de_recusas: timedelta | None = None
    # Envio sem vaga no pool desde a primeira vez escala depois disto (padrão: `prazo_de_recusas`).
    # Conta à parte das recusas: pool cheio não soma no `maximo_de_recusas`.
    prazo_sem_vaga: timedelta | None = None
    # Carência depois de vencer um envio em voo (padrão: `espera`): a primeira leitura só vem
    # depois dela, e `NAO_EFETIVADO` lido antes dela vale como indeterminado.
    carencia: timedelta | None = None
    # Janela de silêncio do alerta da conta inteira (`chave_indisponivel`): entregue um, outro
    # com o mesmo motivo só é gravado depois dela. `None` grava de novo assim que o anterior é
    # entregue.
    silencio_da_conta: timedelta | None = timedelta(minutes=15)
    # Tempo-limite de toda chamada ao provedor (ADR-06): estourou, é resultado desconhecido (envio)
    # ou indeterminado (leitura), nunca nova tentativa no turno. Vale no máximo metade de
    # `em_voo`, para a chamada terminar antes do prazo da tentativa.
    tempo_limite: timedelta = timedelta(seconds=20)
    # Releitura do status depois do aceite (ADR-116). `None`: nenhum canal sabe ler.
    acompanhamento: LimitesDoAcompanhamento | None = None

    def __post_init__(self) -> None:
        if self.silencio_da_conta is not None and (
            not isinstance(self.silencio_da_conta, timedelta)
            or self.silencio_da_conta <= timedelta(0)
        ):
            raise ValueError("silencio_da_conta precisa ser intervalo positivo ou None")
        if self.prazo_de_recusas is None:
            object.__setattr__(self, "prazo_de_recusas", self.prazo_de_reconciliacao)
        if self.prazo_sem_vaga is None:
            object.__setattr__(self, "prazo_sem_vaga", self.prazo_de_recusas)
        if self.carencia is None:
            object.__setattr__(self, "carencia", self.espera)
        for nome in (
            "em_voo",
            "espera",
            "prazo_de_reconciliacao",
            "prazo_de_recusas",
            "prazo_sem_vaga",
            "carencia",
            "tempo_limite",
        ):
            valor = getattr(self, nome)
            if not isinstance(valor, timedelta) or valor <= timedelta(0):
                raise ValueError(f"{nome} precisa ser intervalo positivo")
        for nome in ("lote", "maximo_de_recusas"):
            valor = getattr(self, nome)
            if type(valor) is not int or valor < 1:
                raise ValueError(f"{nome} precisa ser inteiro positivo")
        if self.acompanhamento is not None and self.lote_da_releitura < 1:
            raise ValueError("tolerancia precisa caber ao menos duas leituras de status")

    @property
    def lote_da_releitura(self) -> int:
        """As leituras saem em série: quem vence no meio de um lote espera o lote atual e o dele,
        e os dois precisam caber na `tolerancia` da vigia."""
        if self.acompanhamento is None:
            return self.lote
        return min(self.lote, self.acompanhamento.tolerancia // (2 * self.tempo_limite))


@dataclass(frozen=True)
class Tentativa:
    """Uma tentativa admitida; a carga decifrada viaja fora do `repr` até a rede."""

    conta: str
    operacao_id: UUID
    destinatario: UUID | None
    modo: ModoDaTentativa
    tentativa_id: UUID = field(repr=False)
    acao: str = field(repr=False)
    chave_idempotencia: str = field(repr=False)
    prazo: datetime = field(repr=False)
    carga: bytes = field(repr=False)
    # Contexto do trace gravado com a operação; o despachante o retoma (ADR-85).
    traceparent: str | None = field(default=None, repr=False)
    # Só no envio: a marca do banco que o worker grava fora dele antes de chamar (#137, B2).
    marca: int = field(default=0, repr=False)


SEM_REGISTRO_DA_MARCA = -1
"""`marca_externa` de quem não tem (ou não leu) o registro de fora: com envio já feito no banco,
nada sai."""

REGISTRO_DA_MARCA_ILEGIVEL = -2
"""`marca_externa` de quem não conseguiu ler nem criar o registro: nada sai, qualquer que seja o
banco. Quem chama alerta; o kernel não sabe se o banco voltou."""


@dataclass(frozen=True)
class LeituraDeStatus:
    """Uma releitura reservada. `final`: é a do fim do prazo (ADR-116)."""

    conta: str
    operacao_id: UUID
    acao: str
    classe: ClasseDoEfeito
    destinatario: UUID | None
    final: bool
    chave_idempotencia: str = field(repr=False)
    id_externo: str | None = field(repr=False)
    carga: bytes = field(repr=False)
    reservada_ate: datetime = field(repr=False)
    traceparent: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Desfecho:
    """Resultado da rede, reduzido a tipo e código curto; nunca a mensagem do provedor.

    `id_externo` fora do contrato (WAMID real, issue #67, ou forma de telefone, ADR-100) vira
    `None` na construção. `id_fora_do_contrato` diz que o provedor devolveu um desses: o efeito
    saiu, o id não se guarda e sai o alerta `id_externo_fora_do_contrato`. Também é ligado se
    `id_externo` trouxer um deles.
    """

    tipo: TipoDeDesfecho
    id_externo: str | None = field(default=None, repr=False)
    codigo: str | None = None
    definitivo: bool = False
    id_fora_do_contrato: bool = False
    # O despachante desistiu de esperar a chamada, que pode seguir na rede até o prazo da tentativa:
    # a carência da leitura conta desse prazo (só o `Despachante` liga).
    chamada_em_curso: bool = False
    # `NAO_TENTADO` porque o pool de chamadas ao provedor não tinha vaga (só o `Despachante` liga):
    # a conclusão grava o alerta `pool_esgotado` e espera antes de tentar de novo.
    pool_esgotado: bool = False

    def __post_init__(self) -> None:
        if id_externo_fora_do_contrato(self.id_externo):
            object.__setattr__(self, "id_fora_do_contrato", True)
        object.__setattr__(self, "id_fora_do_contrato", self.id_fora_do_contrato is True)
        object.__setattr__(self, "id_externo", id_externo_valido(self.id_externo))


@dataclass(frozen=True)
class Alerta:
    """Um por transição. Alerta da conta inteira (`chave_indisponivel`) vem sem operação.

    O alerta é gravado na transação da transição e entregue depois do commit, pelo menos uma vez.
    `id` é o id durável (UUIDv7) e a chave de idempotência do coletor: o mesmo alerta reentregue
    chega com o mesmo `id`. Sem `id` só o alerta montado e ainda não gravado.
    """

    motivo: MotivoDoAlerta
    conta: str
    operacao_id: UUID | None
    acao: str | None
    classe: ClasseDoEfeito | None
    id: UUID | None = None


@dataclass(frozen=True)
class AlertaGravado:
    """Alerta durável de qualquer módulo do core (`core.efeitos_alerta`).

    Só códigos e ids opacos: `modulo` e `motivo` em `[a-z_]`, `referencia` UUID (operação,
    conversa), `acao` e `classe` só no alerta de efeito. Nunca carga, id externo, telefone nem
    mensagem de erro (ADR-85, ADR-97). `id` é a chave de idempotência da entrega.
    """

    id: UUID
    conta: str
    modulo: str
    motivo: str
    referencia: UUID | None
    acao: str | None
    classe: ClasseDoEfeito | None
    tentativas_de_entrega: int
    entregue: bool


@dataclass(frozen=True)
class EntregaDeAlertas:
    """Resultado da chamada ao coletor, fora de transação.

    `entregues` e `falhos` foram tentados; `nao_tentados` ficaram para trás quando o disjuntor
    abriu na primeira falha da rodada e voltam à fila sem contar tentativa.
    """

    entregues: tuple[UUID, ...] = ()
    falhos: tuple[UUID, ...] = ()
    nao_tentados: tuple[UUID, ...] = ()


def codigo_seguro(valor: object, padrao: str) -> str:
    """Código curto `[a-z_]` vindo de fora (conferente, provedor); fora disso, o padrão. O hífen dos
    códigos de `contracts.canal` (`conversa-inexistente`) vira `_`, para cada recusa chegar com o
    próprio nome a quem opera."""
    if type(valor) is str and CODIGO.fullmatch(codigo := valor.replace("-", "_")):
        return codigo
    return padrao


WAMID_REAL = re.compile(r"wamid\.[A-Za-z0-9+/=_-]{24,}", re.IGNORECASE)
"""Forma de um WAMID real da Meta (ADR-98, item 4): `wamid.` seguido de 24 ou mais caracteres
base64 ou base64url, sem diferenciar maiúsculas e minúsculas. É a mesma regra da barreira de
`tests/test_sem_dados_sensiveis.py`, aqui sem a exigência de fronteira antes de `wamid.`: em
`id_externo` qualquer ocorrência basta para recusar. Id sintético com menos de 24 caracteres
depois de `wamid.` (`wamid.ficticio-0001`) e o id numérico do Chatwoot não casam."""


def tem_forma_de_wamid(valor: str) -> bool:
    """O texto contém um WAMID real? Só a resposta; o valor nunca entra em exceção nem log."""
    return WAMID_REAL.search(valor) is not None


def contem_wamid(valor: object) -> bool:
    """`valor` é texto com WAMID real, de qualquer tamanho (issue #67)? Só a resposta."""
    return type(valor) is str and tem_forma_de_wamid(valor)


FORMA_DE_TELEFONE = re.compile(r"\s*\+?\d{10,15}\s*")
"""Forma de telefone que `id_externo` recusa (ADR-100, item 2): o texto **inteiro**, com espaço
nas pontas tolerado, é um `+` opcional e de 10 a 15 dígitos (`^\\+?\\d{10,15}$` da decisão,
aplicado por `fullmatch`; `\\d` também aceita dígito Unicode, o que só recusa mais). Falso
positivo conhecido: id numérico do transporte com 10 dígitos ou mais (o id de mensagem do
Chatwoot passa disso acima de 999.999.999) perde a correlação de status e sai com o alerta
`id_externo_fora_do_contrato`.
Risco que sobra: telefone com separador ou embutido em outro formato (base64 sem `wamid.`) não
casa; o contrato do transporte e o kit do conector (X0.4) exigem id opaco curto sem forma de
telefone."""


def tem_forma_de_telefone(valor: str) -> bool:
    """O texto inteiro tem forma de telefone? Só a resposta; o valor nunca vai a exceção nem log."""
    return FORMA_DE_TELEFONE.fullmatch(valor) is not None


def id_externo_fora_do_contrato(valor: object) -> bool:
    """`valor` é texto que o contrato do id externo recusa por poder trazer dado pessoal?

    Verdadeiro para texto com WAMID real (issue #67, ADR-98) ou com forma de telefone (ADR-100,
    item 2), de qualquer tamanho. O despachante trata os dois do mesmo jeito: o efeito saiu,
    a operação fica `aceita` sem `id_externo` e sai o alerta `id_externo_fora_do_contrato`, nunca
    resultado desconhecido nem reenvio. Só a resposta; o valor não é citado.
    """
    if type(valor) is not str:
        return False
    if len(valor) <= MAXIMO_ID_EXTERNO and tem_forma_de_telefone(valor):
        return True
    return tem_forma_de_wamid(valor)


def id_externo_valido(valor: object) -> str | None:
    """O id externo utilizável, ou `None`.

    `None` para o que não é texto de 1 a `MAXIMO_ID_EXTERNO` caracteres e para o que está fora do
    contrato (`id_externo_fora_do_contrato`: WAMID real, issue #67, ou forma de telefone,
    ADR-100): o recibo do transporte carrega o id opaco dele (o do Chatwoot, ADR-96), nunca o
    WAMID, que embute o telefone (ADR-98, item 5), nem um telefone. Por isso a coluna
    `core.efeitos_operacao.id_externo` tem classe `interna` (ADR-100). Recusado, o valor não é
    guardado, devolvido, logado nem citado em exceção; quem chama trata como id ausente.
    """
    if type(valor) is not str or not 1 <= len(valor) <= MAXIMO_ID_EXTERNO:
        return None
    if id_externo_fora_do_contrato(valor):
        return None
    return valor
