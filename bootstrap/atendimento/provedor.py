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
    CanalDivergente,
    CanalRef,
    ConteudoNaoSuportado,
    ConversaNoCanal,
    Envio,
    ForaDaJanela,
    Recibo,
    RecusadoPeloProvedor,
    ResultadoDesconhecido,
)
from contracts.nota import NotaExposta, NotaPublicada, PedidoDeNota
from contracts.provedor import (
    ChaveDeOperacaoReutilizada,
    ConsultaIndisponivel,
    NaoLocalizado,
    OperacaoDesconhecida,
    OperacaoRecusada,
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
from core.envio.api import ACAO_NOTA, ACAO_RESPOSTA, CargaInvalida, montar_envio, montar_nota

MARGEM_PADRAO = timedelta(seconds=10)
"""Quanto precisa faltar para o prazo da tentativa: o tempo-limite do transporte e folga."""


class Transporte(Protocol):
    def enviar(self, envio: Envio) -> Recibo: ...

    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao: ...

    def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido: ...


class NotasDoCanal(Protocol):
    """`PublicadorDeNota` e `ConsultaDeNota` de um canal."""

    def publicar(self, pedido: PedidoDeNota) -> NotaPublicada: ...

    def consultar_por_chave(
        self, conversa: ConversaNoCanal, chave: str
    ) -> NotaPublicada | NaoLocalizado: ...


def _ninguem(*_: object) -> None:
    return None


def _avisado(*_: object) -> bool:
    return True


def _livre(*_: object) -> bool:
    return False


class ProvedorDosCanais:
    def __init__(
        self,
        transportes: Mapping[CanalRef, Transporte],
        *,
        relogio: Callable[[], datetime],
        margem: timedelta = MARGEM_PADRAO,
        notas: Mapping[CanalRef, NotasDoCanal] | None = None,
        ao_publicar: Callable[[Efeito], None] = _ninguem,
        ao_expor: Callable[[CanalRef, Efeito], bool] = _avisado,
        parada: Callable[[CanalRef], bool] = _livre,
    ) -> None:
        """`ao_publicar` recebe a nota confirmada como privada; `ao_expor`, a que saiu pública, e
        devolve `False` se ninguém foi avisado. `parada` é consultada antes de cada publicação."""
        self._transportes = dict(transportes)
        self._relogio = relogio
        self._margem = margem
        self._notas = dict(notas or {})
        self._ao_publicar = ao_publicar
        self._ao_expor = ao_expor
        self._parada = parada

    def _nota(self, efeito: Efeito) -> tuple[PedidoDeNota, NotasDoCanal]:
        """Levanta antes de qualquer chamada."""
        try:
            pedido = montar_nota(efeito.carga, efeito.chave_idempotencia)
        except CargaInvalida:
            raise EfeitoRecusado("carga-invalida", definitivo=True) from None
        canal = pedido.conversa.canal
        notas = self._notas.get(canal)
        if notas is None or canal.tenant_id != efeito.conta:
            raise EfeitoRecusado("canal-desconhecido", definitivo=False)
        return pedido, notas

    def _publicar_nota(self, efeito: Efeito) -> str:
        pedido, notas = self._nota(efeito)
        # Também a nota que já estava na fila quando o canal parou (ADR-125).
        if self._parada(pedido.conversa.canal):
            raise EfeitoRecusado("notas-paradas", definitivo=True)
        if efeito.prazo - self._relogio() < self._margem:
            raise EfeitoDesconhecido
        try:
            recibo = notas.publicar(pedido)
        except NotaExposta:  # o cliente pode ter visto: alerta já e para o canal (ADR-125)
            self._ao_expor(pedido.conversa.canal, efeito)
            raise EfeitoRecusado("nota-exposta", definitivo=True) from None
        except OperacaoRecusada as erro:
            raise EfeitoRecusado(erro.codigo, definitivo=erro.definitiva) from None
        except ChaveDeOperacaoReutilizada:
            raise EfeitoRecusado("chave-reutilizada", definitivo=True) from None
        except CanalDivergente:
            raise EfeitoRecusado("canal-divergente", definitivo=True) from None
        except OperacaoDesconhecida:
            raise EfeitoDesconhecido from None
        self._ao_publicar(efeito)
        return str(recibo.id_externo)

    def _consultar_nota(self, efeito: Efeito) -> Reconciliado:
        indeterminado = Reconciliado(situacao=Reconciliacao.INDETERMINADO)
        try:
            pedido, notas = self._nota(efeito)
        except EfeitoRecusado:
            return indeterminado
        try:
            achada = notas.consultar_por_chave(pedido.conversa, efeito.chave_idempotencia)
        except NotaExposta:  # existe e é pública: conta como feita, para nunca repetir
            if not self._ao_expor(pedido.conversa.canal, efeito):
                return indeterminado  # ninguém foi avisado: a próxima leitura tenta de novo
            return Reconciliado(situacao=Reconciliacao.EFETIVADO)
        except (ConsultaIndisponivel, CanalDivergente):
            return indeterminado
        if isinstance(achada, NaoLocalizado):
            if achada.conclusiva:
                return Reconciliado(situacao=Reconciliacao.NAO_EFETIVADO)
            return indeterminado
        self._ao_publicar(efeito)
        return Reconciliado(situacao=Reconciliacao.EFETIVADO, id_externo=str(achada.id_externo))

    def _envio(self, efeito: Efeito) -> tuple[Envio, Transporte]:
        """A resposta ao cliente. Levanta antes de qualquer chamada."""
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
        if efeito.acao == ACAO_NOTA:
            return self._publicar_nota(efeito)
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
        if efeito.acao == ACAO_NOTA:
            return self._consultar_nota(efeito)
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
