"""Interface pública do módulo `conversas`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

- Saneamento de dado pessoal em texto de conversa (`sanear_texto`), regra pura trazida do projeto
  base na C0.1b.
- Worker do turno (C0.6, ADR-02, ADR-82, ADR-89): `Turnos(chaves=..., relogio=..., limites=
  LimitesDoTurno(...))` com `reivindicar(tx) -> Reivindicacao | None` (etapa 1, transação curta)
  e `concluir(tx, reivindicacao) -> TurnoRegistrado | None` (etapa 3, transação curta de escrita
  que revalida geração e prazo); `listar_turnos(tx, conversa_id)`. Nesta tarefa o turno só é
  registrado: modelo, rascunho e resposta entram na F1 e na C0.9. Detalhes em
  `core/conversas/README.md`.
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
    LimitesDoTurno,
    Reivindicacao,
    ReivindicacaoDeOutraConta,
    TurnoRegistrado,
)
from core.conversas.infra.turnos import Turnos, listar_turnos

__all__ = [
    "LimitesDoTurno",
    "Reivindicacao",
    "ReivindicacaoDeOutraConta",
    "TextoSaneado",
    "TipoDado",
    "TurnoRegistrado",
    "Turnos",
    "cnpj_alfanumerico_valido",
    "cnpj_valido",
    "cpf_valido",
    "listar_turnos",
    "sanear_texto",
]
