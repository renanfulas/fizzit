"""O que o contrato do pedido não alcança: transação única, travas, reserva, e-mail e alertas."""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Connection, text

from contracts.catalogo import CatalogoPublicado
from contracts.fakes.catalogo import carga_ficticia
from contracts.fakes.pedido import EnvioDoDestino, Roteiro
from contracts.pagador import Pagador
from contracts.pedido import (
    AcaoDoPedido,
    ComandoAplicado,
    ComandoDoPedido,
    ComandoNegado,
    EstadoDoPedido,
    MotivoDaNegativa,
    OrigemDoComando,
    PedidoRef,
    RevisaoCriada,
)
from core.base.api import CifraIlegivel, transacao
from core.catalogo import api as catalogo
from core.kernel import api
from core.kernel.tests.apoio_pedido import AUTOR, ESTOQUE, KernelNoBanco
from core.recursos import api as recursos

pytestmark = pytest.mark.banco

E, A, M = EstadoDoPedido, AcaoDoPedido, MotivoDaNegativa
EMAIL = "pagador-marcador@example.com"
TABELAS = ("", "_revisao", "_recibo", "_pagador", "_destino")


def pelo_link(email: str = EMAIL) -> dict[str, Any]:
    return {"origem": OrigemDoComando.LINK, "pagador": Pagador(email=email)}


def negado(saida: object, motivo: MotivoDaNegativa) -> ComandoNegado:
    assert isinstance(saida, ComandoNegado) and saida.motivo is motivo, saida
    return saida


def aplicado(saida: object) -> ComandoAplicado:
    assert isinstance(saida, ComandoAplicado), saida
    return saida


def pronto_para_confirmar(r: Roteiro, **mudancas: Any) -> ComandoDoPedido:
    r.levar_a(E.RASCUNHO)
    r.mostrar_destino()
    return r.comando(A.CONFIRMAR, **mudancas)


def em_seguida(
    kernel: KernelNoBanco,
    primeira: Callable[[Connection], object],
    segunda: Callable[[Connection], object],
) -> tuple[object, object]:
    """`segunda` começa em outra conexão com `primeira` ainda sem confirmar, e precisa esperar."""
    comecou = threading.Event()

    def concorrer() -> object:
        with transacao(kernel.engine, kernel.conta) as tx:
            comecou.set()
            return segunda(tx)

    with ThreadPoolExecutor(1) as pool:
        with transacao(kernel.engine, kernel.conta) as tx:
            saida = primeira(tx)
            depois = pool.submit(concorrer)
            assert comecou.wait(timeout=10)
            with pytest.raises(TimeoutError):
                depois.result(timeout=0.5)
        return saida, depois.result(timeout=10)


def _ler(motivo: MotivoDaNegativa) -> Callable[[KernelNoBanco], None]:
    """A última leitura da cobrança do primeiro pedido passa a trazer a ressalva."""

    def ler(kernel: KernelNoBanco) -> None:
        kernel.ler_cobranca(Roteiro(kernel, kernel.cenario).pedido, motivo)

    return ler


# --- Revisão -------------------------------------------------------------------------------------


def test_editar_recalcula_pelo_catalogo_novo_e_solta_a_reserva(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.AGUARDANDO_ACEITE)
    velha = kernel.consulta.revisao(kernel.cenario.escopo.loja, r.pedido, 1)
    assert velha is not None and kernel.recurso("P").reservado == 2
    torta, suco = kernel.cenario.itens
    cara = torta.model_copy(
        update={
            "variacao": "Média",
            "preco": torta.preco.model_copy(update={"centavos": 1400}),
        }
    )
    with transacao(kernel.engine, kernel.conta) as tx:
        carga = carga_ficticia(kernel.cenario.escopo, cara, suco)
        catalogo.publicar(tx, carga, esperada=1, autor=AUTOR)
    nova = kernel.comandos.revisar(r.pedir("rev-2", versao_esperada=r.atual().versao))
    assert isinstance(nova, RevisaoCriada)
    assert nova.revisao.preco.linhas[0].unitario.centavos == 1400
    assert nova.revisao.preco.linhas[0].variacao == "Média"
    assert nova.revisao.versao_do_catalogo == 2
    assert kernel.recurso("P").reservado == 0
    assert kernel.consulta.revisao(kernel.cenario.escopo.loja, r.pedido, 1) == velha


