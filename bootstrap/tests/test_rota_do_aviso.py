"""A rota HTTP do aviso (C0.9; #46): teto do corpo antes da leitura, assinatura, cota, rota só de
consulta e nada do corpo nem da credencial em log ou traceback. Sem banco."""

from __future__ import annotations

import asyncio
import io
import logging
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer

from bootstrap.atendimento import saida
from bootstrap.atendimento.canais import CanalLigado, FilaDeAvisos
from bootstrap.atendimento.rota import RotaDoAviso, criar_app
from bootstrap.tests.apoio import CONTA_A, Instalacao
from connectors.chatwoot import MAX_AVISO_BYTES
from contracts.rotas import ContaDesconhecida, OrigemAutenticada, RotaResolvida

CAMINHO = "/avisos/chatwoot/instalacao-aaaa/canal-0001"


class Diretorio:
    """Consulta e cadastro no mesmo objeto, como o do plano de controle."""

    def __init__(self, *canais: CanalLigado) -> None:
        self.rotas = {c.origem: c for c in canais}
        self.falhar: str | None = None

    def resolver(self, origem: OrigemAutenticada) -> RotaResolvida | ContaDesconhecida:
        if self.falhar is not None:
            raise RuntimeError(self.falhar)
        canal = self.rotas.get(origem)
        if canal is None:
            return ContaDesconhecida(origem=origem)
        return RotaResolvida(
            origem=origem,
            tenant_id=canal.canal.tenant_id,
            canal=canal.canal,
            celula="celula-0001",
            vinculo="vinculo-0001",
            geracao=1,
        )

    def vincular(self, *args: Any) -> None:
        raise AssertionError("a rota não cadastra vínculos")


class Montagem:
    def __init__(self, **opcoes: Any) -> None:
        self.instalacao = Instalacao(CONTA_A, "aaaa", 3001)
        self.canal = self.instalacao.ligar()
        self.diretorio = Diretorio(self.canal)
        self.fila = FilaDeAvisos()
        self.rota = RotaDoAviso([self.canal], self.diretorio, self.fila, **opcoes)

    def pedir(self, *pedidos: tuple[str, dict[str, str], bytes]) -> list[int]:
        async def rodar() -> list[int]:
            async with TestClient(TestServer(criar_app(self.rota))) as cliente:
                status = []
                for caminho, cabecalhos, corpo in pedidos:
                    resposta = await cliente.post(caminho, headers=cabecalhos, data=corpo)
                    status.append(resposta.status)
                return status

        return asyncio.run(rodar())


def test_aviso_assinado_pede_a_leitura_uma_vez() -> None:
    m = Montagem()
    cabecalhos, corpo = m.instalacao.aviso()

    assert m.pedir((CAMINHO, cabecalhos, corpo), (CAMINHO, cabecalhos, corpo)) == [200, 200]

    assert [c.id for c in m.fila.tirar(CONTA_A)] == ["1"]
    assert m.rota.contagem["aceito"] == 2


def test_corpo_acima_do_teto_nao_e_interpretado() -> None:
    m = Montagem()
    cabecalhos, _ = m.instalacao.aviso()

    assert m.pedir((CAMINHO, cabecalhos, b"x" * (MAX_AVISO_BYTES + 1))) == [413]

    assert m.fila.tirar(CONTA_A) == []


def test_assinatura_errada_e_instalacao_desconhecida_sao_recusadas() -> None:
    m = Montagem()
    outra = Instalacao(CONTA_A, "bbbb", 3002)
    cabecalhos, corpo = outra.aviso()

    status = m.pedir(
        (CAMINHO, cabecalhos, corpo),
        ("/avisos/chatwoot/instalacao-zzzz/canal-0001", cabecalhos, corpo),
        (CAMINHO, {}, corpo),
    )

    assert status == [401, 404, 401]
    assert m.fila.tirar(CONTA_A) == []
    assert m.rota.contagem["assinatura-invalida"] == 1
    assert m.rota.contagem["sem-assinatura"] == 1


