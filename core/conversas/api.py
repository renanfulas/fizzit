"""Interface pública do módulo `conversas`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

- Saneamento de dado pessoal em texto de conversa (`sanear_texto`), regra pura trazida do projeto
  base na C0.1b.
- Worker do turno (C0.6): `Turnos(chaves=..., relogio=..., limites=LimitesDoTurno(...))` com
  `reivindicar(tx)` (etapa 1, transação curta) e `concluir(tx, reivindicacao)` (etapa 3, revalida
  geração e prazo); `listar_turnos(tx, conversa_id)`. Uma conversa por vez, em ordem; nesta tarefa
  o turno só é registrado (modelo, rascunho e resposta: F1 e C0.9). `Turnos.vigiar(tx)` alerta
  conversa sem resposta e `rearmar(tx, conversa_id)` solta a conversa que esgotou as tentativas
  (A2 do #69). Detalhes no README.
"""

from __future__ import annotations

from core.conversas.dominio.saneamento import (
    TextoSaneado,
    TipoDado,
    cnpj_alfanumerico_valido,
    cnpj_valido,
    cpf_valido,
    sanear_texto,
)
from core.conversas.dominio.turno import (
    AlertaDoTurno,
    EnvelopeJaConsumido,
    LimitesDoTurno,
    MotivoDoAlertaDoTurno,
    Reivindicacao,
    TurnoRegistrado,
)
from core.conversas.servicos.turnos import Turnos, listar_turnos, rearmar

__all__ = [
    "AlertaDoTurno",
    "EnvelopeJaConsumido",
    "LimitesDoTurno",
    "MotivoDoAlertaDoTurno",
    "Reivindicacao",
    "TextoSaneado",
    "TipoDado",
    "TurnoRegistrado",
    "Turnos",
    "cnpj_alfanumerico_valido",
    "cnpj_valido",
    "cpf_valido",
    "listar_turnos",
    "rearmar",
    "sanear_texto",
]
