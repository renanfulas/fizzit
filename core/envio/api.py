"""Interface pública do módulo `envio`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Controle bot/humano com versão (C0.6; ADR-54, ADR-58, ADR-96): `estado_do_controle`, `assumir`,
`devolver_ao_bot` e `encerrar_atendimento` (ADR-115); `responder(tx, chave, PedidoDeResposta)`
registra a resposta do bot na outbox de `core/efeitos` como operação `conversacional` só se o bot
está no controle na versão do pedido; `ConferenteDoControle` confere a mesma versão, com a mesma
trava, na admissão de cada tentativa. `montar_resposta` fixa na carga a última mensagem vista, e
`montar_envio` refaz dela o `Envio` de cada tentativa (C0.21; ADR-110). O status do Chatwoot não
muda o controle (ADR-96, condição 4). `listar_escalados`, `reenviar_escalado` e
`descartar_escalado` são a decisão do gerente sobre a mensagem que escalou (ADR-131). Toda função
recebe a transação da etapa e nunca a confirma
(ADR-82). Detalhes em `core/envio/README.md`.
"""

from __future__ import annotations

from core.envio.dominio.carga import CargaInvalida, carga_do_envio, montar_envio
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
    bot_no_controle,
    conversas_com_resposta_em_aberto,
    devolver_ao_bot,
    encerrar_atendimento,
    estado_do_controle,
    montar_resposta,
    responder,
    resposta_em_aberto,
)
from core.envio.servicos.escalados import (
    descartar_escalado,
    listar_escalados,
    reenviar_escalado,
)

__all__ = [
    "ACAO_RESPOSTA",
    "AGREGADO_CONVERSA",
    "CargaInvalida",
    "ConferenteDoControle",
    "Controle",
    "EstadoDoControle",
    "MotivoDaRecusa",
    "PedidoDeResposta",
    "RespostaRecusada",
    "RespostaRegistrada",
    "assumir",
    "bot_no_controle",
    "carga_do_envio",
    "conversas_com_resposta_em_aberto",
    "descartar_escalado",
    "devolver_ao_bot",
    "encerrar_atendimento",
    "estado_do_controle",
    "listar_escalados",
    "montar_envio",
    "montar_resposta",
    "reenviar_escalado",
    "responder",
    "resposta_em_aberto",
]
