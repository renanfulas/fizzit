"""Interface pública do módulo `entrada`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Admissão pré-conta e quarentena cifrada com limites (ADR-57, ADR-59, ADR-71). O `bootstrap/`
monta a `Entrada` com a porta de consulta das rotas (`contracts.rotas.DiretorioDeRotas`, só
`resolver`), o autenticador da origem, a cifra da quarentena, as chaves das contas, os limites, o
relógio UTC e o passo seguinte da admissão normal (`entregar`). A `api` nunca abre, confirma nem
desfaz transação (ADR-82): o `bootstrap/` chama `preparar` sem transação e `gravar` numa
transação curta aberta com `preparado.conta`, e só responde 200 depois do commit de um resultado
com `ack=True`. O id do evento fica cifrado e deduplicado por índice cego (`VersoesDoIndice`,
ADR-98).

Envelope da conta e fila do turno (C0.6): `Envelopes(chaves=..., interpretador=...)` é o
`entregar` da `Entrada`; `conversas_pendentes`, `conversas_sem_resposta`, `envelopes_pendentes`,
`ler_pendentes`, `registrar_leitura`, `devolver_a_fila`, `envelopes_ilegiveis`,
`ler_envelope`, `marcar_consumidos` e `capturas_pendentes`
recebem a transação da etapa. `codigo_http(resultado)` dá a resposta ao provedor depois do commit
(nunca 200 para `Recusada`). A porta `InterpretadorDeEvento`, `MensagemRecebida`,
`MensagemInvalida` e as constantes do tempo-limite vêm do contrato `contracts.interpretacao` (v1) e
são reexportadas aqui; o core aplica `blindar` ao interpretador recebido, sem confiar que o
conector o fez. Detalhes em `core/entrada/README.md`.

Mensagem que a interpretação recusa (ADR-100, item 1(a)): vira item da quarentena **na própria
conta** (`EmQuarentena(motivo="interpretacao")`, ACK depois do commit), cifrado com a chave da
conta, com backlog, taxa e retenção da conta (`LimitesDaQuarentenaDaConta`, dados pelo
`limites_da_conta` da `Entrada`) e alerta durável (`MODULO_DO_ALERTA`, `MotivoDoAlertaDuravel`).
O operador lista com `Entrada.listar_quarentena_da_conta`, reprocessa pelo mesmo protocolo do #78
e o job de retenção chama `Entrada.descartar_vencidas_da_conta` na transação de cada conta.

Entrada por leitura (C0.20, ADR-110): `LeituraDoCanal` lê as conversas pela porta
`contracts.leitura.LeitorDeConversas` e grava cada mensagem de cliente uma vez, na mesma fila. As
etapas de rede (`listar`, `ler`) e as de transação (`iniciar`, `planejar`, `planejar_aviso`,
`gravar`, `vigiar`) são separadas; quem as alterna é o `bootstrap/`. `ultima_vista` dá o que o envio
confere antes de sair, e `fixar_vista` guarda o que o turno viu. `devolver_para_releitura` devolve à
fila as mensagens da resposta que caiu porque a conversa mudou; `espera_releitura` diz se a leitura
exigida ainda não veio, e `conversas_a_reler` lista as que a esperam, para o worker lê-las já
(C0.21). `ControleDaConversa` é a porta por onde a leitura avisa que um humano assumiu a conversa ou
a encerrou (C0.24, ADR-115); quem a cumpre é `core.conversas`.

Retenção (issue #230, ADR-129): `RetencaoDaEntrada.etapas` apaga, um lote por transação da conta, o
que passou dos prazos de `LimitesDaRetencao`; `atrasada` diz ao `bootstrap/` se a limpeza parou.
"""

from __future__ import annotations

