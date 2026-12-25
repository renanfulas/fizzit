"""Tipos da restauração e do diário de exclusões (ADR-53, ADR-60, ADR-75).

Regra pura: sem banco, rede, relógio nem log. Nenhum `repr` nem mensagem de exceção daqui traz
carga, id externo, identificador pessoal ou chave; só código curto, contagem e id opaco.

Restaurar o banco devolve a outbox a um ponto anterior ao que os provedores já viram. Por isso a
restauração começa com os efeitos da conta suspensos e todo item ainda não terminado da outbox
passa a resultado desconhecido (`MOTIVO_DA_RESTAURACAO`): é lido no provedor com a mesma chave e,
se a leitura disser que nada saiu, **escala para uma pessoa decidir**; nunca volta sozinho a
`pendente` (ADR-60, F0 sem pagamentos). A conta só é liberada depois de reconciliar e de reaplicar
o diário de exclusões, que mora fora do banco restaurável.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import NoReturn, final
from uuid import UUID

from contracts.conta import id_de_conta_valido

MOTIVO_DA_RESTAURACAO = "restauracao"
"""Motivo (coluna `motivo`) do item que a restauração pôs em resultado desconhecido, e também o
motivo da trava de efeitos que ela cria. Reservado: só `iniciar_restauracao` o grava, e a trava com
ele só sai por `concluir_restauracao`."""

MOTIVO_NAO_EFETIVADO_NA_RESTAURACAO = "restauracao_nao_efetivada"
"""Motivo do item que a leitura do provedor disse não ter saído: escala, nunca reenvia sozinho."""

TIPO_CONTA_INTEIRA = "conta"
"""Tipo da exclusão da conta inteira: só o id da conta, sem referência (ADR-60). A entrada existe no
modelo, mas `registrar_exclusao` a recusa até a issue #134 (o selo usaria a chave que a exclusão
apaga)."""

TIPO = re.compile(r"[a-z_]{1,64}")
REFERENCIA = re.compile(r"v[0-9]{1,5}:[0-9a-f]{64}")


class RestauracaoEmCurso(Exception):
    """A trava da conta é de uma restauração: só `concluir_restauracao` a solta."""


class RestauracaoNaoIniciada(Exception):
    """A conta não está em restauração (não há trava com o motivo da restauração)."""


class TravaDeOutroMotivo(Exception):
    """A conta já tem uma trava de efeitos que não é da restauração (por exemplo, um incidente).

    `iniciar_restauracao` não a herda nem a substitui em silêncio: uma pessoa precisa soltá-la de
    forma explícita (`liberar_efeitos`), depois de confirmar que o motivo dela acabou, e repetir o
    início. `conta` e `motivo` são códigos opacos (o motivo é `[a-z_]`); `motivo` é `None` se a
    trava mudou durante o início.
    """

    def __init__(self, conta: str, motivo: str | None) -> None:
        super().__init__(
            "a conta tem trava de efeitos de outro motivo: solte-a explicitamente "
            "(liberar_efeitos) antes de iniciar a restauração"
        )
        self.conta = conta
        self.motivo = motivo


class ReconciliacaoPendente(Exception):
    """Ainda há item em resultado desconhecido pela restauração: a conta não é liberada.

    `pendentes` é só a contagem; a mensagem nunca cita operação, carga nem id externo.
    """

    def __init__(self, pendentes: int) -> None:
        super().__init__("itens da outbox ainda em resultado desconhecido")
        self.pendentes = pendentes


class ExclusoesNaoReaplicadas(Exception):
    """Falta o recibo da reaplicação do diário de exclusões desta conta e desta restauração: não
    libera."""


class GeracaoEncerrada(Exception):
    """O diário já está noutra geração: quem publica fala por um banco que ficou para trás.

    A exclusão **não** foi registrada. Quem publica não a dá como concluída: relê a geração no
    banco vigente (`geracao_do_diario`) e repete, ou alerta, se o banco dele foi substituído.
    A reaplicação também a levanta, quando a restauração dela já foi superada por outra."""


class DiarioIndisponivel(Exception):
    """O armazenamento do diário não respondeu ou respondeu de forma incoerente (posição que
    some, fim que não bate com o que foi lido): a conta não é liberada automaticamente
    (ADR-52)."""


class DiarioIlegivel(Exception):
    """Entrada do diário que não abre (chave errada, outra conta, alterada) ou fora do formato,
    ou lacuna na sequência de posições. A mensagem nunca traz o cifrado."""


class ExclusaoDeContaInteiraRecusada(ValueError):
    """O diário ainda não registra a exclusão da conta inteira (`tipo == "conta"`): a entrada seria
    selada com a chave que essa exclusão apaga (ADR-11) e não abriria mais. Decisão do selo de
    instalação e fluxo de exclusão de conta: issue #134."""


class TipoSemAplicador(Exception):
    """O diário tem exclusão de um tipo que ninguém sabe reaplicar: não se pula em silêncio."""


