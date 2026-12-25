"""Prazos da retenção da entrada (issue #230; ADR-39, ADR-49, ADR-129)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

RETENCAO_MINIMA_DAS_TRILHAS = timedelta(days=91)
"""O banco recusa apagar das trilhas antes de 90 dias (`core.entrada_trilha_no_prazo`). Um dia a
mais aqui cobre a diferença entre o relógio do processo e o do banco."""


@dataclass(frozen=True)
class LimitesDaRetencao:
    """Por quanto tempo cada coisa da conta fica guardada.

    - `envelope`: mensagem já consumida (texto cifrado) e as capturas de mídia dela, contado do
      consumo. A pendente e a ilegível não saem: há cliente sem resposta, com alerta. O `bootstrap/`
      usa o mesmo prazo no texto das respostas (ADR-130).
    - `evento`: o registro que impede admitir a mesma mensagem duas vezes, contado da hora dela. O
      do que o atendente fez (`atendente:<canal>`) não sai.
    - `descarte`: o registro, sem conteúdo, do que venceu na quarentena.
    - `lote`: linhas por tabela em cada transação.
    - `tolerancia`: quanto a limpeza pode atrasar antes de `RetencaoDaEntrada.atrasada`.
    """

    envelope: timedelta = timedelta(days=90)
    evento: timedelta = timedelta(days=180)
    descarte: timedelta = timedelta(days=180)
    lote: int = 500
    tolerancia: timedelta = timedelta(days=1)

    def __post_init__(self) -> None:
        if isinstance(self.lote, bool) or not isinstance(self.lote, int) or self.lote < 1:
            raise ValueError("lote precisa ser inteiro positivo")
        if self.envelope < timedelta(days=1):
            raise ValueError("envelope precisa ser de ao menos 1 dia")
        if self.tolerancia <= timedelta(0):
            raise ValueError("tolerancia precisa ser uma duração positiva")
        for nome in ("evento", "descarte"):
            if getattr(self, nome) < RETENCAO_MINIMA_DAS_TRILHAS:
                raise ValueError(f"{nome} precisa ser de ao menos 91 dias")
