"""Aceites da página pública de pagamento (C2.11), contra Postgres e pelo HTTP.

O pedido é o do kernel de verdade, que sempre exige o endereço mostrado. Se um teste daqui usar o
fake do pedido, `core/kernel/tests/test_link_regras.py` cobra `exigir_destino_mostrado()`.
"""

from __future__ import annotations

import html
from datetime import timedelta

import pytest
from sqlalchemy import Engine

from bootstrap.pagina.tela import NEGADAS, tempo_restante
from bootstrap.tests.apoio_pagina import Site
from contracts.fakes.pedido import Roteiro
from contracts.pedido import AcaoDoPedido, EstadoDoPedido, ModalidadeDoPedido, MotivoDaNegativa
from contracts.provedor import OperacaoRecusada
from core.kernel.tests.apoio_link import NOME_CADASTRAL, CenaDoLink
from core.kernel.tests.apoio_pagamentos import EMAIL, aplicado

pytestmark = pytest.mark.banco

A, E, M = AcaoDoPedido, EstadoDoPedido, MotivoDaNegativa
BOTAO = "Confirmar e pagar"
ATUALIZA = 'http-equiv="refresh"'


@pytest.fixture
def cena(engine_paralelo: Engine) -> CenaDoLink:
    return CenaDoLink.nova(engine_paralelo)


@pytest.fixture
def site(cena: CenaDoLink, engine_pagina: Engine) -> Site:
    return Site(cena, engine_pagina)


def _ver(site: Site, link: str) -> str:
    resposta = site.abrir(link)
    assert resposta.status == 200
    return html.unescape(resposta.texto)


def _pagar(cena: CenaDoLink, r: Roteiro, centavos: int | None = None) -> None:
    cena.cena.falso.pagar(cena.cena.cobranca(r).id_externo, centavos)
    cena.cena.ciclos()


# --- Abrir não confirma nem cobra ----------------------------------------------------------------


@pytest.mark.parametrize("metodo", ["GET", "HEAD"])
@pytest.mark.parametrize("agente", ["WhatsApp/2.24", "facebookexternalhit/1.1", "Mozilla/5.0"])
def test_abrir_o_link_nao_confirma_nem_cobra(
    cena: CenaDoLink, site: Site, metodo: str, agente: str
) -> None:
    r = cena.rascunho()
    link = cena.link(r)
    for _ in range(3):
        visto = site.pedir(metodo, f"/p/{link}", cabecalhos=[("User-Agent", agente)])
        assert visto.status == 200
    cena.atender()
    cena.cena.ciclos()
    assert cena.linhas("confirmacao") == [] and r.atual().estado is E.RASCUNHO
    assert cena.cena.falso.cobrancas_criadas() == 0


# --- Nada do cliente -----------------------------------------------------------------------------


def test_pagina_nao_mostra_nada_do_cliente(cena: CenaDoLink, site: Site) -> None:
    cena.cena.kernel.exigir_email()
    r = cena.rascunho()
    link = cena.link(r)
    vistas = [_ver(site, link)]
    site.tocar(link, {"revisao": "1", "versao": "1", "email": EMAIL})
    vistas.append(_ver(site, link))
    cena.atender()
    vistas.append(_ver(site, link))
    aplicado(r.fazer(A.ACEITAR))
    cena.cena.ciclos()
    vistas.append(_ver(site, link))
    _pagar(cena, r)
    vistas.append(_ver(site, link))
    assert "Pagamento recebido" in vistas[-1]
    c = cena.cena.kernel.cenario
    do_cliente = [c.cliente.id, c.destino, r.pedido.id, EMAIL, cena.conta, "endereco cadastrado"]
    assert [d for d in do_cliente for v in vistas if d in v] == []


# --- Cada situação aparece com o que fazer -------------------------------------------------------


def test_do_rascunho_ao_preparo(cena: CenaDoLink, site: Site) -> None:
    r = cena.rascunho()
    link = cena.link(r)
    texto = _ver(site, link)
    assert BOTAO in texto and "Nada é cobrado agora" in texto and NOME_CADASTRAL in texto
    assert "Entrega" in texto and ATUALIZA not in texto, "recarregar apagaria o que se digita"

    assert site.tocar(link).status == 303
    texto = _ver(site, link)
    assert "Estamos confirmando" in texto and "Não precisa tocar de novo" in texto
    assert BOTAO not in texto and ATUALIZA in texto

    cena.atender()
    texto = _ver(site, link)
    assert "Esperando a loja aceitar" in texto and "nada a pagar" in texto and ATUALIZA in texto

    aplicado(r.fazer(A.ACEITAR))
    texto = _ver(site, link)
    assert "Preparando o Pix" in texto and ATUALIZA in texto

    cena.cena.ciclos()
    pagamento = cena.pagina(link).pagamento
    assert pagamento is not None and pagamento.pix is not None
    texto = _ver(site, link)
    assert pagamento.pix in texto and "15 minutos" in texto and ATUALIZA in texto

    _pagar(cena, r)
    texto = _ver(site, link)
    assert "Pagamento recebido" in texto and pagamento.pix not in texto

    cena.cena.kernel.ler_cobranca(r.pedido, None)
    aplicado(r.fazer(A.INICIAR_PREPARO))
    assert "preparando seu pedido" in _ver(site, link)