def test_loja_fechada_nega_confirmar_e_aceitar_sem_mudar_o_preco(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.RASCUNHO)
    total = r.total()
    kernel.estado.aberta = False
    negado(r.fazer(A.CONFIRMAR), M.INDISPONIVEL)
    kernel.estado.aberta = True
    aplicado(r.fazer(A.CONFIRMAR))
    kernel.estado.aberta = False
    negado(r.fazer(A.ACEITAR), M.INDISPONIVEL)
    kernel.estado.aberta = True
    aplicado(r.fazer(A.ACEITAR))
    assert r.total() == total


# --- Uma transação só ----------------------------------------------------------------------------


def test_falha_ao_gravar_a_intencao_desfaz_tudo(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    comando = pronto_para_confirmar(r, **pelo_link())
    kernel.estado.falhar_efeitos = True
    with pytest.raises(RuntimeError, match="não gravou"):
        kernel.comandos.executar(comando)
    assert r.atual().estado is E.RASCUNHO
    assert kernel.email_gravado(r.pedido) is None
    assert kernel.recurso("P").reservado == 0
    kernel.estado.falhar_efeitos = False
    assert not aplicado(kernel.comandos.executar(comando)).repetido
    assert kernel.email_gravado(r.pedido) == EMAIL


def test_publicar_o_catalogo_espera_a_confirmacao_que_o_leu(kernel: KernelNoBanco) -> None:
    kernel.estado.trava_o_catalogo = True
    comando = pronto_para_confirmar(Roteiro(kernel, kernel.cenario))
    carga = carga_ficticia(kernel.cenario.escopo, *kernel.cenario.itens)
    confirmado, publicado = em_seguida(
        kernel,
        lambda tx: kernel.na(tx, comando),
        lambda tx: catalogo.publicar(tx, carga, esperada=1, autor=AUTOR),
    )
    aplicado(confirmado)
    assert isinstance(publicado, CatalogoPublicado)


def test_repeticao_nao_grava_efeito_de_novo(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    comando = pronto_para_confirmar(r)
    for _ in range(3):
        aplicado(kernel.comandos.executar(comando))
    assert [acao for acao, _ in kernel.estado.efeitos] == [A.CONFIRMAR]
    assert kernel.recurso("P").reservado == 2


# --- E-mail do pagador ---------------------------------------------------------------------------


def _tudo_em_texto(kernel: KernelNoBanco) -> str:
    with transacao(kernel.engine, kernel.conta, somente_leitura=True) as tx:
        return "\n".join(
            str(linha)
            for tabela in TABELAS
            for linha in tx.execute(
                text(f"SELECT CAST(t AS text) FROM core.kernel_pedido{tabela} t")
            ).scalars()
        )


def test_email_so_existe_cifrado_e_nunca_no_recibo(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    comando = pronto_para_confirmar(r, **pelo_link())
    aplicado(kernel.comandos.executar(comando))
    gravado = _tudo_em_texto(kernel)
    for forma in (EMAIL, EMAIL.encode().hex(), 'pagador"', "@"):
        assert forma not in gravado
    with transacao(kernel.engine, kernel.conta) as tx:
        guardado = tx.execute(
            text("SELECT comparavel FROM core.kernel_pedido_recibo WHERE chave = :c"),
            {"c": comando.chave},
        ).scalar_one()
    assert guardado == comando.para_comparar()


def test_email_de_um_pedido_nao_abre_em_outro(kernel: KernelNoBanco) -> None:
    c = kernel.cenario
    primeiro, segundo = Roteiro(kernel, c), Roteiro(kernel, c, 2)
    for r, email in ((primeiro, EMAIL), (segundo, "outro@example.com")):
        r.levar_a(E.RASCUNHO)
        aplicado(r.fazer(A.CONFIRMAR, **pelo_link(email)))
    with transacao(kernel.engine, kernel.conta) as tx:
        tx.execute(
            text(
                "UPDATE core.kernel_pedido_pagador SET email_cifrado = (SELECT email_cifrado "
                "FROM core.kernel_pedido_pagador WHERE pedido_id = :de) WHERE pedido_id = :para"
            ),
            {"de": primeiro.pedido.id, "para": segundo.pedido.id},
        )
    with pytest.raises(CifraIlegivel):
        kernel.email_gravado(segundo.pedido)


def test_email_apagado_quando_a_cobranca_nasce_sai_da_tabela(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.RASCUNHO)
    aplicado(r.fazer(A.CONFIRMAR, **pelo_link()))
    aplicado(r.fazer(A.ACEITAR))
    r.cobrar()
    with transacao(kernel.engine, kernel.conta) as tx:
        restam = tx.execute(text("SELECT count(*) FROM core.kernel_pedido_pagador")).scalar_one()
    assert restam == 0


def test_correcao_sem_tempo_para_o_vencimento_minimo_e_negada(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.ACEITO)
    prazo = r.atual().prazo
    assert prazo is not None
    kernel.recusar_email(r.pedido)
    no_limite = prazo - kernel.estado.vencimento_minimo
    kernel.ir_para(no_limite + timedelta(seconds=1))
    corrigir: dict[str, Any] = {"ator": kernel.cenario.cliente, **pelo_link()}
    negado(r.fazer(A.CORRIGIR_EMAIL, **corrigir), M.PRAZO_VENCIDO)
    kernel.ir_para(no_limite)
    corrigido = aplicado(r.fazer(A.CORRIGIR_EMAIL, **corrigir))
    assert corrigido.atual.prazo == prazo


def test_recusa_do_email_so_vale_no_pedido_que_espera_pagamento(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.AGUARDANDO_ACEITE)

    def recusar(revisao: int = 1) -> bool:
        with transacao(kernel.engine, kernel.conta) as tx:
            return api.registrar_email_recusado(tx, r.pedido, revisao)

    assert not recusar()
    aplicado(r.fazer(A.ACEITAR))
    assert not recusar(revisao=2)
    assert recusar()
    aplicado(r.fazer(A.CANCELAR))
    assert not recusar()


# --- Limites -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("limites", "motivo"),
    [({"cliente": 1}, M.LIMITE_DO_CLIENTE), ({"loja": 1}, M.LIMITE_DA_LOJA)],
)
def test_contar_e_confirmar_e_um_passo_so(
    kernel: KernelNoBanco, limites: dict[str, int], motivo: MotivoDaNegativa
) -> None:
    kernel.limitar(**limites)
    comandos = [pronto_para_confirmar(Roteiro(kernel, kernel.cenario, n)) for n in (1, 2)]
    vence, perde = em_seguida(
        kernel, lambda tx: kernel.na(tx, comandos[0]), lambda tx: kernel.na(tx, comandos[1])
    )
    aplicado(vence)
    assert negado(perde, motivo).atual is not None
    assert [alerta for alerta, _ in kernel.alertas()] == [motivo.value]


def test_limite_do_cliente_alerta_uma_vez_e_diz_o_pedido(kernel: KernelNoBanco) -> None:
    kernel.limitar(cliente=1)
    Roteiro(kernel, kernel.cenario).levar_a(E.AGUARDANDO_ACEITE)
    barrado = Roteiro(kernel, kernel.cenario, 2)
    barrado.levar_a(E.RASCUNHO)
    for _ in range(3):
        negado(barrado.fazer(A.CONFIRMAR), M.LIMITE_DO_CLIENTE)
    assert kernel.alertas() == [("limite_do_cliente", api.referencia_do_pedido(barrado.pedido))]


def test_limite_da_loja_tem_um_alerta_pendente_por_loja(kernel: KernelNoBanco) -> None:
    kernel.limitar(loja=1)
    Roteiro(kernel, kernel.cenario).levar_a(E.AGUARDANDO_ACEITE)
    for numero in (2, 3):
        barrado = Roteiro(kernel, kernel.com_outro_cliente(), numero)
        barrado.levar_a(E.RASCUNHO)
        negado(barrado.fazer(A.CONFIRMAR), M.LIMITE_DA_LOJA)
    assert kernel.alertas() == [("limite_da_loja", UUID(kernel.cenario.escopo.loja.id))]


# --- Preparo e cancelamento ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "ordem", [(A.INICIAR_PREPARO, A.CANCELAR), (A.CANCELAR, A.INICIAR_PREPARO)]
)
def test_preparo_e_cancelamento_simultaneos_um_vence(
    kernel: KernelNoBanco, ordem: tuple[AcaoDoPedido, AcaoDoPedido]
) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.PAGO)
    antes, depois = (r.comando(acao) for acao in ordem)
    vence, perde = em_seguida(
        kernel, lambda tx: kernel.na(tx, antes), lambda tx: kernel.na(tx, depois)
    )
    aplicado(vence)
    negado(perde, M.VERSAO_OBSOLETA)
    recurso = kernel.recurso("P")
    preparou = ordem[0] is A.INICIAR_PREPARO
    assert recurso.reservado == 0
    assert recurso.controle == recursos.PorQuantidade(ESTOQUE - 2 if preparou else ESTOQUE, 0)


