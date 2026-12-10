"""Fake da reconciliação de envio v1 e casos de contrato. Contrato: reconciliação v1.

``TransporteReconciliavelFalso`` é o ``TransporteFalso`` do canal com a porta
``ReconciliadorDeEnvio``: lê o que o próprio transporte entregou ao "provedor" (``enviadas``,
inclusive a mensagem que saiu sem recibo depois de ``ResultadoDesconhecido``) e responde pelo
contrato, inclusive os erros. Por padrão a leitura não é confiável e tudo é ``indeterminado``,
como um conector cujo mecanismo de consulta ainda não foi ensaiado (ADR-96, condição 1);
``leitura_confiavel=True`` responde ``efetivado`` ou ``nao_efetivado`` pela verdade do que saiu.

``casos_de_contrato`` devolve as verificações que valem para qualquer implementação que ofereça
``ChannelTransport`` e ``ReconciliadorDeEnvio`` no mesmo canal, no formato de
``contracts.fakes.canal.CasoDeContrato``; o conector roda a mesma lista contra o fake e contra a
implementação real. Cada caso recebe uma implementação nova, sem envios.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from contracts.canal import (
    CanalDivergente,
    CanalRef,
    ChannelTransport,
    Envio,
    ErroDeCanal,
    IdentidadeNoCanal,
    Recibo,
    Texto,
)
from contracts.classificacao import classe_do_campo
from contracts.fakes.canal import CasoDeContrato, TransporteFalso
from contracts.reconciliacao import (
    CLASSES_DA_RECONCILIACAO,
    ClasseDoEfeito,
    ConsultaDeReconciliacao,
    ReconciliadorDeEnvio,
    ResultadoDaReconciliacao,
    SituacaoDoEnvio,
)

DESTINATARIO_FICTICIO = "identidade-0001"


def consulta_ficticia(
    canal: CanalRef,
    chave_idempotencia: str = "chave-0001",
    *,
    destinatario: str = DESTINATARIO_FICTICIO,
    classe_do_efeito: ClasseDoEfeito = ClasseDoEfeito.CONVERSACIONAL,
    id_externo: str | None = None,
) -> ConsultaDeReconciliacao:
    """Consulta fictícia para o canal dado, na conta dele."""
    return ConsultaDeReconciliacao(
        tenant_id=canal.tenant_id,
        canal=canal,
        chave_idempotencia=chave_idempotencia,
        destinatario=destinatario,
        classe_do_efeito=classe_do_efeito,
        id_externo=id_externo,
    )


@dataclass
class TransporteReconciliavelFalso(TransporteFalso):
    """``ChannelTransport`` e ``ReconciliadorDeEnvio`` v1 em memória, no mesmo canal.

    - ``leitura_confiavel``: ``False`` (padrão) responde sempre ``indeterminado``; ``True`` acha
      as mensagens pela chave de idempotência em ``enviadas`` e responde ``efetivado`` (com o id
      da primeira) ou ``nao_efetivado``. No fake, a tentativa que falhou não sai depois; no
      provedor real, ``nao_efetivado`` exige também que ela não possa mais sair.
    - ``id_externo`` da consulta que não bate com nenhuma mensagem achada pela chave é leitura
      ambígua: ``indeterminado``.
    - ``programar_falha_de_leitura``: a próxima leitura falha por dentro com a exceção dada, e a
      resposta é ``indeterminado`` (nunca a exceção).
    - ``consultas`` guarda as consultas recebidas; a leitura não muda ``enviadas`` nem os
      recibos.
    """

    leitura_confiavel: bool = False
    consultas: list[ConsultaDeReconciliacao] = field(default_factory=list)
    _falhas_de_leitura: list[Exception] = field(default_factory=list)

    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        canal = self.descricao.canal
        if consulta.canal != canal or consulta.tenant_id != canal.tenant_id:
            raise CanalDivergente("consulta de outro canal ou conta")
        self.consultas.append(consulta)
        try:
            return self._ler(consulta)
        except Exception:
            return ResultadoDaReconciliacao.indeterminado()

    def programar_falha_de_leitura(self, erro: Exception) -> None:
        """A próxima leitura falha por dentro com ``erro``; a resposta é ``indeterminado``."""
        self._falhas_de_leitura.append(erro)

    def _ler(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        if self._falhas_de_leitura:
            raise self._falhas_de_leitura.pop(0)
        if not self.leitura_confiavel:
            return ResultadoDaReconciliacao.indeterminado()
        achadas = [
            mensagem.id_externo
            for mensagem in self.enviadas
            if mensagem.envio.chave_idempotencia == consulta.chave_idempotencia
        ]
        if consulta.id_externo is not None:
            if consulta.id_externo in achadas:
                return ResultadoDaReconciliacao.efetivado(consulta.id_externo)
            return ResultadoDaReconciliacao.indeterminado()
        if achadas:
            return ResultadoDaReconciliacao.efetivado(achadas[0])
        return ResultadoDaReconciliacao.nao_efetivado()


# ---------------------------------------------------------------------------------------------
# Casos de contrato
# ---------------------------------------------------------------------------------------------


class TransporteReconciliavel(ChannelTransport, ReconciliadorDeEnvio, Protocol):
    """As duas portas no mesmo canal, como o conector e ``TransporteReconciliavelFalso``."""


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise AssertionError(mensagem)


def _tentar(acao: Callable[[], Any]) -> Any:
    try:
        return acao()
    except ErroDeCanal as erro:
        return erro


def _exigir_resultado(saida: Any) -> ResultadoDaReconciliacao:
    _exigir(type(saida) is ResultadoDaReconciliacao, f"resultado fora do contrato: {type(saida)!r}")
    revalidado = ResultadoDaReconciliacao.model_validate(saida.model_dump())
    _exigir(revalidado.situacao in set(SituacaoDoEnvio), "situação fora do conjunto fechado")
    return revalidado


def casos_de_contrato(
    id_no_canal: str = "contato-ficticio-0001",
    relogio: Callable[[], datetime] = lambda: datetime.now(UTC),
    provocar_falha_de_leitura: Callable[[Any], None] | None = None,
) -> list[CasoDeContrato]:
    """Verificações da reconciliação de envio v1 que valem para qualquer implementação.

    ``id_no_canal`` é o contato fictício que a implementação aceita. ``relogio`` anda junto com o
    da implementação (o envio usa última entrada um minuto antes). ``provocar_falha_de_leitura``,
    se dado, arma a implementação para a próxima leitura falhar no provedor (no conector, o
    cassete com erro do provedor) e acrescenta o caso "falha de leitura vira indeterminado"; o
    conector real precisa passá-lo. Os casos aceitam ``indeterminado`` sempre; reprovam
    ``efetivado`` sem envio, ``nao_efetivado`` depois de recibo, leitura com efeito e consulta de
    outro canal aceita.
    """

    def envio(impl: TransporteReconciliavel, chave: str) -> Envio:
        return Envio(
            destinatario=IdentidadeNoCanal(canal=impl.descrever().canal, id_no_canal=id_no_canal),
            conteudo=Texto(corpo="Mensagem de teste da reconciliação."),
            chave_idempotencia=chave,
            ultima_entrada_em=relogio() - timedelta(minutes=1),
        )

    def consulta(impl: TransporteReconciliavel, chave: str) -> ConsultaDeReconciliacao:
        return consulta_ficticia(impl.descrever().canal, chave)

    def nunca_enviada(impl: TransporteReconciliavel) -> Any:
        return impl.reconciliar(consulta(impl, "recon-nunca-enviada"))

    def verificar_nunca_enviada(saida: Any) -> None:
        resultado = _exigir_resultado(saida)
        _exigir(
            resultado.situacao is not SituacaoDoEnvio.EFETIVADO,
            "chave nunca enviada dada como efetivada",
        )

    def aceita(impl: TransporteReconciliavel) -> tuple[Recibo, Any]:
        recibo = impl.enviar(envio(impl, "recon-aceita"))
        return recibo, impl.reconciliar(consulta(impl, "recon-aceita"))

    def verificar_aceita(resultado: tuple[Recibo, Any]) -> None:
        recibo, saida = resultado
        lida = _exigir_resultado(saida)
        _exigir(
            lida.situacao is not SituacaoDoEnvio.NAO_EFETIVADO,
            "envio com recibo dado como não efetivado: autorizaria reenvio duplicado",
        )
        if lida.situacao is SituacaoDoEnvio.EFETIVADO:
            _exigir(lida.id_externo == recibo.id_externo, "id externo lido difere do recibo")

    def estavel(impl: TransporteReconciliavel) -> dict[str, Any]:
        antes = [impl.reconciliar(consulta(impl, "recon-estavel")) for _ in range(3)]
        primeiro = impl.enviar(envio(impl, "recon-estavel"))
        depois = [impl.reconciliar(consulta(impl, "recon-estavel")) for _ in range(3)]
        repetido = _tentar(lambda: impl.enviar(envio(impl, "recon-estavel")))
        return {"antes": antes, "primeiro": primeiro, "depois": depois, "repetido": repetido}

    def verificar_estavel(resultado: dict[str, Any]) -> None:
        antes = [_exigir_resultado(saida) for saida in resultado["antes"]]
        depois = [_exigir_resultado(saida) for saida in resultado["depois"]]
        _exigir(len(set(antes)) == 1, "leitura repetida antes do envio mudou")
        _exigir(len(set(depois)) == 1, "leitura repetida depois do envio mudou")
        _exigir(antes[0].situacao is not SituacaoDoEnvio.EFETIVADO, "leitura criou o envio")
        _exigir(
            isinstance(resultado["primeiro"], Recibo),
            "enviar depois da leitura falhou: a leitura registrou a chave",
        )
        _exigir(
            resultado["repetido"] == resultado["primeiro"],
            "repetir o envio depois da leitura não devolveu o mesmo recibo",
        )

    def outro_canal(impl: TransporteReconciliavel) -> list[Any]:
        canal = impl.descrever().canal
        alheios = [
            CanalRef(tenant_id=canal.tenant_id, id=f"{canal.id}-outro"),
            CanalRef(tenant_id=f"{canal.tenant_id}-outra", id=canal.id),
        ]
        saidas: list[Any] = []
        for alheio in alheios:
            try:
                saidas.append(impl.reconciliar(consulta_ficticia(alheio)))
            except ErroDeCanal as erro:
                saidas.append(erro)
        return saidas

    def verificar_outro_canal(saidas: list[Any]) -> None:
        for saida in saidas:
            _exigir(
                isinstance(saida, CanalDivergente), f"consulta de outro canal aceita: {saida!r}"
            )

    def sem_dado_pessoal(impl: TransporteReconciliavel) -> list[tuple[str, Any]]:
        return [
            (nome, classe_do_campo(ConsultaDeReconciliacao, nome))
            for nome in ConsultaDeReconciliacao.model_fields
        ]

    def verificar_sem_dado_pessoal(classes: list[tuple[str, Any]]) -> None:
        for nome, classe_de_dado in classes:
            _exigir(
                classe_de_dado in CLASSES_DA_RECONCILIACAO,
                f"campo {nome} da consulta não é público nem interno",
            )

    casos = [
        CasoDeContrato(
            "chave nunca enviada não é efetivada", nunca_enviada, verificar_nunca_enviada
        ),
        CasoDeContrato("envio com recibo nunca é não efetivado", aceita, verificar_aceita),
        CasoDeContrato("leitura é estável e sem efeito", estavel, verificar_estavel),
        CasoDeContrato(
            "recusa consulta de outro canal ou conta", outro_canal, verificar_outro_canal
        ),
        CasoDeContrato("consulta sem dado pessoal", sem_dado_pessoal, verificar_sem_dado_pessoal),
    ]

    if provocar_falha_de_leitura is not None:
        armar = provocar_falha_de_leitura

        def falha(impl: TransporteReconciliavel) -> tuple[Recibo, Any]:
            recibo = impl.enviar(envio(impl, "recon-falha"))
            armar(impl)
            try:
                return recibo, impl.reconciliar(consulta(impl, "recon-falha"))
            except Exception as erro:  # o contrato proíbe; o caso registra para reprovar
                return recibo, erro

        def verificar_falha(resultado: tuple[Recibo, Any]) -> None:
            _, saida = resultado
            _exigir(
                not isinstance(saida, Exception),
                f"falha de leitura virou exceção: {type(saida).__name__}",
            )
            lida = _exigir_resultado(saida)
            _exigir(
                lida.situacao is SituacaoDoEnvio.INDETERMINADO,
                f"falha de leitura respondeu {lida.situacao.value}",
            )

        casos.append(CasoDeContrato("falha de leitura vira indeterminado", falha, verificar_falha))
    return casos
