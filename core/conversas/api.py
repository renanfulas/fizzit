"""Interface pública do módulo `conversas`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

- Worker do turno (C0.6): `Turnos(chaves=..., relogio=..., limites=LimitesDoTurno(...))` com
  `reivindicar(tx)` (etapa 1, transação curta) e `concluir(tx, reivindicacao)` (etapa 3, revalida
  geração e prazo); `listar_turnos(tx, conversa_id)`. Uma conversa por vez, em ordem; nesta tarefa
  o turno só é registrado (modelo, rascunho e resposta: F1 e C0.9). `Turnos.vigiar(tx)` alerta
  conversa sem resposta e `rearmar(tx, conversa_id)` solta a conversa que esgotou as tentativas
  (A2 do #69) ou as respostas refeitas. Detalhes no README.
- Conversa que mudou antes do envio (C0.21; ADR-110): `Reivindicacao.ultima_vista` vai na resposta,
  registrada com `origem_da_resposta(turno_id)`; `Turnos.refazer` é a porta
  `core.efeitos.api.RefazResposta` do despachante.
"""

from __future__ import annotations

from core.conversas.dominio.turno import (
    MODULO_DO_ALERTA,
    AlertaDoTurno,
    LimitesDoTurno,
    MotivoDoAlertaDoTurno,
    Reivindicacao,
    TurnoRegistrado,
    origem_da_resposta,
)
from core.conversas.servicos.turnos import Turnos, listar_turnos, rearmar

__all__ = [
    "MODULO_DO_ALERTA",
    "AlertaDoTurno",
    "LimitesDoTurno",
    "MotivoDoAlertaDoTurno",
    "Reivindicacao",
    "TurnoRegistrado",
    "Turnos",
    "listar_turnos",
    "origem_da_resposta",
    "rearmar",
]
