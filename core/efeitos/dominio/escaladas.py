"""A operação escalada, que espera a decisão de uma pessoa (issue #137, B3; ADR-131). Regra pura.

Nenhum `repr` daqui traz a carga, o id externo nem dado do cliente.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from core.efeitos.dominio.modelos import MotivoDoAlerta, RefAgregado
from core.efeitos.dominio.restauracao import MOTIVO_NAO_EFETIVADO_NA_RESTAURACAO

MOTIVO_DESCARTADA = "descartada"
"""Motivo da operação `bloqueada` porque uma pessoa decidiu não enviar."""

MOTIVOS_SEM_SAIDA = frozenset(
    {
        MotivoDoAlerta.RECUSAS_ESGOTADAS.value,
        MotivoDoAlerta.SEM_VAGA_ESGOTADA.value,
        MOTIVO_NAO_EFETIVADO_NA_RESTAURACAO,
    }
)
"""Escalou sabendo que nada saiu: o provedor recusou, não foi chamado ou a leitura não achou."""


class EscaladaMudou(Exception):
    """A operação não está mais escalada como a pessoa a viu: nada muda; liste de novo."""


class EfeitosTravados(Exception):
    """A conta está com os envios travados: reenviar agora sairia só na liberação, fora de hora."""


@dataclass(frozen=True)
class OperacaoEscalada:
    """`desde` é quando ela escalou e identifica o que a pessoa viu: a decisão o devolve, e só vale
    se nada mudou desde então."""

    operacao_id: UUID
    agregado: RefAgregado
    motivo: str | None
    desde: datetime
    saida_incerta: bool
    """Uma tentativa anterior a esta escalada pode ter saído: o motivo de agora não desfaz isso."""

    @property
    def pode_ter_saido(self) -> bool:
        """O provedor pode ter feito o efeito: reenviar pode repeti-lo."""
        return self.saida_incerta or self.motivo not in MOTIVOS_SEM_SAIDA
