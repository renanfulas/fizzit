"""Interface pública do módulo `base`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

- `transacao(engine, conta, *, somente_leitura=False)`: só o ponto de entrada no `bootstrap/` (e,
  por enquanto, os testes) chama; abre a transação, aplica `SET LOCAL app.tenant_id`, confirma ao
  sair e desfaz se houver exceção. Conta vazia levanta `SemConta` antes de tocar no banco (ADR-82,
  ADR-89, ADR-94).
- `conta_da_transacao(conexao)`: conta aplicada na transação recebida.
- `aplicar_migracoes(conexao, diretorio)`: executor de SQL puro com o papel dono (ADR-94).
- `novo_id()`: UUIDv7 (ADR-18).
"""

from __future__ import annotations

from core.base.dominio.ids import novo_id
from core.base.infra.migracoes import MigracaoInvalida, aplicar_migracoes
from core.base.infra.sessao import SemConta, conta_da_transacao, transacao

__all__ = [
    "MigracaoInvalida",
    "SemConta",
    "aplicar_migracoes",
    "conta_da_transacao",
    "novo_id",
    "transacao",
]
