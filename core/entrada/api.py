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
from core.entrada.dominio.mensagem import (
    CapturaPendente,
    Envelope,
    LeituraDaFila,
    RefConversa,
    codigo_http,
)
from core.entrada.dominio.modelos import (
    MAXIMO_CREDENCIAL,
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
    MedidaDaInterpretacao,
    MotivoDeAlerta,
    MotivoDeRecusa,
    Preparado,
    QuarentenaVencida,
    Recusada,
    RegistroDeDescarte,
    ReprocessoNaoConfirmado,
    RequisicaoDeEntrada,
    ResultadoDaEntrada,
    VersoesDoIndice,
)
from core.entrada.infra.cifra import CifraDaQuarentenaPorChave
from core.entrada.servicos.admissao import (
    LOTE_DE_DESCARTE,
    ContaDaTransacaoDivergente,
    Entrada,
    Entregar,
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

__all__ = [
    "FALHAS_DE_LEITURA_PADRAO",
    "LIMITE_DE_CAPTURAS",
    "LOTE_DE_DESCARTE",
    "MAXIMO_CREDENCIAL",
    "MAXIMO_EXCLUIDAS",
    "PREFIXO_DA_QUARENTENA",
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
    "LimitesDaEntrada",
    "MensagemInvalida",
    "MedidaDaInterpretacao",
    "MensagemRecebida",
    "MotivoDeAlerta",
    "MotivoDeRecusa",
    "Preparado",
    "QuarentenaVencida",
    "ReprocessoNaoConfirmado",
    "Recusada",
    "RefConversa",
    "RegistroDeDescarte",
    "RequisicaoDeEntrada",
    "ResultadoDaEntrada",
    "VersoesDoIndice",
    "capturas_pendentes",
    "codigo_http",
    "conta_da_quarentena",
    "conversas_pendentes",
    "conversas_sem_resposta",
    "devolver_a_fila",
    "envelopes_ilegiveis",
    "envelopes_pendentes",
    "ler_envelope",
    "ler_pendentes",
    "marcar_consumidos",
    "registrar_leitura",
]
