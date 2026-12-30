"""O pedido ligado à cobrança: aceites e defeitos da C2.5 que dependem do kernel de verdade."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text

from contracts.dinheiro import Moeda, Money
from contracts.fakes.pagamento import PagamentoFalso
from contracts.pagador import Pagador
from contracts.pagamento import (
    AvisoDePagamento,
    EstadoDaCobranca,
    EstadoDoEstorno,
)
from contracts.pedido import (
    AcaoDoPedido,
    AtorDoComando,
    ComandoNegado,
    EstadoDoPedido,
    MotivoDaNegativa,
    OrigemDoComando,
    TipoDeAtor,
)
from core.base.api import transacao
from core.efeitos import api as efeitos
from core.kernel.tests.apoio_pagamentos import EMAIL, POLITICA, Cena, aplicado
from core.pagamentos import api as pagamentos

pytestmark = pytest.mark.banco

E, A, M = EstadoDoPedido, AcaoDoPedido, MotivoDaNegativa
DEPOIS_DO_PRAZO = timedelta(minutes=16)
D = pagamentos.DecisaoDaPessoa


def pagamentos_rotina() -> AtorDoComando:
    return AtorDoComando(tipo=TipoDeAtor.ROTINA, id="rotina-pagamentos")


def negado(saida: object, motivo: MotivoDaNegativa) -> None:
    assert isinstance(saida, ComandoNegado) and saida.motivo is motivo, saida


# --- Emissão -------------------------------------------------------------------------------------


def test_cobranca_so_nasce_depois_do_aceite(cena: Cena) -> None:
    r = cena.roteiro()
    r.levar_a(E.AGUARDANDO_ACEITE)
    cena.ciclos()
    assert cena.falso.cobrancas_criadas() == 0 and cena.cobrancas(r) == []
    aplicado(r.fazer(A.ACEITAR))
    assert cena.falso.cobrancas_criadas() == 0, "nada sai na transação do aceite"
    cena.ciclos(3)
    assert cena.falso.cobrancas_criadas() == 1
    lida = cena.cobranca(r)
    assert (lida.valor_centavos, lida.expira_em) == (r.total().centavos, r.atual().prazo)


def test_nada_se_recusa_se_a_loja_nao_configurou_o_pagamento(cena: Cena) -> None:
    r = cena.roteiro()
    r.levar_a(E.AGUARDANDO_ACEITE)
    cena.estado.politica = None
    with pytest.raises(pagamentos.ConfiguracaoDePagamentoAusente):
        r.fazer(A.ACEITAR)
    assert r.atual().estado is E.AGUARDANDO_ACEITE


def test_duas_varreduras_ao_mesmo_tempo_emitem_uma_vez(cena: Cena) -> None:
    r = cena.aceito()
    id_, largada = cena.cobranca(r).id, threading.Barrier(2)

    def etapa() -> None:
        largada.wait(timeout=10)
        # `transacoes` do ensaio não vale com duas threads: cada vigia confere a sua.
        propria = replace(cena, transacoes=0)
        propria.vigia().etapa(id_)

    with ThreadPoolExecutor(2) as pool:
        for feito in [pool.submit(etapa) for _ in range(2)]:
            feito.result(timeout=20)
    assert cena.falso.cobrancas_criadas() == 1


def test_resposta_perdida_e_achada_pela_chave_sem_segunda_cobranca(cena: Cena) -> None:
    r = cena.aceito()
    cena.falso.perder_resposta()
    cena.ciclos()
    assert cena.cobranca(r).situacao == "incerta"
    cena.ciclos()
    assert cena.cobranca(r).situacao == "emitida"
    assert cena.falso.cobrancas_criadas() == 1


def test_queda_logo_depois_da_resposta_nao_perde_id_longo_nem_codigo(
    cena: Cena, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Aceite 8: o processo morre entre a resposta do provedor e a gravação."""
    longo = "5" * 24
    original = cena.falso.provedor.cobrar

    def com_id_longo(pedido: Any) -> Any:
        criada = original(pedido).model_copy(update={"id_externo": longo})
        guardadas = cena.falso._estado.cobrancas
        guardadas.clear()
        guardadas[longo] = criada
        cena.falso._estado.criadas[longo] = cena.kernel.agora()
        return criada

    monkeypatch.setattr(cena.falso.provedor, "cobrar", com_id_longo)
    r = cena.aceito()
    id_, vigia = cena.cobranca(r).id, cena.vigia()
    agora = cena.kernel.agora()
    with cena.abrir() as tx:
        tentativa = pagamentos.admitir_etapa(
            tx, id_, portas=cena.portas, agora=agora, em_voo_ate=agora + timedelta(minutes=1)
        )
    assert tentativa is not None
    pagamentos.executar_etapa(tentativa, vigia.conectar(tentativa.destino))
    cena.ciclos()
    assert cena.cobranca(r).situacao == "incerta", "a chamada em voo ainda não venceu"
    cena.passar(timedelta(minutes=2))
    cena.ciclos()
    assert cena.cobranca(r).id_externo == longo
    with cena.abrir() as tx:
        pago = pagamentos.ler_pagamento_do_pedido(
            tx, cena.estado.chaves[cena.kernel.conta], r.pedido, agora=cena.kernel.agora()
        )
    assert pago is not None and pago.pix == "PIX-FICTICIO-0001"
    assert cena.falso.cobrancas_criadas() == 1


def test_conclusao_atrasada_nao_muda_nada(cena: Cena) -> None:
    r = cena.aceito()
    id_, agora = cena.cobranca(r).id, cena.kernel.agora()
    with cena.abrir() as tx:
        velha = pagamentos.admitir_etapa(
            tx, id_, portas=cena.portas, agora=agora, em_voo_ate=agora + timedelta(seconds=1)
        )
    assert velha is not None
    cena.passar(timedelta(minutes=2))
    cena.ciclos()
    with cena.abrir() as tx:
        assert not pagamentos.concluir_etapa(
            tx,
            cena.estado.chaves[cena.kernel.conta],
            velha,
            pagamentos.Resultado(falha=pagamentos.Falha.RECUSADA),
            portas=cena.portas,
            agora=cena.kernel.agora(),
        )
    assert cena.cobranca(r).situacao != "recusada"


# --- E-mail --------------------------------------------------------------------------------------


def test_email_sai_quando_a_cobranca_nasce(cena: Cena) -> None:
    r = cena.aceito()
    assert cena.kernel.email_gravado(r.pedido) == EMAIL
    cena.ciclos()
    assert cena.kernel.email_gravado(r.pedido) is None


