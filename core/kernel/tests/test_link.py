"""Aceites da C2.10: o link, a tabela da página e a execução da confirmação, contra Postgres."""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import Connection, Engine, event, text

from contracts.fakes.pedido import EnvioDoDestino, Roteiro
from contracts.pagador import Pagador
from contracts.pedido import (
    AcaoDoPedido,
    EstadoDoPedido,
    ModalidadeDoPedido,
    MotivoDaNegativa,
    OrigemDoComando,
)
from contracts.provedor import OperacaoRecusada
from core.base.api import transacao
from core.efeitos import api as efeitos
from core.kernel import api
from core.kernel.dominio.link import resumo_do_link
from core.kernel.servicos import link as servico
from core.kernel.tests.apoio_link import NOME_CADASTRAL, CenaDoLink
from core.kernel.tests.apoio_pagamentos import EMAIL, aplicado
from core.observabilidade.api import usar_provedor
from core.pagamentos import api as pagamentos

pytestmark = pytest.mark.banco

E, A, M = EstadoDoPedido, AcaoDoPedido, MotivoDaNegativa
R, T = api.RespostaDaConfirmacao, api.RespostaDoToque
OUTRO_EMAIL = "outro-marcador@example.com"


@pytest.fixture
def cena(engine_paralelo: Engine) -> CenaDoLink:
    return CenaDoLink.nova(engine_paralelo)


def em_paralelo(*tarefas: Callable[[], object]) -> list[object]:
    largada = threading.Barrier(len(tarefas))

    def correr(tarefa: Callable[[], object]) -> object:
        largada.wait(timeout=10)
        return tarefa()

    with ThreadPoolExecutor(len(tarefas)) as pool:
        return [f.result(timeout=30) for f in [pool.submit(correr, t) for t in tarefas]]


def _aceitar_e_cobrar(cena: CenaDoLink, r: Roteiro) -> None:
    aplicado(r.fazer(A.ACEITAR))
    cena.cena.ciclos(3)


# --- Uma cobrança só -----------------------------------------------------------------------------


def test_dois_toques_geram_uma_cobranca(cena: CenaDoLink) -> None:
    r = cena.rascunho()
    link = cena.link(r)
    assert [cena.tocar(link), cena.tocar(link)] == [T.REGISTRADO, T.JA_ESPERANDO]
    assert [x.resposta for x in cena.atender()] == [R.FEITO]
    assert cena.tocar(link) is T.NADA_A_CONFIRMAR
    _aceitar_e_cobrar(cena, r)
    assert cena.tocar(link) is T.NADA_A_CONFIRMAR
    assert cena.cena.falso.cobrancas_criadas() == 1


def test_duas_pessoas_ao_mesmo_tempo_confirmam_uma_vez_e_vale_o_primeiro_email(
    cena: CenaDoLink,
) -> None:
    """O segundo pedido nasce enquanto o primeiro é executado, e nenhum dos dois é negado."""
    cena.cena.kernel.exigir_email()
    r = cena.rascunho()
    link = cena.link(r)
    cena.tocar(link)
    [primeiro] = cena.esperando()
    engine = cena.cena.kernel.engine
    with transacao(engine, cena.conta) as da_outra_pessoa:
        # Leu a página antes da confirmação e só grava depois dela.
        aberta = api.ler_pagina(
            da_outra_pessoa, cena.referencias, link, agora=cena.cena.kernel.agora()
        )
        assert aberta is not None and aberta.esperando
        cena.atender_um(primeiro)
        _forjar(da_outra_pessoa, cena, link, revisao=1, versao=1, email=OUTRO_EMAIL)
    [segundo] = cena.atender()
    assert segundo.resposta is R.FEITO
    assert cena.cena.kernel.email_gravado(r.pedido) == EMAIL
    assert r.atual().versao == 2
    _aceitar_e_cobrar(cena, r)
    assert cena.cena.falso.cobrancas_criadas() == 1


def test_dois_atendimentos_simultaneos_do_mesmo_pedido(cena: CenaDoLink) -> None:
    r = cena.rascunho()
    cena.tocar(cena.link(r))
    [id_] = cena.esperando()

    def atender() -> object:
        with transacao(cena.cena.kernel.engine, cena.conta) as tx:
            return cena.atender_na(tx, id_)

    saidas = em_paralelo(atender, atender)
    assert saidas[0] == saidas[1]
    assert r.atual().versao == 2 and len(cena.avisos) == 1


def test_toques_simultaneos_deixam_um_pedido_de_confirmacao(cena: CenaDoLink) -> None:
    link = cena.link(cena.rascunho())

    def tocar() -> object:
        with transacao(cena.cena.kernel.engine, cena.conta) as tx:
            return cena.tocar_na(tx, link)

    assert sorted(map(str, em_paralelo(*[tocar] * 4))) == ["ja_esperando"] * 3 + ["registrado"]
    assert len(cena.esperando()) == 1


def test_conversa_e_link_sao_uma_confirmacao_so(cena: CenaDoLink) -> None:
    r = cena.rascunho()
    cena.tocar(cena.link(r))
    comando = r.comando(
        A.CONFIRMAR,
        chave=api.chave_da_confirmacao(r.pedido, 1),
        origem=OrigemDoComando.CONVERSA,
    )
    aplicado(cena.cena.kernel.comandos.executar(comando))
    assert [x.resposta for x in cena.atender()] == [R.FEITO]
    assert r.atual().versao == 2