def test_cancelar_pago_alerta_e_solta_a_reserva(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.PAGO)
    aplicado(r.fazer(A.CANCELAR))
    assert kernel.recurso("P").reservado == 0
    assert [motivo for motivo, _ in kernel.alertas()] == ["pedido_pago_cancelado"]


def test_cancelar_com_cobranca_aberta_segura_a_reserva_ate_ela_fechar(
    kernel: KernelNoBanco,
) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.ACEITO)
    r.cobrar()
    aplicado(r.fazer(A.CANCELAR))
    assert kernel.recurso("P").reservado == 2
    with transacao(kernel.engine, kernel.conta) as tx:
        recursos.encerrar_cobranca(tx, r.pedido, 1, r.cobranca, recursos.DesfechoDaCobranca.FECHADA)
        recursos.liberar(
            tx, r.pedido, 1, recursos.MotivoDaLiberacao.CANCELAMENTO, agora=kernel.agora()
        )
    assert kernel.recurso("P").reservado == 0


def test_pago_deixa_a_reserva_paga_na_mesma_transacao(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.PAGO)
    reserva = kernel.reserva(r.pedido)
    assert reserva is not None
    assert reserva.cobranca is recursos.SituacaoDaCobranca.PAGA


def test_cobranca_que_a_reserva_nao_conhece_nao_quita(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.ACEITO)
    kernel.estado.cobrancas[kernel.conta, r.cobranca] = (r.pedido, 1)
    negado(r.fazer(A.REGISTRAR_PAGAMENTO), M.COBRANCA_DIVERGENTE)
    assert r.atual().estado is E.ACEITO