def _corrigir_email(cena: Cena, r: Any) -> Any:
    return r.fazer(
        A.CORRIGIR_EMAIL,
        ator=cena.kernel.cenario.cliente,
        origem=OrigemDoComando.LINK,
        pagador=Pagador(email="outro-marcador@example.com"),
    )


def test_email_recusado_pede_outro_e_a_cobranca_nova_tem_chave_nova(cena: Cena) -> None:
    cena.kernel.exigir_email()
    r = cena.aceito()
    cena.falso.recusar_email()
    cena.ciclos(3)
    assert cena.cobranca(r).situacao == "recusada"
    assert cena.assuntos() == [("cliente", "email_recusado")]
    aplicado(_corrigir_email(cena, r))
    cena.ciclos()
    antes, depois = cena.cobrancas(r)
    assert (antes.situacao, depois.situacao) == ("recusada", "emitida")
    assert antes.chave != depois.chave and depois.tentativa == 2
    assert cena.falso.cobrancas_criadas() == 1


def test_outra_recusa_definitiva_alerta_e_nao_pede_email(cena: Cena) -> None:
    r = cena.aceito()
    cena.falso.recusar()
    cena.ciclos(3)
    assert cena.cobranca(r).situacao == "recusada"
    assert "cobranca_recusada" in cena.alertas()
    negado(_corrigir_email(cena, r), M.CORRECAO_NAO_PEDIDA)
    cena.passar(DEPOIS_DO_PRAZO)
    cena.ciclos()
    assert r.atual().estado is E.EXPIRADO


# --- Pagamento -----------------------------------------------------------------------------------


def test_sem_aviso_do_provedor_a_varredura_acha_o_pagamento(cena: Cena) -> None:
    r = cena.pago()
    assert cena.cobranca(r).quitou_em is not None
    reserva = cena.kernel.reserva(r.pedido)
    assert reserva is not None and reserva.cobranca.value == "paga"


def test_aviso_so_antecipa_a_leitura_e_queda_no_meio_nao_perde_o_pagamento(cena: Cena) -> None:
    r = cena.emitido()
    aviso = AvisoDePagamento(cobranca=cena.cobranca(r).id_externo)

    def avisar(recebedor: str = cena.destino.recebedor) -> bool:
        with cena.abrir() as tx:
            return pagamentos.registrar_aviso(
                tx, cena.destino.provedor, recebedor, aviso, agora=cena.kernel.agora()
            )

    assert avisar() and avisar()
    assert not avisar("outro-recebedor")
    cena.ciclos()
    assert r.atual().estado is E.ACEITO, "o aviso não é prova"
    cena.falso.pagar(aviso.cobranca)
    with pytest.raises(RuntimeError), cena.abrir() as tx:
        pagamentos.registrar_aviso(
            tx, cena.destino.provedor, cena.destino.recebedor, aviso, agora=cena.kernel.agora()
        )
        raise RuntimeError("queda no meio do aviso")
    cena.ciclos()
    assert r.atual().estado is E.PAGO


@pytest.mark.parametrize("diferenca", [-1, 1])
def test_valor_diferente_nao_quita_e_vai_a_uma_pessoa(cena: Cena, diferenca: int) -> None:
    r = cena.emitido()
    cena.falso.pagar(cena.cobranca(r).id_externo, r.total().centavos + diferenca)
    cena.ciclos(3)
    assert r.atual().estado is E.ACEITO
    assert cena.motivos() == ["valor_divergente"]
    assert cena.falso.estornos_criados() == 0
    cena.passar(DEPOIS_DO_PRAZO)
    cena.ciclos(2)
    assert r.atual().estado is E.ACEITO, "há dinheiro nela: não vence calado"
    assert "valor_divergente" in cena.alertas()


def test_dois_pedidos_nao_trocam_pagamento(cena: Cena) -> None:
    r, outro = cena.emitido(1), cena.emitido(2)
    cena.falso.pagar(cena.cobranca(outro).id_externo)
    cena.ciclos()
    assert (r.atual().estado, outro.atual().estado) == (E.ACEITO, E.PAGO)


# --- Cancelamento --------------------------------------------------------------------------------


def test_cancelar_com_cobranca_aberta_fecha_no_provedor_e_solta_a_reserva(cena: Cena) -> None:
    r = cena.emitido()
    aplicado(r.fazer(A.CANCELAR))
    assert cena.kernel.recurso("P").reservado == 2, "sem prova, a reserva fica"
    cena.ciclos()
    lida = cena.falso._estado.cobrancas[cena.cobranca(r).id_externo]
    assert lida.estado is EstadoDaCobranca.CANCELADA
    assert cena.cobranca(r).situacao == "fechada"
    assert cena.kernel.recurso("P").reservado == 0


def test_cancelar_antes_do_envio_nunca_cobra(cena: Cena) -> None:
    r = cena.aceito()
    aplicado(r.fazer(A.CANCELAR))
    cena.ciclos(2)
    assert cena.falso.cobrancas_criadas() == 0
    assert cena.cobranca(r).situacao == "fechada"
    assert cena.kernel.recurso("P").reservado == 0


def test_cancelar_com_a_emissao_em_voo_fecha_a_cobranca_que_nasceu(cena: Cena) -> None:
    r = cena.aceito()
    id_, agora = cena.cobranca(r).id, cena.kernel.agora()
    with cena.abrir() as tx:
        tentativa = pagamentos.admitir_etapa(
            tx, id_, portas=cena.portas, agora=agora, em_voo_ate=agora + timedelta(minutes=1)
        )
    assert tentativa is not None
    aplicado(r.fazer(A.CANCELAR))
    resultado = pagamentos.executar_etapa(tentativa, cena.vigia().conectar(tentativa.destino))
    with cena.abrir() as tx:
        chave = cena.estado.chaves[cena.kernel.conta]
        assert pagamentos.concluir_etapa(
            tx, chave, tentativa, resultado, portas=cena.portas, agora=agora
        )
    assert cena.cobranca(r).situacao == "emitida"
    assert cena.kernel.email_gravado(r.pedido) is None
    cena.ciclos()
    assert cena.cobranca(r).situacao == "fechada"
    assert cena.kernel.recurso("P").reservado == 0


