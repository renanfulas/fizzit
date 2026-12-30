"""Aceites da C1.7 contra Postgres: o turno do copiloto em três etapas (ADR-88, ADR-89).

O pool tem uma conexão só. O modelo falso, no meio do turno, abre outra transação e trava tudo:
se a etapa do modelo segurasse conexão ou lock, o teste esgotaria o tempo.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text

from bootstrap.atendimento.copiloto import LigacaoDoCopiloto, TurnosDoCopiloto
from contracts.catalogo import EscopoDoCatalogo
from contracts.fakes.catalogo import AUTOR_FICTICIO, carga_ficticia, escopo_ficticio, item_ficticio
from contracts.fakes.informacoes import HORARIO_FICTICIO
from contracts.fakes.pack import INTENCAO_DE_INFORMACAO, INTENCAO_DE_ITEM, PackFalso
from contracts.fakes.provedor_de_modelo import (
    CHAMADA_FICTICIA,
    MODELO_FICTICIO,
    PROPOSTA_FICTICIA,
    ProvedorFalso,
)
from contracts.pack import EntradaDoPack, ManifestoDoPack, Sugestao
from contracts.proposta import IntencaoProposta, ItemProposto, MotivoDePessoa, Proposta
from contracts.provedor_de_modelo import CodigoDaFalhaDoModelo, PedidoAoModelo, RespostaDoModelo
from core.agente.api import MotivoSemSugestao, Saida
from core.autorizacao import api as autorizacao
from core.base.api import transacao
from core.catalogo import api as catalogo
from core.configuracao import api as configuracao
from core.conversas import api as conversas
from core.conversas.api import Aplicada, MotivoDaParada, MotivoDaRecusa, Parada, Recusada
from core.conversas.tests.apoio import (
    CANAL_A,
    A,
    Fila,
    Relogio,
    chaves_ficticias,
    engine_curto,
    limpar_core,
    linhas,
)
from core.envio import api as envio
from core.kernel import api as kernel
from core.organizacao import api as organizacao

pytestmark = pytest.mark.banco

Acao = Callable[[], None]


class ProvedorComMeio(ProvedorFalso):
    """Roda `durante` enquanto o modelo "pensa"."""

    durante: Acao | None = None

    def completar(self, pedido: PedidoAoModelo) -> RespostaDoModelo:
        if self.durante is not None:
            self.durante()
        return super().completar(pedido)


class PackComMeio(PackFalso):
    """Roda `durante` depois da última leitura do catálogo e antes da gravação."""

    durante: Acao | None = None

    def avaliar(self, entrada: EntradaDoPack) -> Any:
        if self.durante is not None:
            self.durante()
        return super().avaliar(entrada)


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

    def turnos(
        self,
        provedor: ProvedorFalso,
        *,
        pack: PackFalso | None = None,
        espera: timedelta = timedelta(seconds=40),
        **limites: Any,
    ) -> TurnosDoCopiloto:
        return TurnosDoCopiloto(
            self.engine,
            turnos=conversas.Turnos(
                chaves=lambda conta: self.chaves[conta],
                relogio=self.relogio,
                limites=conversas.LimitesDoTurno(
                    reivindicacao=timedelta(seconds=60), lote=20, **limites
                ),
            ),
            chaves=self.chaves,
            relogio=self.relogio,
            ligacoes={
                CANAL_A: LigacaoDoCopiloto(
                    escopo=self.escopo,
                    bot_id=self.bot,
                    fracao_sem_sugestao=0,
                    pack=pack or PackFalso(),
                    destino=conversas.ProvedorLigado("fake", "sao-paulo", 0),
                    provedor=provedor,
                )
            },
            espera_maxima=espera,
        )

    def cliente(self, numero: int = 1, texto: str = "Quanto custa a torta grande?") -> None:
        Fila(self.chaves, self.relogio).mensagem(self.engine, numero, "conversa-0001", texto)

    def publicar_catalogo(self, esperada: int | None, centavos: int = 2200) -> None:
        carga = carga_ficticia(
            self.escopo, item_ficticio(), item_ficticio("G", "Torta grande", centavos)
        )
        with transacao(self.engine, self.escopo.tenant_id) as tx:
            catalogo.publicar(tx, carga, esperada=esperada, autor=AUTOR_FICTICIO)

    def publicar_configuracao(self, esperada: int | None, **mudancas: Any) -> None:
        manifesto = PackFalso().manifesto
        campos: dict[str, Any] = {
            "provedor": "fake",
            "regiao": "sao-paulo",
            "retencao_no_provedor_em_dias": 0,
            "modelo": MODELO_FICTICIO,
            "maximo_de_tokens": 500,
            "prazo_em_segundos": 5,
            "maximo_de_chamadas": 4,
            "instrucoes": "Regras publicadas.",
            "pack": configuracao.fixar_pack(manifesto),
            "ferramentas": configuracao.fixar_ferramentas(manifesto),
            "informacoes": (HORARIO_FICTICIO,),
            "retencao_da_decisao_em_dias": 30,
        }
        conteudo = configuracao.ConfiguracaoDoCopiloto(**{**campos, **mudancas})
        with transacao(self.engine, self.escopo.tenant_id) as tx:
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

    def revogar(self) -> None:
        with transacao(self.engine, A) as tx:
            assert autorizacao.revogar_cracha(tx, self.titular, self.cracha)

    def desligar_marca(self) -> None:
        with self.admin.connect() as con:
            con.execute(text("SET session_replication_role = replica"))
            con.execute(text("DELETE FROM core.organizacao_loja_marca"))
            con.execute(text("SET session_replication_role = origin"))

    def conversa_id(self) -> uuid.UUID:
        with self.admin.connect() as con:
            valor = con.execute(text("SELECT id FROM core.conversas_conversa")).scalar_one()
        return uuid.UUID(str(valor))

    def assumir(self) -> None:
        with transacao(self.engine, A) as tx:
            envio.assumir(tx, self.conversa_id())

    def gravado(self) -> list[str]:
        """O que um turno aplicado grava: registro de decisão, turno, outbox e alerta."""
        return [
            linha
            for prefixo in ("kernel_", "conversas_turno", "efeitos_")
            for linha in linhas(self.admin, prefixo)
        ]

    def alertas(self) -> list[str]:
        with self.admin.connect() as con:
            return [
                str(m)
                for m in con.execute(text("SELECT motivo FROM core.efeitos_alerta")).scalars()
            ]

    def decisao(self, turno: uuid.UUID) -> kernel.DecisaoRegistrada | None:
        with transacao(self.engine, A, somente_leitura=True) as tx:
            return kernel.ler_decisao(tx, self.chaves[A], turno, agora=self.relogio())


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
    montado.publicar_catalogo(None)
    montado.publicar_configuracao(None)
    montado.cliente()
    yield montado
    engine.dispose()


# --- Aceite 1: modelo lento não retém conexão nem lock --------------------------------------------


def test_modelo_lento_nao_retem_conexao_nem_lock(cenario: Cenario) -> None:
    provedor = ProvedorComMeio((CHAMADA_FICTICIA,), PROPOSTA_FICTICIA)
    vezes: list[int] = []

    def trava_tudo() -> None:
        # Pool de uma conexão: só entra se ninguém a segura; NOWAIT: só trava se ninguém trava.
        with transacao(cenario.engine, A) as tx:
            for tabela in ("conversas_conversa", "entrada_envelope", "envio_controle"):
                tx.execute(text(f"SELECT 1 FROM core.{tabela} FOR UPDATE NOWAIT")).all()
            abertas = tx.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND usename = current_user AND pid <> pg_backend_pid() "
                    "AND state LIKE 'idle in transaction%'"
                )
            ).scalar_one()
        assert abertas == 0
        vezes.append(1)

    provedor.durante = trava_tudo
    saida = cenario.turnos(provedor).atender(A)
    assert len(vezes) == 2
    assert isinstance(saida, Aplicada) and isinstance(saida.resposta, Sugestao)
    assert "R$ 22,00" in saida.resposta.texto


def test_pack_tambem_roda_sem_transacao(cenario: Cenario) -> None:
    def olha() -> None:
        with transacao(cenario.engine, A) as tx:
            tx.execute(text("SELECT 1 FROM core.conversas_conversa FOR UPDATE NOWAIT")).all()

    pack = PackComMeio()
    pack.durante = olha
    saida = cenario.turnos(ProvedorFalso(PROPOSTA_FICTICIA), pack=pack).atender(A)
    assert isinstance(saida, Aplicada) and saida.saida is Saida.SUGESTAO


def test_turno_aplicado_registra_a_decisao_e_nao_envia_nada(cenario: Cenario) -> None:
    turnos = cenario.turnos(ProvedorFalso((CHAMADA_FICTICIA,), PROPOSTA_FICTICIA))
    saida = turnos.atender(A)
    assert isinstance(saida, Aplicada)
    gravada = cenario.decisao(saida.turno_id)
    assert gravada is not None and gravada.configuracao_versao == 1
    assert gravada.conteudo.proposta == PROPOSTA_FICTICIA
    assert gravada.conteudo.resposta == saida.resposta
    assert len(gravada.conteudo.mensagens) == 3
    assert linhas(cenario.admin, "efeitos_operacao") == [] and cenario.alertas() == []
    assert turnos.atender(A) is None


# --- Aceite 2: proposta obsoleta, fora do escopo ou sem autorização não grava nada ----------------


@pytest.mark.parametrize(
    ("mudanca", "motivo"),
    [
        (lambda c: c.publicar_catalogo(1, 2450), MotivoDaRecusa.CATALOGO_MUDOU),
        (
            lambda c: c.publicar_configuracao(1, instrucoes="Outras regras."),
            MotivoDaRecusa.CONFIGURACAO_MUDOU,
        ),
        (lambda c: c.revogar(), MotivoDaRecusa.SEM_AUTORIZACAO),
        (lambda c: c.desligar_marca(), MotivoDaRecusa.SEM_AUTORIZACAO),
        (lambda c: c.assumir(), MotivoDaRecusa.CONTROLE_MUDOU),
        (
            lambda c: c.relogio.avancar(timedelta(seconds=61)),
            MotivoDaRecusa.REIVINDICACAO_PERDIDA,
        ),
    ],
)
def test_mudanca_antes_da_gravacao_nao_grava_nada(
    cenario: Cenario, mudanca: Callable[[Cenario], None], motivo: MotivoDaRecusa
) -> None:
    pack = PackComMeio()
    pack.durante = lambda: mudanca(cenario)
    turnos = cenario.turnos(ProvedorFalso(PROPOSTA_FICTICIA), pack=pack)
    assert turnos.atender(A) == Recusada(motivo)
    assert cenario.gravado() == []


def test_preco_que_muda_enquanto_o_modelo_pensa_sai_novo(cenario: Cenario) -> None:
    """O servidor lê o preço depois do modelo: não há o que refazer."""
    provedor = ProvedorComMeio((CHAMADA_FICTICIA,), PROPOSTA_FICTICIA)

    def muda() -> None:
        provedor.durante = None
        cenario.publicar_catalogo(1, 2450)

    provedor.durante = muda
    saida = cenario.turnos(provedor).atender(A)
    assert isinstance(saida, Aplicada) and isinstance(saida.resposta, Sugestao)
    assert "R$ 24,50" in saida.resposta.texto


def test_cracha_revogado_enquanto_o_modelo_pensa_nao_grava_nada(cenario: Cenario) -> None:
    provedor = ProvedorComMeio((CHAMADA_FICTICIA,), PROPOSTA_FICTICIA)

    def revoga() -> None:
        provedor.durante = None
        cenario.revogar()

    provedor.durante = revoga
    assert cenario.turnos(provedor).atender(A) == Recusada(MotivoDaRecusa.SEM_AUTORIZACAO)
    assert cenario.gravado() == []


def test_proposta_obsoleta_e_refeita_com_o_dado_novo(cenario: Cenario) -> None:
    pack = PackComMeio()

    def muda() -> None:
        pack.durante = None
        cenario.publicar_catalogo(1, 2450)

    pack.durante = muda
    turnos = cenario.turnos(ProvedorFalso(PROPOSTA_FICTICIA, PROPOSTA_FICTICIA), pack=pack)
    assert isinstance(turnos.atender(A), Recusada)
    saida = turnos.atender(A)  # sem esperar a reivindicação vencer
    assert isinstance(saida, Aplicada) and isinstance(saida.resposta, Sugestao)
    assert "R$ 24,50" in saida.resposta.texto


def test_proposta_sempre_obsoleta_para_no_teto_de_tentativas(cenario: Cenario) -> None:
    versao = [1]

    def muda() -> None:
        cenario.publicar_catalogo(versao[0], 2200 + versao[0])
        versao[0] += 1

    provedor, pack = ProvedorFalso(*[PROPOSTA_FICTICIA] * 5), PackComMeio()
    pack.durante = muda
    turnos = cenario.turnos(provedor, pack=pack, tentativas=2)
    assert [type(turnos.atender(A)) for _ in range(3)] == [Recusada, Recusada, type(None)]
    assert len(provedor.pedidos) == 2


@pytest.mark.parametrize(
    "proposta",
    [
        Proposta(
            intencoes=(
                IntencaoProposta(
                    nome=INTENCAO_DE_ITEM, itens=(ItemProposto(candidatos=("de-outra-loja",)),)
                ),
            )
        ),
        Proposta(
            intencoes=(IntencaoProposta(nome=INTENCAO_DE_INFORMACAO, informacoes=("frete",)),)
        ),
    ],
)
def test_id_fora_do_escopo_nao_grava_a_proposta_e_chama_uma_pessoa(
    cenario: Cenario, proposta: Proposta
) -> None:
    saida = cenario.turnos(ProvedorFalso(proposta)).atender(A)
    assert isinstance(saida, Aplicada) and saida.resposta is None
    assert (saida.saida, saida.motivo) == (Saida.PESSOA, MotivoSemSugestao.FORA_DO_ESCOPO)
    assert linhas(cenario.admin, "kernel_") == []
    assert linhas(cenario.admin, "efeitos_operacao") == []
    assert cenario.alertas() == ["copiloto_pessoa"]


# --- Aceite 3: falha ou teto leva ao modo sem LLM ou a uma pessoa ---------------------------------


@pytest.mark.parametrize(
    ("codigo", "saida", "alerta"),
    [
        (CodigoDaFalhaDoModelo.TEMPO_ESGOTADO, Saida.SEM_LLM, "copiloto_sem_modelo"),
        (CodigoDaFalhaDoModelo.RECUSA, Saida.PESSOA, "copiloto_pessoa"),
        (CodigoDaFalhaDoModelo.CREDENCIAL_RECUSADA, Saida.SEM_LLM, "copiloto_parado"),
    ],
)
def test_falha_do_modelo_fecha_o_turno_com_alerta(
    cenario: Cenario, codigo: CodigoDaFalhaDoModelo, saida: Saida, alerta: str
) -> None:
    feito = cenario.turnos(ProvedorFalso(codigo)).atender(A)
    assert isinstance(feito, Aplicada) and feito.saida is saida and feito.resposta is None
    gravada = cenario.decisao(feito.turno_id)
    assert gravada is not None and gravada.conteudo.falha is codigo
    assert cenario.alertas() == [alerta]


# --- Antes do modelo ------------------------------------------------------------------------------


class OutroPack(PackFalso):
    @property
    def manifesto(self) -> ManifestoDoPack:
        return super().manifesto.model_copy(update={"instrucoes": "Mudou no deploy."})


@pytest.mark.parametrize(
    ("antes", "pack", "motivo", "alertas"),
    [
        (lambda c: c.revogar(), None, MotivoDaParada.SEM_AUTORIZACAO, ["copiloto_parado"]),
        (lambda c: None, OutroPack(), MotivoDaParada.VERSAO_DIVERGENTE, ["copiloto_parado"]),
        (
            lambda c: c.publicar_configuracao(1, ferramentas="0" * 64),
            None,
            MotivoDaParada.VERSAO_DIVERGENTE,
            ["copiloto_parado"],
        ),
        *(
            (
                lambda c, m=mudanca: c.publicar_configuracao(1, **m),
                None,
                MotivoDaParada.VERSAO_DIVERGENTE,
                ["copiloto_parado"],
            )
            for mudanca in (
                {"provedor": "outro"},
                {"regiao": "outra-regiao"},
                {"retencao_no_provedor_em_dias": 365},
            )
        ),
        (
            lambda c: (c.cliente(2, "4111 1111"), c.cliente(3, "1111 1111")),
            None,
            MotivoDaParada.CARTAO,
            ["copiloto_pessoa"],
        ),
    ],
)
def test_turno_que_nao_pode_ir_ao_modelo_vai_a_uma_pessoa(
    cenario: Cenario,
    antes: Callable[[Cenario], Any],
    pack: PackFalso | None,
    motivo: MotivoDaParada,
    alertas: list[str],
) -> None:
    antes(cenario)
    provedor = ProvedorFalso()
    saida = cenario.turnos(provedor, pack=pack).atender(A)
    assert isinstance(saida, Parada) and saida.motivo is motivo
    assert provedor.pedidos == [] and cenario.alertas() == alertas
    assert linhas(cenario.admin, "kernel_") == []


def test_erro_na_preparacao_fecha_o_turno_com_alerta_e_nao_repete(
    cenario: Cenario, monkeypatch: pytest.MonkeyPatch
) -> None:

    def quebrado(*_: Any) -> None:
        raise ValueError("defeito")

    monkeypatch.setattr(configuracao, "obter", quebrado)
    turnos = cenario.turnos(ProvedorFalso())
    saida = turnos.atender(A)
    assert isinstance(saida, Parada) and saida.motivo is MotivoDaParada.PREPARO_FALHOU
    assert cenario.alertas() == ["copiloto_parado"]
    assert turnos.atender(A) is None


def _recusar_a_versao(monkeypatch: pytest.MonkeyPatch, recusada: int) -> None:
    """O validador desta versão do código não aceita mais a configuração publicada."""
    obter = configuracao.obter

    def com_recusa(tx: Any, escopo: EscopoDoCatalogo, versao: int | None = None) -> Any:
        lida = obter(tx, escopo, versao)
        if lida is not None and lida.versao == recusada:
            raise configuracao.ConfiguracaoRecusada
        return lida

    monkeypatch.setattr(configuracao, "obter", com_recusa)


def test_configuracao_recusada_para_o_turno_com_alerta(
    cenario: Cenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    _recusar_a_versao(monkeypatch, 1)
    provedor = ProvedorFalso()
    saida = cenario.turnos(provedor).atender(A)
    assert isinstance(saida, Parada) and saida.motivo is MotivoDaParada.CONFIGURACAO_RECUSADA
    assert provedor.pedidos == [] and cenario.alertas() == ["copiloto_parado"]


def test_configuracao_recusada_no_meio_do_turno_nao_grava_e_alerta_no_proximo(
    cenario: Cenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    _recusar_a_versao(monkeypatch, 2)
    provedor = ProvedorComMeio(PROPOSTA_FICTICIA)
    provedor.durante = lambda: cenario.publicar_configuracao(1, instrucoes="Outras regras.")
    turnos = cenario.turnos(provedor)
    assert turnos.atender(A) == Recusada(MotivoDaRecusa.CONFIGURACAO_MUDOU)
    assert cenario.gravado() == []
    saida = turnos.atender(A)
    assert isinstance(saida, Parada) and saida.motivo is MotivoDaParada.CONFIGURACAO_RECUSADA
    assert cenario.alertas() == ["copiloto_parado"]


def test_configuracao_recusada_entre_as_duas_releituras_nao_escapa(
    cenario: Cenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Outra conexão publica entre a leitura da versão e a das informações."""

    def recusada(*_: Any) -> None:
        raise configuracao.ConfiguracaoRecusada

    pack = PackComMeio()
    pack.durante = lambda: monkeypatch.setattr(configuracao, "listar_informacoes", recusada)
    proposta = Proposta(
        intencoes=(
            IntencaoProposta(nome=INTENCAO_DE_INFORMACAO, informacoes=(HORARIO_FICTICIO.id,)),
        )
    )
    turnos = cenario.turnos(ProvedorFalso(proposta), pack=pack)
    assert turnos.atender(A) == Recusada(MotivoDaRecusa.CONFIGURACAO_MUDOU)
    assert cenario.gravado() == []


