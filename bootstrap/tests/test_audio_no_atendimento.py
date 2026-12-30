"""Aceites da C1.8 no atendimento: áudio do cliente em texto (ADR-138).

O serviço, o banco e o canal são os da C1.9; as duas portas do áudio são as falsas.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest

from bootstrap.atendimento import chamado
from bootstrap.atendimento.copiloto import LigacaoDoCopiloto, TranscricaoDoCanal
from bootstrap.tests import apoio
from bootstrap.tests.test_copiloto import Cenario as Publicacao
from bootstrap.tests.test_copiloto_no_atendimento import (
    CANAL,
    PERGUNTA,
    UM_TURNO,
    A,
    B,
    Copiloto,
    montar_copiloto,
)
from contracts.canal import CanalRef, ConversaNoCanal
from contracts.fakes.pack import PackFalso
from contracts.fakes.provedor_de_modelo import PROPOSTA_FICTICIA, ProvedorFalso
from contracts.fakes.transcricao import AUDIO_FICTICIO, BaixadorFalso, TranscritorFalso
from contracts.provedor_de_modelo import FalaDoCliente
from contracts.transcricao import (
    ArquivoDeAudio,
    CodigoDaFalhaDeMidia,
    CodigoDaFalhaDeTranscricao,
    Transcricao,
)
from core.base.api import transacao
from core.conversas import api as conversas
from core.kernel import api as kernel

pytestmark = pytest.mark.banco

type Achado = ArquivoDeAudio | CodigoDaFalhaDeMidia | None

CARTAO = "4111 1111 1111 1111"  # número de teste publicado


class Baixador(BaixadorFalso):
    """O da conversa 1 de um canal, com os anexos que o cliente manda no teste."""

    def __init__(self, canal: CanalRef) -> None:
        super().__init__({}, conversa=ConversaNoCanal(canal=canal, id="1"))

    def anexar(self, midia: str, achado: Achado) -> None:
        self._anexos[midia] = achado


class TranscritorComMeio(TranscritorFalso):
    """Roda `durante` enquanto transcreve."""

    durante: Callable[[], Any] = staticmethod(lambda: None)

    def transcrever(self, audio: ArquivoDeAudio, *, prazo_em_segundos: float) -> Transcricao:
        self.durante()
        return super().transcrever(audio, prazo_em_segundos=prazo_em_segundos)


class Cena:
    def __init__(self, copiloto: Copiloto, transcritor: TranscritorFalso) -> None:
        self.c = copiloto
        self.baixador = Baixador(CANAL)
        self.transcritor = transcritor
        copiloto.transcricao = TranscricaoDoCanal(self.baixador, transcritor)
        copiloto.ligar()

    def manda(self, *anexos: Achado, texto: str = "") -> None:
        """Uma mensagem do cliente com os anexos, ainda sem passar pelo serviço."""
        anexar(self.c.servico.a, self.baixador, *anexos, texto=texto)

    def chegou(self, *anexos: Achado, texto: str = "") -> None:
        self.manda(*anexos, texto=texto)
        self.c.servico.volta(A)

    @property
    def falas(self) -> tuple[Any, ...]:
        return self.c.provedor.pedidos[0].mensagens

    def turnos(self) -> list[uuid.UUID]:
        linhas = self.c.servico.consulta("SELECT id FROM core.conversas_turno")
        return [uuid.UUID(str(linha[0])) for linha in linhas]

    def decisoes(self) -> list[kernel.DecisaoRegistrada]:
        servico = self.c.servico
        with transacao(servico.engine, A, somente_leitura=True) as tx:
            lidas = [
                kernel.ler_decisao(tx, servico.chaves[A], turno, agora=servico.relogio())
                for turno in self.turnos()
            ]
        return [lida for lida in lidas if lida is not None]


def anexar(
    instalacao: apoio.Instalacao, baixador: Baixador, *anexos: Achado, texto: str = ""
) -> None:
    chatwoot = instalacao.chatwoot
    if 1 not in chatwoot.conversas:
        chatwoot.abrir(1, hora=int(time.time()))
    mensagem = chatwoot.do_cliente(
        1,
        instalacao._agora_na_conversa(1),
        content=texto or None,
        attachments=[
            {"id": posicao, "file_type": "image" if achado is None else "audio"}
            for posicao, achado in enumerate(anexos, 1)
        ],
    )
    for posicao, achado in enumerate(anexos, 1):
        baixador.anexar(f"{mensagem['id']}-{posicao}", achado)


@pytest.fixture
def cena(cenario: apoio.Fabrica) -> Callable[..., Cena]:
    def montar(transcritor: TranscritorFalso, *roteiro: Any, **ligacao: Any) -> Cena:
        copiloto = montar_copiloto(cenario(), ProvedorFalso(*roteiro))
        feita = Cena(copiloto, transcritor)
        copiloto.ligar(**ligacao)
        return feita

    return montar


# --- O áudio vira sugestão -----------------------------------------------------------------------


def test_audio_vira_sugestao_e_a_fala_vai_marcada(cena: Callable[..., Cena]) -> None:
    c = cena(TranscritorFalso(PERGUNTA), *UM_TURNO)
    c.chegou(AUDIO_FICTICIO)
    [nota] = c.c.publicadas
    assert nota["private"] is True and "R$ 22,00" in nota["content"]
    assert c.falas == (FalaDoCliente(texto=PERGUNTA, transcrita=True),)
    [decisao] = c.decisoes()
    assert decisao.conteudo.mensagens[0] == c.falas[0]
    assert c.c.motivos() == []
    assert c.c.fatos.tipos() == ["conversa_atribuida", "sugestao_elegivel", "sugestao_exibida"]
    c.c.servico.volta(A)
    assert len(c.baixador.pedidos) == len(c.transcritor.pedidos) == 1


def test_texto_e_audios_seguem_a_ordem_das_mensagens(cena: Callable[..., Cena]) -> None:
    c = cena(TranscritorFalso("um", "dois", "três"), PROPOSTA_FICTICIA)
    c.manda(AUDIO_FICTICIO)
    c.manda(AUDIO_FICTICIO, AUDIO_FICTICIO, texto="junto")
    c.chegou(texto="depois")
    vistas = [(fala.texto, fala.transcrita) for fala in c.falas]
    assert vistas == [
        ("um", True),
        ("junto", False),
        ("dois", True),
        ("três", True),
        ("depois", False),
    ]


def test_a_transcricao_nao_retem_conexao_e_nao_deixa_texto_em_claro(
    cena: Callable[..., Cena], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    transcritor = TranscritorComMeio("fala-secreta-do-cliente")
    c = cena(transcritor, PROPOSTA_FICTICIA)
    vezes = []

    def usa_o_banco() -> None:  # o pool tem uma conexão só
        with transacao(c.c.servico.engine, A) as tx:
            vezes.append(tx)

    transcritor.durante = usa_o_banco
    c.chegou(AUDIO_FICTICIO)
    assert len(vezes) == 1 and len(c.c.publicadas) == 1
    assert "fala-secreta" not in caplog.text
    tabelas = c.c.servico.consulta("SELECT tablename FROM pg_tables WHERE schemaname = 'core'")
    for (tabela,) in tabelas:
        linhas = c.c.servico.consulta(f'SELECT t::text FROM core."{tabela}" t')
        assert "fala-secreta" not in str(linhas), tabela
        assert b"fala-secreta".hex() not in str(linhas), tabela


# --- Sem texto: chamado ao atendente e alerta ----------------------------------------------------


@pytest.mark.parametrize(
    ("anexos", "roteiro", "alerta"),
    [
        ((None,), (), "copiloto_pessoa"),
        ((AUDIO_FICTICIO, None), (), "copiloto_pessoa"),
        ((CodigoDaFalhaDeMidia.INDISPONIVEL,), (), "copiloto_pessoa"),
        ((CodigoDaFalhaDeMidia.RECUSADA,), (), "copiloto_parado"),
        ((AUDIO_FICTICIO,), (CodigoDaFalhaDeTranscricao.PRAZO_ESGOTADO,), "copiloto_pessoa"),
        ((AUDIO_FICTICIO,), (CodigoDaFalhaDeTranscricao.SEM_FALA,), "copiloto_pessoa"),
        ((AUDIO_FICTICIO,), (CodigoDaFalhaDeTranscricao.CREDENCIAL_RECUSADA,), "copiloto_parado"),
        ((AUDIO_FICTICIO,), (CodigoDaFalhaDeTranscricao.PEDIDO_RECUSADO,), "copiloto_parado"),
        ((AUDIO_FICTICIO,), (CodigoDaFalhaDeTranscricao.ARQUIVO_INVALIDO,), "copiloto_pessoa"),
        ((AUDIO_FICTICIO,), ("a" * 10_001,), "copiloto_pessoa"),
    ],
)
def test_sem_texto_chama_o_atendente_com_alerta_e_sem_modelo(
    cena: Callable[..., Cena], anexos: Any, roteiro: Any, alerta: str
) -> None:
    c = cena(TranscritorFalso(*roteiro))
    c.chegou(*anexos, texto="olha isso")
    [nota] = c.c.publicadas
    assert nota["private"] is True and nota["content"] == chamado.SEM_TEXTO
    assert c.c.motivos() == [alerta]
    assert c.c.provedor.pedidos == [] and c.decisoes() == []
    baixados = len(c.baixador.pedidos)
    c.c.servico.volta(A)
    assert len(c.turnos()) == 1 and len(c.baixador.pedidos) == baixados


def test_porta_que_passa_do_prazo_e_abandonada(cena: Callable[..., Cena]) -> None:
    transcritor = TranscritorComMeio(PERGUNTA)
    c = cena(transcritor)
    transcritor.durante = lambda: time.sleep(3)
    copiloto = c.c.servico.atendimento._copiloto
    assert copiloto is not None
    copiloto._transcricao = copiloto._folga = 0.2
    inicio = time.monotonic()
    c.chegou(AUDIO_FICTICIO)
    assert time.monotonic() - inicio < 3
    [nota] = c.c.publicadas
    assert nota["content"] == chamado.SEM_TEXTO and c.c.motivos() == ["copiloto_pessoa"]


def test_o_tempo_do_audio_sai_da_espera_pelo_modelo(cena: Callable[..., Cena]) -> None:
    transcritor = TranscritorComMeio(PERGUNTA)
    c = cena(transcritor, PROPOSTA_FICTICIA)
    copiloto = c.c.servico.atendimento._copiloto
    assert copiloto is not None
    copiloto._espera = timedelta(seconds=3)  # a configuração publicada dá 5 s ao modelo
    transcritor.durante = lambda: time.sleep(1)
    c.chegou(AUDIO_FICTICIO)
    assert 0 < c.c.provedor.pedidos[0].prazo_em_segundos <= 2


# --- Cartão falado -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("faladas", "escrita"),
    [
        ((f"o cartão é {CARTAO}",), ""),
        (("4, 1, 1, 1, 1, 1, 1, 1: 1, 1, 1, 1, 1, 1, 1, 1",), ""),
        (("4111 1111", "1111 1111"), ""),
        (("4, 1, 1, 1, 1, 1, 1, 1", "1, 1, 1, 1, 1, 1, 1, 1."), ""),
        (("4111, 1111", "1111, 1111"), ""),
        (("4111", "111", "11", "111", "1111"), ""),
        (("1111 1111",), CARTAO[:9]),
        (("4111 1111º", "hum", "1111 e 1111123"), ""),
    ],
)
def test_cartao_falado_recebe_so_o_aviso(
    cena: Callable[..., Cena], faladas: tuple[str, ...], escrita: str
) -> None:
    c = cena(TranscritorFalso(*faladas))
    if escrita:
        c.manda(texto=escrita)
    for _ in faladas:
        c.manda(AUDIO_FICTICIO)
    c.c.servico.volta(A)
    [aviso] = c.c.publicadas
    assert aviso["private"] is False and aviso["content"].startswith(conversas.AVISO_DE_CARTAO)
    assert c.c.provedor.pedidos == [] and c.decisoes() == []
    assert c.c.motivos() == ["copiloto_pessoa"] and len(c.turnos()) == 1


# --- O que não pode baixar nem transcrever -------------------------------------------------------


def test_humano_no_controle_nao_baixa(cena: Callable[..., Cena]) -> None:
    c = cena(TranscritorFalso())
    c.manda(AUDIO_FICTICIO)
    c.c.servico.a.atendente_responde()
    c.c.servico.volta(A)
    assert c.baixador.pedidos == [] and c.c.publicadas == []


@pytest.mark.parametrize(
    "roteiro", [(PERGUNTA,), (CARTAO,), (CodigoDaFalhaDeTranscricao.SEM_FALA,)]
)
@pytest.mark.parametrize("escreve", [True, False], ids=["escreveu", "so_assumiu"])
def test_humano_que_assume_durante_a_transcricao_nao_recebe_nada(
    cena: Callable[..., Cena], roteiro: Any, escreve: bool
) -> None:
    transcritor = TranscritorComMeio(*roteiro)
    c = cena(transcritor, PROPOSTA_FICTICIA)

    def assume() -> None:
        if escreve:  # tira a mensagem do cliente da fila, além de tomar a conversa
            c.c.servico.a.atendente_responde()
            c.c.servico.atendimento.varrer(A)
        else:
            c.c.publicacao.assumir()

    transcritor.durante = assume
    c.chegou(AUDIO_FICTICIO)
    assert c.c.publicadas == [] and c.c.servico.operacoes(A) == []
    assert c.c.motivos() == [] and c.decisoes() == []


def test_grupo_sem_sugestao_nao_baixa_e_recebe_o_chamado(cena: Callable[..., Cena]) -> None:
    c = cena(TranscritorFalso(), fracao=1.0)
    c.chegou(AUDIO_FICTICIO)
    assert c.baixador.pedidos == [] and c.c.provedor.pedidos == []
    [nota] = c.c.publicadas
    assert nota["private"] is True and nota["content"] == chamado.SEM_TEXTO
    assert c.c.fatos.tipos() == ["conversa_atribuida", "sugestao_elegivel"]


def test_configuracao_divergente_ou_cracha_revogado_nao_baixa(cena: Callable[..., Cena]) -> None:
    c = cena(TranscritorFalso())
    c.c.publicacao.publicar_configuracao(1, regiao="outra-regiao")
    c.chegou(AUDIO_FICTICIO)
    c.c.publicacao.publicar_configuracao(2)
    c.c.publicacao.revogar()
    c.chegou(AUDIO_FICTICIO)
    assert c.baixador.pedidos == [] and len(c.turnos()) == 2
    assert set(c.c.motivos()) == {"copiloto_parado"}


def test_cartao_escrito_com_audio_nao_baixa(cena: Callable[..., Cena]) -> None:
    c = cena(TranscritorFalso())
    c.chegou(AUDIO_FICTICIO, texto=f"é o {CARTAO}")
    [aviso] = c.c.publicadas
    assert aviso["private"] is False and c.baixador.pedidos == []


def test_modelo_desligado_nao_baixa_e_chama_o_atendente(cena: Callable[..., Cena]) -> None:
    c = cena(TranscritorFalso(), modelo_ligado=lambda: False)
    c.chegou(AUDIO_FICTICIO)
    [nota] = c.c.publicadas
    assert nota["content"] == chamado.SEM_TEXTO and c.baixador.pedidos == []
    assert c.c.motivos() == ["copiloto_pessoa"]


def test_canal_sem_transcricao_continua_como_antes(cena: Callable[..., Cena]) -> None:
    c = cena(TranscritorFalso())
    c.c.transcricao = None
    c.c.ligar()
    c.chegou(AUDIO_FICTICIO)
    [nota] = c.c.publicadas
    assert nota["private"] is True and nota["content"] == chamado.SEM_TEXTO
    assert c.baixador.pedidos == [] and c.c.motivos() == ["copiloto_pessoa"]
    assert c.c.fatos.tipos() == []


# --- Contas e montagem ---------------------------------------------------------------------------


def test_duas_contas_nao_se_misturam(cena: Callable[..., Cena]) -> None:
    c = cena(TranscritorFalso("fala da conta A"), PROPOSTA_FICTICIA)
    servico = c.c.servico
    canal_b = CanalRef(tenant_id=B, id="canal-0001")
    da_b: Publicacao = montar_copiloto(servico, ProvedorFalso(), B).publicacao
    baixador, provedor = Baixador(canal_b), ProvedorFalso(PROPOSTA_FICTICIA)
    c.c.outras = {
        canal_b: LigacaoDoCopiloto(
            escopo=da_b.escopo,
            bot_id=da_b.bot,
            fracao_sem_sugestao=0,
            pack=PackFalso(),
            destino=conversas.ProvedorLigado("fake", "sao-paulo", 0),
            provedor=provedor,
            transcricao=TranscricaoDoCanal(baixador, TranscritorFalso("fala da conta B")),
        )
    }
    c.c.ligar()
    # Mesmo número de conversa e de anexo nas duas instalações.
    c.manda(AUDIO_FICTICIO)
    anexar(servico.b, baixador, AUDIO_FICTICIO)
    servico.volta()
    assert [f.texto for f in c.falas] == ["fala da conta A"]
    [pedido_b] = provedor.pedidos
    assert [getattr(m, "texto", "") for m in pedido_b.mensagens] == ["fala da conta B"]
    assert {conversa.canal for conversa, _, _ in c.baixador.pedidos} == {CANAL}
    assert {conversa.canal for conversa, _, _ in baixador.pedidos} == {canal_b}
    assert len(servico.a.enviadas) == len(servico.b.enviadas) == 1


def test_transcricao_que_nao_deixa_tempo_para_o_modelo_nao_monta(cena: Callable[..., Cena]) -> None:
    c = cena(TranscritorFalso())
    curto = conversas.LimitesDoTurno(reivindicacao=timedelta(seconds=30), lote=20)
    with pytest.raises(ValueError, match="não deixa tempo"):
        c.c.ligar(turno=curto)
    c.c.transcricao = None
    c.c.ligar(turno=curto)


def test_provedor_de_transcricao_fora_para_de_receber_audio(cena: Callable[..., Cena]) -> None:
    fora = CodigoDaFalhaDeTranscricao.INDISPONIVEL
    c = cena(TranscritorFalso(fora, fora, fora))
    for _ in range(4):
        c.chegou(AUDIO_FICTICIO)
    # Três falhas abrem o disjuntor: o quarto áudio não é baixado nem mandado, e o alerta sai.
    assert len(c.baixador.pedidos) == len(c.transcritor.pedidos) == 3
    assert c.c.motivos() == ["copiloto_pessoa"] * 4