def test_cancelar_que_nunca_fecha_insiste_ate_o_limite_e_alerta(
    cena: Cena, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = cena.emitido()
    pedidos: list[str] = []

    def nao_fecha(pedido: Any) -> Any:
        pedidos.append(pedido.chave)
        raise TimeoutError

    monkeypatch.setattr(cena.falso.provedor, "cancelar", nao_fecha)
    aplicado(r.fazer(A.CANCELAR))
    cena.ciclos(6)
    assert len(pedidos) == POLITICA.limite_de_cancelamentos and len(set(pedidos)) == 1
    assert "cancelamento_esgotado" in cena.alertas()
    assert cena.cobranca(r).situacao == "emitida", "sem prova, continua aberta e em leitura"
    assert cena.kernel.recurso("P").reservado == 2


def test_pagamento_depois_do_cancelamento_nao_reabre_o_pedido(cena: Cena) -> None:
    r = cena.emitido()
    aplicado(r.fazer(A.CANCELAR))
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.ciclos(3)
    assert r.atual().estado is E.CANCELADO
    assert cena.motivos() == ["devolucao"]
    assert cena.falso.estornos_criados() == 0, "cancelado não está nos dois casos da ADR-63"


def test_cancelar_pago_vai_a_uma_pessoa_e_a_devolucao_lida_encerra_o_caso(cena: Cena) -> None:
    r = cena.pago()
    aplicado(r.fazer(A.CANCELAR))
    assert cena.motivos() == ["devolucao"]
    [caso] = cena.excecoes()
    assert not cena.resolver(caso, D.CONFERIDA), "dinheiro não se resolve por palavra"
    _devolver_no_painel(cena, r)
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.ciclos()
    assert cena.motivos() == []
    assert ("cliente", "devolucao_concluida") in cena.assuntos()


def _devolver_no_painel(cena: Cena, r: Any, centavos: int | None = None) -> None:
    guardadas = cena.falso._estado.cobrancas
    id_ = cena.cobranca(r).id_externo
    pago = guardadas[id_].valor_pago
    assert pago is not None
    parte = pago if centavos is None else Money(centavos=centavos, moeda=pago.moeda)
    estado = EstadoDaCobranca.ESTORNADA if parte == pago else EstadoDaCobranca.ESTORNADA_EM_PARTE
    guardadas[id_] = guardadas[id_].model_copy(update={"estado": estado, "valor_estornado": parte})


# --- Vencimento ----------------------------------------------------------------------------------


def test_vence_so_depois_de_consultar_o_provedor(cena: Cena) -> None:
    r = cena.emitido()
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.passar(DEPOIS_DO_PRAZO)
    cena.ciclos()
    assert r.atual().estado is E.PAGO, "pago no último minuto vale"


def test_cobranca_que_o_provedor_nao_venceu_e_fechada_antes_de_expirar(cena: Cena) -> None:
    r = cena.emitido()
    cena.passar(DEPOIS_DO_PRAZO)
    cena.ciclos()
    assert r.atual().estado is E.EXPIRADO
    lida = cena.falso._estado.cobrancas[cena.cobranca(r).id_externo]
    assert lida.estado is EstadoDaCobranca.CANCELADA
    assert cena.kernel.recurso("P").reservado == 0


def test_pix_nunca_enviado_expira_com_alerta_e_aviso(cena: Cena) -> None:
    """Defeito 1: a loja aceitou, o cliente não recebeu o Pix, e ninguém sabia."""
    r = cena.aceito()
    cena.passar(DEPOIS_DO_PRAZO)
    cena.ciclos(3)
    assert r.atual().estado is E.EXPIRADO
    assert cena.falso.cobrancas_criadas() == 0
    assert cena.alertas() == ["pedido_expirou_sem_cobranca"]
    assert cena.assuntos() == [("cliente", "encerrado_sem_cobranca")]


def test_resultado_desconhecido_encerra_sem_segunda_cobranca_com_aviso_e_responsavel(
    engine_paralelo: Engine,
) -> None:
    """Aceite 5: o provedor não busca pela chave e a resposta se perdeu."""
    cena = Cena.nova(engine_paralelo, localiza_cobranca_por_chave=False)
    r = cena.aceito()
    cena.falso.perder_resposta()
    cena.ciclos(4)
    assert cena.cobranca(r).situacao == "incerta"
    cena.passar(DEPOIS_DO_PRAZO + POLITICA.prazo_sem_solucao)
    cena.ciclos(3)
    assert cena.falso.cobrancas_criadas() == 1
    assert cena.cobranca(r).situacao == "sem_desfecho"
    assert r.atual().estado is E.EXPIRADO
    assert "cobranca_sem_desfecho" in cena.motivos()
    assert ("cliente", "encerrado_sem_cobranca") in cena.assuntos()
    caso = next(x for x in cena.excecoes() if x.motivo.value == "cobranca_sem_desfecho")
    with cena.abrir() as tx:
        assert pagamentos.assumir_excecao(tx, caso.id, pessoa="pessoa-0001")
    assert "pessoa-0001" in {x.responsavel for x in cena.excecoes()}
    # A lista do provedor ainda pode mostrar que ela existe.
    assert _conferir(cena) is not None
    assert "cobranca_sem_desfecho" in cena.alertas()


def test_cobranca_vencida_que_ninguem_fecha_alerta_no_prazo(cena: Cena) -> None:
    r = cena.emitido()
    cena.falso.derrubar_consulta()
    cena.passar(DEPOIS_DO_PRAZO)
    cena.ciclos()
    assert r.atual().estado is E.ACEITO and cena.motivos() == []
    cena.passar(POLITICA.prazo_sem_solucao)
    cena.ciclos(2)
    assert r.atual().estado is E.ACEITO, "o cliente viu o código: sem prova não se solta"
    assert cena.motivos() == ["leitura_sem_solucao"]
    assert cena.assuntos() == [("cliente", "em_conferencia")]
    cena.passar(POLITICA.prazo_da_excecao)
    cena.ciclos()
    assert "excecao_atrasada" in cena.alertas()


def test_pessoa_diz_que_a_cobranca_nao_existe_e_o_pedido_vence_sem_outra(
    engine_paralelo: Engine,
) -> None:
    """Restaurado, num provedor que não busca pela chave: só uma pessoa resolve."""
    cena = Cena.nova(engine_paralelo, localiza_cobranca_por_chave=False)
    r = cena.aceito()
    cena.iniciar_restauracao(cena.kernel.agora() - timedelta(minutes=5))
    cena.passar(timedelta(minutes=1))
    cena.vigia().conferir_restauracao()
    [caso] = cena.excecoes()
    assert caso.motivo.value == "cobranca_sem_par"
    assert cena.liberar().total == 2, "a leitura sem solução e a decisão da pessoa"
    assert cena.resolver(caso, D.NAO_EXISTE)
    assert not cena.resolver(caso, D.NAO_EXISTE), "resolve-se uma vez"
    assert cena.liberar().total == 0
    cena.ciclos(2)
    cena.passar(DEPOIS_DO_PRAZO)
    cena.ciclos(2)
    assert r.atual().estado is E.EXPIRADO
    assert cena.falso.cobrancas_criadas() == 0
    assert cena.kernel.recurso("P").reservado == 0
    assert "pedido_expirou_sem_cobranca" in cena.alertas()


def test_pagamento_que_o_kernel_nega_alerta_e_se_resolve_ao_registrar(
    cena: Cena,
) -> None:
    r = cena.emitido()
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.kernel.revogar(pagamentos_rotina())
    cena.ciclos()
    assert r.atual().estado is E.ACEITO
    assert cena.motivos() == ["pagamento_sem_registro"]
    cena.estado.revogados.clear()
    cena.passar(DEPOIS_DO_PRAZO)
    cena.ciclos()
    assert r.atual().estado is E.PAGO, "pago não vence, mesmo com o prazo do pedido passado"
    assert cena.motivos() == []


# --- Depois de paga ------------------------------------------------------------------------------


@pytest.mark.parametrize("quando", ["loja", "operador"])
def test_pago_sem_preparo_alerta_no_prazo(cena: Cena, quando: str) -> None:
    r = cena.pago()
    cena.ciclos()
    assert cena.alertas() == []
    prazos = {
        "loja": POLITICA.prazo_do_preparo,
        "operador": POLITICA.prazo_do_preparo_para_o_operador,
    }
    cena.passar(prazos[quando])
    cena.ciclos(2)
    assert f"pago_sem_preparo_{quando}" in cena.alertas()
    assert ("pago_sem_preparo_operador" in cena.alertas()) == (quando == "operador")
    aplicado(r.fazer(A.INICIAR_PREPARO))


def test_em_preparo_nao_alerta(cena: Cena) -> None:
    r = cena.pago()
    aplicado(r.fazer(A.INICIAR_PREPARO))
    cena.passar(POLITICA.prazo_do_preparo_para_o_operador)
    cena.ciclos()
    assert cena.alertas() == []


@pytest.mark.parametrize(
    ("caso", "motivo"),
    [
        ("devolvida", M.COBRANCA_DEVOLVIDA),
        ("em_parte", M.COBRANCA_DEVOLVIDA),
        ("contestada", M.COBRANCA_CONTESTADA),
        ("sem_solucao", M.COBRANCA_SEM_LEITURA),
        ("sumiu", M.COBRANCA_SEM_LEITURA),
    ],
)
def test_leitura_ruim_depois_de_paga_impede_o_preparo(
    cena: Cena, caso: str, motivo: MotivoDaNegativa
) -> None:
    r = cena.pago()
    id_ = cena.cobranca(r).id_externo
    if caso == "devolvida":
        _devolver_no_painel(cena, r)
    elif caso == "em_parte":
        _devolver_no_painel(cena, r, 1)
    elif caso == "contestada":
        cena.falso.contestar(id_)
    elif caso == "sem_solucao":
        cena.falso.tornar_ilegivel(id_)
    else:
        del cena.falso._estado.cobrancas[id_]
    cena.vigia().reler_pedido(r.pedido.id)
    negado(r.fazer(A.INICIAR_PREPARO), motivo)
    assert r.atual().estado is E.PAGO


def test_disputa_alerta_na_hora_e_falha_passageira_nao(cena: Cena) -> None:
    r, outro = cena.pago(1), cena.pago(2)
    cena.falso.contestar(cena.cobranca(r).id_externo)
    cena.falso.tornar_ilegivel(cena.cobranca(outro).id_externo)
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.ciclos()
    assert "cobranca_contestada" in cena.alertas()
    assert cena.motivos() == ["cobranca_contestada"]
    cena.passar(POLITICA.prazo_sem_solucao + POLITICA.intervalo_de_releitura)
    cena.ciclos()
    assert "leitura_sem_solucao" in cena.motivos()


def test_leitura_de_outra_cobranca_nunca_quita(cena: Cena, monkeypatch: pytest.MonkeyPatch) -> None:
    r, outro = cena.emitido(1), cena.emitido(2)
    cena.falso.pagar(cena.cobranca(outro).id_externo)
    trocada = cena.falso._estado.cobrancas[cena.cobranca(outro).id_externo]
    monkeypatch.setattr(cena.falso.consulta, "consultar", lambda _id: trocada)
    for _ in range(3):
        cena.vigia().etapa(cena.cobranca(r).id)
    assert r.atual().estado is E.ACEITO
    assert "leitura_divergente" in cena.alertas()


# --- Pagamento tardio e estorno ------------------------------------------------------------------


def test_pagamento_tardio_e_achado_sem_ninguem_procurar_e_devolvido(cena: Cena) -> None:
    """Defeito 3: a varredura segue lendo a cobrança vencida até o fim da janela."""
    r = cena.expirado()
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.ciclos(3)
    assert r.atual().estado is E.EXPIRADO, "pagar depois não reabre"
    assert cena.falso.estornos_criados() == 1
    [feito] = cena.estornos()
    assert (feito.situacao, feito.valor_centavos) == ("efetivada", r.total().centavos)
    assert (feito.provedor, feito.recebedor) == ("provedor_falso", "recebedor-0001")
    assert "estorno_automatico" in cena.alertas()
    assert {("titular", "devolucao_pedida"), ("titular", "devolucao_concluida")} <= set(
        cena.assuntos()
    )
    assert cena.motivos() == []


def test_janela_so_termina_com_leitura_que_a_cobre(cena: Cena) -> None:
    r = cena.expirado()
    cena.passar(POLITICA.janela_do_pagamento_tardio * 2)
    assert cena.cobranca(r).acompanhar, "sem leitura depois da janela, não larga"
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.ciclos()
    assert cena.cobranca(r).situacao == "paga"


def test_janela_coberta_encerra_a_leitura(cena: Cena) -> None:
    r = cena.expirado()
    cena.passar(POLITICA.janela_do_pagamento_tardio)
    cena.passar(timedelta(hours=1))
    cena.ciclos()
    assert not cena.cobranca(r).acompanhar


def test_tardio_com_recurso_disponivel_vai_a_uma_pessoa(cena: Cena) -> None:
    r = cena.expirado(sem_recurso=False)
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.ciclos(2)
    assert cena.falso.estornos_criados() == 0
    assert cena.motivos() == ["devolucao"]
    assert cena.kernel.recurso("P").reservado == 0, "o ensaio da reserva não deixa rastro"


@pytest.mark.parametrize("teto", [None, 1])
def test_acima_do_teto_ou_sem_teto_vira_excecao_sem_estorno(cena: Cena, teto: int | None) -> None:
    r = cena.expirado()
    limite = None if teto is None else Money(centavos=r.total().centavos - teto, moeda=Moeda.BRL)
    cena.politica(teto_de_estorno=limite)
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.ciclos(3)
    assert cena.falso.estornos_criados() == 0 and cena.estornos() == []
    assert cena.motivos() == ["devolucao"] and "devolucao" in cena.alertas()


def test_teto_exato_devolve(cena: Cena) -> None:
    r = cena.expirado()
    cena.politica(teto_de_estorno=r.total())
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.ciclos(2)
    assert cena.falso.estornos_criados() == 1


def test_teto_reduzido_antes_do_envio_para_o_estorno(cena: Cena) -> None:
    r = cena.expirado()
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.vigia().etapa(cena.cobranca(r).id)
    assert cena.estornos()[0].situacao == "pendente"
    cena.politica(teto_de_estorno=Money(centavos=1, moeda=Moeda.BRL))
    cena.ciclos()
    assert cena.falso.estornos_criados() == 0
    assert cena.estornos()[0].situacao == "com_pessoa" and cena.motivos() == ["devolucao"]


def test_estorno_de_resposta_perdida_nao_se_repete(cena: Cena) -> None:
    r = cena.expirado()
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.vigia().etapa(cena.cobranca(r).id)
    cena.falso.perder_resposta()
    cena.ciclos(3)
    assert cena.falso.estornos_criados() == 1
    assert cena.estornos()[0].situacao == "efetivada"


def test_devolucao_parada_alerta_no_prazo(cena: Cena, monkeypatch: pytest.MonkeyPatch) -> None:
    """Pedido não é feito: o provedor aceitou, e o dinheiro não voltou."""
    r = cena.expirado()
    original = cena.falso.provedor.estornar

    def so_pedido(pedido: Any) -> Any:
        feito = original(pedido).model_copy(update={"estado": EstadoDoEstorno.SOLICITADO})
        cena.falso._estado.estornos[pedido.chave] = feito
        return feito

    monkeypatch.setattr(cena.falso.provedor, "estornar", so_pedido)
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.vigia().etapa(cena.cobranca(r).id)
    cena.ciclos()
    assert cena.estornos()[0].situacao == "solicitada"
    assert ("titular", "devolucao_concluida") not in cena.assuntos()
    cena.passar(POLITICA.prazo_da_devolucao)
    cena.ciclos(2)
    assert "devolucao_parada" in cena.alertas() and "devolucao" in cena.motivos()
    assert cena.falso.estornos_criados() == 1


def _paga_duas_vezes(cena: Cena) -> tuple[Any, str]:
    """O provedor disse que recusou a primeira, a segunda quitou, e a primeira aparece paga."""
    cena.kernel.exigir_email()
    r = cena.aceito()
    cena.falso.recusar_email()
    cena.ciclos()
    aplicado(_corrigir_email(cena, r))
    cena.ciclos()
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.ciclos()
    assert r.atual().estado is E.PAGO
    primeira, segunda = cena.cobrancas(r)
    guardadas = cena.falso._estado.cobrancas
    guardadas["prov-9002"] = guardadas[segunda.id_externo].model_copy(
        update={"id_externo": "prov-9002", "chave": primeira.chave}
    )
    cena.falso._estado.criadas["prov-9002"] = cena.kernel.agora()
    cena.passar(POLITICA.intervalo_de_releitura)
    return r, segunda.id_externo


def test_duplicada_provada_devolve_so_a_que_nao_quitou(cena: Cena) -> None:
    r, quitou = _paga_duas_vezes(cena)
    cena.ciclos(3)
    [feito] = cena.estornos()
    assert (feito.motivo, feito.situacao) == ("cobranca_duplicada", "efetivada")
    guardadas = cena.falso._estado.cobrancas
    assert guardadas["prov-9002"].estado is EstadoDaCobranca.ESTORNADA
    assert guardadas[quitou].estado is EstadoDaCobranca.PAGA
    assert r.atual().estado is E.PAGO
    aplicado(r.fazer(A.INICIAR_PREPARO))


def test_duplicada_sem_prova_no_provedor_vai_a_uma_pessoa(cena: Cena) -> None:
    """A que quitou foi devolvida no painel: devolver a outra deixaria o pedido sem pagamento."""
    r, quitou = _paga_duas_vezes(cena)
    cena.vigia().etapa(cena.cobrancas(r)[0].id)
    assert [x.situacao for x in cena.estornos()] == ["pendente"]
    guardadas = cena.falso._estado.cobrancas
    guardadas[quitou] = guardadas[quitou].model_copy(
        update={
            "estado": EstadoDaCobranca.ESTORNADA,
            "valor_estornado": guardadas[quitou].valor_pago,
        }
    )
    cena.vigia().etapa_do_estorno(cena.estornos()[0].id)
    assert cena.falso.estornos_criados() == 0
    assert cena.estornos()[0].situacao == "com_pessoa" and "devolucao" in cena.motivos()


# --- Provedor e recebedor ------------------------------------------------------------------------


def test_toda_operacao_usa_o_provedor_e_o_recebedor_gravados(cena: Cena) -> None:
    """A empresa troca de recebedor com cobrança aberta: a antiga segue onde nasceu."""
    antiga = cena.emitido(1)
    novo = replace(cena.destino, provedor="outro_falso", recebedor="recebedor-0002")
    outro = PagamentoFalso(cena.destino.empresa, agora=cena.kernel.agora())
    cena.ligar(novo, outro)
    cena.estado.destino = novo
    nova = cena.emitido(2)
    assert (cena.cobranca(nova).provedor, cena.cobranca(nova).recebedor) == (
        "outro_falso",
        "recebedor-0002",
    )
    assert (cena.falso.cobrancas_criadas(), outro.cobrancas_criadas()) == (1, 1)
    cena.conectados.clear()
    aplicado(antiga.fazer(A.CANCELAR))
    cena.vigia().etapa(cena.cobranca(antiga).id)
    assert set(cena.conectados) == {("provedor_falso", "recebedor-0001")}
    assert cena.cobranca(antiga).situacao == "fechada"
    with cena.abrir() as tx, pytest.raises(Exception, match="origem de cobrança"):
        tabela = "core." + "_".join(("pagamentos", "cobranca"))
        with tx.begin_nested():
            tx.execute(text(f"UPDATE {tabela} SET recebedor = 'recebedor-0002'"))


# --- Restauração ---------------------------------------------------------------------------------


@pytest.mark.parametrize("busca", [True, False])
@pytest.mark.parametrize("ponto", ["antes_do_aceite", "antes_do_envio", "aceito_depois_de_liberar"])
def test_banco_restaurado_nao_cobra_de_novo(
    engine_paralelo: Engine, engine_admin: Engine, ponto: str, busca: bool
) -> None:
    """Defeitos 2 e 4: a cobrança existe no provedor, que pode não buscar pela nossa chave."""
    cena = Cena.nova(engine_paralelo, localiza_cobranca_por_chave=busca)
    if ponto != "antes_do_envio":
        r = cena.roteiro()
        r.levar_a(E.AGUARDANDO_ACEITE)
        cena.fotografar(engine_admin)
        aplicado(r.fazer(A.ACEITAR))
    else:
        r = cena.aceito()
        cena.fotografar(engine_admin)
    desde = cena.kernel.agora() - timedelta(minutes=1)
    cena.ciclos()
    externo = cena.cobranca(r).id_externo
    cena.passar(timedelta(minutes=1))
    cena.restaurar(engine_admin)
    cena.iniciar_restauracao(desde)
    if ponto == "antes_do_aceite":
        aplicado(r.fazer(A.ACEITAR))
        cena.ciclos(2)
        assert "cobranca_espera_liberacao" in cena.alertas()
    cena.vigia().conferir_restauracao()
    for caso in cena.excecoes():
        assert cena.resolver(caso, D.CONFERIDA)
    cena.vigia().conferir_restauracao()
    for caso in cena.excecoes():
        assert cena.resolver(caso, D.CONFERIDA)
    assert cena.liberar().total == 0
    if ponto == "aceito_depois_de_liberar":
        aplicado(r.fazer(A.ACEITAR))
    cena.ciclos(2)
    assert cena.cobranca(r).id_externo == externo
    assert cena.falso.cobrancas_criadas() == 1
    assert cena.cobranca(r).situacao == "emitida"


def test_restaurado_antes_da_correcao_do_email_adota_a_cobranca_que_ja_existe(
    cena: Cena, engine_admin: Engine
) -> None:
    """A segunda tentativa existe no provedor, e o banco só conhece a primeira."""
    cena.kernel.exigir_email()
    r = cena.aceito()
    cena.fotografar(engine_admin)
    desde = cena.kernel.agora() - timedelta(minutes=1)
    cena.falso.recusar_email()
    cena.ciclos()
    aplicado(_corrigir_email(cena, r))
    cena.ciclos()
    segunda = cena.cobranca(r)
    cena.passar(timedelta(minutes=1))
    cena.restaurar(engine_admin)
    cena.iniciar_restauracao(desde)
    cena.vigia().conferir_restauracao()
    [caso] = cena.excecoes()
    assert caso.motivo.value == "cobranca_sem_par" and cena.resolver(caso, D.CONFERIDA)
    assert cena.liberar().total == 0
    cena.ciclos(2)
    assert cena.falso.cobrancas_criadas() == 1
    primeira, adotada = cena.cobrancas(r)
    assert primeira.situacao == "fechada"
    assert (adotada.chave, adotada.id_externo) == (segunda.chave, segunda.id_externo)
    cena.falso.pagar(adotada.id_externo)
    cena.ciclos()
    assert r.atual().estado is E.PAGO


def test_estorno_restaurado_nao_devolve_duas_vezes(cena: Cena, engine_admin: Engine) -> None:
    r = cena.expirado()
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.vigia().etapa(cena.cobranca(r).id)
    cena.fotografar(engine_admin)
    desde = cena.kernel.agora() - timedelta(days=1)
    cena.ciclos()
    assert cena.falso.estornos_criados() == 1
    cena.passar(timedelta(minutes=1))
    cena.restaurar(engine_admin)
    cena.iniciar_restauracao(desde)
    cena.vigia().conferir_restauracao()
    cena.vigia().conferir_restauracao()
    assert cena.estornos()[0].situacao == "efetivada"
    for caso in cena.excecoes():
        cena.resolver(caso, D.CONFERIDA)
    assert cena.liberar().total == 0
    cena.ciclos(2)
    assert cena.falso.estornos_criados() == 1


def test_restaurado_sem_iniciar_a_conferencia_nao_cobra(cena: Cena) -> None:
    """Quem liberar a conta sem passar por pagamentos não faz sair cobrança."""
    with cena.abrir() as tx:
        efeitos.iniciar_restauracao(
            tx, agora=cena.kernel.agora(), limites=cena.kernel.despachante._limites
        )
    with cena.abrir() as tx:
        restauracao = efeitos.restauracao_em_curso(tx)
    recibo = efeitos.reaplicar_exclusoes(
        cena.diario,
        cena.estado.chaves[cena.kernel.conta],
        lambda entrada: None,
        restauracao=lambda: restauracao,
    )
    with cena.abrir() as tx:
        efeitos.concluir_restauracao(tx, recibo)
    cena.aceito()
    cena.ciclos(2)
    assert cena.falso.cobrancas_criadas() == 0
    assert "cobranca_espera_liberacao" in cena.alertas()


def test_conta_so_e_liberada_depois_da_lista_e_de_cada_cobranca_sem_par(
    cena: Cena, engine_admin: Engine
) -> None:
    """Aceite 11: o pedido inteiro nasceu depois do ponto restaurado."""
    cena.fotografar(engine_admin)
    desde = cena.kernel.agora() - timedelta(minutes=1)
    r = cena.emitido()
    externo = cena.cobranca(r).id_externo
    cena.passar(timedelta(minutes=1))
    cena.restaurar(engine_admin)
    cena.iniciar_restauracao(desde)
    assert cena.liberar().listas == 1
    assert _travada(cena)
    cena.vigia().conferir_restauracao()
    [caso] = cena.excecoes()
    assert (caso.motivo.value, caso.id_externo) == ("cobranca_sem_par", externo)
    assert cena.liberar().excecoes == 1 and _travada(cena)
    assert cena.resolver(caso, D.CONFERIDA)
    assert cena.liberar().total == 0 and not _travada(cena)


def test_restaurado_so_cobra_depois_de_uma_pessoa_confirmar_os_recebedores(
    cena: Cena,
) -> None:
    """N7: a lista informada pode ter esquecido o recebedor onde o Pix antigo ainda vale."""
    cena.iniciar_restauracao(cena.kernel.agora() - timedelta(minutes=1))
    cena.passar(timedelta(minutes=1))
    cena.vigia().conferir_restauracao()
    assert cena.liberar(confirma=False).total == 0 and not _travada(cena)
    cena.aceito()
    cena.ciclos(2)
    assert cena.falso.cobrancas_criadas() == 0
    assert "recebedores_sem_confirmacao" in cena.alertas()
    with cena.abrir() as tx:
        lista = pagamentos.recebedores_a_confirmar(tx)
        assert lista is not None
        assert not pagamentos.confirmar_recebedores(
            tx, replace(lista, destinos=()), pessoa="pessoa-0001", agora=cena.kernel.agora()
        ), "a lista confirmada tem de ser a que a pessoa viu"
    assert cena.confirmar_recebedores()
    cena.ciclos(2)
    assert cena.falso.cobrancas_criadas() == 1
    assert not cena.confirmar_recebedores(), "nada mais a confirmar"


def test_tela_antiga_nao_confirma_outra_restauracao_e_o_ponto_antigo_se_herda(
    cena: Cena,
) -> None:
    primeiro = cena.kernel.agora() - timedelta(hours=3)
    cena.iniciar_restauracao(primeiro)
    cena.passar(timedelta(minutes=1))
    cena.vigia().conferir_restauracao()
    assert cena.liberar(confirma=False).total == 0
    with cena.abrir() as tx:
        antiga = pagamentos.recebedores_a_confirmar(tx)
    assert antiga is not None
    cena.iniciar_restauracao(cena.kernel.agora() - timedelta(minutes=1))
    with cena.abrir() as tx:
        nova = pagamentos.recebedores_a_confirmar(tx)
        assert nova is not None and nova.desde == primeiro
        assert not pagamentos.confirmar_recebedores(
            tx, antiga, pessoa="pessoa-0001", agora=cena.kernel.agora()
        )
    cena.passar(timedelta(minutes=1))
    cena.vigia().conferir_restauracao()
    assert cena.liberar().total == 0
    assert not cena.confirmar_recebedores(), "as duas ficaram confirmadas"


def test_efeitos_recusa_liberar_com_pagamentos_pendente(cena: Cena) -> None:
    cena.iniciar_restauracao(cena.kernel.agora() - timedelta(minutes=1))
    with cena.abrir() as tx:
        restauracao = efeitos.restauracao_em_curso(tx)
    recibo = efeitos.reaplicar_exclusoes(
        cena.diario,
        cena.estado.chaves[cena.kernel.conta],
        lambda entrada: None,
        restauracao=lambda: restauracao,
    )
    with pytest.raises(efeitos.ReconciliacaoPendente), cena.abrir() as tx:
        efeitos.concluir_restauracao(tx, recibo)
    assert _travada(cena)


@pytest.mark.parametrize("falha", ["cortada", "fora", "sem_suporte"])
def test_lista_que_nao_veio_inteira_nunca_libera(engine_paralelo: Engine, falha: str) -> None:
    cena = Cena.nova(engine_paralelo, lista_cobrancas_por_periodo=falha != "sem_suporte")
    if falha == "cortada":
        cena.falso.cortar_lista()
    if falha == "fora":
        cena.falso.derrubar_consulta()
    cena.iniciar_restauracao(cena.kernel.agora() - timedelta(minutes=1))
    cena.passar(timedelta(minutes=1))
    cena.vigia().conferir_restauracao()
    assert cena.liberar().listas == 1 and _travada(cena)
    if falha != "sem_suporte":
        assert "conferencia_sem_lista" in cena.alertas()
        return
    [caso] = cena.excecoes()
    assert caso.motivo.value == "provedor_sem_lista"
    assert cena.resolver(caso, D.CONFERIDA), "a pessoa conferiu no painel"
    assert cena.liberar().total == 0


def _travada(cena: Cena) -> bool:
    with cena.abrir() as tx:
        return efeitos.efeitos_travados(tx)


def test_restaurado_sem_lista_nem_busca_nunca_emite_o_que_estava_em_duvida(
    engine_paralelo: Engine,
) -> None:
    """A pessoa diz que conferiu, mas ninguém prova que a cobrança não saiu."""
    cena = Cena.nova(
        engine_paralelo, localiza_cobranca_por_chave=False, lista_cobrancas_por_periodo=False
    )
    r = cena.aceito()
    cena.iniciar_restauracao(cena.kernel.agora() - timedelta(minutes=5))
    cena.passar(timedelta(minutes=1))
    cena.vigia().conferir_restauracao()
    for caso in cena.excecoes():
        assert cena.resolver(caso, D.CONFERIDA)
    assert cena.liberar().total == 0
    cena.ciclos(3)
    assert cena.falso.cobrancas_criadas() == 0
    assert cena.cobranca(r).situacao == "incerta"
    cena.passar(DEPOIS_DO_PRAZO + POLITICA.prazo_sem_solucao)
    cena.ciclos(2)
    assert r.atual().estado is E.ACEITO, "ninguém provou que o cliente não pode pagar"
    [caso] = cena.excecoes()
    assert caso.motivo.value == "leitura_sem_solucao"
    assert cena.resolver(caso, D.NAO_EXISTE)
    cena.ciclos(2)
    assert r.atual().estado is E.EXPIRADO
    assert cena.kernel.recurso("P").reservado == 0


# --- Conferência diária --------------------------------------------------------------------------


def _conferir(cena: Cena) -> int | None:
    agora = cena.kernel.agora()
    return cena.vigia().conferir(
        cena.destino, desde=agora - timedelta(days=1), ate=agora + timedelta(minutes=1)
    )


def test_conferencia_igual_nao_aponta_nada(cena: Cena) -> None:
    cena.pago(1)
    cena.emitido(2)
    assert _conferir(cena) == 0
    assert cena.alertas() == [] and cena.motivos() == []


@pytest.mark.parametrize(
    ("caso", "motivo"),
    [
        ("so_no_provedor", "cobranca_sem_par"),
        ("so_aqui", "cobranca_sem_par"),
        ("pago_so_no_provedor", "pago_so_no_provedor"),
        ("pago_so_aqui", "pago_so_aqui"),
        ("devolvido_so_no_provedor", "devolvido_so_no_provedor"),
        ("ilegivel", "cobranca_ilegivel"),
        ("mesma_chave", "cobranca_duplicada_no_provedor"),
    ],
)
def test_conferencia_alerta_a_diferenca_nos_dois_sentidos(
    cena: Cena, caso: str, motivo: str
) -> None:
    r = cena.emitido() if caso == "pago_so_no_provedor" else cena.pago()
    guardadas = cena.falso._estado.cobrancas
    id_ = cena.cobranca(r).id_externo
    if caso in ("so_no_provedor", "mesma_chave"):
        chave = "chave-perdida" if caso == "so_no_provedor" else guardadas[id_].chave
        guardadas["prov-9001"] = guardadas[id_].model_copy(
            update={"id_externo": "prov-9001", "chave": chave}
        )
        cena.falso._estado.criadas["prov-9001"] = cena.kernel.agora()
    elif caso == "so_aqui":
        del guardadas[id_]
    elif caso == "pago_so_no_provedor":
        cena.falso.pagar(id_)
    elif caso == "pago_so_aqui":
        guardadas[id_] = guardadas[id_].model_copy(
            update={"estado": EstadoDaCobranca.ABERTA, "valor_pago": None}
        )
    elif caso == "devolvido_so_no_provedor":
        _devolver_no_painel(cena, r)
    else:
        cena.falso.tornar_ilegivel(id_)
    antes = r.atual().estado
    assert _conferir(cena) == 1
    assert cena.motivos() == [motivo] and motivo in cena.alertas()
    assert r.atual().estado is antes, "a lista só aponta; quem muda estado é a leitura"
    assert _conferir(cena) == 1
    assert cena.motivos() == [motivo], "o mesmo caso não abre duas vezes"


def test_conferencia_atrasada_alerta_uma_vez_ate_uma_lista_inteira(cena: Cena) -> None:
    def atrasadas() -> int:
        with cena.abrir() as tx:
            return pagamentos.alertar_conferencia_atrasada(
                tx, [cena.destino], agora=cena.kernel.agora(), prazo=timedelta(days=1)
            )

    assert (atrasadas(), atrasadas()) == (1, 1)
    assert cena.alertas() == ["conferencia_atrasada"]
    assert _conferir(cena) == 0
    assert atrasadas() == 0
    cena.passar(timedelta(days=2))
    cena.falso.cortar_lista()
    assert _conferir(cena) is None
    assert atrasadas() == 1, "lista cortada não vale como conferência"


# --- Vigia ---------------------------------------------------------------------------------------


def test_uma_cobranca_que_falha_nao_segura_as_outras_nem_o_laco(
    cena: Cena, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Defeito 6."""
    ruins, boa = [cena.aceito(1), cena.aceito(3)], cena.aceito(2)
    vigia = cena.vigia(pagina=1)
    ids_ruins = {cena.cobranca(r).id for r in ruins}
    original = pagamentos.Vigia.etapa

    def etapa(self: pagamentos.Vigia, id_: Any) -> None:
        if id_ in ids_ruins:
            raise RuntimeError("defeito do item")
        original(self, id_)

    monkeypatch.setattr(pagamentos.Vigia, "etapa", etapa)
    parar = threading.Event()
    voltas: list[int] = []

    class Sinal:
        def is_set(self) -> bool:
            return parar.is_set()

        def wait(self, timeout: float) -> bool:
            voltas.append(1)
            return len(voltas) == 3

    vigia.rodar(Sinal(), intervalo=timedelta(seconds=1))
    assert len(voltas) == 3
    assert cena.cobranca(boa).situacao == "emitida"
    assert cena.alertas() == ["etapa_falhou", "etapa_falhou"]
    assert set(cena.falhas) == {("cobranca", "RuntimeError")}


def test_banco_fora_do_ar_nao_derruba_o_laco(cena: Cena) -> None:
    vigia, voltas = cena.vigia(), []

    def sem_banco() -> Any:
        raise ConnectionError("banco fora")

    vigia.abrir = sem_banco

    class Sinal:
        def is_set(self) -> bool:
            return False

        def wait(self, timeout: float) -> bool:
            voltas.append(timeout)
            return len(voltas) == 2

    vigia.rodar(Sinal(), intervalo=timedelta(seconds=7))
    assert voltas == [7.0, 7.0]
    assert ("ciclo", "ConnectionError") in cena.falhas


def test_provedor_sem_conexao_e_leitura_que_falhou(cena: Cena) -> None:
    r = cena.aceito()
    cena.conexoes.clear()
    cena.vigia().ciclo()
    assert cena.cobranca(r).situacao == "pendente"
    assert cena.falhas == [("conectar", "KeyError")]


# --- Isolamento e dados --------------------------------------------------------------------------


def test_outra_conta_nao_ve_nem_mexe(cena: Cena) -> None:
    r = cena.emitido()
    alheia = cena.kernel.cenario.outra_conta.tenant_id
    linha = cena.cobranca(r)
    agora = cena.kernel.agora()
    with transacao(cena.kernel.engine, alheia) as tx:
        assert not pagamentos.registrar_aviso(
            tx,
            linha.provedor,
            linha.recebedor,
            AvisoDePagamento(cobranca=linha.id_externo),
            agora=agora,
        )
        assert pagamentos.listar_excecoes(tx, limite=10) == ()
        assert pagamentos.destinos_com_cobranca(tx) == ()
        with pytest.raises(Exception, match="outra conta"):
            pagamentos.resumir_cobrancas(tx, r.pedido)


def test_codigo_pix_nao_fica_em_claro_nem_no_log(
    cena: Cena, engine_admin: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(0)
    r = cena.emitido()
    tudo = repr([tuple(linha) for linha in cena.cobrancas(r)])
    assert "PIX-FICTICIO" not in tudo and EMAIL not in tudo
    assert "PIX-FICTICIO" not in caplog.text and EMAIL not in caplog.text


# --- Página de pagamento -------------------------------------------------------------------------


def test_pagamento_mostrado_segue_o_estado(cena: Cena) -> None:
    def ler(r: Any) -> pagamentos.PagamentoDoPedido:
        with cena.abrir() as tx:
            lido = pagamentos.ler_pagamento_do_pedido(
                tx, cena.estado.chaves[cena.kernel.conta], r.pedido, agora=cena.kernel.agora()
            )
        assert lido is not None
        return lido

    X = pagamentos.EstadoDoPagamento
    r = cena.aceito()
    assert ler(r).estado is X.PREPARANDO
    cena.ciclos()
    aberto = ler(r)
    assert aberto.estado is X.ABERTO and aberto.pix and "PIX" not in repr(aberto)
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.ciclos()
    assert (ler(r).estado, ler(r).pix) == (X.PAGO, None)
    outro = cena.emitido(2)
    cena.passar(DEPOIS_DO_PRAZO)
    assert (ler(outro).estado, ler(outro).pix) == (X.ENCERRADO, None)