def _receber_sem_registrar(kernel: KernelNoBanco, leitura: api.LeituraDaCobrancaPaga) -> Roteiro:
    """Aceito, com a cobrança dada por fechada e uma leitura posterior que achou o dinheiro."""
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.ACEITO)
    r.cobrar()
    with transacao(kernel.engine, kernel.conta) as tx:
        recursos.encerrar_cobranca(tx, r.pedido, 1, r.cobranca, recursos.DesfechoDaCobranca.FECHADA)
    kernel.estado.leituras[r.pedido] = leitura
    return r


COM_DINHEIRO = [api.LeituraDaCobrancaPaga.PAGA, api.LeituraDaCobrancaPaga.CONTESTADA]


@pytest.mark.parametrize("leitura", COM_DINHEIRO)
def test_pagamento_lido_e_nao_registrado_impede_expirar(
    kernel: KernelNoBanco, leitura: api.LeituraDaCobrancaPaga
) -> None:
    r = _receber_sem_registrar(kernel, leitura)
    r.vencer_prazo()
    negado(r.fazer(A.EXPIRAR), M.COBRANCA_ABERTA)
    assert r.atual().estado is E.ACEITO
    assert kernel.recurso("P").reservado == 2


@pytest.mark.parametrize("leitura", COM_DINHEIRO)
def test_cancelar_aceito_ja_recebido_alerta(
    kernel: KernelNoBanco, leitura: api.LeituraDaCobrancaPaga
) -> None:
    r = _receber_sem_registrar(kernel, leitura)
    aplicado(r.fazer(A.CANCELAR))
    assert kernel.alertas() == [("pedido_pago_cancelado", api.referencia_do_pedido(r.pedido))]


def test_cancelar_aceito_sem_dinheiro_nao_alerta(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.ACEITO)
    aplicado(r.fazer(A.CANCELAR))
    assert kernel.alertas() == []


@pytest.mark.parametrize("acao", [A.ACEITAR, A.CORRIGIR_EMAIL])
def test_porta_que_nao_abre_a_cobranca_desfaz_o_comando(
    kernel: KernelNoBanco, acao: AcaoDoPedido
) -> None:
    r = Roteiro(kernel, kernel.cenario)
    extras: dict[str, Any] = {}
    if acao is A.ACEITAR:
        r.levar_a(E.AGUARDANDO_ACEITE)
    else:
        r.levar_a(E.ACEITO)
        kernel.recusar_email(r.pedido)
        extras = {"ator": kernel.cenario.cliente, **pelo_link()}
    antes = r.atual()
    comando = r.comando(acao, **extras)
    kernel.estado.abre_cobranca = False
    with pytest.raises(RuntimeError, match="não abriu a cobrança"):
        kernel.comandos.executar(comando)
    assert r.atual() == antes and kernel.email_gravado(r.pedido) is None
    kernel.estado.abre_cobranca = True
    aplicado(kernel.comandos.executar(comando))


