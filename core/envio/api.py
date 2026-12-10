"""Interface pública do módulo `envio`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Controle bot/humano com versão (C0.6; ADR-54, ADR-58, ADR-66, ADR-96 condição 4). O estado
bot/humano é a versão de controle do core; o status da conversa no Chatwoot é só sinal até o
ensaio da pergunta 5 do spike, e nada aqui o lê.

- `estado_do_controle(tx, conversa_id) -> EstadoDoControle` (só lê; sem registro, `BOT` versão 0).
- `assumir(tx, conversa_id)` e `devolver_ao_bot(tx, conversa_id)`: trocam o controle e sobem a
  versão, com trava na linha do controle; repetir a mesma troca não muda a versão.
- `responder(tx, chave, PedidoDeResposta(...)) -> RespostaRegistrada | RespostaRecusada`: na
  etapa 3 do turno, sob a mesma trava; versão diferente dá `controle_mudou`, humano no controle dá
  `humano_no_controle`, e nada vai para a outbox. Senão registra em `core.efeitos` uma operação
  `CONVERSACIONAL` do agregado `AGREGADO_CONVERSA` com a versão de controle do pedido.
- `ConferenteDoControle()`: conferente de precondições de `core.efeitos` para o agregado
  `AGREGADO_CONVERSA`; o `bootstrap/` o registra para esse tipo. Tomada por humano faz a resposta
  antiga cair como `bloqueada` (`controle_mudou`) na admissão; o transacional segue (ADR-58).

Toda função recebe a transação da etapa e nunca confirma, desfaz nem abre outra (ADR-82).
Detalhes em `core/envio/README.md`.
"""

from __future__ import annotations

from core.envio.dominio.controle import (
    AGREGADO_CONVERSA,
    Controle,
    EstadoDoControle,
    MotivoDaRecusa,
    PedidoDeResposta,
    RespostaRecusada,
    RespostaRegistrada,
)
from core.envio.infra.controle import (
    ConferenteDoControle,
    assumir,
    devolver_ao_bot,
    estado_do_controle,
    responder,
)

__all__ = [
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
