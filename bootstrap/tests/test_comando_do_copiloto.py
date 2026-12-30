"""`publicar-copiloto`: a simulação que uma pessoa aprova e as recusas antes de gastar."""

from __future__ import annotations

import inspect
import io
import json
import logging
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from bootstrap.atendimento import __main__ as comandos
from bootstrap.atendimento import configuracao as arquivo_de_contas
from bootstrap.atendimento import saida, servir, simulacao
from bootstrap.atendimento.avaliacao import Caso
from bootstrap.atendimento.publicacao import (
    MENSAGENS,
    Motivo,
    PublicacaoRecusada,
    carregar_pedido,
)
from bootstrap.atendimento.simulacao import carregar_roteiro
from bootstrap.tests import test_copiloto as aceite
from bootstrap.tests.apoio import Instalacao
from bootstrap.tests.gravacao import Gravacao
from contracts.fakes.provedor_de_modelo import PROPOSTA_FICTICIA, ProvedorFalso
from contracts.provedor_de_modelo import (
    CodigoDaFalhaDoModelo,
    FalhaDoModelo,
    PedidoAoModelo,
    ProvedorDeModelo,
    RespostaDoModelo,
)
from core.base.api import transacao
from core.configuracao import api as configuracao
from core.conversas.tests.apoio import A, linhas

EXEMPLOS = Path(__file__).parents[1] / "atendimento"
FALA = "Quanto custa a torta grande?"

cenario = aceite.cenario


@pytest.fixture
def escrito() -> Iterator[io.StringIO]:
    fluxo = io.StringIO()
    manipulador = saida.manipulador(fluxo)
    raiz = logging.getLogger()
    nivel = raiz.level
    raiz.addHandler(manipulador)
    raiz.setLevel(logging.INFO)
    yield fluxo
    raiz.removeHandler(manipulador)
    raiz.setLevel(nivel)


class _Modelo(ProvedorFalso):
    """Na simulação, propõe sempre o mesmo; `fora` é o provedor que não responde."""

    fora = False

    def completar(self, pedido: PedidoAoModelo) -> RespostaDoModelo:
        if self.fora:
            raise FalhaDoModelo(CodigoDaFalhaDoModelo.INDISPONIVEL)
        return super().completar(pedido)


def _gravado(caso: Caso) -> ProvedorDeModelo:
    return Gravacao(caso.boa)


