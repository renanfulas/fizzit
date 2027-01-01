"""`inbox_id` que aponta para outra caixa acessível não pode calar o canal sem alerta (critério 6).

Os avisos da caixa certa viram `ignorado` com 200, a varredura lê a caixa errada e nada falha.
"""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest
from aiohttp.test_utils import TestClient, TestServer
from pydantic import ValidationError

from bootstrap.atendimento import ciclo, servir
from bootstrap.atendimento.alertas import VigiaDasFalhas
from bootstrap.atendimento.canais import CanalLigado, FilaDeAvisos
from bootstrap.atendimento.configuracao import (
    ContaNoAtendimento,
    ligar_canal,
    segredos_da_conta,
)
from bootstrap.atendimento.marcas import MarcasEmMemoria
from bootstrap.atendimento.rota import RotaDoAviso, criar_app
from bootstrap.tests.apoio import (
    CONTA_A,
    NOME_DA_CAIXA,
    Cenario,
    Fabrica,
    Instalacao,
    Relogio,
)
from bootstrap.tests.test_rota_do_aviso import CAMINHO, Diretorio
from connectors.chatwoot.tests.simulado import CAIXA, OUTRA_CAIXA
from core.efeitos import api as efeitos

ALERTA = ("atendimento", "caixa_divergente")
NAO_CONFERIDA = ("atendimento", "caixa_nao_conferida")
AMBIENTE = {
    "TOKEN": "token-ficticio",
    "MARCADOR": "chave-ficticia-do-marcador-aaaa-0000",
    "AVISO": "segredo-ficticio-do-aviso-aaaa",
}


def _avisar(c: Cenario, rota: RotaDoAviso) -> int:
    cabecalhos, corpo = c.a.aviso()

    async def rodar() -> int:
        async with TestClient(TestServer(criar_app(rota))) as cliente:
            resposta = await cliente.post(CAMINHO, headers=cabecalhos, data=corpo)
            return resposta.status

    return asyncio.run(rodar())


def _rota(canal: CanalLigado) -> RotaDoAviso:
    return RotaDoAviso([canal], Diretorio(canal), FilaDeAvisos())


def _vigiar(c: Cenario, rota: RotaDoAviso) -> None:
    """A vigia do processo, como o `servir` a roda, e a entrega do que ela gravou."""
    montagem = SimpleNamespace(
        atendimento=c.atendimento,
        falhas=VigiaDasFalhas(c.alertas.append),
        diretorio=SimpleNamespace(recarregar=lambda: None),
        rota=rota,
    )
    servir.passo_da_vigia(cast(servir.Montagem, montagem), CONTA_A)
    c.atendimento.entregar_alertas(CONTA_A)


@pytest.mark.banco
def test_inbox_id_de_outra_caixa_alerta(cenario: Fabrica) -> None:
    c = cenario()
    c.a.inbox_id = OUTRA_CAIXA  # o erro de quem configurou: a caixa do site, não a do WhatsApp
    c.atendimento = c.novo_atendimento()
    rota = _rota(c.a.ligar())
    c.a.cliente_escreve()  # na caixa certa

    assert _avisar(c, rota) == 200
    assert rota.contagem == {"ignorado": 1}
    for _ in range(3):
        c.volta(CONTA_A)
    assert c.a.enviadas == []  # ninguém respondeu ao cliente

    _vigiar(c, rota)

    assert c.motivos() == [ALERTA]

    _vigiar(c, rota)
    assert c.motivos() == [ALERTA]  # não repete a cada volta

    c.relogio.avancar(timedelta(hours=1, minutes=1))
    _vigiar(c, rota)
    assert c.motivos().count(ALERTA) == 2  # enquanto durar, volta a avisar


@pytest.mark.banco
def test_caixa_certa_nao_alerta(cenario: Fabrica) -> None:
    c = cenario()
    c.a.cliente_escreve()
    c.volta(CONTA_A)

    _vigiar(c, _rota(c.a.ligar()))

    assert ALERTA not in c.motivos()
    assert len(c.a.enviadas) == 1


@pytest.mark.banco
@pytest.mark.parametrize("falha", ["http-403", "sem-nome", "em-branco"])
def test_caixa_que_nao_se_confere_por_5_min_alerta(cenario: Fabrica, falha: str) -> None:
    """A lista de conversas responde e a consulta da caixa não: a varredura segue saudável."""
    c = cenario()
    if falha == "http-403":
        c.a.erro_na_caixa = 403
    else:
        c.a.nomes_das_caixas[CAIXA] = cast(str, None) if falha == "sem-nome" else "   "
    c.atendimento = c.novo_atendimento()
    rota = _rota(c.a.ligar())
    c.a.cliente_escreve()
    c.volta(CONTA_A)

    _vigiar(c, rota)
    assert c.motivos() == []  # uma falha só pode ser passageira

    c.relogio.avancar(timedelta(minutes=5))
    c.volta(CONTA_A)
    _vigiar(c, rota)

    assert c.motivos() == [NAO_CONFERIDA]  # sem acusar caixa errada


