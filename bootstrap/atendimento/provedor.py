"""`ProvedorDeEfeito` da outbox sobre os transportes das contas (C0.9; ADR-68, ADR-110).

Cada tentativa refaz o `Envio` só da carga registrada e da chave da operação. A consulta de
reconciliação usa a conversa do envio registrado, nunca uma atual (ADR-108). Recusa do transporte,
que não enviou nada, vira `EfeitoRecusado`; o que não se sabe vira resultado desconhecido.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Protocol

from contracts.canal import (
    CanalRef,
    ConteudoNaoSuportado,
    Envio,
    ForaDaJanela,
    Recibo,
    RecusadoPeloProvedor,
    ResultadoDesconhecido,
)
from contracts.reconciliacao import (
    ClasseDoEfeito,
    ConsultaDeReconciliacao,
    ResultadoDaReconciliacao,
)
from contracts.status_de_entrega import ConsultaDeStatus, StatusLido
from core.efeitos.api import (
    Efeito,
    EfeitoDesconhecido,
    EfeitoRecusado,
    Reconciliacao,
    Reconciliado,
)
from core.envio.api import ACAO_RESPOSTA, CargaInvalida, montar_envio

MARGEM_PADRAO = timedelta(seconds=10)
"""Quanto precisa faltar para o prazo da tentativa: o tempo-limite do transporte e folga."""


class Transporte(Protocol):
    def enviar(self, envio: Envio) -> Recibo: ...

    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao: ...

    def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido: ...


class ProvedorDosCanais:
    def __init__(
        self,
        transportes: Mapping[CanalRef, Transporte],
        *,
        relogio: Callable[[], datetime],
        margem: timedelta = MARGEM_PADRAO,
    ) -> None:
        self._transportes = dict(transportes)
        self._relogio = relogio
        self._margem = margem

    def _envio(self, efeito: Efeito) -> tuple[Envio, Transporte]:
        """Só resposta de conversa é ligada aqui. Levanta antes de qualquer chamada."""
        if efeito.acao != ACAO_RESPOSTA:
            raise EfeitoRecusado("acao-desconhecida", definitivo=True)
        try:
            envio = montar_envio(efeito.carga, efeito.chave_idempotencia)
        except CargaInvalida:
            raise EfeitoRecusado("carga-invalida", definitivo=True) from None
        canal = envio.destinatario.canal
        transporte = self._transportes.get(canal)
        if transporte is None or canal.tenant_id != efeito.conta:
            raise EfeitoRecusado("canal-desconhecido", definitivo=False)
        return envio, transporte

    def executar(self, efeito: Efeito) -> str:
        envio, transporte = self._envio(efeito)
        if efeito.prazo - self._relogio() < self._margem:
            raise EfeitoDesconhecido  # não cabe até o prazo: não envia (contrato de `Efeito`)
        try:
            recibo = transporte.enviar(envio)
        except RecusadoPeloProvedor as erro:
            raise EfeitoRecusado(erro.codigo, definitivo=erro.definitivo) from None
        except ForaDaJanela:
            raise EfeitoRecusado("fora-da-janela", definitivo=True) from None
        except ConteudoNaoSuportado:
            raise EfeitoRecusado("conteudo-nao-suportado", definitivo=True) from None
        except ResultadoDesconhecido:
            raise EfeitoDesconhecido from None
        return str(recibo.id_externo)

    def ler_status(self, efeito: Efeito, id_externo: str) -> StatusLido:
        try:
            envio, transporte = self._envio(efeito)
        except EfeitoRecusado:
            return StatusLido.indeterminado()
        return transporte.ler_status(
            ConsultaDeStatus(
                tenant_id=efeito.conta,
                canal=envio.destinatario.canal,
                id_externo=id_externo,
                conversa=envio.conversa,
            )
        )

    def reconciliar(self, efeito: Efeito) -> Reconciliado:
        try:
            envio, transporte = self._envio(efeito)
        except EfeitoRecusado:
            return Reconciliado(situacao=Reconciliacao.INDETERMINADO)
        resultado = transporte.reconciliar(
            ConsultaDeReconciliacao(
                tenant_id=efeito.conta,
                canal=envio.destinatario.canal,
                chave_idempotencia=envio.chave_idempotencia,
                destinatario=str(efeito.destinatario),
                classe_do_efeito=ClasseDoEfeito.CONVERSACIONAL,
                conversa=envio.conversa,
            )
        )
        return Reconciliado(
            situacao=Reconciliacao(resultado.situacao.value), id_externo=resultado.id_externo
        )
