"""Aceites da C1.10: o grupo sem sugestão (ADR-76) e a nota ao lado do turno (ADR-58, ADR-125).

Escritos antes do código (risco alto). O teste faz o papel do `bootstrap/`: só ele abre transação.
Os nomes novos são buscados em tempo de execução por `api()`, para cada teste falhar sozinho.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from contracts.canal import ConversaNoCanal
from contracts.catalogo import EscopoDoCatalogo
from contracts.fakes.catalogo import AUTOR_FICTICIO, escopo_ficticio
from contracts.fakes.informacoes import HORARIO_FICTICIO
from contracts.fakes.pack import PackFalso
from contracts.fakes.provedor_de_modelo import MODELO_FICTICIO, PROPOSTA_FICTICIA
from contracts.medicao import ConversaAtribuida, GrupoDaConversa, SugestaoElegivel
from contracts.pack import Sugestao
from core.agente.api import ResultadoDoAgente, Saida
from core.autorizacao import api as autorizacao
from core.base.api import transacao
from core.configuracao import api as configuracao
from core.conversas.tests.apoio import (
    A,
    Fila,
    Relogio,
    api,
    chaves_ficticias,
    conferir_catalogo,
    engine_curto,
    limpar_core,
    linhas,
)
from core.envio import api as envio
from core.organizacao import api as organizacao

SEM, COM = GrupoDaConversa.SEM_SUGESTAO, GrupoDaConversa.COM_SUGESTAO
B = "conta-bbbbbbbbbbbbbbbbr"


def _nunca() -> float:
    raise AssertionError("a conversa já tinha grupo")


def _sugestao(preparo: Any) -> ResultadoDoAgente:
    return ResultadoDoAgente(
        saida=Saida.SUGESTAO,
        motivo=None,
        mensagens=preparo.falas,
        modelo=MODELO_FICTICIO,
        proposta=PROPOSTA_FICTICIA,
        resposta=Sugestao(texto="Abrimos às 9h."),
    )


@dataclass
class Cenario:
    engine: Engine
    admin: Engine
    chaves: dict[str, Any]
    relogio: Relogio
    escopo: EscopoDoCatalogo
    titular: uuid.UUID
    bot: uuid.UUID
    cracha: uuid.UUID
    sorteio: Callable[[], float] = lambda: 0.5
    turnos: Any = field(init=False)

    def __post_init__(self) -> None:
        conversas = api("core.conversas.api")
        self.turnos = conversas.Turnos(
            chaves=lambda conta: self.chaves[conta],
            relogio=self.relogio,
            limites=conversas.LimitesDoTurno(reivindicacao=timedelta(seconds=60), lote=20),
        )

    @property
    def copiloto(self) -> Any:
        return api("core.conversas.api").Copiloto(
            turnos=self.turnos,
            chaves=lambda conta: self.chaves[conta],
            relogio=self.relogio,
            sorteio=self.sorteio,
        )

    def cliente(self, numero: int, texto: str = "Qual o horário?", conversa: int = 1) -> None:
        Fila(self.chaves, self.relogio).mensagem(
            self.engine, numero, f"conversa-{conversa:04d}", texto
        )

    def alvo(self, fracao: float) -> Any:
        conversas = api("core.conversas.api")
        return conversas.AlvoDoCopiloto(
            self.escopo,
            self.bot,
            conversas.ProvedorLigado("fake", "sao-paulo", 0),
            PackFalso().manifesto,
            fracao_sem_sugestao=fracao,
        )

    def preparar(self, fracao: float) -> Any:
        with transacao(self.engine, A) as tx:
            reivindicacao = self.turnos.reivindicar(tx)
            assert reivindicacao is not None
            return self.copiloto.preparar(tx, reivindicacao, self.alvo(fracao))

    def aplicar(self, preparo: Any, *, com_nota: bool = False) -> Any:
        """A etapa 3 como o `bootstrap/` a fará: a nota vai na transação do `aplicar`."""
        with transacao(self.engine, A) as tx:
            saida = self.copiloto.aplicar(tx, preparo, _sugestao(preparo))
            if com_nota:
                self.registrar_nota(tx, preparo, saida)
        return saida

    def registrar_nota(self, tx: Any, preparo: Any, saida: Any) -> Any:
        ref = preparo.reivindicacao.conversa
        nota = api("core.envio.api")
        return nota.registrar_nota(
            tx,
            self.chaves[A],
            nota.NotaARegistrar(
                conversa_id=preparo.reivindicacao.conversa_id,
                origem=api("core.conversas.api").origem_da_nota(saida.turno_id),
                versao_controle=preparo.versao_do_controle,
                conversa=ConversaNoCanal(canal=ref.canal, id=ref.conversa),
                texto=saida.resposta.texto,
            ),
        )

    def publicar_configuracao(self, esperada: int | None, instrucoes: str = "Regras.") -> None:
        manifesto = PackFalso().manifesto
        conteudo = configuracao.ConfiguracaoDoCopiloto(
            provedor="fake",
            regiao="sao-paulo",
            retencao_no_provedor_em_dias=0,
            modelo=MODELO_FICTICIO,
            maximo_de_tokens=500,
            prazo_em_segundos=5,
            maximo_de_chamadas=4,
            instrucoes=instrucoes,
            pack=configuracao.fixar_pack(manifesto),
            ferramentas=configuracao.fixar_ferramentas(manifesto),
            informacoes=(HORARIO_FICTICIO,),
            retencao_da_decisao_em_dias=30,
        )
        with transacao(self.engine, A) as tx:
            candidata = configuracao.registrar_candidata(
                tx, self.escopo, conteudo, autor=AUTOR_FICTICIO
            )
            for tipo in configuracao.TipoDeVerificacao:
                configuracao.registrar_verificacao(
                    tx,
                    self.escopo,
                    candidata,
                    tipo,
                    aprovada=True,
                    evidencia="ensaio-0001",
                    autor=AUTOR_FICTICIO,
                )
            configuracao.publicar(
                tx, self.escopo, candidata, esperada=esperada, autor=AUTOR_FICTICIO
            )

    def assumir(self) -> None:
        with transacao(self.engine, A) as tx:
            ident = tx.execute(text("SELECT id FROM core.conversas_conversa")).scalar_one()
            envio.assumir(tx, uuid.UUID(str(ident)))

    def revogar(self) -> None:
        with transacao(self.engine, A) as tx:
            assert autorizacao.revogar_cracha(tx, self.titular, self.cracha)

    def grupos(self) -> Sequence[str]:
        return linhas(self.admin, "conversas_grupo")


@pytest.fixture
def cenario(engine_app: Engine, engine_admin: Engine) -> Iterator[Cenario]:
    limpar_core(engine_admin)
    engine = engine_curto(engine_app)
    titular, bot = uuid.uuid4(), uuid.uuid4()
    with transacao(engine, A) as tx:
        marca = organizacao.criar_marca(tx, "Marca")
        empresa = organizacao.criar_empresa(tx, "Empresa XXXX")
        loja = organizacao.criar_loja(tx, empresa, "Loja", "America/Sao_Paulo")
        organizacao.ligar_marca_a_loja(tx, loja, marca)
        autorizacao.criar_titular_da_conta(tx, titular)
        cracha = autorizacao.conceder_cracha(
            tx, titular, bot, autorizacao.Papel.BOT, autorizacao.Escopo.loja(loja)
        )
    montado = Cenario(
        engine,
        engine_admin,
        chaves_ficticias(),
        Relogio(),
        escopo_ficticio(A, str(loja), str(marca)),
        titular,
        bot,
        cracha,
    )
    montado.publicar_configuracao(None)
    montado.cliente(1)
    yield montado
    engine.dispose()


# --- A fração é escolha do negócio ----------------------------------------------------------------


@pytest.mark.parametrize("fracao", [-0.01, 1.01, float("nan"), True, "0.5", None])
def test_fracao_fora_do_intervalo_e_recusada(fracao: Any) -> None:
    conversas = api("core.conversas.api")
    alvo, destino = conversas.AlvoDoCopiloto, conversas.ProvedorLigado("fake", "sao-paulo", 0)
    escopo = escopo_ficticio(A)
    with pytest.raises(ValueError, match="fracao_sem_sugestao"):
        alvo(escopo, uuid.uuid4(), destino, PackFalso().manifesto, fracao_sem_sugestao=fracao)


def test_fracao_nao_tem_valor_padrao() -> None:
    conversas = api("core.conversas.api")
    alvo, destino = conversas.AlvoDoCopiloto, conversas.ProvedorLigado("fake", "sao-paulo", 0)
    with pytest.raises(TypeError, match="fracao_sem_sugestao"):
        alvo(escopo_ficticio(A), uuid.uuid4(), destino, PackFalso().manifesto)


# --- O grupo --------------------------------------------------------------------------------------


@pytest.mark.banco
def test_conversa_sem_sugestao_conclui_o_turno_sem_modelo_nem_alerta(cenario: Cenario) -> None:
    conversas = api("core.conversas.api")
    parada = cenario.preparar(1)
    assert isinstance(parada, conversas.Parada)
    assert parada.motivo is conversas.MotivoDaParada.GRUPO_SEM_SUGESTAO
    assert parada.turno_id is not None
    assert (parada.observacao.grupo, parada.observacao.atribuida_agora) == (SEM, True)
    assert linhas(cenario.admin, "efeitos_") == [] and linhas(cenario.admin, "kernel_") == []
    with transacao(cenario.engine, A) as tx:
        assert cenario.turnos.reivindicar(tx) is None


@pytest.mark.banco
def test_o_grupo_nao_muda_com_fracao_nem_configuracao_nova(cenario: Cenario) -> None:
    primeira = cenario.preparar(1).observacao
    gravado = cenario.grupos()
    cenario.relogio.avancar(timedelta(hours=1))
    cenario.publicar_configuracao(1, "Outras regras.")
    cenario.sorteio = _nunca
    cenario.cliente(2)
    segunda = cenario.preparar(0).observacao
    assert (segunda.grupo, segunda.atribuida_agora) == (SEM, False)
    assert segunda.atribuida_em == primeira.atribuida_em
    assert segunda.versoes != primeira.versoes
    assert cenario.grupos() == gravado and len(gravado) == 1


@pytest.mark.banco
def test_turno_que_caiu_no_meio_volta_no_mesmo_grupo(cenario: Cenario) -> None:
    """O processo caiu com o modelo pensando: a reivindicação vence e a conversa é retomada."""
    primeira = cenario.preparar(0)
    cenario.relogio.avancar(timedelta(seconds=61))
    cenario.sorteio = _nunca
    retomada = cenario.preparar(1)
    assert isinstance(retomada, api("core.conversas.api").Preparo)
    assert (retomada.observacao.grupo, retomada.observacao.atribuida_agora) == (COM, False)
    assert retomada.observacao.atribuida_em == primeira.observacao.atribuida_em


@pytest.mark.banco
def test_o_sorteio_usa_a_fracao_e_e_um_por_conversa(cenario: Cenario) -> None:
    cenario.cliente(2, conversa=2)
    sorteados = iter([0.2999, 0.3])
    cenario.sorteio = lambda: next(sorteados)
    assert [cenario.preparar(0.3).observacao.grupo for _ in range(2)] == [SEM, COM]


@pytest.mark.banco
@pytest.mark.parametrize(
    ("antes", "motivo"),
    [
        (lambda c: c.assumir(), "HUMANO_NO_CONTROLE"),
        (lambda c: c.revogar(), "SEM_AUTORIZACAO"),
        (lambda c: c.cliente(2, "4111 1111 1111 1111"), "CARTAO"),
    ],
)
def test_as_conferencias_valem_antes_do_sorteio(
    cenario: Cenario, antes: Callable[[Cenario], None], motivo: str
) -> None:
    with transacao(cenario.engine, A) as tx:  # a conversa do core já existe, sem reivindicação
        cenario.turnos.soltar(tx, cenario.turnos.reivindicar(tx))
    antes(cenario)
    cenario.sorteio = _nunca
    parada = cenario.preparar(1)
    assert parada.motivo is api("core.conversas.api").MotivoDaParada[motivo]
    assert parada.observacao is None and cenario.grupos() == []


@pytest.mark.banco
@pytest.mark.parametrize("fracao", [0, 1])
def test_o_resultado_basta_para_montar_os_fatos(cenario: Cenario, fracao: float) -> None:
    saida = cenario.preparar(fracao)
    observacao = saida.observacao
    turno = saida.turno_id if fracao else cenario.aplicar(saida).turno_id
    conversa = str(uuid.uuid4())
    comum: dict[str, Any] = {
        "tenant_id": A,
        "conversa": conversa,
        "grupo": observacao.grupo,
        "versoes": observacao.versoes,
    }
    fato = ConversaAtribuida(origem=conversa, ocorrido_em=observacao.atribuida_em, **comum)
    assert fato.ocorrido_em == cenario.relogio()
    SugestaoElegivel(origem=str(turno), sugestao=str(turno), ocorrido_em=cenario.relogio(), **comum)
    with transacao(cenario.engine, A) as tx:
        publicada = configuracao.obter(tx, cenario.escopo)
    assert publicada is not None
    assert observacao.versoes.configuracao == publicada.identificador
    assert observacao.versoes.prompt == publicada.versoes.prompt


@pytest.mark.banco
def test_a_tabela_do_grupo_e_isolada_por_conta_e_nao_se_altera(cenario: Cenario) -> None:
    cenario.preparar(1)
    conferir_catalogo(cenario.admin, "conversas_grupo")
    with transacao(cenario.engine, B) as tx:
        assert tx.execute(text("SELECT count(*) FROM core.conversas_grupo")).scalar_one() == 0
    with (
        pytest.raises(DBAPIError, match="grupo da conversa"),
        transacao(cenario.engine, A) as tx,
    ):
        tx.execute(text("UPDATE core.conversas_grupo SET grupo = 'com_sugestao'"))


# --- A nota ao lado do turno ----------------------------------------------------------------------


@pytest.mark.banco
def test_nota_pendente_nao_impede_o_turno_seguinte(cenario: Cenario) -> None:
    cenario.aplicar(cenario.preparar(0), com_nota=True)
    assert len(linhas(cenario.admin, "efeitos_operacao")) == 1
    cenario.cliente(2)
    segundo = cenario.preparar(0)
    assert isinstance(segundo, api("core.conversas.api").Preparo)
    cenario.aplicar(segundo, com_nota=True)
    assert len(linhas(cenario.admin, "efeitos_operacao")) == 2


@pytest.mark.banco
def test_nota_e_turno_caem_juntos(cenario: Cenario) -> None:
    preparo = cenario.preparar(0)
    with pytest.raises(RuntimeError), transacao(cenario.engine, A) as tx:
        saida = cenario.copiloto.aplicar(tx, preparo, _sugestao(preparo))
        cenario.registrar_nota(tx, preparo, saida)
        raise RuntimeError("caiu antes do commit")
    assert linhas(cenario.admin, "efeitos_") == [] and linhas(cenario.admin, "kernel_") == []


def test_a_nota_recusada_pelo_provedor_nunca_refaz_o_turno() -> None:
    """A origem da nota não é a da resposta: `Turnos.refazer` não a reconhece."""
    from core.conversas.dominio.turno import turno_da_origem

    conversas, turno = api("core.conversas.api"), uuid.uuid4()
    assert conversas.origem_da_nota(turno) != conversas.origem_da_resposta(turno)
    assert turno_da_origem(conversas.origem_da_nota(turno)) is None
