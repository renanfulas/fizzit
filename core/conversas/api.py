"""Interface pública do módulo `conversas`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Hoje expõe só o saneamento de dado pessoal em texto de conversa (`sanear_texto`), regra pura trazida
do projeto base na C0.1b. Worker do turno, histórico e handoff entram na onda 3.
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

__all__ = [
    "TextoSaneado",
    "TipoDado",
    "cnpj_alfanumerico_valido",
    "cnpj_valido",
    "cpf_valido",
    "sanear_texto",
]