def test_esperando_nunca_vira_vencido_pelo_relogio_da_pagina(cena: CenaDoLink, site: Site) -> None:
    link = cena.link(cena.rascunho())
    site.tocar(link)
    cena.cena.passar(timedelta(minutes=40))  # passou do prazo do toque e do pedido
    texto = _ver(site, link)
    assert "Estamos confirmando" in texto and "prazo" not in texto
    cena.atender()
    texto = _ver(site, link)
    assert "não foi concluída a tempo" in texto and "Nada foi cobrado" in texto and BOTAO in texto


def test_negado_diz_o_que_fazer_e_deixa_tentar_de_novo(cena: CenaDoLink, site: Site) -> None:
    r = cena.rascunho(mostrar=False)
    link = cena.link(r)
    site.tocar(link)
    cena.atender()
    texto = _ver(site, link)
    assert "Não deu para confirmar" in texto and "endereço" in texto and "conversa" in texto
    assert "Nada foi cobrado" in texto and BOTAO in texto
    r.mostrar_destino()
    site.tocar(link)
    cena.atender()
    assert "Esperando a loja aceitar" in _ver(site, link)


@pytest.mark.parametrize("motivo", list(M))
def test_toda_negativa_tem_o_que_fazer(motivo: MotivoDaNegativa) -> None:
    texto = NEGADAS[motivo]
    assert texto.endswith(".") and motivo.value not in texto


def test_falta_do_email_e_email_torto_pedem_de_novo_sem_repetir_o_que_se_digitou(
    cena: CenaDoLink, site: Site
) -> None:
    cena.cena.kernel.exigir_email()
    link = cena.link(cena.rascunho())
    assert "só" in _ver(site, link).split('name="email"')[0].rsplit("<label", 1)[1]
    for digitado in ("", "sem-arroba", "a@b@example.com", "a" * 300 + "@example.com"):
        resposta = site.tocar(link, {"revisao": "1", "versao": "1", "email": digitado})
        assert resposta.status == 422 and "e-mail" in resposta.texto and BOTAO in resposta.texto
        assert not digitado or digitado not in resposta.texto
        assert ATUALIZA not in resposta.texto
    assert cena.linhas("confirmacao") == []
    com_espaco = {"revisao": "1", "versao": "1", "email": f"  {EMAIL} "}
    assert site.tocar(link, com_espaco).status == 303


def test_email_que_a_pagina_nao_pediu_nao_se_guarda(cena: CenaDoLink, site: Site) -> None:
    r = cena.rascunho()
    link = cena.link(r)
    assert 'name="email"' not in _ver(site, link)
    assert site.tocar(link, {"revisao": "1", "versao": "1", "email": EMAIL}).status == 303
    cena.atender()
    assert r.atual().estado is E.AGUARDANDO_ACEITE
    assert cena.cena.kernel.email_gravado(r.pedido) is None


def test_cobranca_recusada_pelo_email_pede_outro(cena: CenaDoLink, site: Site) -> None:
    cena.cena.kernel.exigir_email()
    r, link = cena.confirmado()
    cena.cena.falso.recusar_email()
    aplicado(r.fazer(A.ACEITAR))
    cena.cena.ciclos()
    texto = _ver(site, link)
    assert "não aceitou o e-mail" in texto and "Nada foi cobrado" in texto
    versao = str(cena.pagina(link).versao)
    certo = {"revisao": "1", "versao": versao, "email": "outro@example.com"}
    assert site.tocar(link, certo | {"email": ""}).status == 422
    assert site.tocar(link, certo).status == 303
    assert "corrigindo" in _ver(site, link)
    cena.atender()
    cena.cena.ciclos()
    pagamento = cena.pagina(link).pagamento
    assert pagamento is not None and pagamento.pix and pagamento.pix in _ver(site, link)


