"""Interface pública do módulo `conversas`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

- Worker do turno (C0.6): `Turnos(chaves=..., relogio=..., limites=LimitesDoTurno(...))` com
  `reivindicar(tx)` (etapa 1, transação curta) e `concluir(tx, reivindicacao)` (etapa 3, revalida
  geração e prazo); `listar_turnos(tx, conversa_id)`. Uma conversa por vez, em ordem; nesta tarefa
  o turno só é registrado (modelo, rascunho e resposta: F1 e C0.9). `Turnos.vigiar(tx)` alerta
  conversa sem resposta e `rearmar(tx, conversa_id)` solta a conversa que esgotou as tentativas
  (A2 do #69) ou as respostas refeitas. `ref_da_conversa(tx, conversa_id)` diz qual é a conversa no
  provedor. Detalhes no README.
- Conversa que mudou antes do envio (C0.21; ADR-110): `Reivindicacao.ultima_vista` vai na resposta,
  registrada com `origem_da_resposta(turno_id)`; `Turnos.refazer` é a porta
  `core.efeitos.api.RefazResposta` do despachante.
- Atendente humano (C0.24; ADR-115): `ControlePeloCanal` é a porta `ControleDaConversa` da leitura:
  quem escreve no canal assume a conversa, e quem encerra o atendimento a devolve ao bot.
- Copiloto (C1.7; ADR-88, ADR-89): `Copiloto.preparar(tx, ...)` é a etapa 1 do turno com modelo e
  `Copiloto.aplicar(tx, preparo, resultado)`, a etapa 3, que revalida tudo antes de gravar. Entre as
  duas, sem transação, roda `core.agente.api.Agente`. `bot_autorizado(tx, bot_id, escopo)` diz se o
  bot ainda pode ler as conversas e o catálogo da loja.
- Grupo sem sugestão (C1.10; ADR-76): `preparar` sorteia o grupo da conversa uma vez, pela
  `AlvoDoCopiloto.fracao_sem_sugestao`, e o grava. `Preparo.observacao` e, no grupo sem sugestão,
  `Parada.observacao` (`ObservacaoDaConversa`) dão o que os fatos de `contracts.medicao` pedem.
  `origem_da_nota(turno_id)` é a origem da nota privada na outbox.
- Cartão no chat (ADR-103): `aviso_de_cartao(reivindicacao.envelopes)` devolve o texto fixo de
  segurança, ou `None` se o cliente não mandou cartão. Aceita também as falas transcritas.
- Áudio (C1.8; ADR-138): com `AlvoDoCopiloto.transcreve`, o `Preparo` traz em `midias` os anexos que
  faltam virar texto. Quem roda a etapa 2 os transcreve (`core.midia.api`) e chama
  `com_transcricao(preparo, transcritas)`; sem texto ou com cartão falado, fecha o turno com
  `Copiloto.encerrar(tx, preparo, motivo)`.
"""

from __future__ import annotations

from core.conversas.dominio.aviso_de_cartao import AVISO_DE_CARTAO, aviso_de_cartao
from core.conversas.dominio.copiloto import (
    AlvoDoCopiloto,
    Aplicada,
    MotivoDaParada,
    MotivoDaRecusa,
    MotivoDoAlertaDoCopiloto,
    ObservacaoDaConversa,
    Parada,
    Preparo,
    ProvedorLigado,
    Recusada,
    com_transcricao,
)
from core.conversas.dominio.turno import (
    MODULO_DO_ALERTA,
    AlertaDoTurno,
    LimitesDoTurno,
    MotivoDoAlertaDoTurno,
    Reivindicacao,
    TurnoRegistrado,
    origem_da_nota,
    origem_da_resposta,
)
from core.conversas.servicos.atendente import ControlePeloCanal
from core.conversas.servicos.copiloto import Copiloto, bot_autorizado
from core.conversas.servicos.turnos import Turnos, listar_turnos, rearmar, ref_da_conversa

__all__ = [
    "AVISO_DE_CARTAO",
    "MODULO_DO_ALERTA",
    "AlertaDoTurno",
    "AlvoDoCopiloto",
    "Aplicada",
    "ControlePeloCanal",
    "Copiloto",
    "LimitesDoTurno",
    "MotivoDaParada",
    "MotivoDaRecusa",
    "MotivoDoAlertaDoCopiloto",
    "MotivoDoAlertaDoTurno",
    "ObservacaoDaConversa",
    "Parada",
    "Preparo",
    "ProvedorLigado",
    "Recusada",
    "Reivindicacao",
    "TurnoRegistrado",
    "Turnos",
    "aviso_de_cartao",
    "bot_autorizado",
    "com_transcricao",
    "listar_turnos",
    "origem_da_nota",
    "origem_da_resposta",
    "rearmar",
    "ref_da_conversa",
]