def test_correcao_com_a_cobranca_recusada_ainda_aberta_e_desfeita(kernel: KernelNoBanco) -> None:
    """A reserva está `aberta`, mas pela cobrança velha: a nova não existe."""
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.ACEITO)
    with transacao(kernel.engine, kernel.conta) as tx:
        assert api.registrar_email_recusado(tx, r.pedido, 1)
    kernel.estado.abre_cobranca = False
    with pytest.raises(RuntimeError, match="não abriu a cobrança"):
        r.fazer(A.CORRIGIR_EMAIL, ator=kernel.cenario.cliente, **pelo_link())


def test_cobranca_vale_ate_o_prazo_do_pagamento(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.ACEITO)
    reserva = kernel.reserva(r.pedido)
    assert reserva is not None
    assert reserva.cobranca is recursos.SituacaoDaCobranca.ABERTA
    assert reserva.expira_em == r.atual().prazo


@pytest.mark.parametrize("motivo", [M.VALOR_DIVERGENTE, M.COBRANCA_DIVERGENTE])
def test_pagamento_divergente_alerta_uma_vez(
    kernel: KernelNoBanco, motivo: MotivoDaNegativa
) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.ACEITO)
    r.cobrar()
    mudanca: dict[str, Any] = (
        {"valor": kernel.cenario.taxa}
        if motivo is M.VALOR_DIVERGENTE
        else {"cobranca": "cobranca-inexistente"}
    )
    for _ in range(2):
        negado(r.fazer(A.REGISTRAR_PAGAMENTO, pagamento=r.pagamento(**mudanca)), motivo)
    assert kernel.alertas() == [(motivo.value, api.referencia_do_pedido(r.pedido))]


@pytest.mark.parametrize(
    ("impedir", "motivo"),
    [
        (lambda k: setattr(k.estado, "aberta", False), M.INDISPONIVEL),
        (lambda k: k.esgotar("P"), M.INDISPONIVEL),
        (lambda k: k.despublicar_configuracao(), M.CONFIGURACAO_AUSENTE),
        (lambda k: k.estado.taxas.clear(), M.DESTINO_NAO_ATENDIDO),
        (_ler(M.COBRANCA_DEVOLVIDA), M.COBRANCA_DEVOLVIDA),
        (_ler(M.COBRANCA_CONTESTADA), M.COBRANCA_CONTESTADA),
        (_ler(M.COBRANCA_SEM_LEITURA), M.COBRANCA_SEM_LEITURA),
    ],
)
def test_pago_que_nao_pode_ser_preparado_alerta_uma_vez(
    kernel: KernelNoBanco, impedir: Callable[[KernelNoBanco], None], motivo: MotivoDaNegativa
) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.PAGO)
    impedir(kernel)
    for _ in range(2):
        negado(r.fazer(A.INICIAR_PREPARO), motivo)
    assert kernel.alertas() == [(f"preparo_{motivo.value}", api.referencia_do_pedido(r.pedido))]


# --- Recontagem para menos -----------------------------------------------------------------------


def test_recontagem_para_menos_nega_o_aceite_ate_a_falta_sair(kernel: KernelNoBanco) -> None:
    """Dois pedidos de 2; a contagem acha 2. Cada um sozinho caberia; os dois juntos, não."""
    um, dois = (Roteiro(kernel, kernel.cenario, n) for n in (1, 2))
    for r in (um, dois):
        r.levar_a(E.AGUARDANDO_ACEITE)
    kernel.recontar("P", 2)
    for r in (um, dois, um):
        assert negado(r.fazer(A.ACEITAR), M.INDISPONIVEL).itens == ("P",)
    assert sorted(kernel.alertas()) == sorted(
        ("reserva_em_falta", api.referencia_do_pedido(r.pedido)) for r in (um, dois)
    )
    aplicado(dois.fazer(A.RECUSAR))
    aplicado(um.fazer(A.ACEITAR))