def test_correcao_negada_diz_o_que_fazer(cena: CenaDoLink, site: Site) -> None:
    cena.cena.kernel.exigir_email()
    cena.cena.kernel.limitar(correcoes=0)
    r, link = cena.confirmado()
    cena.cena.falso.recusar_email()
    aplicado(r.fazer(A.ACEITAR))
    cena.cena.ciclos()
    versao = str(cena.pagina(link).versao)
    site.tocar(link, {"revisao": "1", "versao": versao, "email": "outro@example.com"})
    cena.atender()
    assert NEGADAS[M.LIMITE_DE_CORRECOES] in _ver(site, link)


def test_cobranca_recusada_por_outro_motivo_nao_pede_nada_a_quem_paga(
    cena: CenaDoLink, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    def recusar(pedido: object) -> object:
        raise OperacaoRecusada("credencial_invalida", definitiva=True)

    monkeypatch.setattr(cena.cena.falso.provedor, "cobrar", recusar)
    r, link = cena.confirmado()
    aplicado(r.fazer(A.ACEITAR))
    cena.cena.ciclos(3)
    texto = _ver(site, link)
    assert "Não há Pix para pagar agora" in texto and "conversa" in texto
    assert "<form" not in texto


def test_pix_vencido_some_e_diz_a_quem_pagou_para_esperar(cena: CenaDoLink, site: Site) -> None:
    _, link = cena.com_pix()
    pix = cena.pagina(link).pagamento
    assert pix is not None and pix.pix is not None
    cena.cena.passar(timedelta(minutes=16))
    texto = _ver(site, link)
    assert pix.pix not in texto and "Não há Pix para pagar agora" in texto
    assert "Se você já pagou" in texto


def test_pagamento_em_conferencia_pede_para_nao_pagar_de_novo(cena: CenaDoLink, site: Site) -> None:
    r, link = cena.com_pix()
    _pagar(cena, r, centavos=1)
    texto = _ver(site, link)
    assert "Pagamento em conferência" in texto and "Não pague de novo" in texto


def test_pago_que_o_pagador_contestou_deixa_de_aparecer_como_recebido(
    cena: CenaDoLink, site: Site
) -> None:
    r, link = cena.com_pix()
    _pagar(cena, r)
    assert "Pagamento recebido" in _ver(site, link)
    cena.cena.falso.contestar(cena.cena.cobranca(r).id_externo)
    cena.cena.passar(timedelta(minutes=16))
    cena.cena.ciclos(2)
    texto = _ver(site, link)
    assert "Pagamento recebido" not in texto and "Pagamento em conferência" in texto


@pytest.mark.parametrize(
    ("acao", "titulo"),
    [(A.RECUSAR, "não pôde aceitar"), (A.CANCELAR, "Pedido cancelado"), (A.EXPIRAR, "O prazo")],
)
def test_pedido_encerrado_antes_da_cobranca(
    cena: CenaDoLink, site: Site, acao: AcaoDoPedido, titulo: str
) -> None:
    r, link = cena.confirmado()
    if acao is A.EXPIRAR:
        cena.cena.passar(timedelta(minutes=11))
        assert "Esperando a loja aceitar" in _ver(site, link), "quem encerra é o servidor"
    aplicado(r.fazer(acao))
    texto = _ver(site, link)
    assert titulo in texto and "Não há nada a pagar" in texto and "conversa" in texto
    assert BOTAO not in texto and ATUALIZA not in texto


def test_pedido_encerrado_com_dinheiro_dentro_nao_diz_que_nao_ha_nada(
    cena: CenaDoLink, site: Site
) -> None:
    r, link = cena.com_pix()
    aplicado(r.fazer(A.CANCELAR))
    _pagar(cena, r)
    texto = _ver(site, link)
    assert "Pedido cancelado" in texto and "em conferência" in texto
    assert "Não há nada a pagar" not in texto and "Pagamento recebido" not in texto


def test_avisa_que_o_destino_mudou(cena: CenaDoLink, site: Site) -> None:
    r = cena.rascunho()
    link = cena.link(r)
    assert "mudou" not in _ver(site, link)
    cena.cena.kernel.comandos.revisar(
        r.pedir("rev-2", versao_esperada=1, modalidade=ModalidadeDoPedido.RETIRADA, destino=None)
    )
    texto = _ver(site, link)
    assert "mudou" in texto and "Retirada" in texto


@pytest.mark.parametrize(
    ("segundos", "texto"),
    [
        (0, "menos de 1 minuto"),
        (59, "menos de 1 minuto"),
        (60, "1 minuto"),
        (899, "14 minutos"),
        (3600, "1 hora"),
        (5460, "1 hora e 31 minutos"),
        (7200, "2 horas"),
    ],
)
def test_tempo_restante(segundos: int, texto: str) -> None:
    assert tempo_restante(timedelta(seconds=segundos)) == texto
