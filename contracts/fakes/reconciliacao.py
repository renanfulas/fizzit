"""Fake da reconciliação de envio v1 e casos de contrato. Contrato: reconciliação v1.

``TransporteReconciliavelFalso`` é o ``TransporteFalso`` do canal com a porta
``ReconciliadorDeEnvio``: lê o que o próprio transporte entregou ao "provedor" (``enviadas``,
inclusive a mensagem que saiu sem recibo depois de ``ResultadoDesconhecido``) e responde pelo
contrato, inclusive os erros. Por padrão a leitura não é confiável e tudo é ``indeterminado``,
como um conector cujo mecanismo de consulta ainda não foi ensaiado (ADR-96, condição 1);
``leitura_confiavel=True`` responde ``efetivado`` ou ``nao_efetivado`` pela verdade do que saiu.
``leitura_por_conversa=True`` imita o Chatwoot (ADR-108): só lê a conversa da consulta.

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
    ConversaNoCanal,
    Envio,
    ErroDeCanal,
    IdentidadeNoCanal,
    Recibo,
    ResultadoDesconhecido,
    Texto,
)
from contracts.classificacao import classe_do_campo
from contracts.fakes.canal import (
    CONVERSA_FICTICIA as CONVERSA_FICTICIA,
)
from contracts.fakes.canal import (
    CasoDeContrato,
    MensagemEnviada,
    TransporteFalso,
)
from contracts.fakes.conta import outra_conta_ficticia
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
    conversa: str | None = None,
) -> ConsultaDeReconciliacao:
    """Consulta fictícia para o canal dado, na conta dele; ``conversa`` é o id no provedor."""
    return ConsultaDeReconciliacao(
        tenant_id=canal.tenant_id,
        canal=canal,
        chave_idempotencia=chave_idempotencia,
        destinatario=destinatario,
        classe_do_efeito=classe_do_efeito,
        id_externo=id_externo,
        conversa=None if conversa is None else ConversaNoCanal(canal=canal, id=conversa),
    )


@dataclass
class TransporteReconciliavelFalso(TransporteFalso):
    """``ChannelTransport`` e ``ReconciliadorDeEnvio`` v1 em memória, no mesmo canal.

    - ``leitura_confiavel``: ``False`` (padrão) responde sempre ``indeterminado``; ``True`` acha
      as mensagens pela chave de idempotência em ``enviadas`` e responde ``efetivado`` (com o id
      da única achada) ou ``nao_efetivado``. No fake, a tentativa que falhou não sai depois; no
      provedor real, ``nao_efetivado`` exige também que ela não possa mais sair.
    - ``leitura_por_conversa``: ``True`` imita o provedor que só lista mensagens por conversa
      (Chatwoot, ADR-108). Consulta sem ``conversa``, ou com conversa que o "provedor" não
      conhece nesta inbox (fora de ``conversas``), responde ``indeterminado``; com ela, só as
      mensagens enviadas com o mesmo ``Envio.conversa`` são vistas. Como no provedor real,
      consulta com a conversa errada não acha a mensagem e pode responder ``nao_efetivado``:
      quem chama garante a conversa do envio registrado.
    - Duas ou mais mensagens com a chave (``duplicar``) são leitura ambígua: ``indeterminado``.
    - Mensagem vista com o marcador sobrescrito (``sobrescrever_marcador``) torna a leitura
      ``indeterminado``: pode ser a desta tentativa.
    - ``id_externo`` da consulta que não bate com nenhuma mensagem achada pela chave é leitura
      ambígua: ``indeterminado``.
    - ``programar_falha_de_leitura``: a próxima leitura falha por dentro com a exceção dada, e a
      resposta é ``indeterminado`` (nunca a exceção).
    - ``consultas`` guarda as consultas recebidas; a leitura não muda ``enviadas`` nem os
      recibos.
    """

    leitura_confiavel: bool = False
    leitura_por_conversa: bool = False
    consultas: list[ConsultaDeReconciliacao] = field(default_factory=list)
    _falhas_de_leitura: list[Exception] = field(default_factory=list)
    _sobrescritas: set[str] = field(default_factory=set)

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

    def duplicar(self, envio: Envio) -> str:
        """O "provedor" passa a ter mais uma mensagem com o marcador de ``envio`` (por exemplo,
        dois POSTs concorrentes que o provedor não deduplicou). Devolve o id dela."""
        id_externo = self._novo_id_externo()
        self.enviadas.append(MensagemEnviada(envio, id_externo, confirmada=False))
        return id_externo

    def sobrescrever_marcador(self, id_externo: str) -> None:
        """O "provedor" troca o marcador da mensagem ``id_externo`` (como o Chatwoot trocando o
        ``source_id`` pelo id da Meta): a leitura não sabe mais de que chave ela é."""
        self._sobrescritas.add(id_externo)

    def _ler(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        if self._falhas_de_leitura:
            raise self._falhas_de_leitura.pop(0)
        if not self.leitura_confiavel:
            return ResultadoDaReconciliacao.indeterminado()
        vistas = self.enviadas
        if self.leitura_por_conversa:
            if consulta.conversa is None or consulta.conversa.id not in self.conversas:
                return ResultadoDaReconciliacao.indeterminado()
            vistas = [m for m in vistas if m.envio.conversa == consulta.conversa]
        if any(m.id_externo in self._sobrescritas for m in vistas):
            return ResultadoDaReconciliacao.indeterminado()
        achadas = [
            mensagem.id_externo
            for mensagem in vistas
            if mensagem.envio.chave_idempotencia == consulta.chave_idempotencia
        ]
        if len(achadas) > 1:
            return ResultadoDaReconciliacao.indeterminado()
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


CASO_REENVIO_DEPOIS_DE_NAO_EFETIVADO = "reenvia depois de leitura não efetivada"


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise AssertionError(mensagem)


def _tentar(acao: Callable[[], Any]) -> Any:
    try:
        return acao()
    except ErroDeCanal as erro:
        return erro


def _tentar_tudo(acao: Callable[[], Any]) -> Any:
    """Como ``_tentar``, mas registra qualquer exceção para o caso reprovar com mensagem clara."""
    try:
        return acao()
    except Exception as erro:
        return erro


def _exigir_resultado(saida: Any) -> ResultadoDaReconciliacao:
    _exigir(type(saida) is ResultadoDaReconciliacao, f"resultado fora do contrato: {type(saida)!r}")
    try:
        revalidado = ResultadoDaReconciliacao.model_validate(saida.model_dump())
    except ValueError:  # ValidationError, sem repetir o valor
        raise AssertionError("resultado fora do contrato: não passa na revalidação") from None
    _exigir(revalidado.situacao in set(SituacaoDoEnvio), "situação fora do conjunto fechado")
    return revalidado


def casos_de_contrato(
    id_no_canal: str = "contato-ficticio-0001",
    relogio: Callable[[], datetime] = lambda: datetime.now(UTC),
    *,
    provocar_falha_de_leitura: Callable[[Any], None],
    conversa: str | None = None,
    provocar_duplicata: Callable[[Any, Envio], None] | None = None,
    provocar_marcador_sobrescrito: Callable[[Any, str], None] | None = None,
    provocar_nova_conversa: Callable[[Any], str] | None = None,
    conversas_de_outra_inbox: tuple[str, ...] = (),
    provocar_tempo_esgotado: Callable[[Any], None] | None = None,
) -> list[CasoDeContrato]:
    """Verificações da reconciliação de envio v1 que valem para qualquer implementação.

    ``id_no_canal`` é o contato fictício que a implementação aceita. ``relogio`` anda junto com o
    da implementação (o envio usa última entrada um minuto antes). ``provocar_falha_de_leitura``,
    obrigatório, arma a implementação para a próxima leitura falhar no provedor (no conector, uma
    resposta sintética com erro do provedor), para o caso "falha de leitura vira indeterminado".
    Fora do caso de reenvio, ``indeterminado`` é sempre aceito; os casos reprovam ``efetivado`` sem
    envio, ``nao_efetivado`` depois de recibo, leitura com efeito e consulta de outro canal
    aceita.

    Leitura por conversa (ADR-108), para o conector cujo provedor só lista mensagens dentro de
    uma conversa (Chatwoot). Com ``conversa``, os outros quatro são obrigatórios
    (``provocar_duplicata``, ``provocar_marcador_sobrescrito``, ``provocar_nova_conversa`` e
    ``conversas_de_outra_inbox``) e a falta de qualquer um levanta ``ValueError`` com os nomes:
    sem eles não rodam os casos que reprovam ``nao_efetivado`` falso (conversa errada, marcador
    sobrescrito, duplicata). Sem ``conversa`` esses casos não entram, e quem lê por conversa
    precisa passá-la: sem ela, toda leitura dá ``indeterminado`` e, sem
    ``provocar_tempo_esgotado``, a lista passa sem provar nada da leitura. Os argumentos:

    - ``conversa``: id fictício de uma conversa que a implementação aceita. Envios e consultas
      dos casos passam a levá-la, e entra o caso "sem a conversa a leitura é indeterminada".
    - ``provocar_duplicata(impl, envio)``: deixa no provedor mais uma mensagem com o marcador de
      ``envio`` (no conector, uma resposta sintética com duas); entra "marcador repetido é
      indeterminado".
    - ``provocar_marcador_sobrescrito(impl, id_externo)``: o provedor mostra a mensagem
      ``id_externo`` com o marcador trocado (o ``source_id`` com o id da Meta); entra "marcador
      sobrescrito nunca vira não efetivado".
    - ``provocar_nova_conversa(impl)``: abre no provedor uma conversa mais recente do mesmo
      contato e devolve o id; entra "lê só a conversa da consulta", que reprova o conector que
      lê a conversa atual do contato em vez de ``consulta.conversa`` (duplicaria a mensagem).
    - ``conversas_de_outra_inbox``: ids de conversas de outra inbox ou inexistentes; entra
      "conversa de outra inbox é indeterminada" (item 7b).

    Conversa errada da mesma inbox e do mesmo contato não é detectável pelo conector (a consulta
    não tem o contato): é garantia de quem monta a consulta, e nenhum caso a cobra do conector.

    Reenvio depois de ``nao_efetivado`` (issue #121, itens b, c e 4 de ``ChannelTransport.enviar``):
    ``provocar_tempo_esgotado(impl)`` arma a implementação para que a próxima tentativa que
    passar das conferências termine em ``ResultadoDesconhecido`` **sem a mensagem sair** (no
    conector, o transporte de teste esgota o tempo antes de o provedor criar a mensagem) e
    acrescenta ``CASO_REENVIO_DEPOIS_DE_NAO_EFETIVADO``: o caso lê antes de repetir, exige
    ``nao_efetivado`` (o gancho declara leitura confiável nesse cenário; ``indeterminado`` reprova
    com "caso de reenvio não exercitado", sem repetir), e só então chama ``enviar`` com a mesma
    chave e o mesmo envio e exige recibo, depois o mesmo recibo e, na leitura final,
    ``efetivado`` com o ``id_externo`` do recibo (duas mensagens com a chave dão
    ``indeterminado`` e reprovam). O resultado da primeira leitura é revalidado antes de repetir.
    Reprova quem prende a chave ao desconhecido (recusa ou devolve o desconhecido guardado sem
    tentar), quem inventa recibo sem a mensagem sair e quem duplica a mensagem no reenvio ou na
    repetição.

    ``provocar_tempo_esgotado`` é obrigatório para quem responde ``nao_efetivado``, porque é essa
    resposta que autoriza o reenvio: sem o gancho, qualquer ``nao_efetivado`` lido nos casos
    reprova. Quem nunca o responde (o Chatwoot, que não publica limite para o atraso de um POST
    aceito) nunca autoriza reenvio e passa sem o gancho. Rode a lista em toda configuração que
    muda a resposta da leitura.

    Limites do tempo esgotado: sem o gancho, os casos não criam nenhum, e quem só responde
    ``nao_efetivado`` depois de um passa sem ser pego. Com ou sem o gancho, nenhum caso cobre o
    tempo esgotado em que a mensagem **saiu**: quem nega toda chave terminada em
    ``ResultadoDesconhecido``, ou decide pelo recibo em memória, passa, e o reenvio duplicaria a
    mensagem.
    """
    if conversa is not None:
        faltam = [
            nome
            for nome, valor in (
                ("provocar_duplicata", provocar_duplicata),
                ("provocar_marcador_sobrescrito", provocar_marcador_sobrescrito),
                ("provocar_nova_conversa", provocar_nova_conversa),
                ("conversas_de_outra_inbox", conversas_de_outra_inbox),
            )
            if not valor
        ]
        if faltam:
            raise ValueError(
                f"com conversa, faltam {', '.join(faltam)}: sem eles não rodam os casos que "
                "reprovam nao_efetivado falso (conversa atual do contato, outra inbox, marcador "
                "sobrescrito ou duplicata) e a outbox reenviaria"
            )
    return _casos_de_contrato(
        id_no_canal,
        relogio,
        provocar_falha_de_leitura=provocar_falha_de_leitura,
        conversa=conversa,
        provocar_duplicata=provocar_duplicata,
        provocar_marcador_sobrescrito=provocar_marcador_sobrescrito,
        provocar_nova_conversa=provocar_nova_conversa,
        conversas_de_outra_inbox=conversas_de_outra_inbox,
        provocar_tempo_esgotado=provocar_tempo_esgotado,
    )


def _casos_de_contrato(
    id_no_canal: str = "contato-ficticio-0001",
    relogio: Callable[[], datetime] = lambda: datetime.now(UTC),
    *,
    provocar_falha_de_leitura: Callable[[Any], None],
    conversa: str | None = None,
    provocar_duplicata: Callable[[Any, Envio], None] | None = None,
    provocar_marcador_sobrescrito: Callable[[Any, str], None] | None = None,
    provocar_nova_conversa: Callable[[Any], str] | None = None,
    conversas_de_outra_inbox: tuple[str, ...] = (),
    provocar_tempo_esgotado: Callable[[Any], None] | None = None,
) -> list[CasoDeContrato]:
    """Monta a lista sem conferir os argumentos; só os testes do kit a chamam direto."""

    def envio(impl: TransporteReconciliavel, chave: str) -> Envio:
        canal = impl.descrever().canal
        return Envio(
            destinatario=IdentidadeNoCanal(canal=canal, id_no_canal=id_no_canal),
            conteudo=Texto(corpo="Mensagem de teste da reconciliação."),
            chave_idempotencia=chave,
            ultima_entrada_em=relogio() - timedelta(minutes=1),
            conversa=None if conversa is None else ConversaNoCanal(canal=canal, id=conversa),
        )

    def consulta(impl: TransporteReconciliavel, chave: str) -> ConsultaDeReconciliacao:
        return consulta_ficticia(impl.descrever().canal, chave, conversa=conversa)

    def exigir_reenvio_exercitado(saida: Any) -> ResultadoDaReconciliacao:
        """``_exigir_resultado`` para a leitura em que o caso aceita ``nao_efetivado``: sem
        ``provocar_tempo_esgotado``, essa resposta reprova, porque o reenvio não foi exercitado."""
        lida = _exigir_resultado(saida)
        _exigir(
            provocar_tempo_esgotado is not None
            or lida.situacao is not SituacaoDoEnvio.NAO_EFETIVADO,
            "a leitura respondeu nao_efetivado, que autoriza o reenvio, e o caso "
            f"{CASO_REENVIO_DEPOIS_DE_NAO_EFETIVADO!r} não está na lista: passe "
            "provocar_tempo_esgotado",
        )
        return lida

    def nunca_enviada(impl: TransporteReconciliavel) -> list[Any]:
        """Lê antes de qualquer envio e depois do envio de outra chave."""
        antes = impl.reconciliar(consulta(impl, "recon-nunca-enviada"))
        impl.enviar(envio(impl, "recon-outra-chave"))
        return [antes, impl.reconciliar(consulta(impl, "recon-nunca-enviada"))]

    def verificar_nunca_enviada(saidas: list[Any]) -> None:
        for saida in saidas:
            _exigir(
                exigir_reenvio_exercitado(saida).situacao is not SituacaoDoEnvio.EFETIVADO,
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
        antes = [exigir_reenvio_exercitado(saida) for saida in resultado["antes"]]
        depois = [_exigir_resultado(saida) for saida in resultado["depois"]]
        _exigir(len(set(antes)) == 1, "leitura repetida antes do envio mudou")
        _exigir(len(set(depois)) == 1, "leitura repetida depois do envio mudou")
        _exigir(antes[0].situacao is not SituacaoDoEnvio.EFETIVADO, "leitura criou o envio")
        _exigir(
            depois[0].situacao is not SituacaoDoEnvio.NAO_EFETIVADO,
            "releitura depois do recibo respondeu não efetivado: autorizaria reenvio duplicado",
        )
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
            CanalRef(tenant_id=outra_conta_ficticia(canal.tenant_id), id=canal.id),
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
            (f"{modelo.__name__}.{nome}", classe_do_campo(modelo, nome))
            for modelo in (ConsultaDeReconciliacao, ConversaNoCanal)
            for nome in modelo.model_fields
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

    def falha(impl: TransporteReconciliavel) -> tuple[Recibo, Any]:
        recibo = impl.enviar(envio(impl, "recon-falha"))
        provocar_falha_de_leitura(impl)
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

    if provocar_tempo_esgotado is not None:
        esgotar = provocar_tempo_esgotado
        chave_do_reenvio = "recon-reenvio"

        def reenvio(impl: TransporteReconciliavel) -> dict[str, Any]:
            e = envio(impl, chave_do_reenvio)
            esgotar(impl)
            saidas: dict[str, Any] = {"primeiro": _tentar_tudo(lambda: impl.enviar(e))}
            saidas["lida"] = _tentar_tudo(
                lambda: impl.reconciliar(consulta(impl, chave_do_reenvio))
            )
            if not isinstance(saidas["primeiro"], ResultadoDesconhecido):
                return saidas
            try:  # revalida antes de decidir repetir: resultado forjado não prova nada
                provou = _exigir_resultado(saidas["lida"]).situacao is SituacaoDoEnvio.NAO_EFETIVADO
            except Exception:
                provou = False
            if not provou:  # item c: sem nao_efetivado provado, nem o kit repete
                return saidas
            saidas["segundo"] = _tentar_tudo(lambda: impl.enviar(e))
            saidas["terceiro"] = _tentar_tudo(lambda: impl.enviar(e))
            saidas["depois"] = _tentar_tudo(
                lambda: impl.reconciliar(consulta(impl, chave_do_reenvio))
            )
            return saidas

        def verificar_reenvio(saidas: dict[str, Any]) -> None:
            primeiro = saidas["primeiro"]
            _exigir(
                isinstance(primeiro, ResultadoDesconhecido),
                f"tempo esgotado armado não virou ResultadoDesconhecido: {primeiro!r}",
            )
            lida_crua = saidas["lida"]
            _exigir(
                not isinstance(lida_crua, Exception),
                f"leitura depois do tempo esgotado virou exceção: {type(lida_crua).__name__}",
            )
            lida = _exigir_resultado(lida_crua)
            _exigir(
                lida.situacao is not SituacaoDoEnvio.EFETIVADO,
                "tempo esgotado sem a mensagem sair dado como efetivado",
            )
            _exigir(
                lida.situacao is SituacaoDoEnvio.NAO_EFETIVADO,
                "caso de reenvio não exercitado: a leitura depois do tempo esgotado sem saída "
                f"respondeu {lida.situacao.value}; o gancho exige leitura confiável e completa",
            )
            _exigir("segundo" in saidas, "leitura nao_efetivado não revalidada: o caso não repetiu")
            segundo = saidas["segundo"]
            _exigir(
                isinstance(segundo, ErroDeCanal) or not isinstance(segundo, Exception),
                "reenvio depois de nao_efetivado levantou exceção fora do contrato: "
                f"{type(segundo).__name__}",
            )
            _exigir(
                isinstance(segundo, Recibo),
                "reenvio com a mesma chave e o mesmo envio depois de nao_efetivado não devolveu "
                f"recibo (chave presa ao desconhecido): {segundo!r}",
            )
            _exigir(segundo.chave_idempotencia == chave_do_reenvio, "recibo com outra chave")
            _exigir(saidas["terceiro"] == segundo, "depois do reenvio a chave não ficou memorizada")
            depois_crua = saidas["depois"]
            _exigir(
                not isinstance(depois_crua, Exception),
                f"leitura depois do reenvio virou exceção: {type(depois_crua).__name__}",
            )
            depois = _exigir_resultado(depois_crua)
            _exigir(
                depois.situacao is not SituacaoDoEnvio.NAO_EFETIVADO,
                "reenvio com recibo dado como não efetivado: o recibo não corresponde a envio",
            )
            # leitura confiável (o gancho a declara): uma única mensagem, a do recibo; duas
            # mensagens com a chave dão indeterminado e denunciam a duplicata
            _exigir(
                depois.situacao is SituacaoDoEnvio.EFETIVADO,
                f"leitura depois do reenvio respondeu {depois.situacao.value}, não efetivado: "
                "mais de uma mensagem com a chave (duplicata) ou leitura que não acha o recibo",
            )
            _exigir(depois.id_externo == segundo.id_externo, "id externo lido difere do recibo")

        casos.append(
            CasoDeContrato(CASO_REENVIO_DEPOIS_DE_NAO_EFETIVADO, reenvio, verificar_reenvio)
        )

    if conversa is not None:

        def sem_conversa(impl: TransporteReconciliavel) -> list[Any]:
            impl.enviar(envio(impl, "recon-sem-conversa"))
            canal = impl.descrever().canal
            saidas: list[Any] = []
            for chave in ("recon-sem-conversa", "recon-sem-conversa-nunca-enviada"):
                try:
                    saidas.append(impl.reconciliar(consulta_ficticia(canal, chave)))
                except ErroDeCanal as erro:
                    saidas.append(erro)
            return saidas

        def verificar_sem_conversa(saidas: list[Any]) -> None:
            for saida in saidas:
                lida = _exigir_resultado(saida)
                _exigir(
                    lida.situacao is SituacaoDoEnvio.INDETERMINADO,
                    f"consulta sem conversa respondeu {lida.situacao.value}",
                )

        casos.append(
            CasoDeContrato(
                "sem a conversa a leitura é indeterminada", sem_conversa, verificar_sem_conversa
            )
        )

    if conversa is not None and provocar_nova_conversa is not None:
        abrir = provocar_nova_conversa
        primeira = conversa

        def so_a_da_consulta(impl: TransporteReconciliavel) -> dict[str, Any]:
            canal = impl.descrever().canal
            impl.enviar(envio(impl, "recon-na-primeira"))
            nova = abrir(impl)
            na_nova = envio(impl, "recon-na-nova").model_copy(
                update={"conversa": ConversaNoCanal(canal=canal, id=nova)}
            )
            impl.enviar(na_nova)

            def ler(chave: str, id_conversa: str) -> Any:
                return impl.reconciliar(consulta_ficticia(canal, chave, conversa=id_conversa))

            return {
                "primeira_na_primeira": ler("recon-na-primeira", primeira),
                "nova_na_primeira": ler("recon-na-nova", primeira),
                "nova_na_nova": ler("recon-na-nova", nova),
            }

        def verificar_so_a_da_consulta(lidas: dict[str, Any]) -> None:
            primeira_lida = _exigir_resultado(lidas["primeira_na_primeira"])
            _exigir(
                primeira_lida.situacao is not SituacaoDoEnvio.NAO_EFETIVADO,
                "mensagem da conversa da consulta dada como não efetivada depois de o contato "
                "abrir outra conversa: a leitura não usou consulta.conversa",
            )
            _exigir(
                exigir_reenvio_exercitado(lidas["nova_na_primeira"]).situacao
                is not SituacaoDoEnvio.EFETIVADO,
                "mensagem de outra conversa dada como efetivada na conversa da consulta",
            )
            _exigir(
                _exigir_resultado(lidas["nova_na_nova"]).situacao
                is not SituacaoDoEnvio.NAO_EFETIVADO,
                "envio com recibo na conversa nova dado como não efetivado",
            )

        casos.append(
            CasoDeContrato(
                "lê só a conversa da consulta", so_a_da_consulta, verificar_so_a_da_consulta
            )
        )

    if conversas_de_outra_inbox:
        de_outra_inbox = conversas_de_outra_inbox

        def outra_inbox(impl: TransporteReconciliavel) -> list[Any]:
            impl.enviar(envio(impl, "recon-outra-inbox"))
            canal = impl.descrever().canal
            saidas: list[Any] = []
            for id_conversa in de_outra_inbox:
                for chave in ("recon-outra-inbox", "recon-outra-inbox-nunca-enviada"):
                    try:
                        saidas.append(
                            impl.reconciliar(consulta_ficticia(canal, chave, conversa=id_conversa))
                        )
                    except ErroDeCanal as erro:
                        saidas.append(erro)
            return saidas

        def verificar_outra_inbox(saidas: list[Any]) -> None:
            for saida in saidas:
                lida = _exigir_resultado(saida)
                _exigir(
                    lida.situacao is SituacaoDoEnvio.INDETERMINADO,
                    f"conversa de outra inbox respondeu {lida.situacao.value}",
                )

        casos.append(
            CasoDeContrato(
                "conversa de outra inbox é indeterminada", outra_inbox, verificar_outra_inbox
            )
        )

    if provocar_duplicata is not None:
        duplicar = provocar_duplicata

        def duplicata(impl: TransporteReconciliavel) -> Any:
            original = envio(impl, "recon-duplicata")
            impl.enviar(original)
            duplicar(impl, original)
            return impl.reconciliar(consulta(impl, "recon-duplicata"))

        def verificar_duplicata(saida: Any) -> None:
            lida = _exigir_resultado(saida)
            _exigir(
                lida.situacao is SituacaoDoEnvio.INDETERMINADO,
                f"duas mensagens com o mesmo marcador responderam {lida.situacao.value}",
            )

        casos.append(
            CasoDeContrato("marcador repetido é indeterminado", duplicata, verificar_duplicata)
        )

    if provocar_marcador_sobrescrito is not None:
        sobrescrever = provocar_marcador_sobrescrito

        def sobrescrito(impl: TransporteReconciliavel) -> list[Any]:
            recibo = impl.enviar(envio(impl, "recon-sobrescrita"))
            sobrescrever(impl, recibo.id_externo)
            return [
                impl.reconciliar(consulta(impl, chave))
                for chave in ("recon-sobrescrita", "recon-sobrescrita-em-voo")
            ]

        def verificar_sobrescrito(saidas: list[Any]) -> None:
            for saida in saidas:
                lida = _exigir_resultado(saida)
                _exigir(
                    lida.situacao is not SituacaoDoEnvio.NAO_EFETIVADO,
                    "marcador sobrescrito na conversa virou não efetivado: autorizaria reenvio",
                )
                _exigir(
                    lida.situacao is not SituacaoDoEnvio.EFETIVADO,
                    "mensagem sem marcador legível dada como efetivada",
                )

        casos.append(
            CasoDeContrato(
                "marcador sobrescrito nunca vira não efetivado", sobrescrito, verificar_sobrescrito
            )
        )
    return casos