from contracts.interpretacao import (
    TAMANHO_DE_REFERENCIA,
    TEMPO_LIMITE_DO_INTERPRETADOR,
    ErroDeInterpretacao,
    InterpretadorDeEvento,
    MensagemInvalida,
    MensagemRecebida,
)
from core.entrada.dominio.conta import PREFIXO_DA_QUARENTENA, conta_da_quarentena
from core.entrada.dominio.envelope import ConteudoDivergente
from core.entrada.dominio.leitura import (
    LeituraFeita,
    LimitesDaLeitura,
    Listagem,
    PlanoDeLeitura,
    ResultadoDaLeitura,
    Varredura,
)
from core.entrada.dominio.mensagem import (
    CapturaPendente,
    Envelope,
    LeituraDaFila,
    RefConversa,
    codigo_http,
)
from core.entrada.dominio.modelos import (
    MAXIMO_CREDENCIAL,
    MODULO_DO_ALERTA,
    Admitida,
    AlertaAgregado,
    Autenticador,
    CifraDaQuarentena,
    Duplicada,
    EmQuarentena,
    EventoAdmitido,
    EventoAutenticado,
    ItemDaQuarentena,
    LimitesDaEntrada,
    LimitesDaQuarentenaDaConta,
    MedidaDaInterpretacao,
    MotivoDaQuarentena,
    MotivoDeAlerta,
    MotivoDeRecusa,
    MotivoDoAlertaDuravel,
    Preparado,
    QuarentenaVencida,
    Recusada,
    RegistroDeDescarte,
    ReprocessoNaoConfirmado,
    RequisicaoDeEntrada,
    ResultadoDaEntrada,
    VersoesDoIndice,
)
from core.entrada.dominio.retencao import RETENCAO_MINIMA_DAS_TRILHAS, LimitesDaRetencao
from core.entrada.infra.cifra import CifraDaQuarentenaPorChave
from core.entrada.servicos.admissao import (
    LIMITE_DE_LISTAGEM,
    LOTE_DE_DESCARTE,
    ContaDaTransacaoDivergente,
    Entrada,
    Entregar,
    LimitesPorConta,
)
from core.entrada.servicos.envelopes import (
    FALHAS_DE_LEITURA_PADRAO,
    LIMITE_DE_CAPTURAS,
    MAXIMO_EXCLUIDAS,
    Envelopes,
    capturas_pendentes,
    conversas_pendentes,
    conversas_sem_resposta,
    devolver_a_fila,
    envelopes_ilegiveis,
    envelopes_pendentes,
    ler_envelope,
    ler_pendentes,
    marcar_consumidos,
    registrar_leitura,
)
from core.entrada.servicos.leitura import (
    ControleDaConversa,
    LeituraDoCanal,
    conversas_a_reler,
    devolver_para_releitura,
    espera_releitura,
    fixar_vista,
    ultima_vista,
)
from core.entrada.servicos.retencao import RetencaoDaEntrada

__all__ = [
    "FALHAS_DE_LEITURA_PADRAO",
    "LIMITE_DE_CAPTURAS",
    "LIMITE_DE_LISTAGEM",
    "LOTE_DE_DESCARTE",
    "MAXIMO_CREDENCIAL",
    "MAXIMO_EXCLUIDAS",
    "MODULO_DO_ALERTA",
    "PREFIXO_DA_QUARENTENA",
    "RETENCAO_MINIMA_DAS_TRILHAS",
    "TAMANHO_DE_REFERENCIA",
    "TEMPO_LIMITE_DO_INTERPRETADOR",
    "Admitida",
    "AlertaAgregado",
    "Autenticador",
    "CapturaPendente",
    "CifraDaQuarentena",
    "CifraDaQuarentenaPorChave",
    "ContaDaTransacaoDivergente",
    "ConteudoDivergente",
    "ControleDaConversa",
    "Duplicada",
    "EmQuarentena",
    "ErroDeInterpretacao",
    "Entrada",
    "Entregar",
    "Envelope",
    "Envelopes",
    "EventoAdmitido",
    "EventoAutenticado",
    "InterpretadorDeEvento",
    "ItemDaQuarentena",
    "LeituraDaFila",
    "LeituraDoCanal",
    "LeituraFeita",
    "LimitesDaEntrada",
    "LimitesDaLeitura",
    "LimitesDaQuarentenaDaConta",
    "LimitesDaRetencao",
    "LimitesPorConta",
    "Listagem",
    "MensagemInvalida",
    "MedidaDaInterpretacao",
    "MensagemRecebida",
    "MotivoDaQuarentena",
    "MotivoDeAlerta",
    "MotivoDeRecusa",
    "MotivoDoAlertaDuravel",
    "PlanoDeLeitura",
    "Preparado",
    "QuarentenaVencida",
    "ReprocessoNaoConfirmado",
    "Recusada",
    "RefConversa",
    "RegistroDeDescarte",
    "RequisicaoDeEntrada",
    "ResultadoDaEntrada",
    "ResultadoDaLeitura",
    "RetencaoDaEntrada",
    "Varredura",
    "VersoesDoIndice",
    "capturas_pendentes",
    "codigo_http",
    "conta_da_quarentena",
    "conversas_a_reler",
    "conversas_pendentes",
    "conversas_sem_resposta",
    "devolver_a_fila",
    "devolver_para_releitura",
    "envelopes_ilegiveis",
    "envelopes_pendentes",
    "espera_releitura",
    "fixar_vista",
    "ler_envelope",
    "ler_pendentes",
    "marcar_consumidos",
    "registrar_leitura",
    "ultima_vista",
]
