"""O que o provedor tem e o banco restaurado esqueceu: nada fica mudo, e nada sai duas vezes."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine

from contracts.fakes.pagamento import PagamentoFalso
from contracts.pagador import Pagador
from contracts.pagamento import AvisoDePagamento, EstadoDaCobranca, EstadoDoEstorno, Estorno
from contracts.pedido import AcaoDoPedido, EstadoDoPedido, OrigemDoComando
from contracts.provedor import NaoLocalizado
from core.efeitos import api as efeitos
from core.kernel.tests.apoio_pagamentos import EMAIL, POLITICA, Cena, aplicado
from core.pagamentos import api as pagamentos

pytestmark = pytest.mark.banco

E, A = EstadoDoPedido, AcaoDoPedido
D = pagamentos.DecisaoDaPessoa


def _conferir(cena: Cena) -> int | None:
    agora = cena.kernel.agora()
    return cena.vigia().conferir(
        cena.destino, desde=agora - timedelta(days=1), ate=agora + timedelta(minutes=1)
    )


def _resolver_tudo(cena: Cena) -> None:
    for caso in cena.excecoes():
        assert cena.resolver(caso, D.CONFERIDA)


def _restaurar_e_liberar(cena: Cena, admin: Engine) -> None:
    """O ritual inteiro, com uma pessoa que só responde que conferiu."""
    desde = cena.kernel.agora() - timedelta(days=1)
    cena.passar(timedelta(minutes=1))
    cena.restaurar(admin)
    cena.iniciar_restauracao(desde)
    for _ in range(2):
        cena.vigia().conferir_restauracao()
        _resolver_tudo(cena)
    assert cena.liberar().total == 0


def _aguardando(cena: Cena) -> Any:
    r = cena.roteiro()
    cena.kernel.comandos.revisar(r.pedir())
    aplicado(r.fazer(A.CONFIRMAR, origem=OrigemDoComando.LINK, pagador=Pagador(email=EMAIL)))
    return r


def _editar_e_aceitar(cena: Cena, r: Any) -> None:
    cena.kernel.comandos.revisar(r.pedir("rev-nova", versao_esperada=r.atual().versao))
    aplicado(r.fazer(A.CONFIRMAR, origem=OrigemDoComando.LINK, pagador=Pagador(email=EMAIL)))
    aplicado(r.fazer(A.ACEITAR))
    assert r.atual().revisao == 2


def _abertas(cena: Cena) -> list[str]:
    return [
        id_
        for id_, x in cena.falso._estado.cobrancas.items()
        if x.estado is EstadoDaCobranca.ABERTA
    ]


def _duplicar(cena: Cena, r: Any) -> str:
    guardadas = cena.falso._estado.cobrancas
    guardadas["prov-9001"] = guardadas[cena.cobranca(r).id_externo].model_copy(
        update={
            "id_externo": "prov-9001",
            "estado": EstadoDaCobranca.ABERTA,
            "valor_pago": None,
        }
    )
    cena.falso._estado.criadas["prov-9001"] = cena.kernel.agora()
    return "prov-9001"


# --- B1: o que uma pessoa resolveu e depois mudou ------------------------------------------------


@pytest.mark.parametrize("como", ["conferencia", "aviso", "so_a_varredura"])
@pytest.mark.parametrize("motivo", ["cobranca_sem_par", "cobranca_duplicada_no_provedor"])
def test_pagamento_depois_de_resolvida_reabre_com_alerta(
    cena: Cena, engine_admin: Engine, motivo: str, como: str
) -> None:
    if motivo == "cobranca_sem_par":
        cena.fotografar(engine_admin)
        externo = cena.cobranca(cena.emitido()).id_externo
        _restaurar_e_liberar(cena, engine_admin)
    else:
        externo = _duplicar(cena, cena.pago())
        _conferir(cena)
        assert cena.motivos() == [motivo]
        _resolver_tudo(cena)
    _conferir(cena)
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.ciclos(2)
    assert cena.motivos() == [], "o mesmo fato não volta"
    antes = cena.alertas().count(motivo)
    cena.falso.pagar(externo)
    if como == "conferencia":
        assert _conferir(cena)
    elif como == "aviso":
        with cena.abrir() as tx:
            assert pagamentos.registrar_aviso(
                tx,
                cena.destino.provedor,
                cena.destino.recebedor,
                AvisoDePagamento(cobranca=externo),
                agora=cena.kernel.agora(),
            )
        cena.ciclos()
    else:
        # Dias depois, a cobrança já não está no período que a conferência diária lê.
        cena.passar(POLITICA.janela_do_pagamento_tardio)
        cena.ciclos()
    assert cena.motivos() == [motivo]
    assert cena.alertas().count(motivo) == antes + 1
    _conferir(cena)
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.ciclos(2)
    assert cena.alertas().count(motivo) == antes + 1, "um alerta por fato"
    _resolver_tudo(cena)
    guardadas = cena.falso._estado.cobrancas
    guardadas[externo] = guardadas[externo].model_copy(
        update={
            "estado": EstadoDaCobranca.ESTORNADA,
            "valor_estornado": guardadas[externo].valor_pago,
        }
    )
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.ciclos()
    assert cena.motivos() == [motivo], "devolução nova também é fato novo"


def test_dinheiro_novo_com_a_excecao_ainda_aberta_alerta_de_novo(cena: Cena) -> None:
    externo = _duplicar(cena, cena.pago())
    _conferir(cena)
    cena.falso.pagar(externo)
    _conferir(cena)
    motivo = "cobranca_duplicada_no_provedor"
    assert cena.motivos() == [motivo] and cena.alertas().count(motivo) == 2


def test_esquecida_que_ninguem_consegue_ler_reabre_no_prazo(
    cena: Cena, engine_admin: Engine
) -> None:
    cena.fotografar(engine_admin)
    cena.emitido()
    _restaurar_e_liberar(cena, engine_admin)
    cena.falso.derrubar_consulta()
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.ciclos()
    assert cena.motivos() == []
    cena.passar(POLITICA.prazo_sem_solucao + POLITICA.intervalo_de_releitura)
    cena.ciclos()
    assert cena.motivos() == ["cobranca_sem_par"]


def test_esquecida_encerrada_sai_da_leitura_depois_da_janela(
    cena: Cena, engine_admin: Engine
) -> None:
    cena.fotografar(engine_admin)
    externo = cena.cobranca(cena.emitido()).id_externo
    _restaurar_e_liberar(cena, engine_admin)
    cena.falso.vencer(externo)
    cena.passar(POLITICA.janela_do_pagamento_tardio + timedelta(hours=1))
    cena.ciclos()
    lidas: list[str] = []
    cena.falso.consulta.consultar = lambda id_: lidas.append(id_)  # type: ignore[method-assign, assignment]
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.ciclos()
    assert lidas == [] and cena.motivos() == []


# --- B2: a cobrança de outra revisão -------------------------------------------------------------


@pytest.mark.parametrize("busca", [True, False])
def test_editado_depois_do_restore_fecha_a_antiga_antes_de_cobrar(
    engine_paralelo: Engine, engine_admin: Engine, busca: bool
) -> None:
    cena = Cena.nova(engine_paralelo, localiza_cobranca_por_chave=busca)
    r = _aguardando(cena)
    cena.fotografar(engine_admin)
    aplicado(r.fazer(A.ACEITAR))
    cena.ciclos()
    antiga = cena.cobranca(r).id_externo
    _restaurar_e_liberar(cena, engine_admin)
    _editar_e_aceitar(cena, r)
    cena.ciclos(2)
    assert cena.falso._estado.cobrancas[antiga].estado is EstadoDaCobranca.CANCELADA
    assert _abertas(cena) == [cena.cobranca(r).id_externo]
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.ciclos()
    assert r.atual().estado is E.PAGO


@pytest.mark.parametrize("busca", [True, False])
@pytest.mark.parametrize("caso", ["paga", "nao_fecha"])
def test_antiga_que_nao_fecha_impede_a_nova_e_alerta(
    engine_paralelo: Engine,
    engine_admin: Engine,
    monkeypatch: pytest.MonkeyPatch,
    caso: str,
    busca: bool,
) -> None:
    cena = Cena.nova(engine_paralelo, localiza_cobranca_por_chave=busca)
    r = _aguardando(cena)
    cena.fotografar(engine_admin)
    aplicado(r.fazer(A.ACEITAR))
    cena.ciclos()
    antiga = cena.cobranca(r).id_externo
    _restaurar_e_liberar(cena, engine_admin)
    if caso == "paga":
        cena.falso.pagar(antiga)
    else:

        def nao_fecha(_pedido: Any) -> Any:
            raise TimeoutError

        monkeypatch.setattr(cena.falso.provedor, "cancelar", nao_fecha)
    _editar_e_aceitar(cena, r)
    cena.ciclos(3)
    assert cena.falso.cobrancas_criadas() == 1
    assert "cobranca_de_outra_revisao" in cena.alertas()
    assert ("cobranca_sem_par" in cena.motivos()) == (caso == "paga")
    cena.passar(timedelta(minutes=16))
    cena.ciclos(3)
    assert r.atual().estado is not E.PAGO
    assert cena.falso.cobrancas_criadas() == 1


def test_antiga_em_outro_recebedor_impede_a_nova_ate_fechar(
    cena: Cena, engine_admin: Engine
) -> None:
    r = _aguardando(cena)
    cena.fotografar(engine_admin)
    aplicado(r.fazer(A.ACEITAR))
    cena.ciclos()
    antiga = cena.cobranca(r).id_externo
    _restaurar_e_liberar(cena, engine_admin)
    novo = pagamentos.DestinoDaCobranca("outro_falso", "recebedor-0002", cena.destino.empresa)
    outro = PagamentoFalso(cena.destino.empresa, agora=cena.kernel.agora())
    cena.ligar(novo, outro)
    cena.estado.destino = novo
    aplicado(r.fazer(A.ACEITAR))
    cena.ciclos(2)
    assert outro.cobrancas_criadas() == 0
    assert "cobranca_em_outro_recebedor" in cena.alertas()
    cena.falso.vencer(antiga)
    with cena.abrir() as tx:
        pagamentos.registrar_aviso(
            tx,
            cena.destino.provedor,
            cena.destino.recebedor,
            AvisoDePagamento(cobranca=antiga),
            agora=cena.kernel.agora(),
        )
    cena.ciclos(2)
    assert outro.cobrancas_criadas() == 1


def test_recebedor_esquecido_na_restauracao_nao_cobra_no_novo_sem_confirmacao(
    cena: Cena, engine_admin: Engine
) -> None:
    """N7: o Pix de A segue aberto, o banco não o conhece e só B foi informado."""
    r = _aguardando(cena)
    cena.fotografar(engine_admin)
    aplicado(r.fazer(A.ACEITAR))
    cena.ciclos()
    assert cena.falso.cobrancas_criadas() == 1
    desde = cena.kernel.agora() - timedelta(days=1)
    cena.passar(timedelta(minutes=1))
    cena.restaurar(engine_admin)
    novo = pagamentos.DestinoDaCobranca("outro_falso", "recebedor-0002", cena.destino.empresa)
    outro = PagamentoFalso(cena.destino.empresa, agora=cena.kernel.agora())
    cena.ligar(novo, outro)
    cena.estado.destino = novo
    cena.iniciar_restauracao(desde, [novo])
    for _ in range(2):
        cena.vigia().conferir_restauracao()
        _resolver_tudo(cena)
    assert cena.liberar(confirma=False).total == 0
    aplicado(r.fazer(A.ACEITAR))
    cena.ciclos(3)
    assert outro.cobrancas_criadas() == 0, "o cliente ainda pode pagar o Pix de A"
    assert "recebedores_sem_confirmacao" in cena.alertas()


# --- B3: sem busca, e a lista não provou ---------------------------------------------------------


def _contar_envios(cena: Cena, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    envios: list[str] = []
    original = cena.falso.provedor.cobrar

    def cobrar(pedido: Any) -> Any:
        envios.append(pedido.chave)
        return original(pedido)

    monkeypatch.setattr(cena.falso.provedor, "cobrar", cobrar)
    return envios


@pytest.mark.parametrize("revisao", ["mesma", "outra"])
@pytest.mark.parametrize("lista", ["sem_lista", "ilegivel_sem_chave"])
def test_sem_busca_e_sem_prova_da_lista_nao_emite_o_pedido_antigo(
    engine_paralelo: Engine,
    engine_admin: Engine,
    monkeypatch: pytest.MonkeyPatch,
    lista: str,
    revisao: str,
) -> None:
    cena = Cena.nova(
        engine_paralelo,
        localiza_cobranca_por_chave=False,
        lista_cobrancas_por_periodo=lista != "sem_lista",
    )
    envios = _contar_envios(cena, monkeypatch)
    r = _aguardando(cena)
    cena.fotografar(engine_admin)
    aplicado(r.fazer(A.ACEITAR))
    cena.ciclos()
    assert len(envios) == 1
    if lista == "ilegivel_sem_chave":
        original = cena.falso.listagem.listar
        cena.falso.tornar_ilegivel(cena.cobranca(r).id_externo)
        monkeypatch.setattr(
            cena.falso.listagem,
            "listar",
            lambda periodo: tuple(
                x.model_copy(update={"chave": None, "id_externo": None}) for x in original(periodo)
            ),
        )
    _restaurar_e_liberar(cena, engine_admin)
    cena.passar(timedelta(minutes=1))
    if revisao == "mesma":
        aplicado(r.fazer(A.ACEITAR))
    else:
        _editar_e_aceitar(cena, r)
    cena.ciclos(3)
    assert len(envios) == 1
    cena.passar(timedelta(minutes=16) + POLITICA.prazo_sem_solucao)
    cena.ciclos(2)
    assert len(envios) == 1
    assert r.atual().estado is E.ACEITO, "o cliente pode ter visto o código antigo"
    assert "leitura_sem_solucao" in cena.motivos()
    # O pedido que nasce depois da liberação não tem passado, e cobra normalmente.
    cena.emitido(2)
    assert len(envios) == 2


# --- N1 e N2 -------------------------------------------------------------------------------------


@pytest.mark.parametrize("busca", [True, False])
def test_estorno_recriado_depois_do_restore_nao_sai_de_novo(
    engine_paralelo: Engine, engine_admin: Engine, monkeypatch: pytest.MonkeyPatch, busca: bool
) -> None:
    cena = Cena.nova(engine_paralelo, localiza_estorno_por_chave=busca)
    r = cena.expirado()
    cena.fotografar(engine_admin)
    envios: list[str] = []

    def so_pedido(pedido: Any) -> Estorno:
        envios.append(pedido.chave)
        feito = Estorno(
            chave=pedido.chave,
            empresa=pedido.empresa,
            cobranca=pedido.cobranca,
            id_externo=f"est-{len(envios)}",
            estado=EstadoDoEstorno.SOLICITADO,
            valor=pedido.valor,
            lido_em=cena.kernel.agora(),
        )
        cena.falso._estado.estornos[pedido.chave] = feito
        return feito

    monkeypatch.setattr(cena.falso.provedor, "estornar", so_pedido)
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.ciclos(2)
    assert len(envios) == 1
    _restaurar_e_liberar(cena, engine_admin)
    cena.ciclos(3)
    assert len(envios) == 1
    [recriado] = cena.estornos()
    assert recriado.situacao == ("solicitada" if busca else "com_pessoa")
    assert ("devolucao" in cena.motivos()) == (not busca)


def test_recusa_definitiva_avisa_o_cliente_quando_o_pedido_encerra(cena: Cena) -> None:
    r = cena.aceito()
    cena.falso.recusar()
    cena.ciclos(2)
    cena.passar(timedelta(minutes=16))
    cena.ciclos(2)
    assert r.atual().estado is E.EXPIRADO
    assert ("cliente", "encerrado_sem_cobranca") in cena.assuntos()


# --- P1: o recebedor antigo não provou o que tem -------------------------------------------------


@pytest.mark.parametrize("troca", ["antes_de_liberar", "depois_de_liberar"])
@pytest.mark.parametrize("busca", [True, False])
def test_recebedor_antigo_sem_prova_impede_cobrar_no_novo(
    engine_paralelo: Engine, engine_admin: Engine, busca: bool, troca: str
) -> None:
    cena = Cena.nova(engine_paralelo, lista_cobrancas_por_periodo=False)
    r = _aguardando(cena)
    cena.fotografar(engine_admin)
    aplicado(r.fazer(A.ACEITAR))
    cena.ciclos()
    assert cena.falso.cobrancas_criadas() == 1
    novo = pagamentos.DestinoDaCobranca("outro_falso", "recebedor-0002", cena.destino.empresa)
    outro = PagamentoFalso(
        cena.destino.empresa, agora=cena.kernel.agora(), localiza_cobranca_por_chave=busca
    )
    if troca == "antes_de_liberar":
        cena.ligar(novo, outro)
    _restaurar_e_liberar(cena, engine_admin)
    cena.ligar(novo, outro)
    cena.estado.destino = novo
    cena.passar(timedelta(minutes=1))
    outro._estado.agora = cena.kernel.agora()
    aplicado(r.fazer(A.ACEITAR))
    cena.ciclos(3)
    assert outro.cobrancas_criadas() == 0, "a antiga pode estar aberta no outro recebedor"
    assert cena.alertas().count("outro_recebedor_sem_prova") == 1
    # O pedido que nasce depois da liberação não tem passado, e cobra normalmente.
    cena.emitido(2)
    assert outro.cobrancas_criadas() == 1


# --- P2: a pessoa resolve o que viu --------------------------------------------------------------


def test_resolver_recusa_o_fato_que_a_pessoa_nao_viu(cena: Cena) -> None:
    externo = _duplicar(cena, cena.pago())
    _conferir(cena)
    [listado] = cena.excecoes()
    cena.falso.pagar(externo)
    _conferir(cena)
    assert not cena.resolver(listado, D.CONFERIDA), "pagou depois de a pessoa abrir a tela"
    [atual] = cena.excecoes()
    assert atual.id == listado.id and atual.visto != listado.visto
    assert "pago:" not in repr(atual)
    assert cena.resolver(atual, D.CONFERIDA)
    assert cena.excecoes() == []


# --- P3: a leitura velha -------------------------------------------------------------------------


@pytest.mark.parametrize("como", ["aviso", "conferencia"])
def test_leitura_iniciada_antes_do_pagamento_nao_encerra_o_acompanhamento(
    cena: Cena, engine_admin: Engine, monkeypatch: pytest.MonkeyPatch, como: str
) -> None:
    cena.fotografar(engine_admin)
    externo = cena.cobranca(cena.emitido()).id_externo
    _restaurar_e_liberar(cena, engine_admin)
    cena.falso.vencer(externo)
    cena.passar(POLITICA.janela_do_pagamento_tardio + timedelta(hours=1))
    original = cena.falso.consulta.consultar
    cruzou: list[str] = []

    def consultar(id_: str) -> Any:
        lida = original(id_)
        if id_ == externo and not cruzou:
            cruzou.append(id_)
            cena.falso.pagar(externo)
            if como == "conferencia":
                agora = cena.kernel.agora()
                cena.vigia().conferir(
                    cena.destino, desde=agora - timedelta(days=5), ate=agora + timedelta(minutes=1)
                )
                _resolver_tudo(cena)
            else:
                with cena.abrir() as tx:
                    assert pagamentos.registrar_aviso(
                        tx,
                        cena.destino.provedor,
                        cena.destino.recebedor,
                        AvisoDePagamento(cobranca=externo),
                        agora=agora_do_aviso,
                    )
        return lida

    agora_do_aviso = cena.kernel.agora()
    monkeypatch.setattr(cena.falso.consulta, "consultar", consultar)
    antes = cena.alertas().count("cobranca_sem_par")
    cena.ciclos()
    assert cruzou == [externo]
    [guardada] = cena._linhas("esquecida", "id_externo = :p", externo)
    assert guardada.acompanhar and guardada.vale
    cena.ciclos()
    if como == "aviso":
        assert cena.motivos() == ["cobranca_sem_par"]
        assert cena.alertas().count("cobranca_sem_par") == antes + 1


# --- P4: a antiga que fechou ---------------------------------------------------------------------


@pytest.mark.parametrize("caso", ["busca_sem_lista", "lista_sem_busca", "conclusao_perdida"])
def test_antiga_fechada_e_paga_depois_e_reconhecida(
    engine_paralelo: Engine, engine_admin: Engine, monkeypatch: pytest.MonkeyPatch, caso: str
) -> None:
    cena = Cena.nova(
        engine_paralelo,
        localiza_cobranca_por_chave=caso != "lista_sem_busca",
        lista_cobrancas_por_periodo=caso == "lista_sem_busca",
    )
    r = _aguardando(cena)
    cena.fotografar(engine_admin)
    aplicado(r.fazer(A.ACEITAR))
    cena.ciclos()
    antiga = cena.cobranca(r).id_externo
    _restaurar_e_liberar(cena, engine_admin)
    _editar_e_aceitar(cena, r)
    if caso == "conclusao_perdida":
        # O processo cai depois de fechar a antiga e emitir a nova, e antes de gravar.
        with cena.abrir() as tx:
            tentativa = pagamentos.admitir_etapa(
                tx,
                cena.cobranca(r).id,
                portas=cena.portas,
                agora=cena.kernel.agora(),
                em_voo_ate=cena.kernel.agora() + timedelta(minutes=1),
            )
        assert tentativa is not None
        pagamentos.executar_etapa(tentativa, cena._conectar(cena.destino))
        cena.passar(timedelta(minutes=2))
    cena.ciclos(2)
    assert cena.falso._estado.cobrancas[antiga].estado is EstadoDaCobranca.CANCELADA
    assert _abertas(cena) == [cena.cobranca(r).id_externo]
    cena.passar(POLITICA.intervalo_de_releitura / 3)
    cena.ciclos(2)
    assert cena.motivos() == [], "fechada sem dinheiro não ocupa ninguém"
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.ciclos()
    antes = cena.alertas().count("cobranca_sem_par")
    cena.falso.pagar(antiga)
    with cena.abrir() as tx:
        assert pagamentos.registrar_aviso(
            tx,
            cena.destino.provedor,
            cena.destino.recebedor,
            AvisoDePagamento(cobranca=antiga),
            agora=cena.kernel.agora(),
        )
    cena.ciclos()
    assert r.atual().estado is E.PAGO
    assert cena.motivos() == ["cobranca_sem_par"]
    assert cena.alertas().count("cobranca_sem_par") == antes + 1


# --- O que muda enquanto a chamada ao provedor está em voo ---------------------------------------


def _avisar(cena: Cena, externo: str) -> None:
    with cena.abrir() as tx:
        assert pagamentos.registrar_aviso(
            tx,
            cena.destino.provedor,
            cena.destino.recebedor,
            AvisoDePagamento(cobranca=externo),
            agora=cena.kernel.agora(),
        )


@pytest.mark.parametrize("leitura", ["dentro_da_janela", "a_ultima"])
def test_aviso_no_meio_da_leitura_da_cobranca_nao_se_perde(
    cena: Cena, monkeypatch: pytest.MonkeyPatch, leitura: str
) -> None:
    r = cena.expirado()
    externo = cena.cobranca(r).id_externo
    cena.passar(
        POLITICA.intervalo_de_releitura
        if leitura == "dentro_da_janela"
        else POLITICA.janela_do_pagamento_tardio + timedelta(hours=1)
    )
    original = cena.falso.consulta.consultar
    cruzou: list[str] = []

    def consultar(id_: str) -> Any:
        lida = original(id_)
        if not cruzou:
            cruzou.append(id_)
            cena.falso.pagar(externo)
            _avisar(cena, externo)
        return lida

    monkeypatch.setattr(cena.falso.consulta, "consultar", consultar)
    cena.vigia().etapa(cena.cobranca(r).id)
    assert cruzou == [externo]
    assert cena.cobranca(r).situacao == "fechada", "a leitura velha não viu o dinheiro"
    assert cena.cobranca(r).acompanhar
    cena.ciclos()
    assert cena.cobranca(r).situacao == "paga"
    assert len(cena.estornos()) == 1 and "estorno_automatico" in cena.alertas()


def test_estorno_entregue_a_uma_pessoa_no_meio_da_consulta_nao_volta_a_fila(
    cena: Cena, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = cena.expirado()
    envios: list[str] = []

    def sem_resposta(pedido: Any) -> Any:
        envios.append(pedido.chave)
        raise TimeoutError

    monkeypatch.setattr(cena.falso.provedor, "estornar", sem_resposta)
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.ciclos()
    [estorno] = cena.estornos()
    assert estorno.situacao == "incerta" and len(envios) == 1
    monkeypatch.setattr(
        cena.falso.consulta, "consultar_estorno", lambda *_: NaoLocalizado(conclusiva=False)
    )
    cena.iniciar_restauracao(cena.kernel.agora() - timedelta(days=1))
    cena.ciclos()
    assert "cobranca_sem_par" in cena.motivos()
    cruzou: list[str] = []

    def consultar_estorno(*_: Any) -> Any:
        if not cruzou:
            cruzou.append("sim")
            _resolver_tudo(cena)
        return NaoLocalizado(conclusiva=True)

    monkeypatch.setattr(cena.falso.consulta, "consultar_estorno", consultar_estorno)
    cena.vigia().etapa_do_estorno(estorno.id)
    assert cruzou and cena.estornos()[0].situacao == "com_pessoa"
    cena.vigia().conferir_restauracao()
    assert cena.liberar().total == 0
    cena.ciclos(2)
    assert len(envios) == 1, "a pessoa já cuida da devolução"
    assert "devolucao" in cena.motivos()


def test_cobranca_encerrada_por_uma_pessoa_no_meio_do_envio_nao_volta_a_fila(cena: Cena) -> None:
    r = cena.aceito()
    cena.falso.derrubar_consulta()
    cena.ciclos()
    cena.passar(POLITICA.prazo_sem_solucao)
    cena.ciclos()
    [caso] = cena.excecoes()
    agora, id_ = cena.kernel.agora(), cena.cobranca(r).id
    with cena.abrir() as tx:
        tentativa = pagamentos.admitir_etapa(
            tx, id_, portas=cena.portas, agora=agora, em_voo_ate=agora + timedelta(minutes=1)
        )
    assert tentativa is not None
    resultado = pagamentos.executar_etapa(tentativa, cena._conectar(cena.destino))
    assert resultado.falha is pagamentos.Falha.NAO_ENVIADA
    assert cena.resolver(caso, D.NAO_EXISTE)
    with cena.abrir() as tx:
        assert pagamentos.concluir_etapa(
            tx,
            cena.estado.chaves[cena.kernel.conta],
            tentativa,
            resultado,
            portas=cena.portas,
            agora=agora,
        )
    assert cena.cobranca(r).situacao == "fechada"


def test_lista_velha_nao_diz_que_a_esquecida_paga_deixou_de_valer(
    cena: Cena, engine_admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    cena.fotografar(engine_admin)
    externo = cena.cobranca(cena.emitido()).id_externo
    _restaurar_e_liberar(cena, engine_admin)
    cena.falso.vencer(externo)
    original = cena.falso.listagem.listar

    def listar(periodo: Any) -> Any:
        lista = original(periodo)
        cena.falso.pagar(externo)
        _avisar(cena, externo)
        cena.ciclos()
        return lista

    monkeypatch.setattr(cena.falso.listagem, "listar", listar)
    _conferir(cena)
    [guardada] = cena._linhas("esquecida", "id_externo = :p", externo)
    assert guardada.vale, "sem isto, outro recebedor cobraria o mesmo pedido"
    assert guardada.acompanhar and guardada.proxima_em <= cena.kernel.agora()
    cena.ciclos()
    [caso] = cena.excecoes()
    assert caso.visto is not None and not caso.visto.startswith("pago:0:")


# --- Restauração iniciada de novo antes de acabar ------------------------------------------------


def _outro_recebedor(cena: Cena, **provedor: Any) -> tuple[Any, PagamentoFalso]:
    novo = pagamentos.DestinoDaCobranca("outro_falso", "recebedor-0002", cena.destino.empresa)
    falso = PagamentoFalso(cena.destino.empresa, agora=cena.kernel.agora(), **provedor)
    cena.ligar(novo, falso)
    return novo, falso


@pytest.mark.parametrize("destinos", [1, 2])
@pytest.mark.parametrize("busca", [True, False])
def test_restauracao_reiniciada_nao_prende_o_pedido_novo(
    engine_paralelo: Engine, busca: bool, destinos: int
) -> None:
    cena = Cena.nova(
        engine_paralelo, localiza_cobranca_por_chave=busca, localiza_estorno_por_chave=False
    )
    if destinos == 2:
        _outro_recebedor(cena)
    for _ in range(2):
        cena.passar(timedelta(minutes=1))
        cena.iniciar_restauracao(cena.kernel.agora() - timedelta(days=1))
    cena.vigia().conferir_restauracao()
    assert cena.liberar().total == 0
    cena.passar(timedelta(days=1))
    r = cena.expirado()
    assert cena.falso.cobrancas_criadas() == 1
    cena.falso.pagar(cena.cobranca(r).id_externo)
    cena.passar(POLITICA.intervalo_de_releitura)
    cena.ciclos(2)
    assert [x.situacao for x in cena.estornos()] != ["com_pessoa"], "a dúvida acabou na liberação"


@pytest.mark.parametrize("provada", [True, False])
def test_restauracao_reiniciada_herda_a_duvida_da_primeira(
    engine_paralelo: Engine, engine_admin: Engine, provada: bool
) -> None:
    cena = Cena.nova(engine_paralelo, lista_cobrancas_por_periodo=provada)
    r = _aguardando(cena)
    cena.fotografar(engine_admin)
    if not provada:
        aplicado(r.fazer(A.ACEITAR))
        cena.ciclos()
        assert cena.falso.cobrancas_criadas() == 1
    cena.passar(timedelta(minutes=1))
    cena.restaurar(engine_admin)
    desde = cena.kernel.agora() - timedelta(days=1)
    cena.iniciar_restauracao(desde, [cena.destino])
    # Quem repete o início só conhece o recebedor novo, e um ponto mais recente.
    cena.passar(timedelta(minutes=1))
    novo, outro = _outro_recebedor(cena)
    cena.estado.destino = novo
    cena.iniciar_restauracao(cena.kernel.agora() - timedelta(minutes=1), [novo])
    for _ in range(2):
        cena.vigia().conferir_restauracao()
        _resolver_tudo(cena)
    assert cena.liberar().total == 0
    [concluida] = cena._linhas("restauracao", "concluida_em IS NOT NULL", "")
    lidas = cena._linhas(
        "conferencia", "restauracao_id = CAST(:p AS uuid)", str(concluida.restauracao_id)
    )
    assert {(x.provedor, x.desde) for x in lidas} == {
        (cena.destino.provedor, desde),
        (novo.provedor, desde),
    }
    cena.passar(timedelta(minutes=1))
    outro._estado.agora = cena.kernel.agora()
    aplicado(r.fazer(A.ACEITAR))
    cena.ciclos(2)
    assert outro.cobrancas_criadas() == int(provada)
    assert ("outro_recebedor_sem_prova" in cena.alertas()) == (not provada)
    cena.emitido(2)
    assert outro.cobrancas_criadas() == 1 + int(provada), "o pedido novo não tem passado"


def _perder_a_cobranca(cena: Cena, admin: Engine) -> Any:
    """O provedor tem a cobrança do pedido, e o banco voltou a antes dela."""
    r = _aguardando(cena)
    cena.fotografar(admin)
    aplicado(r.fazer(A.ACEITAR))
    cena.ciclos()
    assert cena.falso.cobrancas_criadas() == 1
    cena.passar(timedelta(minutes=5))
    cena.restaurar(admin)
    return r


@pytest.mark.parametrize("inicios", ["sem_destino_e_certo", "tres", "so_sem_destino"])
def test_inicio_sem_destino_nao_perde_o_periodo(
    engine_paralelo: Engine, engine_admin: Engine, inicios: str
) -> None:
    cena = Cena.nova(engine_paralelo, localiza_cobranca_por_chave=False)
    r = _perder_a_cobranca(cena, engine_admin)
    [antiga] = _abertas(cena)
    cena.iniciar_restauracao(cena.kernel.agora() - timedelta(days=1), [])
    if inicios == "tres":
        cena.passar(timedelta(minutes=1))
        cena.iniciar_restauracao(cena.kernel.agora() - timedelta(minutes=1), [])
    if inicios != "so_sem_destino":
        cena.passar(timedelta(minutes=1))
        cena.iniciar_restauracao(cena.kernel.agora() - timedelta(minutes=1), [cena.destino])
    for _ in range(2):
        cena.vigia().conferir_restauracao()
        _resolver_tudo(cena)
    assert cena.liberar().total == 0
    _editar_e_aceitar(cena, r)
    cena.ciclos(3)
    [aberta] = _abertas(cena)
    # Lida na lista, a antiga se fecha e a nova sai. Sem lista nenhuma, nada mais sai.
    assert (aberta == antiga) == (inicios == "so_sem_destino")
    cena.passar(POLITICA.prazo_sem_solucao)
    cena.ciclos()
    assert ("leitura_sem_solucao" in cena.motivos()) == (inicios == "so_sem_destino")


def test_lista_da_restauracao_substituida_nao_solta_a_nova(
    cena: Cena, engine_admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _perder_a_cobranca(cena, engine_admin)
    original = cena.falso.listagem.listar
    cruzou: list[str] = []

    def listar(periodo: Any) -> Any:
        lista = original(periodo)
        if not cruzou:
            cruzou.append("sim")
            cena.passar(timedelta(minutes=1))
            cena.iniciar_restauracao(cena.kernel.agora() - timedelta(days=1))
            assert cena.vigia().conferir_restauracao().excecoes == 1
        return lista

    monkeypatch.setattr(cena.falso.listagem, "listar", listar)
    cena.iniciar_restauracao(cena.kernel.agora() - timedelta(days=1))
    cena.vigia().conferir_restauracao()
    assert cruzou and cena.motivos() == ["cobranca_sem_par"]
    assert cena.liberar().total == 1, "ninguém resolveu o caso"
    _resolver_tudo(cena)
    assert cena.liberar().total == 0


def test_caso_aberto_na_substituida_prende_a_nova(
    cena: Cena, engine_admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _perder_a_cobranca(cena, engine_admin)
    cena.iniciar_restauracao(cena.kernel.agora() - timedelta(days=1))
    assert cena.vigia().conferir_restauracao().excecoes == 1
    cena.passar(timedelta(minutes=1))
    cena.iniciar_restauracao(cena.kernel.agora() - timedelta(days=1))
    # A segunda lista vem sem a cobrança que a primeira mostrou.
    monkeypatch.setattr(cena.falso.listagem, "listar", lambda _periodo: ())
    cena.vigia().conferir_restauracao()
    assert cena.liberar().total == 1, "ninguém resolveu o caso"
    _resolver_tudo(cena)
    assert cena.liberar().total == 0


def test_concluir_antes_da_hora_nao_solta_nem_fecha_a_substituida(cena: Cena) -> None:
    desde = cena.kernel.agora() - timedelta(days=1)
    cena.iniciar_restauracao(desde)
    with cena.abrir() as tx:
        # Só a conta recomeçou: a parte de pagamentos ainda é a da primeira.
        efeitos.iniciar_restauracao(
            tx, agora=cena.kernel.agora(), limites=cena.kernel.despachante._limites
        )
    cena.vigia().conferir_restauracao()
    assert cena.liberar().total == 1
    cena.passar(timedelta(minutes=1))
    cena.iniciar_restauracao(desde)
    assert cena.liberar().total == 1, "falta a lista da nova"
    cena.vigia().conferir_restauracao()
    assert cena.liberar().total == 0
    linhas = cena._linhas("restauracao", "true ORDER BY iniciada_em", "")
    assert [x.concluida_em is not None for x in linhas] == [False, True]
    assert linhas[0].substituida_por == linhas[1].restauracao_id
    cena.passar(timedelta(minutes=1))
    cena.emitido()
