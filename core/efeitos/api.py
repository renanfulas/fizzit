"""Interface pública do módulo `efeitos`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Operações externas duráveis e outbox por classe (ADR-50, ADR-58, ADR-68, ADR-79), registro de
uso (ADR-15) e trava de efeitos por conta (ADR-53). Toda função recebe a transação da etapa, aberta
pelo ponto de entrada no `bootstrap/`, e nunca confirma, desfaz nem abre outra (ADR-82); a rede
fica fora dela (ADR-89). Fluxo, estados e garantias: `core/efeitos/README.md`.

Registro, na transação de quem muda o estado:

- `registrar_operacao(tx, chave, pedido) -> OperacaoRegistrada`: grava intenção, chave de
  idempotência, sequência por destinatário, carga cifrada e uso. Deduplica por `(conta, origem)`;
  a mesma origem com outro pedido levanta `ConflitoDeOrigem`. Pedido fora do contrato levanta
  `PedidoInvalido` (na construção ou aqui).
- `situacao(tx, operacao_id)`, `listar_pendencias(tx)` (`desconhecida`, `escalada`),
  `listar_falhas(tx)` (`falhou`, `bloqueada`), `total_de_uso(tx, medida)`.
- `travar_efeitos(tx, motivo)`, `liberar_efeitos(tx)`, `efeitos_travados(tx)`.

Despacho, pelo worker do `bootstrap/`: `Despachante(...)` com `admitir(tx)`, `executar(tentativa)`
sem transação e `concluir(tx, tentativa, desfecho)`. Portas: `ProvedorDeEfeito` e
`ConferenteDePrecondicoes`.
"""

from __future__ import annotations

from core.efeitos.dominio.modelos import (
    Alerta,
    ClasseDoEfeito,
    Conferencia,
    ConflitoDeOrigem,
    Desfecho,
    Efeito,
    EfeitoDesconhecido,
    EfeitoRecusado,
    EstadoDaOperacao,
    LimitesDoDespacho,
    ModoDaTentativa,
    MotivoDoAlerta,
    OperacaoRegistrada,
    PedidoDeOperacao,
    PedidoInvalido,
    Reconciliacao,
    Reconciliado,
    RefAgregado,
    SituacaoDaOperacao,
    Tentativa,
    TipoDeDesfecho,
    Uso,
)
from core.efeitos.infra.despacho import (
    ConferenteDePrecondicoes,
    Despachante,
    ProvedorDeEfeito,
)
from core.efeitos.infra.repositorio import (
    efeitos_travados,
    liberar_efeitos,
    listar_falhas,
    listar_pendencias,
    registrar_operacao,
    situacao,
    total_de_uso,
    travar_efeitos,
)

__all__ = [
    "Alerta",
    "ClasseDoEfeito",
    "Conferencia",
    "ConferenteDePrecondicoes",
    "ConflitoDeOrigem",
    "Desfecho",
    "Despachante",
    "Efeito",
    "EfeitoDesconhecido",
    "EfeitoRecusado",
    "EstadoDaOperacao",
    "LimitesDoDespacho",
    "ModoDaTentativa",
    "MotivoDoAlerta",
    "OperacaoRegistrada",
    "PedidoDeOperacao",
    "PedidoInvalido",
    "ProvedorDeEfeito",
    "Reconciliacao",
    "Reconciliado",
    "RefAgregado",
    "SituacaoDaOperacao",
    "Tentativa",
    "TipoDeDesfecho",
    "Uso",
    "efeitos_travados",
    "liberar_efeitos",
    "listar_falhas",
    "listar_pendencias",
    "registrar_operacao",
    "situacao",
    "total_de_uso",
    "travar_efeitos",
]
