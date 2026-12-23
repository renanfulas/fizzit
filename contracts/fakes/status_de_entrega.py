"""Fake do status de entrega v1 e casos de contrato. Contrato: status de entrega v1.

``TransporteComStatusFalso`` é o ``TransporteReconciliavelFalso`` com a porta
``LeitorDeStatusDeEntrega``: as três portas de um conector de canal numa instância. O "provedor" do
fake dá ``enviada`` a toda mensagem que recebeu, até o teste mudar com ``mudar_status`` (a recusa
posterior ao recibo é ``mudar_status(id, DeliveryStatus.FALHOU, codigo)``). Com
``leitura_por_conversa=True`` imita o Chatwoot: só acha a mensagem na conversa da consulta.

``casos_de_contrato`` devolve as verificações que valem para qualquer implementação que ofereça
``ChannelTransport`` e ``LeitorDeStatusDeEntrega`` no mesmo canal, no formato de
``contracts.fakes.canal.CasoDeContrato``. Cada caso recebe uma implementação nova, sem envios.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from contracts.canal import (
    CanalDivergente,
    CanalRef,
    ConversaNoCanal,
    DeliveryStatus,
    Envio,
    IdentidadeNoCanal,
    Recibo,
    Texto,
)
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.reconciliacao import TransporteReconciliavelFalso
from contracts.status_de_entrega import ConsultaDeStatus, StatusLido

ID_INEXISTENTE = "999999999"
"""Id que nenhum envio dos casos recebe; numérico, a forma do Chatwoot."""

_CONFIRMACOES = frozenset({DeliveryStatus.ENTREGUE, DeliveryStatus.LIDA})


def consulta_de_status_ficticia(
    canal: CanalRef, id_externo: str, *, conversa: str | None = None
) -> ConsultaDeStatus:
    """Consulta para o canal dado, na conta dele; ``conversa`` é o id no provedor."""
    return ConsultaDeStatus(
        tenant_id=canal.tenant_id,
        canal=canal,
        id_externo=id_externo,
        conversa=None if conversa is None else ConversaNoCanal(canal=canal, id=conversa),
    )


@dataclass
class TransporteComStatusFalso(TransporteReconciliavelFalso):
    """``ChannelTransport``, ``ReconciliadorDeEnvio`` e ``LeitorDeStatusDeEntrega`` em memória.

    - ``mudar_status``: o "provedor" passa a dar esse status à mensagem. Vale em qualquer ordem,
      inclusive de ``falhou`` de volta a ``enviada`` (alguém mandou tentar de novo).
    - ``apagar_mensagem``: a mensagem some do "provedor"; a leitura fica indeterminada.
    - ``programar_falha_ao_ler_status``: a próxima leitura de status falha por dentro com a exceção
      dada, e a resposta é indeterminada.
    - ``entregue`` e ``lida`` que o canal não declara saem como ``enviada``.
    - ``consultas_de_status`` guarda as consultas recebidas.
    """

    consultas_de_status: list[ConsultaDeStatus] = field(default_factory=list)
    _status: dict[str, StatusLido] = field(default_factory=dict)
    _apagadas: set[str] = field(default_factory=set)
    _falhas_ao_ler_status: list[Exception] = field(default_factory=list)

    def ler_status(self, consulta: ConsultaDeStatus) -> StatusLido:
        canal = self.descricao.canal
        if consulta.canal != canal or consulta.tenant_id != canal.tenant_id:
            raise CanalDivergente("consulta de outro canal ou conta")
        self.consultas_de_status.append(consulta)
        if self._falhas_ao_ler_status:
            self._falhas_ao_ler_status.pop(0)
            return StatusLido.indeterminado()
        achada = next(
            (m for m in self.enviadas if m.id_externo == consulta.id_externo),
            None,
        )
        if achada is None or consulta.id_externo in self._apagadas:
            return StatusLido.indeterminado()
        if self.leitura_por_conversa and (
            consulta.conversa is None or achada.envio.conversa != consulta.conversa
        ):
            return StatusLido.indeterminado()
        lido = self._status.get(consulta.id_externo, StatusLido(status=DeliveryStatus.ENVIADA))
        declarados = self.descricao.capacidades.status_informados or frozenset()
        if lido.status in _CONFIRMACOES and lido.status not in declarados:
            return StatusLido(status=DeliveryStatus.ENVIADA)
        return lido

    def mudar_status(
        self, id_externo: str, status: DeliveryStatus, codigo_erro: str | None = None
    ) -> None:
        """O "provedor" passa a dar ``status`` à mensagem ``id_externo``."""
        self._status[id_externo] = StatusLido(status=status, codigo_erro=codigo_erro)

    def apagar_mensagem(self, id_externo: str) -> None:
        self._apagadas.add(id_externo)

    def programar_falha_ao_ler_status(self, erro: Exception) -> None:
        self._falhas_ao_ler_status.append(erro)


# ---------------------------------------------------------------------------------------------
# Casos de contrato
# ---------------------------------------------------------------------------------------------

CASO_DECLARA_FALHOU = "quem lê status declara falhou"
CASO_ACEITA_NAO_E_ENTREGA = "mensagem recém-aceita não é falha nem entrega"
CASO_FALHA_DEPOIS_DO_RECIBO = "falha depois do recibo é lida como falhou"
CASO_FALHA_E_SO_DA_MENSAGEM = "a falha de uma mensagem não passa para outra"
CASO_CONFIRMACAO = "confirmação de entrega é lida"


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise AssertionError(mensagem)


def _ler(impl: Any, consulta: ConsultaDeStatus) -> Any:
    """A saída da leitura ou a exceção, para o caso reprovar sem repetir o valor dela."""
    try:
        return impl.ler_status(consulta)
    except Exception as erro:
        return erro


def _exigir_lido(saida: Any, impl: Any) -> StatusLido:
    _exigir(
        type(saida) is StatusLido,
        f"resultado fora do contrato: {type(saida).__name__}",
    )
    try:
        lido = StatusLido.model_validate(saida.model_dump())
    except ValueError:  # ValidationError, sem repetir o valor
        raise AssertionError("resultado fora do contrato: não passa na revalidação") from None
    declarados = impl.descrever().capacidades.status_informados or frozenset()
    _exigir(
        lido.status in {None, DeliveryStatus.ENVIADA} or lido.status in declarados,
        "status lido que o canal não declara em status_informados",
    )
    return lido


def _situacao(lido: StatusLido) -> str:
    return "indeterminado" if lido.status is None else lido.status.value


def casos_de_contrato(
    id_no_canal: str = "contato-ficticio-0001",
    relogio: Callable[[], datetime] = lambda: datetime.now(UTC),
    *,
    provocar_falha_de_entrega: Callable[[Any, str], None],
    provocar_falha_de_leitura: Callable[[Any], None],
    conversa: str | None = None,
    conversas_de_outra_inbox: tuple[str, ...] = (),
    provocar_entrega: Callable[[Any, str], None] | None = None,
) -> list[CasoDeContrato]:
    """Verificações do status de entrega v1 que valem para qualquer implementação.

    - ``provocar_falha_de_entrega(impl, id_externo)``: o provedor passa a mostrar a mensagem como
      falha, como faz depois do recibo (no conector, o cassete com ``status`` ``failed`` e o texto
      do erro do provedor).
    - ``provocar_falha_de_leitura(impl)``: só a próxima leitura de status falha no provedor.
    - ``conversa``: só para o conector cujo provedor lê mensagens por conversa (Chatwoot), com
      uma conversa fictícia que ele aceita. Envios e consultas passam a levá-la, e
      ``conversas_de_outra_inbox`` (inexistentes ou de outra inbox) é obrigatório: a falta levanta
      ``ValueError``.
    - ``provocar_entrega(impl, id_externo)``: o provedor confirma a entrega. Obrigatório para quem
      declara ``entregue`` ou ``lida``: sem ele o caso ``CASO_CONFIRMACAO`` reprova.
    """
    if conversa is not None and not conversas_de_outra_inbox:
        raise ValueError(
            "com conversa, faltam conversas_de_outra_inbox: sem elas não roda o caso que reprova "
            "a leitura de outra caixa"
        )

    def enviar(impl: Any, chave: str) -> Recibo:
        canal = impl.descrever().canal
        envio = Envio(
            destinatario=IdentidadeNoCanal(canal=canal, id_no_canal=id_no_canal),
            conteudo=Texto(corpo="Mensagem de teste do status de entrega."),
            chave_idempotencia=chave,
            ultima_entrada_em=relogio() - timedelta(minutes=1),
            conversa=None if conversa is None else ConversaNoCanal(canal=canal, id=conversa),
        )
        recibo = impl.enviar(envio)
        assert isinstance(recibo, Recibo)
        return recibo

    def consulta(impl: Any, id_externo: str, na: str | None = conversa) -> ConsultaDeStatus:
        return consulta_de_status_ficticia(impl.descrever().canal, id_externo, conversa=na)

    def esperar(situacoes: tuple[str, ...], saida: Any, impl: Any, contexto: str) -> None:
        lido = _exigir_lido(saida, impl)
        _exigir(
            _situacao(lido) in situacoes,
            f"{contexto}: esperava {' ou '.join(situacoes)}, veio {_situacao(lido)}",
        )

    def declara(impl: Any) -> Any:
        return impl.descrever().capacidades.status_informados

    def verificar_declara(declarados: Any) -> None:
        _exigir(
            declarados is not None and DeliveryStatus.FALHOU in declarados,
            "quem oferece a leitura de status declara falhou em status_informados",
        )

    def aceita(impl: Any) -> tuple[Any, Any]:
        recibo = enviar(impl, "status-aceita")
        return _ler(impl, consulta(impl, recibo.id_externo)), impl

    def verificar_aceita(resultado: tuple[Any, Any]) -> None:
        saida, impl = resultado
        esperar(("enviada", "indeterminado"), saida, impl, "mensagem recém-aceita")

    def falha(impl: Any) -> tuple[Any, Any]:
        recibo = enviar(impl, "status-falha")
        provocar_falha_de_entrega(impl, recibo.id_externo)
        return _ler(impl, consulta(impl, recibo.id_externo)), impl

    def verificar_falha(resultado: tuple[Any, Any]) -> None:
        saida, impl = resultado
        esperar(("falhou",), saida, impl, "o provedor marcou a mensagem como falha")

    def so_uma(impl: Any) -> tuple[Any, Any, Any]:
        primeira = enviar(impl, "status-primeira")
        segunda = enviar(impl, "status-segunda")
        provocar_falha_de_entrega(impl, primeira.id_externo)
        return (
            _ler(impl, consulta(impl, segunda.id_externo)),
            _ler(impl, consulta(impl, primeira.id_externo)),
            impl,
        )

    def verificar_so_uma(resultado: tuple[Any, Any, Any]) -> None:
        segunda, primeira, impl = resultado
        esperar(("enviada", "indeterminado"), segunda, impl, "a mensagem que não falhou")
        esperar(("falhou",), primeira, impl, "a mensagem que falhou")

    def inexistente(impl: Any) -> tuple[Any, Any]:
        enviar(impl, "status-outra")
        return _ler(impl, consulta(impl, ID_INEXISTENTE)), impl

    def verificar_indeterminado(resultado: tuple[Any, Any]) -> None:
        saida, impl = resultado
        esperar(("indeterminado",), saida, impl, "sem leitura confiável desta mensagem")

    def estavel(impl: Any) -> dict[str, Any]:
        primeiro = enviar(impl, "status-estavel")
        lidas = [_ler(impl, consulta(impl, primeiro.id_externo)) for _ in range(3)]
        return {"primeiro": primeiro, "repetido": enviar(impl, "status-estavel"), "lidas": lidas}

    def verificar_estavel(resultado: dict[str, Any]) -> None:
        lidas = resultado["lidas"]
        _exigir(all(type(lida) is StatusLido for lida in lidas), "leitura fora do contrato")
        _exigir(len(set(lidas)) == 1, "leitura repetida sem mudança no provedor deu outro status")
        _exigir(
            resultado["repetido"] == resultado["primeiro"],
            "repetir o envio depois da leitura não devolveu o mesmo recibo",
        )

    def leitura_quebrada(impl: Any) -> tuple[Any, Any]:
        recibo = enviar(impl, "status-quebrada")
        provocar_falha_de_entrega(impl, recibo.id_externo)
        provocar_falha_de_leitura(impl)
        return _ler(impl, consulta(impl, recibo.id_externo)), impl

    def outro_canal(impl: Any) -> list[Any]:
        recibo = enviar(impl, "status-outro-canal")
        canal = impl.descrever().canal
        alheios = (
            CanalRef(tenant_id=canal.tenant_id, id=f"{canal.id}-outro"),
            CanalRef(tenant_id=f"{canal.tenant_id}-outra", id=canal.id),
        )
        return [
            _ler(impl, consulta_de_status_ficticia(alheio, recibo.id_externo)) for alheio in alheios
        ]

    def verificar_outro_canal(saidas: list[Any]) -> None:
        for saida in saidas:
            _exigir(
                isinstance(saida, CanalDivergente),
                f"consulta de outro canal aceita: {type(saida).__name__}",
            )

    def confirmacao(impl: Any) -> tuple[Any, Any] | None:
        declarados = impl.descrever().capacidades.status_informados or frozenset()
        if not declarados & _CONFIRMACOES:
            return None
        if provocar_entrega is None:
            return "falta o gancho", impl
        recibo = enviar(impl, "status-entregue")
        provocar_entrega(impl, recibo.id_externo)
        return _ler(impl, consulta(impl, recibo.id_externo)), impl

    def verificar_confirmacao(resultado: tuple[Any, Any] | None) -> None:
        if resultado is None:
            return
        saida, impl = resultado
        _exigir(
            saida != "falta o gancho",
            "o canal declara entregue ou lida e falta o gancho provocar_entrega",
        )
        esperar(("entregue", "lida"), saida, impl, "o provedor confirmou a entrega")

    casos = [
        CasoDeContrato(CASO_DECLARA_FALHOU, declara, verificar_declara),
        CasoDeContrato(CASO_ACEITA_NAO_E_ENTREGA, aceita, verificar_aceita),
        CasoDeContrato(CASO_FALHA_DEPOIS_DO_RECIBO, falha, verificar_falha),
        CasoDeContrato(CASO_FALHA_E_SO_DA_MENSAGEM, so_uma, verificar_so_uma),
        CasoDeContrato(
            "mensagem inexistente é indeterminada", inexistente, verificar_indeterminado
        ),
        CasoDeContrato("leitura é estável e sem efeito", estavel, verificar_estavel),
        CasoDeContrato(
            "falha de leitura vira indeterminado", leitura_quebrada, verificar_indeterminado
        ),
        CasoDeContrato(
            "recusa consulta de outro canal ou conta", outro_canal, verificar_outro_canal
        ),
        CasoDeContrato(CASO_CONFIRMACAO, confirmacao, verificar_confirmacao),
    ]

    if conversa is not None:

        def outra_inbox(impl: Any) -> tuple[list[Any], Any]:
            recibo = enviar(impl, "status-outra-inbox")
            provocar_falha_de_entrega(impl, recibo.id_externo)
            return [
                _ler(impl, consulta(impl, recibo.id_externo, na=alheia))
                for alheia in conversas_de_outra_inbox
            ], impl

        def verificar_outra_inbox(resultado: tuple[list[Any], Any]) -> None:
            saidas, impl = resultado
            for saida in saidas:
                esperar(("indeterminado",), saida, impl, "conversa de outra inbox")

        casos.append(
            CasoDeContrato(
                "conversa de outra inbox é indeterminada", outra_inbox, verificar_outra_inbox
            )
        )
    return casos
