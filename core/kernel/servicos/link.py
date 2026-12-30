"""Mandar, revogar e atender o link de pagamento (ADR-136).

Três papéis, cada um com a própria transação curta. A conversa manda o link. A página, processo
público sem chave de conta, lê a linha pronta e deixa o pedido de confirmação. O atendimento confere
o link de novo e executa o comando. Toda escrita trava o pedido antes de reler.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from pydantic import Field
from sqlalchemy import Connection

from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import LojaRef
from contracts.modelo import ModeloImutavel, SemEntradaNoErro
from contracts.pagador import Pagador
from contracts.pedido import (
    AcaoDoPedido,
    AtorDoComando,
    ComandoAplicado,
    EstadoDoPedido,
    MotivoDaNegativa,
    PedidoRef,
    TipoDeAtor,
)
from core.base.api import (
    ChaveDaConta,
    ChaveDoSelo,
    CifraIlegivel,
    SeloPublico,
    conta_da_transacao,
    exigir_chave_da_transacao,
    novo_id,
)
from core.efeitos import api as efeitos
from core.envio.api import ACAO_RESPOSTA
from core.kernel.dominio.link import (
    LINK_INVALIDO,
    Atendimento,
    AvisoDoLink,
    EstadoDoPagamentoNaPagina,
    LinkEnviado,
    LinkNegado,
    MotivoDoLinkNegado,
    PagamentoNaPagina,
    PaginaAberta,
    PoliticaDoLink,
    ReferenciasDoLink,
    RespostaDaConfirmacao,
    RespostaDoToque,
    chave_da_confirmacao,
    chave_da_correcao,
    comando_do_link,
    resumo_do_link,
)
from core.kernel.infra import link as repositorio
from core.kernel.infra import pedido as pedidos
from core.kernel.infra.link import ConfirmacaoGravada, LinkGravado
from core.kernel.infra.pedido import PedidoGravado
from core.kernel.servicos.pagina import atualizar_pagina, ler_recebedor
from core.kernel.servicos.pedido import (
    PortasDoPedido,
    alertar_pedido,
    executar_comando_do_pedido,
    referencia_do_pedido,
)
from core.observabilidade.api import iniciar_span

_ENCERRADO = (EstadoDoPedido.RECUSADO, EstadoDoPedido.EXPIRADO, EstadoDoPedido.CANCELADO)
_PRECONDICAO = "link"
_R = RespostaDaConfirmacao
_RESULTADO = {_R.FEITO: "ok", _R.NEGADO: "recusado", _R.VENCIDO: "expirado"}
_MUDOU = (MotivoDaNegativa.REVISAO_OBSOLETA, MotivoDaNegativa.VERSAO_OBSOLETA)


@dataclass(frozen=True, slots=True)
class PortasDoLink:
    """O que o ponto de entrada liga. Todas usam a transação recebida, sem rede.

    - `ler_politica`: o que a loja publicou para o link; `None` se não publicou.
    - `avisar`: põe na outbox o aviso da confirmação, na conversa do cliente do pedido. Exceção
      desfaz a confirmação.
    """

    pedido: PortasDoPedido
    ler_politica: Callable[[Connection, LojaRef], PoliticaDoLink | None]
    avisar: Callable[[Connection, AvisoDoLink], None]


# --- Conversa ------------------------------------------------------------------------------------


def enviar_link(
    tx: Connection,
    chave: ChaveDaConta,
    loja: LojaRef,
    pedido: PedidoRef,
    *,
    cliente: str,
    origem: str,
    montar_carga: Callable[[str], bytes],
    referencias: ReferenciasDoLink,
    agora: datetime,
    portas: PortasDoLink,
) -> LinkEnviado | LinkNegado:
    """Põe na outbox a mensagem com o link do pedido, na conversa do cliente dele.

    Enquanto o link vive, é sempre o mesmo: quem o perdeu recebe o mesmo. `cliente` é o contato
    autenticado da conversa que pediu. `montar_carga` recebe o link e devolve a carga do canal; o
    link não sai daqui de outro jeito. `origem` é a da outbox: repetir não manda de novo, e repetir
    depois de o link mudar levanta `efeitos.ConflitoDeOrigem`.
    """
    conta, agora = exigir_chave_da_transacao(tx, chave), _utc(agora)
    with iniciar_span(
        "kernel.enviar_link",
        {"fizzit.modulo": "kernel", "fizzit.operacao": "enviar", "fizzit.tenant": conta},
    ) as span:
        saida = _enviar(
            tx, chave, loja, pedido, cliente, origem, montar_carga, referencias, agora, portas
        )
        span.definir_atributo(
            "fizzit.resultado", "ok" if isinstance(saida, LinkEnviado) else "recusado"
        )
        return saida


def _enviar(
    tx: Connection,
    chave: ChaveDaConta,
    loja: LojaRef,
    pedido: PedidoRef,
    cliente: str,
    origem: str,
    montar_carga: Callable[[str], bytes],
    referencias: ReferenciasDoLink,
    agora: datetime,
    portas: PortasDoLink,
) -> LinkEnviado | LinkNegado:
    m = MotivoDoLinkNegado
    if chave.conta != pedido.tenant_id:
        return LinkNegado(m.NAO_ENCONTRADO)
    pedidos.travar_pedido(tx, pedido)
    gravado = pedidos.ler_pedido(tx, pedido)
    if gravado is None or gravado.situacao.loja != loja or gravado.cliente != cliente:
        return LinkNegado(m.NAO_ENCONTRADO)
    if _em_restauracao(tx):
        return LinkNegado(m.CONTA_EM_RESTAURACAO)
    politica = portas.ler_politica(tx, loja)
    if politica is None or ler_recebedor(tx, chave, gravado.situacao) is None:
        return LinkNegado(m.CONFIGURACAO_AUSENTE)
    vivo = repositorio.ler_vivo(tx, pedido)
    if vivo is not None and (fim := _acabou(tx, vivo, agora)) is not None:
        repositorio.encerrar(tx, vivo, fim, agora)
        vivo = None
    novo = vivo is None
    if vivo is None:
        if gravado.situacao.estado in _ENCERRADO:
            return LinkNegado(m.PEDIDO_ENCERRADO)
        referencia = referencias.emitir(chave.conta)
        repositorio.inserir(
            tx,
            chave,
            pedido,
            referencia,
            resumo=resumo_do_link(referencia),
            valido_ate=agora + politica.validade,
            geracao=efeitos.geracao_do_diario(tx),
            agora=agora,
        )
        atualizar_pagina(tx, chave, pedido, agora=agora, portas=portas.pedido)
        vivo = repositorio.ler_vivo(tx, pedido)
        assert vivo is not None
    else:
        referencia = repositorio.abrir_link(tx, chave, vivo)
    registrada = efeitos.registrar_operacao(
        tx,
        chave,
        efeitos.PedidoDeOperacao(
            origem=origem,
            acao=ACAO_RESPOSTA,
            classe=efeitos.ClasseDoEfeito.TRANSACIONAL,
            agregado=efeitos.RefAgregado(tipo="pedido", id=referencia_do_pedido(pedido)),
            # O link é do pedido, não de uma revisão: repetir a origem depois de uma transição não
            # pode parecer outro envio.
            revisao=0,
            versao=0,
            precondicoes={_PRECONDICAO: str(vivo.id)},
            versao_controle=None,
            destinatario=UUID(gravado.cliente),
            carga=montar_carga(referencia),
        ),
    )
    return LinkEnviado(registrada.operacao_id, vivo.valido_ate, novo)


def conferir_envio_do_link(tx: Connection, conferencia: efeitos.Conferencia) -> str | None:
    """Antes de a mensagem sair: `None` libera, e o texto é o motivo do bloqueio. Só lê.

    Vale para toda operação; a que não leva link passa.
    """
    id_ = conferencia.precondicoes.get(_PRECONDICAO)
    if id_ is None:
        return None
    link = repositorio.ler_por_id(tx, UUID(str(id_)))
    return None if link is not None and link.motivo_do_fim is None else "link_encerrado"


def revogar_link(tx: Connection, pedido: PedidoRef, *, agora: datetime) -> bool:
    """Apaga o link vivo do pedido e a página dele. O próximo envio cria outro. `False`: não havia.

    Autorizar quem revoga é de quem chama. O que já foi confirmado não se desfaz.
    """
    if conta_da_transacao(tx) != pedido.tenant_id:
        return False
    return _encerrar(tx, pedido, "revogado", _utc(agora))


def revogar_links_da_conta(tx: Connection, *, agora: datetime) -> int:
    """Chame na transação de `efeitos.iniciar_restauracao`: o banco pode ter esquecido revogações.

    Sem isso, a página antiga ainda abre até o primeiro toque, que é recusado.
    """
    agora = _utc(agora)
    return sum(
        _encerrar(tx, link.pedido, "restauracao", agora) for link in repositorio.listar_vivos(tx)
    )


def apagar_links_vencidos(tx: Connection, *, agora: datetime, lote: int) -> int:
    """Apaga até `lote` links vencidos da conta e diz quantos; repita até devolver zero."""
    if lote < 1:
        raise ValueError("lote precisa ser positivo")
    agora = _utc(agora)
    vencidos = repositorio.listar_vivos(tx, vencidos_ate=agora, limite=lote)
    return sum(_encerrar(tx, link.pedido, "vencido", agora) for link in vencidos)


def _encerrar(tx: Connection, pedido: PedidoRef, motivo: str, agora: datetime) -> bool:
    pedidos.travar_pedido(tx, pedido)
    # Relido com a trava: um aceite pode ter estendido o que a listagem viu vencido.
    link = repositorio.ler_vivo(tx, pedido)
    if link is None or (motivo == "vencido" and link.valido_ate > agora):
        return False
    repositorio.encerrar(tx, link, motivo, agora)
    return True


def _acabou(tx: Connection, link: LinkGravado, agora: datetime) -> str | None:
    """Por que o link não vale mais; `None`: vale."""
    if link.motivo_do_fim is not None:
        return link.motivo_do_fim
    if link.geracao != efeitos.geracao_do_diario(tx):
        return "restauracao"
    return "vencido" if link.valido_ate <= agora else None


def _em_restauracao(tx: Connection) -> bool:
    try:
        efeitos.restauracao_em_curso(tx)
    except efeitos.RestauracaoNaoIniciada:
        return False
    return True


# --- Página --------------------------------------------------------------------------------------


def ler_pagina(
    tx: Connection, referencias: ReferenciasDoLink, referencia: str, *, agora: datetime
) -> PaginaAberta | None:
    """O que mostrar a quem abriu o link. Só lê: abrir não confirma.

    `None`: o link não existe, venceu, foi revogado ou é de outra conta, sem distinção. O código Pix
    sai da resposta no instante em que a cobrança vence.
    """
    if referencias.conta(referencia) != conta_da_transacao(tx):
        return None
    agora, resumo = _utc(agora), resumo_do_link(referencia)
    pagina = repositorio.ler_pagina(tx, resumo, agora)
    if pagina is None:
        return None
    pagamento = pagina.pagamento
    if pagamento is not None and pagamento.expira_em is not None and pagamento.expira_em <= agora:
        encerrado = PagamentoNaPagina(estado=EstadoDoPagamentoNaPagina.ENCERRADO)
        pagina = pagina.model_copy(update={"pagamento": encerrado})
    esperando = repositorio.espera_resposta(tx, resumo, pagina.revisao, pagina.versao)
    return PaginaAberta(pagina, esperando)


def pedir_confirmacao(
    tx: Connection,
    referencias: ReferenciasDoLink,
    selo: SeloPublico,
    referencia: str,
    *,
    revisao: int,
    versao: int,
    pagador: Pagador | None,
    agora: datetime,
) -> RespostaDoToque:
    """O toque no botão: deixa o pedido selado para o atendimento. Não confirma nada.

    `revisao` e `versao` são as que estavam na tela. As conferências daqui só poupam uma espera a
    quem toca; as que protegem são as de `atender_confirmacao`.
    """
    aberta = ler_pagina(tx, referencias, referencia, agora=agora)
    if aberta is None:
        return RespostaDoToque.LINK_INVALIDO
    pagina = aberta.pagina
    if (pagina.revisao, pagina.versao) != (revisao, versao):
        return RespostaDoToque.DESATUALIZADO
    if not pagina.aceita_toque:
        return RespostaDoToque.NADA_A_CONFIRMAR
    if pagador is None and (pagina.exige_email or pagina.pede_outro_email):
        return RespostaDoToque.EMAIL_AUSENTE
    nova = gravar_pedido_de_confirmacao(
        tx,
        selo,
        resumo=resumo_do_link(referencia),
        referencia=referencia,
        revisao=revisao,
        versao=versao,
        pagador=pagador,
        agora=agora,
    )
    return RespostaDoToque.REGISTRADO if nova else RespostaDoToque.JA_ESPERANDO


class _Selado(SemEntradaNoErro, ModeloImutavel):
    """O que a página sela: a prova de que tinha o link e o e-mail digitado."""

    referencia: Annotated[str, Field(repr=False), classe(ClasseDeDado.SENSIVEL)]
    pagador: Annotated[Pagador | None, Field(repr=False), classe(ClasseDeDado.PESSOAL)]


def gravar_pedido_de_confirmacao(
    tx: Connection,
    selo: SeloPublico,
    *,
    resumo: str,
    referencia: str,
    revisao: int,
    versao: int,
    pagador: Pagador | None,
    agora: datetime,
) -> bool:
    """Grava sem conferir nada; use `pedir_confirmacao`. `False`: já há um igual esperando."""
    id_ = novo_id()
    dados = _Selado(referencia=referencia, pagador=pagador).model_dump_json().encode()
    associado = _associado(conta_da_transacao(tx), id_, resumo, revisao, versao)
    return repositorio.inserir_confirmacao(
        tx,
        id_,
        resumo=resumo,
        revisao=revisao,
        versao=versao,
        selado=selo.selar(dados, associado=associado),
        agora=_utc(agora),
    )


def _associado(conta: str, id_: UUID, resumo: str, revisao: int, versao: int) -> bytes:
    return (
        f"core.kernel_confirmacao\x1f{conta}\x1f{id_}\x1f{resumo}\x1f{revisao}\x1f{versao}".encode()
    )


# --- Atendimento ---------------------------------------------------------------------------------


def listar_confirmacoes(tx: Connection, *, limite: int) -> tuple[UUID, ...]:
    """Os pedidos da conta que esperam resposta, do mais antigo ao mais novo."""
    if limite < 1:
        raise ValueError("limite precisa ser positivo")
    return repositorio.listar_esperando(tx, limite)


def ha_confirmacao_parada(tx: Connection, *, antes: datetime) -> bool:
    """`True` se um pedido feito até `antes` ainda espera: o atendimento parou, e alguém alerta."""
    return repositorio.ha_esperando_desde(tx, _utc(antes))


def atender_confirmacao(
    tx: Connection,
    chave: ChaveDaConta,
    id_: UUID,
    *,
    selo: ChaveDoSelo,
    referencias: ReferenciasDoLink,
    agora: datetime,
    portas: PortasDoLink,
) -> Atendimento | None:
    """Confere o link de novo, executa o comando e responde, tudo na mesma transação.

    `esperando`: a conta está em restauração; chame de novo depois. Pedido já respondido devolve a
    resposta dele. Toda resposta apaga o que estava selado. Confirme a transação também na negativa:
    ela leva o alerta. `None`: não há esse pedido na conta.
    """
    conta, agora = exigir_chave_da_transacao(tx, chave), _utc(agora)
    with iniciar_span(
        "kernel.atender_confirmacao",
        {"fizzit.modulo": "kernel", "fizzit.operacao": "confirmar", "fizzit.tenant": conta},
    ) as span:
        pedida = repositorio.ler_confirmacao(tx, id_)
        if pedida is None:
            return None
        link = repositorio.ler_por_resumo(tx, pedida.resumo)
        if link is not None:
            # A chave antes do pedido, como todo comando; a da correção só se usa com esta em mãos.
            pedidos.travar(tx, link.pedido, chave_da_confirmacao(link.pedido, pedida.revisao))
            link = repositorio.ler_por_resumo(tx, pedida.resumo)
        pedida = repositorio.ler_confirmacao(tx, id_, travar=True)
        assert pedida is not None
        if pedida.selado is None:
            return Atendimento(pedida.resposta, pedida.motivo)
        aberto = _abrir(conta, pedida, pedida.selado, selo, referencias)
        if aberto is None or link is None:
            efeitos.registrar_alerta(tx, modulo="kernel", motivo="confirmacao_sem_segredo")
            saida = Atendimento(_R.NEGADO, LINK_INVALIDO)
            repositorio.responder(tx, id_, _R.NEGADO, acao=None, motivo=LINK_INVALIDO, agora=agora)
        else:
            saida = _Toque(tx, chave, pedida, link, aberto.pagador, agora, portas).atender()
        span.definir_atributo("fizzit.resultado", _RESULTADO.get(saida.resposta, "ignorado"))
        return saida


def _abrir(
    conta: str,
    pedida: ConfirmacaoGravada,
    selado: bytes,
    selo: ChaveDoSelo,
    referencias: ReferenciasDoLink,
) -> _Selado | None:
    """O que a página selou, se prova ter o link desta conta e deste resumo."""
    associado = _associado(conta, pedida.id, pedida.resumo, pedida.revisao, pedida.versao)
    try:
        aberto = _Selado.model_validate_json(selo.abrir(selado, associado=associado))
    except (CifraIlegivel, ValueError):
        return None
    confere = (
        referencias.conta(aberto.referencia) == conta
        and resumo_do_link(aberto.referencia) == pedida.resumo
    )
    return aberto if confere else None


@dataclass(frozen=True, slots=True)
class _Toque:
    """Um toque que provou ter o link, com o pedido e a linha dele travados."""

    tx: Connection
    chave: ChaveDaConta
    pedida: ConfirmacaoGravada
    link: LinkGravado
    pagador: Pagador | None
    agora: datetime
    portas: PortasDoLink

    def atender(self) -> Atendimento:
        gravado = pedidos.ler_pedido(self.tx, self.link.pedido)
        if gravado is None:
            raise RuntimeError("link sem o pedido dele")
        acao, feita = self.ja_feita(gravado)
        # Antes de qualquer recusa: o que já valeu nunca vira negado nem vencido.
        if feita:
            return self.responder(acao, _R.FEITO)
        fim = _acabou(self.tx, self.link, self.agora)
        if fim in ("revogado", "restauracao"):
            self.alertar("confirmacao_com_link_revogado")
            repositorio.encerrar(self.tx, self.link, fim, self.agora)
            return self.responder(acao, _R.NEGADO, LINK_INVALIDO)
        politica = self.portas.ler_politica(self.tx, gravado.situacao.loja)
        if politica is None:
            self.alertar("politica_do_link_ausente")
            return self.responder(acao, _R.NEGADO, MotivoDaNegativa.CONFIGURACAO_AUSENTE)
        # Nos dois sentidos: a hora é a da página, e uma no futuro esperaria para sempre.
        espera = abs(self.agora - self.pedida.criada_em)
        if fim is not None or espera >= politica.prazo_da_confirmacao:
            self.alertar("confirmacao_vencida")
            return self.responder(acao, _R.VENCIDO)
        if _em_restauracao(self.tx):
            return Atendimento(_R.ESPERANDO)
        return self.executar(acao, gravado)

    def ja_feita(self, gravado: PedidoGravado) -> tuple[AcaoDoPedido, bool]:
        """O que este toque queria e se já aconteceu na revisão vigente, por este ou outro toque."""
        pedido, pedida = self.link.pedido, self.pedida
        recibo = repositorio.ler_recibo_da_confirmacao(self.tx, pedido, pedida.revisao)
        vigente = pedida.revisao == gravado.situacao.revisao
        if recibo is None or pedida.versao == recibo.versao - 1:
            return AcaoDoPedido.CONFIRMAR, recibo is not None and vigente
        chave = chave_da_correcao(pedido, pedida.revisao, pedida.versao)
        feita = pedidos.ler_recibo(self.tx, pedido.tenant_id, chave) is not None
        return AcaoDoPedido.CORRIGIR_EMAIL, feita and vigente

    def executar(self, acao: AcaoDoPedido, gravado: PedidoGravado) -> Atendimento:
        atual, pedida = gravado.situacao, self.pedida
        if pedida.revisao != atual.revisao:
            # Aqui, e não no comando: a chave da revisão antiga devolveria o recibo dela.
            return self.negar(acao, MotivoDaNegativa.REVISAO_OBSOLETA)
        if acao is AcaoDoPedido.CORRIGIR_EMAIL and self.pagador is None:
            return self.negar(acao, MotivoDaNegativa.EMAIL_AUSENTE)
        resposta = executar_comando_do_pedido(
            self.tx,
            self.chave,
            comando_do_link(
                acao,
                atual.pedido,
                atual.loja,
                revisao=pedida.revisao,
                versao=pedida.versao,
                cliente=AtorDoComando(tipo=TipoDeAtor.CLIENTE, id=gravado.cliente),
                valida_ate=self.link.valido_ate,
                pagador=self.pagador,
            ),
            agora=self.agora,
            portas=self.portas.pedido,
        )
        if not isinstance(resposta, ComandoAplicado):
            return self.negar(acao, resposta.motivo)
        if acao is AcaoDoPedido.CONFIRMAR:
            recebedor = ler_recebedor(self.tx, self.chave, resposta.atual)
            if recebedor is None:
                raise RuntimeError("link vivo sem o nome de quem recebe")
            chave = f"kernel:link:confirmado:{resposta.recibo.chave}"
            self.portas.avisar(self.tx, AvisoDoLink(resposta.atual, recebedor, chave))
        return self.responder(acao, _R.FEITO)

    def negar(self, acao: AcaoDoPedido, motivo: MotivoDaNegativa) -> Atendimento:
        if motivo in _MUDOU:
            self.alertar("confirmacao_desatualizada")
        return self.responder(acao, _R.NEGADO, motivo)

    def alertar(self, motivo: str) -> None:
        alertar_pedido(self.tx, self.link.pedido, motivo)

    def responder(
        self, acao: AcaoDoPedido, resposta: RespostaDaConfirmacao, motivo: str | None = None
    ) -> Atendimento:
        """A resposta e a linha da página mudam juntas."""
        codigo = None if motivo is None else str(motivo)
        repositorio.responder(
            self.tx, self.pedida.id, resposta, acao=acao, motivo=codigo, agora=self.agora
        )
        atualizar_pagina(
            self.tx, self.chave, self.link.pedido, agora=self.agora, portas=self.portas.pedido
        )
        return Atendimento(resposta, codigo)


def _utc(agora: datetime) -> datetime:
    if agora.utcoffset() is None:
        raise ValueError("data sem fuso")
    return agora.astimezone(UTC)