def test_dois_pagos_e_estoque_para_um_so_um_entra_em_preparo(kernel: KernelNoBanco) -> None:
    um, dois = (Roteiro(kernel, kernel.cenario, n) for n in (1, 2))
    for r in (um, dois):
        r.levar_a(E.PAGO)
    kernel.recontar("P", 2)
    antes, depois = (r.comando(A.INICIAR_PREPARO) for r in (um, dois))
    vence, perde = em_seguida(
        kernel, lambda tx: kernel.na(tx, antes), lambda tx: kernel.na(tx, depois)
    )
    aplicado(vence)
    assert negado(perde, M.INDISPONIVEL).itens == ("P",)
    assert kernel.recurso("P").controle == recursos.PorQuantidade(0, 0)
    assert dois.atual().estado is E.PAGO
    assert kernel.alertas() == [("pedido_pago_sem_estoque", api.referencia_do_pedido(dois.pedido))]


# --- Prazo de aceite -----------------------------------------------------------------------------


def test_sem_aceite_expira_sem_cobrar_e_alerta_uma_vez(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.AGUARDANDO_ACEITE)
    r.vencer_prazo()
    negado(r.fazer(A.ACEITAR), M.PRAZO_VENCIDO)
    comando = r.comando(A.EXPIRAR)
    assert aplicado(kernel.comandos.executar(comando)).atual.estado is E.EXPIRADO
    assert aplicado(kernel.comandos.executar(comando)).repetido
    negado(r.fazer(A.EXPIRAR), M.ESTADO_NAO_PERMITE)
    assert kernel.alertas() == [("prazo_de_aceite_vencido", api.referencia_do_pedido(r.pedido))]
    reserva = kernel.reserva(r.pedido)
    assert reserva is not None
    assert reserva.cobranca is recursos.SituacaoDaCobranca.NENHUMA
    assert kernel.recurso("P").reservado == 0
    assert A.ACEITAR not in [acao for acao, _ in kernel.estado.efeitos]


@pytest.mark.parametrize("saida", [None, A.CANCELAR, A.RECUSAR])
def test_toda_saida_vencida_da_espera_do_aceite_alerta(
    kernel: KernelNoBanco, saida: AcaoDoPedido | None
) -> None:
    """`None`: editar. O pedido sai da lista de vencidos e ninguém mais o veria."""
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.AGUARDANDO_ACEITE)
    r.vencer_prazo()
    if saida is None:
        editado = kernel.comandos.revisar(r.pedir("rev-2", versao_esperada=r.atual().versao))
        assert isinstance(editado, RevisaoCriada)
    else:
        aplicado(r.fazer(saida))
    assert kernel.alertas() == [("prazo_de_aceite_vencido", api.referencia_do_pedido(r.pedido))]


@pytest.mark.parametrize("saida", [None, A.CANCELAR, A.RECUSAR])
def test_saida_dentro_do_prazo_nao_alerta(
    kernel: KernelNoBanco, saida: AcaoDoPedido | None
) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.AGUARDANDO_ACEITE)
    if saida is None:
        kernel.comandos.revisar(r.pedir("rev-2", versao_esperada=r.atual().versao))
    else:
        aplicado(r.fazer(saida))
    assert kernel.alertas() == []


def test_lista_so_quem_venceu_sem_aceite_em_paginas(kernel: KernelNoBanco) -> None:
    c = kernel.cenario
    esperando = [Roteiro(kernel, c, n) for n in (1, 2)]
    for r in esperando:
        r.levar_a(E.AGUARDANDO_ACEITE)
    Roteiro(kernel, c, 3).levar_a(E.ACEITO)
    Roteiro(kernel, c, 4).levar_a(E.RASCUNHO)
    prazo = esperando[0].atual().prazo
    assert prazo is not None

    def listar(conta: str = kernel.conta, **mudancas: Any) -> list[PedidoRef]:
        argumentos: dict[str, Any] = {"agora": prazo + timedelta(days=1), "limite": 10} | mudancas
        with transacao(kernel.engine, conta, somente_leitura=True) as tx:
            return [s.pedido for s in api.listar_pedidos_sem_aceite(tx, **argumentos)]

    assert listar(agora=prazo - timedelta(microseconds=1)) == []
    assert listar(agora=prazo) == [r.pedido for r in esperando]
    assert listar(limite=1) == [esperando[0].pedido]
    assert listar(apos=esperando[0].atual()) == [esperando[1].pedido]
    assert listar(c.outra_conta.tenant_id) == []
    with pytest.raises(ValueError):
        listar(limite=0)


