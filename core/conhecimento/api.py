"""Interface pública do módulo `conhecimento`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Hoje expõe só o divisor de texto da ingestão (`dividir_em_trechos`), regra pura trazida do projeto
base na C0.1b. Embeddings, busca e carregadores entram na onda 3.
"""

from __future__ import annotations

from core.conhecimento.dominio.trechos import (
    SOBREPOSICAO_PADRAO,
    TAMANHO_PADRAO,
    Trecho,
    dividir_em_trechos,
)

__all__ = ["SOBREPOSICAO_PADRAO", "TAMANHO_PADRAO", "Trecho", "dividir_em_trechos"]