def test_cota_por_canal() -> None:
    m = Montagem(avisos_por_minuto=2)
    cabecalhos, corpo = m.instalacao.aviso()

    assert m.pedir(*[(CAMINHO, cabecalhos, corpo)] * 3) == [200, 200, 429]


def test_rota_sem_vinculo_nao_pede_leitura() -> None:
    m = Montagem()
    m.diretorio.rotas.clear()
    cabecalhos, corpo = m.instalacao.aviso()

    assert m.pedir((CAMINHO, cabecalhos, corpo)) == [503]
    assert m.fila.tirar(CONTA_A) == []


def test_a_rota_so_consulta_o_diretorio() -> None:
    m = Montagem()
    assert not hasattr(m.rota.rotas, "vincular")


def test_pedido_malformado_nao_leva_cabecalho_a_log(caplog: pytest.LogCaptureFixture) -> None:
    m = Montagem()

    async def rodar() -> bytes:
        async with TestServer(criar_app(m.rota)) as servidor:
            leitor, escritor = await asyncio.open_connection(servidor.host, servidor.port)
            escritor.write(
                f"POST {CAMINHO} HTTP/1.1\r\n"
                "Host: localhost\r\n"
                "X-Segredo: segredo-ficticio-no-cabecalho\x00\r\n\r\n".encode()
            )
            await escritor.drain()
            resposta = await asyncio.wait_for(leitor.read(200), 5)
            escritor.close()
            return resposta

    escrito = io.StringIO()
    destino = saida.manipulador(escrito)
    logging.getLogger().addHandler(destino)
    try:
        with caplog.at_level(logging.DEBUG):
            assert b"400" in asyncio.run(rodar())
    finally:
        logging.getLogger().removeHandler(destino)

    assert "a biblioteca registrou um evento" in escrito.getvalue()
    assert "segredo-ficticio-no-cabecalho" not in escrito.getvalue()


def test_erro_interno_nao_leva_corpo_nem_credencial_a_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    m = Montagem()
    cabecalhos, corpo = m.instalacao.aviso()
    m.diretorio.falhar = f"{corpo.decode()} {m.instalacao.segredo_do_aviso} token-ficticio"

    with caplog.at_level(logging.DEBUG):
        assert m.pedir((CAMINHO, cabecalhos, corpo)) == [500]

    registrado = "\n".join(
        f"{r.getMessage()} {r.exc_text or ''} {r.exc_info or ''}" for r in caplog.records
    )
    assert "message_created" not in registrado
    assert m.instalacao.segredo_do_aviso not in registrado
    assert "token-ficticio" not in registrado


def test_aviso_sem_assinatura_nao_gasta_a_cota_de_quem_assina() -> None:
    m = Montagem(avisos_por_minuto=1)
    cabecalhos, corpo = m.instalacao.aviso()
    sem_assinatura: tuple[str, dict[str, str], bytes] = (CAMINHO, {}, corpo)
    assinado = (CAMINHO, cabecalhos, corpo)

    status = m.pedir(sem_assinatura, sem_assinatura, sem_assinatura, assinado, assinado)

    assert status == [401, 401, 401, 200, 429]


def test_corpo_que_nunca_termina_e_cortado() -> None:
    m = Montagem(segundos_para_o_corpo=0.2)

    async def rodar() -> bytes:
        async with TestServer(criar_app(m.rota)) as servidor:
            leitor, escritor = await asyncio.open_connection(servidor.host, servidor.port)
            escritor.write(
                f"POST {CAMINHO} HTTP/1.1\r\nHost: localhost\r\n"
                "Content-Length: 100\r\n\r\nso um pedaco".encode()
            )
            await escritor.drain()
            resposta = await asyncio.wait_for(leitor.read(200), 5)
            escritor.close()
            return resposta

    assert b" 408 " in asyncio.run(rodar())