def test_banco_restaurado_com_cobranca_ja_emitida_cobra_uma_vez(
    cena: CenaDoLink, engine_admin: Engine
) -> None:
    c = cena.cena
    r = cena.rascunho()
    antigo = cena.link(r)
    cena.tocar(antigo)
    c.fotografar(engine_admin)
    desde = c.kernel.agora() - timedelta(minutes=1)
    cena.atender()
    _aceitar_e_cobrar(cena, r)
    externo = c.cobranca(r).id_externo
    c.passar(timedelta(minutes=1))
    c.restaurar(engine_admin)
    c.iniciar_restauracao(desde)

    assert [x.resposta for x in cena.atender()] == [R.ESPERANDO], "conta em restauração"
    assert r.atual().estado is E.RASCUNHO
    recusa = cena.enviar(r)
    assert isinstance(recusa, api.LinkNegado)
    assert recusa.motivo is api.MotivoDoLinkNegado.CONTA_EM_RESTAURACAO
    for _ in range(2):
        c.vigia().conferir_restauracao()
        for caso in c.excecoes():
            assert c.resolver(caso, pagamentos.DecisaoDaPessoa.CONFERIDA)
    assert c.liberar().total == 0

    # O link do banco antigo pode ter sido revogado depois do ponto restaurado: não vale mais.
    [atendido] = cena.atender()
    assert (atendido.resposta, r.atual().estado) == (R.NEGADO, E.RASCUNHO)
    assert cena.ver(antigo) is None
    novo = cena.link(r)
    assert novo != antigo
    cena.tocar(novo)
    assert [x.resposta for x in cena.atender()] == [R.FEITO]
    _aceitar_e_cobrar(cena, r)
    assert c.falso.cobrancas_criadas() == 1
    assert c.cobranca(r).id_externo == externo


def test_restauracao_iniciada_de_novo_continua_sem_confirmar(cena: CenaDoLink) -> None:
    r = cena.rascunho()
    cena.tocar(cena.link(r))
    for _ in range(2):
        cena.cena.iniciar_restauracao(cena.cena.kernel.agora() - timedelta(minutes=1))
        assert [x.resposta for x in cena.atender()] == [R.ESPERANDO]
    with cena.cena.abrir() as tx:
        assert api.revogar_links_da_conta(tx, agora=cena.cena.kernel.agora()) == 1
        assert api.revogar_links_da_conta(tx, agora=cena.cena.kernel.agora()) == 0
    assert [x.resposta for x in cena.atender()] == [R.NEGADO]
    assert r.atual().estado is E.RASCUNHO


# --- O link não vaza -----------------------------------------------------------------------------