class Comando:
    def __init__(
        self, cenario: aceite.Cenario, pasta: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.cenario = cenario
        self.modelo = _Modelo(PROPOSTA_FICTICIA)
        self.pasta = pasta
        dados = Instalacao(A, "aaaa", 3000).configuracao().model_dump(mode="json")
        dados["copiloto"] = {
            "marca": cenario.escopo.marca.id,
            "loja": cenario.escopo.loja.id,
            "bot": str(cenario.bot),
            "pack": "restaurante",
            "provedor": "anthropic",
            "regiao": "global",
            "retencao_em_dias": 30,
            "chave_ref": "env:MODELO",
            "esforco": "low",
            "fracao_sem_sugestao": 0,
        }
        self.contas = dados
        (pasta / "roteiro.txt").write_text(f"{FALA}\n\n", encoding="utf-8")
        monkeypatch.setattr(arquivo_de_contas, "build_anthropic", lambda *_, **__: self.modelo)
        monkeypatch.setattr(servir, "_engine_dos_comandos", lambda _: cenario.engine)

    def rodar(
        self,
        resposta: str | None = "aprovo",
        *,
        pessoa: bool = True,
        pedido: Path = EXEMPLOS / "copiloto.exemplo.json",
        canal: str | None = None,
        autor: str = "operador-0001",
    ) -> list[str]:
        """Devolve o que foi perguntado à pessoa."""
        contas = self.pasta / "contas.json"
        contas.write_text(
            json.dumps({"celula": "local", "contas": [self.contas]}), encoding="utf-8"
        )
        perguntas: list[str] = []

        def perguntar() -> str:
            perguntas.append("aprovar?")
            if resposta is None:
                raise EOFError
            return resposta

        servir.publicar_configuracao_do_copiloto(
            {"FIZZIT_ATENDIMENTO_CONFIG": str(contas), "MODELO": "chave-ficticia-do-modelo"},
            conta=A,
            canal=canal,
            arquivo=pedido,
            roteiro=self.pasta / "roteiro.txt",
            autor=autor,
            ha_pessoa=lambda: pessoa,
            perguntar=perguntar,
            provedor_dos_evals=_gravado,
        )
        return perguntas

    def vigente(self) -> configuracao.ConfiguracaoPublicada:
        with transacao(self.cenario.engine, A, somente_leitura=True) as tx:
            publicada = configuracao.obter(tx, self.cenario.escopo)
        assert publicada is not None
        return publicada

    def recusa(self, resposta: str | None = "aprovo", **opcoes: Any) -> Motivo:
        antes = self.vigente().versao
        with pytest.raises(PublicacaoRecusada) as erro:
            self.rodar(resposta, **opcoes)
        assert self.vigente().versao == antes
        return erro.value.codigo


@pytest.fixture
def comando(cenario: aceite.Cenario, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Comando:
    return Comando(cenario, tmp_path, monkeypatch)


def _sem_ensaio(cenario: aceite.Cenario) -> list[str]:
    return linhas(cenario.admin, "configuracao_")


@pytest.mark.banco
def test_pessoa_le_a_simulacao_e_aprova(comando: Comando, escrito: io.StringIO) -> None:
    assert comando.rodar() == ["aprovar?"]
    publicada = comando.vigente()
    assert publicada.versao == 2
    assert publicada.autor.id == "operador-0001"
    assert publicada.conteudo.instrucoes.endswith(
        carregar_pedido(EXEMPLOS / "copiloto.exemplo.json").instrucoes_adicionais
    )
    texto = escrito.getvalue()
    assert f"cliente: {FALA}" in texto and "sugestão: " in texto
    assert "versão 2 publicada" in texto and "crachá" not in texto


@pytest.mark.banco
def test_bot_sem_cracha_publica_e_avisa(comando: Comando, escrito: io.StringIO) -> None:
    comando.contas["copiloto"]["bot"] = str(uuid.uuid4())
    comando.rodar()
    assert "o bot não tem crachá" in escrito.getvalue()


@pytest.mark.banco
def test_pessoa_reprova_a_simulacao(comando: Comando) -> None:
    assert comando.recusa("reprovo") is Motivo.SIMULACAO_REPROVADA


@pytest.mark.banco
@pytest.mark.parametrize("resposta", ["", "sim", None], ids=["enter", "outra", "entrada-fechada"])
def test_sem_resposta_clara_nao_ha_veredito_da_simulacao(
    comando: Comando, resposta: str | None
) -> None:
    assert comando.recusa(resposta) is Motivo.SEM_APROVACAO_DA_PESSOA
    gravados = [linha for linha in _sem_ensaio(comando.cenario) if ",simulacao," in linha]
    assert len(gravados) == 1  # só o da publicação que o cenário já traz


@pytest.mark.banco
def test_modelo_fora_na_simulacao_nao_pergunta_nem_publica(comando: Comando) -> None:
    comando.modelo.fora = True
    assert comando.recusa() is Motivo.SEM_VEREDITO


@pytest.mark.banco
def test_sem_terminal_recusa_antes_de_tudo(comando: Comando) -> None:
    antes = _sem_ensaio(comando.cenario)
    assert comando.recusa(pessoa=False) is Motivo.SEM_TERMINAL
    assert _sem_ensaio(comando.cenario) == antes and comando.modelo.pedidos == []


@pytest.mark.banco
def test_recusas_antes_de_chamar_o_modelo(comando: Comando, tmp_path: Path) -> None:
    antes = _sem_ensaio(comando.cenario)
    errado = tmp_path / "pedido.json"
    dados = json.loads((EXEMPLOS / "copiloto.exemplo.json").read_text(encoding="utf-8"))
    errado.write_text(json.dumps({**dados, "modelo": "claude-haiku-4-5"}), encoding="utf-8")
    assert comando.recusa(pedido=errado) is Motivo.CONFIGURACAO_INVALIDA
    assert comando.recusa(pedido=tmp_path / "nao-existe.json") is Motivo.CONFIGURACAO_INVALIDA
    assert comando.recusa(canal="outro-canal") is Motivo.CANAL
    assert comando.recusa(autor="operador@example.com") is Motivo.AUTOR_INVALIDO
    (tmp_path / "roteiro.txt").write_text("\n", encoding="utf-8")
    assert comando.recusa() is Motivo.ROTEIRO_INVALIDO
    (tmp_path / "roteiro.txt").write_text(f"{FALA}\n", encoding="utf-8")
    comando.contas["copiloto"]["loja"] = str(uuid.uuid4())
    assert comando.recusa() is Motivo.SEM_CATALOGO
    assert _sem_ensaio(comando.cenario) == antes and comando.modelo.pedidos == []


@pytest.mark.banco
def test_prazo_maior_que_o_do_atendimento_nao_vale_na_simulacao(
    comando: Comando, tmp_path: Path
) -> None:
    pedido = tmp_path / "pedido.json"
    dados = json.loads((EXEMPLOS / "copiloto.exemplo.json").read_text(encoding="utf-8"))
    pedido.write_text(json.dumps({**dados, "prazo_em_segundos": 120}), encoding="utf-8-sig")
    comando.rodar(pedido=pedido)
    assert comando.modelo.pedidos
    assert all(p.prazo_em_segundos <= 40 for p in comando.modelo.pedidos)


@pytest.mark.parametrize("plataforma", ["win32", "linux"])
def test_o_que_foi_digitado_antes_da_pergunta_nao_aprova(
    plataforma: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    digitado = list("aprovo")
    terminais = {
        "msvcrt": SimpleNamespace(kbhit=lambda: bool(digitado), getwch=lambda: digitado.pop(0)),
        "termios": SimpleNamespace(TCIFLUSH=0, tcflush=lambda *_: digitado.clear()),
    }
    for nome, falso in terminais.items():
        monkeypatch.setitem(sys.modules, nome, falso)
    monkeypatch.setattr(sys, "platform", plataforma)
    monkeypatch.setattr("builtins.input", lambda: "".join(digitado))
    assert simulacao.perguntar_no_terminal() == ""


def test_o_comando_pergunta_descartando_o_que_ja_foi_digitado() -> None:
    parametros = inspect.signature(servir.publicar_configuracao_do_copiloto).parameters
    assert parametros["perguntar"].default is simulacao.perguntar_no_terminal


@pytest.mark.parametrize(
    "autor", ["5511999990000", "55-11-99999-0000", "4111111111111111", "cliente@example.com"]
)
def test_autor_com_telefone_cartao_ou_email_e_recusado(autor: str) -> None:
    with pytest.raises(ValueError):
        servir._autor_da_publicacao(autor)


@pytest.mark.parametrize("autor", ["operador-0001", "12345678-1234-4234-8234-123456789012"])
def test_autor_opaco_ou_uuid_passa(autor: str) -> None:
    assert servir._autor_da_publicacao(autor).id == autor


def test_sequencia_de_controle_nao_chega_ao_terminal(escrito: io.StringIO) -> None:
    saida.simulacao_sugestao(1, 1, "oi\x1b[2K", "a torta\x1b[1A custa isso")
    assert "\x1b" not in escrito.getvalue()
    assert "a torta\\x1b[1A custa isso" in escrito.getvalue()


def test_roteiro_com_numero_de_cartao_e_recusado(tmp_path: Path) -> None:
    roteiro = tmp_path / "roteiro.txt"
    roteiro.write_text("meu cartão é 4111 1111 1111 1111\n", encoding="utf-8")
    with pytest.raises(ValueError, match="cartão"):
        carregar_roteiro(roteiro)


def test_os_exemplos_do_repositorio_carregam() -> None:
    assert carregar_pedido(EXEMPLOS / "copiloto.exemplo.json").informacoes
    assert len(carregar_roteiro(EXEMPLOS / "roteiro.exemplo.txt")) == 4


def test_toda_recusa_tem_mensagem() -> None:
    assert set(MENSAGENS) == set(Motivo)


def test_o_subcomando_leva_os_argumentos_e_mostra_a_recusa(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vistos: dict[str, Any] = {}

    def recusar(ambiente: object, **opcoes: Any) -> None:
        vistos.update(opcoes)
        raise PublicacaoRecusada(Motivo.SEM_TERMINAL)

    monkeypatch.setattr(comandos, "publicar_configuracao_do_copiloto", recusar)
    monkeypatch.setattr(saida, "instalar", lambda: None)
    argumentos = "publicar-copiloto --conta c --configuracao a.json --roteiro r.txt --autor op"
    with pytest.raises(SystemExit) as erro:
        comandos.main(argumentos.split())
    assert erro.value.code == MENSAGENS[Motivo.SEM_TERMINAL]
    assert vistos == {
        "conta": "c",
        "canal": None,
        "arquivo": Path("a.json"),
        "roteiro": Path("r.txt"),
        "autor": "op",
    }
