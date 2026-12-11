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
`ConferenteDePrecondicoes`. Os alertas do despacho são gravados na transação da transição e
entregues depois do commit: `reservar_alertas(tx)`, `entregar_alertas(alertas)` sem transação e
`confirmar_alertas(tx, entrega)`.

Alertas duráveis para qualquer módulo de camada acima (issue #63), no mesmo padrão:

- `registrar_alerta(tx, modulo=, motivo=, referencia=, acao=, classe=, agora=, silencio=)`, na
  transação da transição; `motivo` é código de catálogo, nunca texto livre; alerta da conta (sem
  referência) não se repete enquanto o anterior não for entregue nem dentro do `silencio`;
- `reservar_alertas(tx, modulo=, agora=, reserva=, limite=)` curta; `entregar_alertas(alertas,
  coletor, id_de=)` sem transação, com disjuntor; `confirmar_alertas(tx, entrega, modulo=,
  agora=, espera=)` curta, só no módulo dado;
- `listar_alertas_pendentes(tx, modulo=None)`: o que ainda não chegou ao coletor.
"""

from __future__ import annotations

from core.efeitos.dominio.modelos import (
    Alerta,
    AlertaGravado,
    ClasseDoEfeito,
    Conferencia,
    ConflitoDeOrigem,
    Desfecho,
    Efeito,
    EfeitoDesconhecido,
    EfeitoRecusado,
    EntregaDeAlertas,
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
from core.efeitos.infra.alertas import (
    confirmar_alertas,
    entregar_alertas,
    listar_alertas_pendentes,
    registrar_alerta,
    reservar_alertas,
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
    "AlertaGravado",
    "ClasseDoEfeito",
    "Conferencia",
    "ConferenteDePrecondicoes",
    "ConflitoDeOrigem",
    "Desfecho",
    "Despachante",
    "Efeito",
    "EfeitoDesconhecido",
    "EfeitoRecusado",
    "EntregaDeAlertas",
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
    "confirmar_alertas",
    "efeitos_travados",
    "entregar_alertas",
    "liberar_efeitos",
    "listar_alertas_pendentes",
    "listar_falhas",
    "listar_pendencias",
    "registrar_alerta",
    "registrar_operacao",
    "reservar_alertas",
    "situacao",
    "total_de_uso",
    "travar_efeitos",
]
