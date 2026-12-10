"""Interface pública do módulo `entrada`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Admissão pré-conta e quarentena cifrada com limites (ADR-57, ADR-59, ADR-71). O `bootstrap/`
monta a `Entrada` com a porta de consulta das rotas (`contracts.rotas.DiretorioDeRotas`, só
`resolver`), o autenticador da origem, a cifra da quarentena, os limites, o relógio UTC e o passo
seguinte da admissão normal (`entregar`). A `api` nunca abre, confirma nem desfaz transação
(ADR-82): o `bootstrap/` chama `preparar` sem transação e `gravar` numa transação curta aberta com
`preparado.conta`, e só responde 200 depois do commit de um resultado com `ack=True`.

Envelope durável e fila do turno (C0.6): o `bootstrap/` monta `Envelopes(chaves=...,
interpretador=...)` e passa `envelopes.entregar` como `entregar` da `Entrada`; o worker do turno
lê a fila por `conversas_pendentes`, `envelopes_pendentes`, `ler_envelope` e `marcar_consumidos`;
a captura de mídia, por `capturas_pendentes`. `codigo_http(resultado)` dá a resposta ao provedor
(200 só para entrada durável). `MensagemRecebida` e `InterpretadorDeEvento` moram aqui até o
`arquiteto-contratos` publicá-los em `contracts/`. Detalhes em `core/entrada/README.md`.
"""

from __future__ import annotations

from core.entrada.dominio.conta import PREFIXO_DA_QUARENTENA, conta_da_quarentena
from core.entrada.dominio.envelope import ConteudoDivergente
from core.entrada.dominio.mensagem import (
    MAXIMO_DE_MIDIAS,
    CapturaPendente,
    Envelope,
    InterpretadorDeEvento,
    MensagemInvalida,
    MensagemRecebida,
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
    MotivoDeAlerta,
    MotivoDeRecusa,
    Preparado,
    QuarentenaVencida,
    Recusada,
    RegistroDeDescarte,
    RequisicaoDeEntrada,
    ResultadoDaEntrada,
)
from core.entrada.infra.cifra import CifraDaQuarentenaPorChave
from core.entrada.servicos.admissao import (
    LOTE_DE_DESCARTE,
    ContaDaTransacaoDivergente,
    Entrada,
    Entregar,
)
from core.entrada.servicos.envelopes import (
    Envelopes,
    capturas_pendentes,
    conversas_pendentes,
    envelopes_pendentes,
    ler_envelope,
    marcar_consumidos,
)

__all__ = [
    "LOTE_DE_DESCARTE",
    "MAXIMO_CREDENCIAL",
    "MAXIMO_DE_MIDIAS",
    "PREFIXO_DA_QUARENTENA",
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
    "Entrada",
    "Entregar",
    "Envelope",
    "Envelopes",
    "EventoAdmitido",
    "EventoAutenticado",
    "InterpretadorDeEvento",
    "ItemDaQuarentena",
    "LimitesDaEntrada",
    "MensagemInvalida",
    "MensagemRecebida",
    "MotivoDeAlerta",
    "MotivoDeRecusa",
    "Preparado",
    "QuarentenaVencida",
    "Recusada",
    "RefConversa",
    "RegistroDeDescarte",
    "RequisicaoDeEntrada",
    "ResultadoDaEntrada",
    "capturas_pendentes",
    "codigo_http",
    "conta_da_quarentena",
    "conversas_pendentes",
    "envelopes_pendentes",
    "ler_envelope",
    "marcar_consumidos",
]