# --- Destino mostrado ----------------------------------------------------------------------------


def _falhar(kernel: KernelNoBanco, operacao: UUID | None) -> bool:
    assert operacao is not None
    with kernel.falhar_na_entrega(operacao) as tx:
        return api.conferir_envio_do_destino(tx, operacao)


def test_vale_o_ultimo_resultado_de_cada_envio_do_destino(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.RASCUNHO)
    comando = r.comando(A.CONFIRMAR, **pelo_link())
    assert not _falhar(kernel, kernel.enviar_destino(r.pedido, 1))
    negado(kernel.comandos.executar(comando), M.DESTINO_NAO_MOSTRADO)
    assert kernel.email_gravado(r.pedido) is None
    kernel.enviar_destino(r.pedido, 1)
    aplicado(kernel.comandos.executar(comando))
    assert kernel.alertas() == []


def test_falha_de_um_envio_nao_anula_o_outro_da_mesma_revisao(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.RASCUNHO)
    enviados = [kernel.enviar_destino(r.pedido, 1) for _ in range(2)]
    assert not _falhar(kernel, enviados[0])
    comando = r.comando(A.CONFIRMAR)
    aplicado(kernel.comandos.executar(comando))
    # Agora cai também o último: a confirmação fica, e a loja é avisada.
    assert _falhar(kernel, enviados[1])


def test_falha_depois_de_confirmar_alerta_e_nao_desfaz(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.RASCUNHO)
    operacao = kernel.enviar_destino(r.pedido, 1)
    confirmado = aplicado(kernel.comandos.executar(r.comando(A.CONFIRMAR)))
    assert _falhar(kernel, operacao)
    assert r.atual() == confirmado.atual
    assert kernel.alertas() == [("destino_nao_entregue", api.referencia_do_pedido(r.pedido))]
    assert operacao is not None
    with transacao(kernel.engine, kernel.conta) as tx:
        assert not api.conferir_envio_do_destino(tx, operacao)
    assert len(kernel.alertas()) == 1
    aplicado(r.fazer(A.ACEITAR))


@pytest.mark.parametrize("encerrado", [False, True])
def test_falha_do_envio_de_revisao_velha_ou_pedido_encerrado_nao_alerta(
    kernel: KernelNoBanco, encerrado: bool
) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.RASCUNHO)
    operacao = kernel.enviar_destino(r.pedido, 1)
    aplicado(kernel.comandos.executar(r.comando(A.CONFIRMAR)))
    if encerrado:
        r.fazer(A.CANCELAR)
    else:
        kernel.comandos.revisar(r.pedir("rev-2", versao_esperada=r.atual().versao))
        r.fazer(A.CONFIRMAR)
    assert not _falhar(kernel, operacao)
    assert kernel.alertas() == []


def test_confirmar_durante_a_falha_do_envio_espera_e_a_ve(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.RASCUNHO)
    operacao = kernel.enviar_destino(r.pedido, 1)
    comando = r.comando(A.CONFIRMAR)
    assert operacao is not None
    with ThreadPoolExecutor(1) as pool:
        with kernel.falhar_na_entrega(operacao) as tx:
            assert not api.conferir_envio_do_destino(tx, operacao)
            confirmacao = pool.submit(kernel.comandos.executar, comando)
            with pytest.raises(TimeoutError):
                confirmacao.result(timeout=0.5)
        negado(confirmacao.result(timeout=10), M.DESTINO_NAO_MOSTRADO)


def test_mesmo_envio_nao_mostra_duas_revisoes(kernel: KernelNoBanco) -> None:
    r = Roteiro(kernel, kernel.cenario)
    r.levar_a(E.RASCUNHO)
    operacao = kernel.enviar_destino(r.pedido, 1, EnvioDoDestino.ENFILEIRADO)
    kernel.comandos.revisar(r.pedir("rev-2", versao_esperada=1))
    assert operacao is not None
    with transacao(kernel.engine, kernel.conta) as tx:
        api.registrar_envio_do_destino(tx, r.pedido, 1, operacao)
        with pytest.raises(ValueError, match="outra revisão"):
            api.registrar_envio_do_destino(tx, r.pedido, 2, operacao)
