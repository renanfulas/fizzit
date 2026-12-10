"""Interface pública do módulo `entrada`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Admissão pré-conta e quarentena cifrada com limites (ADR-57, ADR-59, ADR-71). O `bootstrap/`
monta a `Entrada` com a porta de consulta das rotas (`contracts.rotas.DiretorioDeRotas`, só
`resolver`), o autenticador da origem, a cifra da quarentena, os limites, o relógio UTC e o passo
seguinte da admissão normal (`entregar`). A `api` nunca abre, confirma nem desfaz transação
(ADR-82): o `bootstrap/` chama `preparar` sem transação e `gravar` numa transação curta aberta com
`preparado.conta`, e só responde 200 depois do commit de um resultado com `ack=True`.
Detalhes em `core/entrada/README.md`.
"""

from __future__ import annotations

from core.entrada.dominio.conta import PREFIXO_DA_QUARENTENA, conta_da_quarentena
from core.entrada.dominio.envelope import ConteudoDivergente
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

__all__ = [
    "LOTE_DE_DESCARTE",
    "MAXIMO_CREDENCIAL",
    "PREFIXO_DA_QUARENTENA",
    "Admitida",
    "AlertaAgregado",
    "Autenticador",
    "CifraDaQuarentena",
    "CifraDaQuarentenaPorChave",
    "ContaDaTransacaoDivergente",
    "ConteudoDivergente",
    "Duplicada",
    "EmQuarentena",
    "Entrada",
    "Entregar",
    "EventoAdmitido",
    "EventoAutenticado",
    "ItemDaQuarentena",
    "LimitesDaEntrada",
    "MotivoDeAlerta",
    "MotivoDeRecusa",
    "Preparado",
    "QuarentenaVencida",
    "Recusada",
    "RegistroDeDescarte",
    "RequisicaoDeEntrada",
    "ResultadoDaEntrada",
    "conta_da_quarentena",
]