def _imutavel(objeto: object) -> NoReturn:
    raise AttributeError(f"{type(objeto).__name__} é imutável")


@dataclass(frozen=True)
class EntradaDeExclusao:
    """O que o diário guarda de uma exclusão: conta, tipo, referência pseudonimizada e data.

    Nunca o dado apagado. `referencia` é um HMAC com a chave de índice da conta (`v<versão>:<64
    hex>`, ver `pseudonimizar`); na exclusão da conta inteira (`tipo == "conta"`, ainda recusada no
    registro, issue #134) não há
    referência, só o id da conta. `id` é a chave de idempotência da publicação: o mesmo id
    acrescentado duas vezes ocupa uma posição só.
    """

    id: UUID
    conta: str
    tipo: str
    referencia: str | None
    em: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.id, UUID):
            raise ValueError("id precisa ser UUID")
        if type(self.conta) is not str or not id_de_conta_valido(self.conta):
            raise ValueError("conta fora do formato")
        if type(self.tipo) is not str or not TIPO.fullmatch(self.tipo):
            raise ValueError("tipo fora do formato [a-z_]")
        if (self.tipo == TIPO_CONTA_INTEIRA) != (self.referencia is None):
            raise ValueError("só a exclusão da conta inteira fica sem referência")
        if self.referencia is not None and (
            type(self.referencia) is not str or not REFERENCIA.fullmatch(self.referencia)
        ):
            raise ValueError("referência precisa ser um HMAC pseudonimizado")
        if not isinstance(self.em, datetime) or self.em.utcoffset() != timedelta(0):
            raise ValueError("a data da exclusão precisa estar em UTC")


@dataclass(frozen=True)
class EntradaSelada:
    """Uma entrada cifrada do diário, na posição em que o armazenamento a guardou (de 1 em
    diante, sem lacuna). O cifrado fica fora do `repr`."""

    posicao: int
    id: UUID
    selado: bytes

    def __repr__(self) -> str:
        return f"EntradaSelada(posicao={self.posicao}, id={self.id})"


_SELO = object()


@final
class ExclusoesReaplicadas:
    """Recibo de que o diário da conta foi lido até a cabeça e cada exclusão foi reaplicada.

    Só `reaplicar_exclusoes` o cria (o construtor recusa quem não tem o selo do módulo), então
    `concluir_restauracao` não aceita um recibo montado à mão. Vale para a conta e para a
    restauração que o geraram, e sai com o diário já fechado para bancos anteriores a ela.
    """

    __slots__ = ("_ate", "_conta", "_restauracao", "_total")
    _ate: int
    _conta: str
    _restauracao: UUID
    _total: int

    def __init__(
        self, conta: str, restauracao: UUID, ate: int, total: int, *, _selo: object = None
    ) -> None:
        if _selo is not _SELO:
            raise TypeError("o recibo sai só de reaplicar_exclusoes")
        object.__setattr__(self, "_conta", conta)
        object.__setattr__(self, "_restauracao", restauracao)
        object.__setattr__(self, "_ate", ate)
        object.__setattr__(self, "_total", total)

    @property
    def conta(self) -> str:
        return self._conta

    @property
    def restauracao(self) -> UUID:
        """A restauração em curso quando o diário foi lido (`restauracao_em_curso`)."""
        return self._restauracao

    @property
    def ate(self) -> int:
        """Posição da última entrada reaplicada (0 com o diário vazio)."""
        return self._ate

    @property
    def total(self) -> int:
        return self._total

    def __setattr__(self, nome: str, valor: object) -> NoReturn:
        _imutavel(self)

    def __delattr__(self, nome: str) -> NoReturn:
        _imutavel(self)

    def __repr__(self) -> str:
        return f"ExclusoesReaplicadas(conta={self._conta!r}, ate={self._ate}, total={self._total})"

    def __reduce__(self) -> NoReturn:
        raise TypeError("o recibo não se serializa")


def _recibo(conta: str, restauracao: UUID, ate: int, total: int) -> ExclusoesReaplicadas:
    """Uso interno de `reaplicar_exclusoes`."""
    return ExclusoesReaplicadas(conta, restauracao, ate, total, _selo=_SELO)


@dataclass(frozen=True)
class SituacaoDaRestauracao:
    """Onde a restauração da conta está: `a_reconciliar` itens ainda em resultado desconhecido
    pela restauração (precisa chegar a zero) e `escaladas` itens que uma pessoa decide."""

    em_curso: bool
    a_reconciliar: int
    escaladas: int


@dataclass(frozen=True)
class RestauracaoConcluida:
    """A conta foi liberada. `escaladas` itens seguem escalados para decisão humana (nunca
    reenviados sozinhos); `exclusoes_reaplicadas` é o total reaplicado do diário."""

    conta: str
    escaladas: int
    exclusoes_reaplicadas: int