@pytest.mark.banco
def test_conferencia_que_volta_zera_a_contagem(cenario: Fabrica) -> None:
    c = cenario()
    rota = _rota(c.a.ligar())
    c.a.erro_na_caixa = 503
    c.atendimento = c.novo_atendimento()
    _vigiar(c, rota)

    c.a.erro_na_caixa = None
    _vigiar(c, rota)
    c.relogio.avancar(timedelta(minutes=5))
    c.a.erro_na_caixa = 503
    c.volta(CONTA_A)
    _vigiar(c, rota)

    assert NAO_CONFERIDA not in c.motivos()


@pytest.mark.parametrize(
    ("no_chatwoot", "confere"),
    [
        (NOME_DA_CAIXA, True),
        (f"  {NOME_DA_CAIXA} ", True),
        ("Chat do site", False),
        (NOME_DA_CAIXA.upper(), False),
    ],
)
def test_so_o_nome_declarado_confere(no_chatwoot: str | None, confere: bool) -> None:
    instalacao = Instalacao(CONTA_A, "aaaa", 3001)
    instalacao.nomes_das_caixas[CAIXA] = cast(str, no_chatwoot)

    assert instalacao.ligar().caixa.confere() is confere


def test_acento_decomposto_e_o_mesmo_nome() -> None:
    instalacao = Instalacao(CONTA_A, "aaaa", 3001)
    dados = instalacao.configuracao().model_dump() | {"nome_da_caixa": "Balc\u00e3o"}
    conta = ContaNoAtendimento.model_validate(dados)
    instalacao.nomes_das_caixas[CAIXA] = "Balca\u0303o"
    canal = ligar_canal(conta, segredos_da_conta(conta, AMBIENTE), abrir=instalacao.abrir_url)

    assert canal.caixa.confere()


@pytest.mark.parametrize("nome", [None, "", "   "])
def test_sem_o_nome_da_caixa_a_configuracao_nao_carrega(nome: str | None) -> None:
    dados = Instalacao(CONTA_A, "aaaa", 3001).configuracao().model_dump()
    del dados["nome_da_caixa"]
    if nome is not None:
        dados["nome_da_caixa"] = nome

    with pytest.raises(ValidationError, match="nome_da_caixa"):
        ContaNoAtendimento.model_validate(dados)


@pytest.mark.parametrize(
    ("erro", "nome", "codigo"),
    [
        (403, NOME_DA_CAIXA, "http-403"),
        (None, None, "resposta-ilegivel"),
        (None, "", "resposta-ilegivel"),
        (None, "   ", "resposta-ilegivel"),
    ],
)
def test_sem_o_nome_alerta_nao_conferida_e_o_log_diz_o_codigo(
    erro: int | None,
    nome: str | None,
    codigo: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Sem banco: o alerta é anotado no lugar de gravado."""
    alertas: list[str] = []
    monkeypatch.setattr(ciclo, "transacao", lambda *_: nullcontext())
    monkeypatch.setattr(efeitos, "registrar_alerta", lambda _, **a: alertas.append(a["motivo"]))
    instalacao = Instalacao(CONTA_A, "aaaa", 3001)
    instalacao.erro_na_caixa = erro
    instalacao.nomes_das_caixas[CAIXA] = cast(str, nome)
    relogio = Relogio()
    atendimento = ciclo.Atendimento(
        MagicMock(),
        [instalacao.ligar()],
        chaves={CONTA_A: MagicMock()},
        coletor=lambda _: None,
        relogio=relogio,
        marcas=MarcasEmMemoria(),
    )

    atendimento.conferir_caixas(CONTA_A)
    assert alertas == []
    relogio.avancar(timedelta(minutes=5))
    atendimento.conferir_caixas(CONTA_A)

    assert alertas == ["caixa_nao_conferida"]
    assert f"FalhaDeLeitura ({codigo})" in caplog.text


def test_o_nome_recebido_nao_vai_ao_log(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(ciclo, "transacao", lambda *_: nullcontext())
    monkeypatch.setattr(efeitos, "registrar_alerta", lambda *_, **__: None)
    instalacao = Instalacao(CONTA_A, "aaaa", 3001)
    instalacao.nomes_das_caixas[CAIXA] = "Caixa do Cliente Teste"
    atendimento = ciclo.Atendimento(
        MagicMock(),
        [instalacao.ligar()],
        chaves={CONTA_A: MagicMock()},
        coletor=lambda _: None,
        relogio=Relogio(),
        marcas=MarcasEmMemoria(),
    )

    atendimento.conferir_caixas(CONTA_A)

    assert "não tem o nome declarado" in caplog.text
    assert "Cliente Teste" not in caplog.text
