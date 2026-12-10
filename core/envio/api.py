"""Interface pública do módulo `envio`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Controle bot/humano com versão (C0.6; ADR-54, ADR-58, ADR-96): `estado_do_controle`, `assumir` e
`devolver_ao_bot`; `responder(tx, chave, PedidoDeResposta)` registra a resposta do bot na outbox
de `core/efeitos` como operação `conversacional` só se o bot está no controle na versão do
pedido; `ConferenteDoControle` confere a mesma versão, com a mesma trava, na admissão de cada
tentativa. O status do Chatwoot não muda o controle (ADR-96, condição 4). Toda função recebe a
transação da etapa e nunca a confirma (ADR-82). Detalhes em `core/envio/README.md`.
"""

from __future__ import annotations

from core.envio.dominio.controle import (
    ACAO_RESPOSTA,
    AGREGADO_CONVERSA,
    Controle,
    EstadoDoControle,
    MotivoDaRecusa,
    PedidoDeResposta,
    RespostaRecusada,
    RespostaRegistrada,
)
from core.envio.servicos.controle import (
    ConferenteDoControle,
    assumir,
    devolver_ao_bot,
    estado_do_controle,
    responder,
)

__all__ = [
    "ACAO_RESPOSTA",
    "AGREGADO_CONVERSA",
    "ConferenteDoControle",
    "Controle",
    "EstadoDoControle",
    "MotivoDaRecusa",
    "PedidoDeResposta",
    "RespostaRecusada",
    "RespostaRegistrada",
    "assumir",
    "devolver_ao_bot",
    "estado_do_controle",
    "responder",
]
