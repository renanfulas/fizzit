"""Interface pública do módulo `agente`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

`Agente.propor` faz um turno: chama o modelo, executa as tools de leitura, confere a proposta no
escopo do servidor e pede a resposta ao pack. Não grava, não envia e não recebe transação; quem
aplica é `core.conversas.api.Copiloto`, que revalida tudo (ADR-88, ADR-89). `com_prazo` é o corte
e `Disjuntor` são o que ele usa no modelo e no pack, para quem precisa do mesmo antes de chamá-lo
(ADR-06).
"""

from __future__ import annotations

from core.agente.dominio.turno import (
    LimitesDoAgente,
    MotivoSemSugestao,
    RegrasDoTurno,
    ResultadoDoAgente,
    Saida,
)
from core.agente.servicos.agente import Agente
from core.agente.servicos.limites import Disjuntor, com_prazo

__all__ = [
    "Agente",
    "Disjuntor",
    "LimitesDoAgente",
    "MotivoSemSugestao",
    "RegrasDoTurno",
    "ResultadoDoAgente",
    "Saida",
    "com_prazo",
]