def test_turno_que_nao_cabe_na_reivindicacao_nem_monta(cenario: Cenario) -> None:
    """60 s de reivindicação menos 8 s: consulta em curso, duas leituras finais e pack, 2 s cada."""
    with pytest.raises(ValueError, match="não cabe"):
        cenario.turnos(ProvedorFalso(), espera=timedelta(seconds=52))
    cenario.turnos(ProvedorFalso(), espera=timedelta(seconds=51))


def test_pedido_de_pessoa_nao_grava_id_sem_conferir(cenario: Cenario) -> None:
    item = ItemProposto(candidatos=("de-outra-loja",))
    proposta = Proposta(
        intencoes=(IntencaoProposta(nome=INTENCAO_DE_ITEM, itens=(item,)),),
        pessoa=MotivoDePessoa.PEDIU_PESSOA,
    )
    saida = cenario.turnos(ProvedorFalso(proposta)).atender(A)
    assert isinstance(saida, Aplicada) and saida.saida is Saida.PESSOA
    gravada = cenario.decisao(saida.turno_id)
    assert gravada is not None and gravada.conteudo.proposta is not None
    assert gravada.conteudo.proposta.ids_de_itens == ()


def test_com_um_humano_no_controle_o_bot_nao_sugere_nem_alerta(cenario: Cenario) -> None:
    provedor = ProvedorComMeio(PROPOSTA_FICTICIA)
    provedor.durante = cenario.assumir
    turnos = cenario.turnos(provedor)
    assert turnos.atender(A) == Recusada(MotivoDaRecusa.CONTROLE_MUDOU)
    saida = turnos.atender(A)
    assert isinstance(saida, Parada) and saida.motivo is MotivoDaParada.HUMANO_NO_CONTROLE
    assert len(provedor.pedidos) == 1 and cenario.alertas() == []
    assert turnos.atender(A) is None


def test_consulta_do_agente_e_somente_leitura_e_exige_o_cracha(cenario: Cenario) -> None:
    consulta = cenario.turnos(ProvedorFalso()).consultas(CANAL_A)[0]
    assert consulta.obter(cenario.escopo, ["G"])
    cenario.revogar()
    with pytest.raises(PermissionError):
        consulta.obter(cenario.escopo, ["G"])