def test_link_nao_vai_a_log_trace_alerta_nem_fica_em_claro_no_banco(
    cena: CenaDoLink, engine_admin: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    exportador = InMemorySpanExporter()
    sdk = TracerProvider()
    sdk.add_span_processor(SimpleSpanProcessor(exportador))
    with caplog.at_level(0), usar_provedor(sdk):
        r = cena.rascunho()
        enviado = cena.enviar(r)
        assert isinstance(enviado, api.LinkEnviado)
        link = cena.no_canal(enviado.operacao)
        cena.tocar(link)
        # Com o pedido de confirmação ainda esperando, e depois de atendido.
        antes = _tudo_no_banco(engine_admin, cena.conta)
        atendidos = cena.atender()
        aberta = cena.ver(link)
    nomes = [x.name for x in exportador.get_finished_spans()]
    assert "kernel.atender_confirmacao" in nomes and "kernel.enviar_link" in nomes
    rastros = " ".join(x.to_json() for x in exportador.get_finished_spans())
    saidas = repr([enviado, atendidos, aberta, cena.avisos, cena.cena.kernel.alertas()])
    depois = _tudo_no_banco(engine_admin, cena.conta)
    segredo = link[-60:]
    for lugar in (rastros, saidas, caplog.text, antes, depois):
        assert segredo not in lugar and segredo.encode().hex() not in lugar
        assert EMAIL not in lugar and EMAIL.encode().hex() not in lugar


def _tudo_no_banco(admin: Engine, conta: str) -> str:
    with admin.connect() as con:
        tabelas = con.execute(
            text("SELECT table_name FROM information_schema.tables WHERE table_schema = 'core'")
        ).scalars()
        linhas = [
            str(linha)
            for tabela in tabelas
            if tabela != "base_migracoes"
            for linha in con.execute(
                text(f"SELECT row_to_json(x)::text FROM core.{tabela} x WHERE tenant_id = :t"),
                {"t": conta},
            ).scalars()
        ]
    assert linhas
    return "\n".join(linhas)


def test_falha_ao_montar_a_mensagem_nao_mostra_o_link_e_nao_deixa_nada(cena: CenaDoLink) -> None:
    r = cena.rascunho()
    with pytest.raises(RuntimeError) as erro, cena.cena.abrir() as tx:
        api.enviar_link(
            tx,
            cena.chave,
            cena.loja,
            r.pedido,
            cliente=cena.cliente,
            origem="teste:link:falha",
            montar_carga=_quebrar,
            referencias=cena.referencias,
            agora=cena.cena.kernel.agora(),
            portas=cena.portas,
        )
    assert str(erro.value) == "sem endereço público"
    assert cena.linhas("link") == [] and cena.linhas("pagina") == []


def _quebrar(referencia: str) -> bytes:
    raise RuntimeError("sem endereço público")


# --- Ataque 1: segredo, validade, revogação e um link por pedido ---------------------------------


def _forjar(
    tx: Connection,
    cena: CenaDoLink,
    link: str,
    *,
    revisao: int,
    versao: int,
    email: str = EMAIL,
    resumo_de: str | None = None,
) -> None:
    """Grava o pedido como faria um processo da página invadido, sem conferir nada antes."""
    servico.gravar_pedido_de_confirmacao(
        tx,
        cena.selo.publico,
        resumo=resumo_do_link(resumo_de or link),
        referencia=link,
        revisao=revisao,
        versao=versao,
        pagador=Pagador(email=email),
        agora=cena.cena.kernel.agora(),
    )


def test_pedido_sem_o_segredo_do_link_e_recusado_com_alerta(cena: CenaDoLink) -> None:
    """Quem lê a tabela da página conhece o resumo de cada link, e não o segredo."""
    r = cena.rascunho()
    link = cena.link(r)
    outra = cena.referencias.emitir(cena.conta)
    with cena.cena.abrir() as tx:
        _forjar(tx, cena, outra, revisao=1, versao=1, resumo_de=link)
        _forjar(tx, cena, "sem-segredo", revisao=1, versao=1, resumo_de=link)
        _forjar(tx, cena, outra, revisao=1, versao=1)
    atendidos = cena.atender()
    assert len(atendidos) >= 2
    assert {(x.resposta, x.motivo) for x in atendidos} == {(R.NEGADO, "link_invalido")}
    assert r.atual().estado is E.RASCUNHO
    assert cena.alertas() == ["confirmacao_sem_segredo"]
    assert cena.pagina(link).confirmacao is None, "o ataque não muda a página do cliente"
    assert all(x.selado is None for x in cena.linhas("confirmacao"))


def test_envelope_copiado_para_outra_linha_nao_abre(cena: CenaDoLink) -> None:
    """Repetir o selado de outra pessoa, com outra revisão, não confirma nada."""
    r = cena.rascunho()
    cena.tocar(cena.link(r))
    with cena.cena.abrir() as tx:
        tx.execute(
            text(
                "INSERT INTO core.kernel_confirmacao "
                "(tenant_id, id, resumo, revisao, versao, selado, criada_em) "
                "SELECT tenant_id, gen_random_uuid(), resumo, 2, 2, selado, criada_em "
                "FROM core.kernel_confirmacao"
            )
        )
    [copiado] = [x.id for x in cena.linhas("confirmacao") if x.revisao == 2]
    recusa = cena.atender_um(copiado)
    assert (recusa.resposta, recusa.motivo) == (R.NEGADO, "link_invalido")
    assert r.atual().estado is E.RASCUNHO


def test_link_de_outra_conta_nao_abre_nem_confirma(
    cena: CenaDoLink, engine_paralelo: Engine
) -> None:
    outra = CenaDoLink.nova(engine_paralelo)
    outra.selo = cena.selo
    r, vizinho = cena.rascunho(), outra.rascunho()
    link, alheio = cena.link(r), outra.link(vizinho)
    assert cena.referencias.conta(alheio) == outra.conta != cena.conta
    assert cena.ver(alheio) is None
    assert cena.tocar(alheio) is T.LINK_INVALIDO
    with cena.cena.abrir() as tx:
        _forjar(tx, cena, alheio, revisao=1, versao=1)
        _forjar(tx, cena, alheio, revisao=1, versao=1, resumo_de=link)
    assert {x.resposta for x in cena.atender()} == {R.NEGADO}
    assert r.atual().estado is vizinho.atual().estado is E.RASCUNHO


@pytest.mark.parametrize("tabela", ["link", "pagina", "confirmacao"])
def test_tabelas_novas_nao_mostram_nem_aceitam_linha_de_outra_conta(
    cena: CenaDoLink, engine_paralelo: Engine, tabela: str
) -> None:
    outra = CenaDoLink.nova(engine_paralelo)
    cena.tocar(cena.link(cena.rascunho()))
    assert len(cena.linhas(tabela)) == 1
    with transacao(engine_paralelo, outra.conta) as tx:
        assert tx.execute(text(f"SELECT 1 FROM core.kernel_{tabela}")).all() == []
        assert tx.execute(text(f"DELETE FROM core.kernel_{tabela}")).rowcount == 0
    with pytest.raises(Exception, match="row-level security"), cena.cena.abrir() as tx:
        tx.execute(
            text(f"UPDATE core.kernel_{tabela} SET tenant_id = :outra"), {"outra": outra.conta}
        )


def test_link_alterado_ou_de_outra_chave_nao_diz_a_conta(cena: CenaDoLink) -> None:
    link = cena.link(cena.rascunho())
    assert cena.referencias.conta(link) == cena.conta
    for posicao in range(0, len(link), 7):
        trocada = "A" if link[posicao] != "A" else "B"
        alterado = link[:posicao] + trocada + link[posicao + 1 :]
        assert cena.referencias.conta(alterado) is None
        assert cena.ver(alterado) is None
    estranha = api.ReferenciasDoLink(b"outro-segredo-da-instalacao-0002")
    assert estranha.conta(link) is None


def test_um_link_vivo_por_pedido_mesmo_com_dois_envios_simultaneos(cena: CenaDoLink) -> None:
    r = cena.rascunho()

    def enviar() -> object:
        with transacao(cena.cena.kernel.engine, cena.conta) as tx:
            return cena.enviar_na(tx, r.pedido)

    saidas = em_paralelo(enviar, enviar, enviar)
    links = {cena.no_canal(x.operacao) for x in saidas if isinstance(x, api.LinkEnviado)}
    assert len(links) == 1
    assert len([x for x in cena.linhas("link") if x.motivo_do_fim is None]) == 1


def test_quem_perdeu_o_link_recebe_o_mesmo_so_na_conversa_do_pedido(cena: CenaDoLink) -> None:
    r, link = cena.confirmado()
    enviado = cena.enviar(r)
    assert isinstance(enviado, api.LinkEnviado) and not enviado.novo
    assert cena.no_canal(enviado.operacao) == link
    with cena.cena.abrir() as tx:
        envio = efeitos.situacao(tx, enviado.operacao)
    assert envio is not None and str(envio.destinatario) == cena.cliente
    recusa = cena.enviar(r, cliente=cena.cena.kernel.cenario.outro_cliente.id)
    assert isinstance(recusa, api.LinkNegado)
    assert recusa.motivo is api.MotivoDoLinkNegado.NAO_ENCONTRADO


def test_link_revogado_e_apagado_e_nao_volta(cena: CenaDoLink) -> None:
    r, link = cena.confirmado()
    with cena.cena.abrir() as tx:
        assert api.revogar_link(tx, r.pedido, agora=cena.cena.kernel.agora())
        assert not api.revogar_link(tx, r.pedido, agora=cena.cena.kernel.agora())
    [linha] = cena.linhas("link")
    assert linha.link_cifrado is None and linha.motivo_do_fim == "revogado"
    assert cena.ver(link) is None and cena.tocar(link) is T.LINK_INVALIDO
    novo = cena.link(r)
    assert novo != link and cena.ver(link) is None
    assert cena.pagina(novo).estado is E.AGUARDANDO_ACEITE


def test_revogacao_que_chega_depois_do_toque_impede_a_confirmacao(cena: CenaDoLink) -> None:
    r = cena.rascunho()
    cena.tocar(cena.link(r))
    with cena.cena.abrir() as tx:
        api.revogar_link(tx, r.pedido, agora=cena.cena.kernel.agora())
    [recusa] = cena.atender()
    assert (recusa.resposta, recusa.motivo) == (R.NEGADO, "link_invalido")
    assert r.atual().estado is E.RASCUNHO
    assert cena.alertas() == ["confirmacao_com_link_revogado"]


def test_revogacao_no_meio_do_atendimento_espera_e_nao_desfaz_a_confirmacao(
    cena: CenaDoLink,
) -> None:
    r = cena.rascunho()
    link = cena.link(r)
    cena.tocar(link)
    [id_] = cena.esperando()
    engine, comecou = cena.cena.kernel.engine, threading.Event()

    def revogar() -> bool:
        with transacao(engine, cena.conta) as tx:
            comecou.set()
            return api.revogar_link(tx, r.pedido, agora=cena.cena.kernel.agora())

    with ThreadPoolExecutor(1) as pool:
        with transacao(engine, cena.conta) as tx:
            assert cena.atender_na(tx, id_).resposta is R.FEITO
            depois = pool.submit(revogar)
            assert comecou.wait(timeout=10)
            with pytest.raises(TimeoutError):
                depois.result(timeout=0.5)
        assert depois.result(timeout=10)
    assert r.atual().estado is E.AGUARDANDO_ACEITE
    assert cena.ver(link) is None and cena.linhas("pagina") == []


def test_atendimento_espera_a_revogacao_que_ja_comecou(cena: CenaDoLink) -> None:
    r = cena.rascunho()
    cena.tocar(cena.link(r))
    [id_] = cena.esperando()
    engine, comecou = cena.cena.kernel.engine, threading.Event()

    def atender() -> api.Atendimento:
        with transacao(engine, cena.conta) as tx:
            comecou.set()
            return cena.atender_na(tx, id_)

    with ThreadPoolExecutor(1) as pool:
        with transacao(engine, cena.conta) as tx:
            assert api.revogar_link(tx, r.pedido, agora=cena.cena.kernel.agora())
            depois = pool.submit(atender)
            assert comecou.wait(timeout=10)
            with pytest.raises(TimeoutError):
                depois.result(timeout=0.5)
        assert depois.result(timeout=10) == api.Atendimento(R.NEGADO, "link_invalido")
    assert r.atual().estado is E.RASCUNHO


def test_link_revogado_na_fila_nao_sai_pelo_canal(cena: CenaDoLink) -> None:
    r = cena.rascunho()
    enviado = cena.enviar(r)
    assert isinstance(enviado, api.LinkEnviado)
    cena.cena.kernel.canal.conferir = api.conferir_envio_do_link  # type: ignore[method-assign]
    with cena.cena.abrir() as tx:
        api.revogar_link(tx, r.pedido, agora=cena.cena.kernel.agora())
    cena.cena.kernel._despachar(cena.conta)
    estado = cena.cena.kernel.estado_do_envio(r.pedido, enviado.operacao)
    assert estado.value == "bloqueada"


def test_validade_do_link_nunca_e_menor_que_a_da_cobranca(cena: CenaDoLink) -> None:
    cena.politica = api.PoliticaDoLink(
        validade=timedelta(minutes=1), prazo_da_confirmacao=timedelta(minutes=5)
    )
    r = cena.rascunho()
    link = cena.link(r)
    cena.tocar(link)
    cena.atender()
    cena.cena.passar(timedelta(minutes=9))
    _aceitar_e_cobrar(cena, r)
    [linha] = cena.linhas("link")
    assert linha.valido_ate >= cena.cena.cobranca(r).expira_em
    cena.cena.passar(timedelta(minutes=14))
    pagamento = cena.pagina(link).pagamento
    assert pagamento is not None and pagamento.pix


def test_link_vencido_some_e_o_seguinte_e_outro(cena: CenaDoLink) -> None:
    r, link = cena.confirmado()
    aplicado(r.fazer(A.CANCELAR))
    cena.cena.passar(timedelta(hours=3))
    assert cena.ver(link) is None and cena.tocar(link) is T.LINK_INVALIDO
    agora = cena.cena.kernel.agora()
    with cena.cena.abrir() as tx:
        assert api.apagar_links_vencidos(tx, agora=agora, lote=10) == 1
        assert api.apagar_links_vencidos(tx, agora=agora, lote=10) == 0
    [linha] = cena.linhas("link")
    assert linha.link_cifrado is None and cena.linhas("pagina") == []


def test_limpeza_nao_apaga_o_link_que_o_aceite_acabou_de_estender(cena: CenaDoLink) -> None:
    r, link = cena.confirmado()
    with cena.cena.abrir() as tx:
        # Vence junto com o prazo do aceite.
        tx.execute(text("UPDATE core.kernel_link SET valido_ate = :ate"), {"ate": r.atual().prazo})
    cena.cena.passar(timedelta(minutes=9))
    engine, comecou = cena.cena.kernel.engine, threading.Event()
    depois_do_prazo = cena.cena.kernel.agora() + timedelta(minutes=2)

    def limpar() -> int:
        with transacao(engine, cena.conta) as tx:
            comecou.set()
            return api.apagar_links_vencidos(tx, agora=depois_do_prazo, lote=10)

    with ThreadPoolExecutor(1) as pool:
        with transacao(engine, cena.conta) as tx:
            aplicado(cena.cena.kernel.na(tx, r.comando(A.ACEITAR)))
            limpeza = pool.submit(limpar)
            assert comecou.wait(timeout=10)
            with pytest.raises(TimeoutError):
                limpeza.result(timeout=0.5)
        assert limpeza.result(timeout=10) == 0
    assert cena.pagina(link).estado is E.ACEITO


@pytest.mark.parametrize("revisao_velha", [True, False])
def test_revisao_nova_deixa_a_pagina_antiga_sem_efeito(
    cena: CenaDoLink, revisao_velha: bool
) -> None:
    r = cena.rascunho()
    link = cena.link(r)
    if revisao_velha:
        cena.cena.kernel.comandos.revisar(r.pedir("rev-2", versao_esperada=1))
        r.mostrar_destino()
        assert cena.tocar(link, revisao=1, versao=1) is T.DESATUALIZADO
    else:
        cena.tocar(link)
        cena.cena.kernel.comandos.revisar(r.pedir("rev-2", versao_esperada=1))
        r.mostrar_destino()
        [recusa] = cena.atender()
        assert (recusa.resposta, recusa.motivo) == (R.NEGADO, M.REVISAO_OBSOLETA.value)
        assert cena.alertas() == ["confirmacao_desatualizada"]
    assert r.atual().estado is E.RASCUNHO
    assert cena.pagina(link).revisao == 2


def test_pedido_forjado_com_a_versao_errada_e_recusado_com_alerta(cena: CenaDoLink) -> None:
    r = cena.rascunho()
    link = cena.link(r)
    with cena.cena.abrir() as tx:
        _forjar(tx, cena, link, revisao=1, versao=7)
    [recusa] = cena.atender()
    assert (recusa.resposta, recusa.motivo) == (R.NEGADO, M.VERSAO_OBSOLETA.value)
    assert cena.alertas() == ["confirmacao_desatualizada"]


def test_confirmacao_da_revisao_anterior_nao_vale_para_a_nova(cena: CenaDoLink) -> None:
    """Um pedido repetido da revisão 1, já confirmada, não faz a 2 parecer confirmada."""
    r, link = cena.confirmado()
    cena.cena.kernel.comandos.revisar(r.pedir("rev-2", versao_esperada=r.atual().versao))
    with cena.cena.abrir() as tx:
        _forjar(tx, cena, link, revisao=1, versao=1)
    [recusa] = cena.atender()
    assert recusa.resposta is R.NEGADO
    pagina = cena.pagina(link)
    assert pagina.estado is E.RASCUNHO
    assert pagina.confirmacao is None or pagina.confirmacao.resposta is not R.FEITO


# --- Ataque 3: e-mail ----------------------------------------------------------------------------


def test_sem_o_email_que_o_provedor_exige_nada_se_confirma(cena: CenaDoLink) -> None:
    cena.cena.kernel.exigir_email()
    r = cena.rascunho()
    link = cena.link(r)
    assert cena.pagina(link).exige_email
    assert cena.tocar(link, email=None) is T.EMAIL_AUSENTE
    with cena.cena.abrir() as tx:
        servico.gravar_pedido_de_confirmacao(
            tx,
            cena.selo.publico,
            resumo=resumo_do_link(link),
            referencia=link,
            revisao=1,
            versao=1,
            pagador=None,
            agora=cena.cena.kernel.agora(),
        )
    [recusa] = cena.atender()
    assert (recusa.resposta, recusa.motivo) == (R.NEGADO, M.EMAIL_AUSENTE.value)
    assert r.atual().estado is E.RASCUNHO


def test_so_a_recusa_do_email_deixa_corrigir_uma_vez_por_tentativa(cena: CenaDoLink) -> None:
    cena.cena.kernel.exigir_email()
    r, link = cena.confirmado()
    cena.cena.falso.recusar_email()
    _aceitar_e_cobrar(cena, r)
    assert cena.pagina(link).pede_outro_email
    prazo = r.atual().prazo
    assert cena.tocar(link, OUTRO_EMAIL) is T.REGISTRADO
    versao = cena.pagina(link).versao
    [feito] = cena.atender()
    assert feito.resposta is R.FEITO
    with cena.cena.abrir() as tx:
        _forjar(tx, cena, link, revisao=1, versao=versao, email="terceiro@example.com")
    assert [x.resposta for x in cena.atender()] == [R.FEITO], "o segundo toque é a mesma correção"
    assert cena.cena.kernel.email_gravado(r.pedido) == OUTRO_EMAIL
    assert not cena.pagina(link).pede_outro_email and r.atual().prazo == prazo
    cena.cena.ciclos()
    assert cena.cena.falso.cobrancas_criadas() == 1
    pagamento = cena.pagina(link).pagamento
    assert pagamento is not None and pagamento.pix


def test_correcao_respeita_o_teto_do_pedido_e_o_prazo_do_provedor(cena: CenaDoLink) -> None:
    cena.cena.kernel.exigir_email()
    cena.cena.kernel.limitar(correcoes=0)
    r, link = cena.confirmado()
    cena.cena.falso.recusar_email()
    _aceitar_e_cobrar(cena, r)
    cena.tocar(link, OUTRO_EMAIL)
    [recusa] = cena.atender()
    assert (recusa.resposta, recusa.motivo) == (R.NEGADO, M.LIMITE_DE_CORRECOES.value)
    pagina = cena.pagina(link)
    assert pagina.correcao == api.Retorno(resposta=R.NEGADO, motivo=M.LIMITE_DE_CORRECOES)
    assert pagina.confirmacao is not None and pagina.confirmacao.resposta is R.FEITO
    cena.cena.kernel.limitar()
    cena.cena.passar(timedelta(minutes=14))
    cena.tocar(link, OUTRO_EMAIL)
    [recusa] = cena.atender()
    assert recusa.motivo == M.PRAZO_VENCIDO.value


def test_outra_recusa_alerta_a_loja_e_nao_pede_nada_ao_cliente(
    cena: CenaDoLink, monkeypatch: pytest.MonkeyPatch
) -> None:
    def recusar(pedido: object) -> object:
        raise OperacaoRecusada("credencial_invalida", definitiva=True)

    monkeypatch.setattr(cena.cena.falso.provedor, "cobrar", recusar)
    r, link = cena.confirmado()
    _aceitar_e_cobrar(cena, r)
    assert "cobranca_recusada" in cena.cena.alertas()
    assert not cena.pagina(link).pede_outro_email
    assert cena.tocar(link, OUTRO_EMAIL) is T.NADA_A_CONFIRMAR
    with cena.cena.abrir() as tx:
        _forjar(tx, cena, link, revisao=1, versao=r.atual().versao, email=OUTRO_EMAIL)
    [recusa] = cena.atender()
    assert (recusa.resposta, recusa.motivo) == (R.NEGADO, M.CORRECAO_NAO_PEDIDA.value)


# --- Ataque 4: recibo, aviso na conversa e nome de quem recebe -----------------------------------


def test_recibo_diz_link_e_a_conversa_avisa_uma_vez_com_o_nome_e_deixa_cancelar(
    cena: CenaDoLink,
) -> None:
    r, link = cena.confirmado()
    [recibo] = [x.transicao for x in cena.linhas("pedido_recibo") if x.transicao is not None]
    assert recibo["origem"] == "link"
    [aviso] = cena.avisos
    assert (aviso.recebedor, aviso.situacao) == (NOME_CADASTRAL, r.atual())
    with cena.cena.abrir() as tx:
        _forjar(tx, cena, link, revisao=1, versao=1)
    cena.atender()
    assert len(cena.avisos) == 1
    cancelar = r.comando(
        A.CANCELAR,
        ator=cena.cena.kernel.cenario.cliente,
        versao_esperada=aviso.situacao.versao,
    )
    aplicado(cena.cena.kernel.comandos.executar(cancelar))
    assert cena.pagina(link).estado is E.CANCELADO


def test_aviso_que_falha_desfaz_a_confirmacao_e_o_pedido_segue_esperando(cena: CenaDoLink) -> None:
    r = cena.rascunho()
    cena.tocar(cena.link(r))
    [id_] = cena.esperando()

    def falhar(tx: Connection, aviso: api.AvisoDoLink) -> None:
        raise RuntimeError("a outbox recusou")

    portas = api.PortasDoLink(cena.portas.pedido, cena.portas.ler_politica, falhar)
    with pytest.raises(RuntimeError, match="recusou"), cena.cena.abrir() as tx:
        api.atender_confirmacao(
            tx,
            cena.chave,
            id_,
            selo=cena.selo,
            referencias=cena.referencias,
            agora=cena.cena.kernel.agora(),
            portas=portas,
        )
    assert r.atual().estado is E.RASCUNHO and cena.esperando() == (id_,)


def test_sem_nome_cadastral_o_link_nao_sai(cena: CenaDoLink, engine_paralelo: Engine) -> None:
    sem_nome = CenaDoLink(type(cena.cena).nova(engine_paralelo))
    recusa = sem_nome.enviar(sem_nome.rascunho())
    assert isinstance(recusa, api.LinkNegado)
    assert recusa.motivo is api.MotivoDoLinkNegado.CONFIGURACAO_AUSENTE


def test_pagina_traz_o_nome_pronto_e_nada_do_cliente(cena: CenaDoLink) -> None:
    r, link = cena.com_pix()
    [linha] = cena.linhas("pagina")
    assert linha.conteudo["recebedor"] == NOME_CADASTRAL
    escrito = str(linha.conteudo)
    revisao = cena.cena.kernel.consulta.revisao(cena.loja, r.pedido)
    assert revisao is not None
    for proibido in (cena.cliente, revisao.destino, r.pedido.id, EMAIL, link):
        assert proibido is not None and proibido not in escrito


# --- Ataque 5: limites ---------------------------------------------------------------------------


def test_limite_de_abertos_alerta_responde_e_nao_esconde_o_pix_de_quem_confirmou(
    cena: CenaDoLink,
) -> None:
    _, primeiro = cena.com_pix(1)
    cena.cena.kernel.limitar(cliente=1)
    r = cena.rascunho(2)
    segundo = cena.link(r)
    cena.tocar(segundo)
    [recusa] = cena.atender()
    assert (recusa.resposta, recusa.motivo) == (R.NEGADO, M.LIMITE_DO_CLIENTE.value)
    assert cena.pagina(segundo).confirmacao == api.Retorno(
        resposta=R.NEGADO, motivo=M.LIMITE_DO_CLIENTE
    )
    assert "limite_do_cliente" in cena.alertas()
    pagamento = cena.pagina(primeiro).pagamento
    assert pagamento is not None and pagamento.pix


# --- Ataque 6: prazo, resposta e a página na mesma transação -------------------------------------


def test_pedido_vencido_nao_executa_alerta_e_apaga_o_email(cena: CenaDoLink) -> None:
    r = cena.rascunho()
    link = cena.link(r)
    cena.tocar(link)
    aberta = cena.ver(link)
    assert aberta is not None and aberta.esperando
    cena.cena.passar(timedelta(minutes=5))
    with cena.cena.abrir() as tx:
        assert api.ha_confirmacao_parada(tx, antes=cena.cena.kernel.agora())
    [vencido] = cena.atender()
    assert vencido.resposta is R.VENCIDO and r.atual().estado is E.RASCUNHO
    assert cena.alertas() == ["confirmacao_vencida"]
    assert cena.pagina(link).confirmacao == api.Retorno(resposta=R.VENCIDO)
    assert [x.selado for x in cena.linhas("confirmacao")] == [None]
    with cena.cena.abrir() as tx:
        assert not api.ha_confirmacao_parada(tx, antes=cena.cena.kernel.agora())
    assert cena.tocar(link) is T.REGISTRADO, "o cliente pode tocar de novo"


def test_queda_depois_de_confirmar_nao_vira_negado_nem_vencido(cena: CenaDoLink) -> None:
    """O pedido confirmado cuja resposta demorou além do prazo, e depois foi até cancelado."""
    r = cena.rascunho()
    link = cena.link(r)
    cena.tocar(link)
    comando = r.comando(
        A.CONFIRMAR, chave=api.chave_da_confirmacao(r.pedido, 1), origem=OrigemDoComando.LINK
    )
    aplicado(cena.cena.kernel.comandos.executar(comando))
    pagina = cena.pagina(link)
    assert pagina.confirmacao == api.Retorno(resposta=R.FEITO), "antes mesmo da resposta"
    cena.cena.kernel.revogar(cena.cena.kernel.cenario.cliente)
    cena.cena.passar(timedelta(minutes=6))
    [atendido] = cena.atender()
    assert atendido.resposta is R.FEITO
    assert cena.pagina(link).confirmacao == api.Retorno(resposta=R.FEITO)


def test_queda_antes_de_gravar_deixa_tudo_como_estava_e_a_volta_confirma(cena: CenaDoLink) -> None:
    r = cena.rascunho()
    link = cena.link(r)
    cena.tocar(link)
    [id_] = cena.esperando()
    with pytest.raises(KeyboardInterrupt), cena.cena.abrir() as tx:
        assert cena.atender_na(tx, id_).resposta is R.FEITO
        raise KeyboardInterrupt
    assert r.atual().estado is E.RASCUNHO and cena.pagina(link).confirmacao is None
    assert [x.resposta for x in cena.atender()] == [R.FEITO]


def test_pedido_cancelado_nunca_aparece_com_pix(cena: CenaDoLink) -> None:
    r, link = cena.com_pix()
    pagamento = cena.pagina(link).pagamento
    assert pagamento is not None and pagamento.pix
    aplicado(r.fazer(A.CANCELAR, ator=cena.cena.kernel.cenario.cliente))
    pagina = cena.pagina(link)
    assert pagina.estado is E.CANCELADO
    assert pagina.pagamento is None or pagina.pagamento.pix is None
    cena.cena.ciclos()
    pagina = cena.pagina(link)
    assert pagina.pagamento is None or pagina.pagamento.pix is None


def test_pix_some_no_cancelamento_mesmo_que_a_cobranca_ainda_diga_aberta(
    cena: CenaDoLink, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, link = cena.com_pix()
    aberto = cena.pagina(link).pagamento
    assert aberto is not None and aberto.pix
    monkeypatch.setattr(type(cena.cena.estado), "ler_pagamento", lambda *_: aberto)
    aplicado(r.fazer(A.CANCELAR))
    pagamento = cena.pagina(link).pagamento
    assert pagamento == api.PagamentoNaPagina(estado=api.EstadoDoPagamentoNaPagina.ENCERRADO)


def test_pix_some_no_instante_em_que_vence_sem_esperar_a_varredura(cena: CenaDoLink) -> None:
    _, link = cena.com_pix()
    aberto = cena.pagina(link).pagamento
    assert aberto is not None and aberto.expira_em is not None
    cena.cena.passar(aberto.expira_em - cena.cena.kernel.agora())
    pagamento = cena.pagina(link).pagamento
    assert pagamento == api.PagamentoNaPagina(estado=api.EstadoDoPagamentoNaPagina.ENCERRADO)


def test_pedido_com_a_hora_no_futuro_nao_espera_para_sempre(cena: CenaDoLink) -> None:
    r = cena.rascunho()
    link = cena.link(r)
    cena.cena.passar(timedelta(hours=1))
    with cena.cena.abrir() as tx:
        _forjar(tx, cena, link, revisao=1, versao=1)
    cena.cena.passar(-timedelta(hours=1))
    assert [x.resposta for x in cena.atender()] == [R.VENCIDO]
    assert r.atual().estado is E.RASCUNHO


def test_resposta_grava_uma_vez_so(cena: CenaDoLink) -> None:
    cena.confirmado()
    with pytest.raises(Exception, match="selado"), cena.cena.abrir() as tx:
        tx.execute(text("UPDATE core.kernel_confirmacao SET resposta = 'esperando'"))


def test_sem_politica_publicada_nao_ha_link_nem_espera_sem_prazo(cena: CenaDoLink) -> None:
    r = cena.rascunho()
    cena.tocar(cena.link(r))
    cena.politica = None
    [recusa] = cena.atender()
    assert (recusa.resposta, recusa.motivo) == (R.NEGADO, M.CONFIGURACAO_AUSENTE.value)
    assert cena.alertas() == ["politica_do_link_ausente"]
    sem_link = cena.enviar(r)
    assert isinstance(sem_link, api.LinkNegado)
    assert sem_link.motivo is api.MotivoDoLinkNegado.CONFIGURACAO_AUSENTE


# --- Ataque 7: endereço --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "envio", [EnvioDoDestino.ENFILEIRADO, EnvioDoDestino.RECUSADO, EnvioDoDestino.OUTRA_CONVERSA]
)
def test_entrega_so_confirma_com_o_endereco_mostrado_nesta_conversa(
    cena: CenaDoLink, envio: EnvioDoDestino
) -> None:
    r = cena.rascunho(mostrar=False)
    # O link vai primeiro: quem o abre antes de o endereço chegar não confirma.
    link = cena.link(r)
    cena.cena.kernel.mostrar_destino(r.pedido, 1, envio)
    cena.tocar(link)
    [recusa] = cena.atender()
    assert (recusa.resposta, recusa.motivo) == (R.NEGADO, M.DESTINO_NAO_MOSTRADO.value)
    cena.cena.kernel.mostrar_destino(r.pedido, 1)
    cena.tocar(link)
    assert [x.resposta for x in cena.atender()] == [R.FEITO]


def test_pagina_avisa_quando_o_destino_mudou(cena: CenaDoLink) -> None:
    r = cena.rascunho()
    link = cena.link(r)
    assert not cena.pagina(link).destino_mudou
    cena.cena.kernel.comandos.revisar(
        r.pedir("rev-2", versao_esperada=1, modalidade=ModalidadeDoPedido.RETIRADA, destino=None)
    )
    pagina = cena.pagina(link)
    assert pagina.destino_mudou and pagina.modalidade is ModalidadeDoPedido.RETIRADA


# --- A página acompanha o pedido e a cobrança ----------------------------------------------------


def test_pagina_segue_do_rascunho_ao_pago(cena: CenaDoLink) -> None:
    e = api.EstadoDoPagamentoNaPagina
    r = cena.rascunho()
    link = cena.link(r)
    pagina = cena.pagina(link)
    assert (pagina.estado, pagina.pagamento, pagina.confirmacao) == (E.RASCUNHO, None, None)
    assert pagina.total == r.total() and [x.quantidade for x in pagina.linhas] == [2, 1]
    cena.tocar(link)
    cena.atender()
    assert cena.pagina(link).estado is E.AGUARDANDO_ACEITE
    aplicado(r.fazer(A.ACEITAR))
    pagamento = cena.pagina(link).pagamento
    assert pagamento is not None and (pagamento.estado, pagamento.pix) == (e.PREPARANDO, None)
    cena.cena.ciclos()
    pagamento = cena.pagina(link).pagamento
    assert pagamento is not None and pagamento.estado is e.ABERTO and pagamento.pix
    cena.cena.falso.pagar(cena.cena.cobranca(r).id_externo)
    cena.cena.ciclos()
    pagina = cena.pagina(link)
    assert pagina.estado is E.PAGO and pagina.pagamento is not None
    assert (pagina.pagamento.estado, pagina.pagamento.pix) == (e.PAGO, None)


# --- O que a página alcança ----------------------------------------------------------------------


@pytest.fixture
def tabelas_tocadas(cena: CenaDoLink) -> Iterator[set[str]]:
    tocadas: set[str] = set()

    def anotar(conexao: object, cursor: object, sql: str, *resto: object) -> None:
        tocadas.update(re.findall(r"core\.([a-z_]+)", sql))

    event.listen(cena.cena.kernel.engine, "before_cursor_execute", anotar)
    yield tocadas
    event.remove(cena.cena.kernel.engine, "before_cursor_execute", anotar)


def test_funcoes_da_pagina_so_tocam_as_duas_tabelas_dela(
    cena: CenaDoLink, tabelas_tocadas: set[str]
) -> None:
    link = cena.link(cena.rascunho())
    tabelas_tocadas.clear()
    assert cena.ver(link) is not None
    assert cena.tocar(link) is T.REGISTRADO
    assert tabelas_tocadas == {"kernel_pagina", "kernel_confirmacao"}


def test_abrir_a_pagina_nao_confirma(cena: CenaDoLink) -> None:
    r = cena.rascunho()
    link = cena.link(r)
    for _ in range(3):
        cena.ver(link)
    assert cena.esperando() == () and r.atual().estado is E.RASCUNHO
