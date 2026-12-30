"""Aceites da C1.9: o copiloto ligado ao atendimento (ADR-76, ADR-125).

O serviço, o banco e o conector são os de verdade; o Chatwoot é o simulado, o modelo e o registro
de fatos são os falsos. O pool tem uma conexão só.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from bootstrap.atendimento import chamado
from bootstrap.atendimento.ciclo import Atendimento, LimitesDoAtendimento
from bootstrap.atendimento.copiloto import LigacaoDoCopiloto, TranscricaoDoCanal
from bootstrap.atendimento.notas import NotasParadasEmArquivo, NotasParadasEmMemoria
from bootstrap.tests import apoio
from bootstrap.tests.test_copiloto import Cenario as Publicacao
from contracts.canal import CanalRef
from contracts.conta import TenantContext
from contracts.fakes.catalogo import escopo_ficticio
from contracts.fakes.medicao import RegistroDeFatosFalso
from contracts.fakes.pack import PackFalso
from contracts.fakes.provedor_de_modelo import (
    CHAMADA_FICTICIA,
    PROPOSTA_FICTICIA,
    ProvedorFalso,
)
from contracts.medicao import FatoDeMedicao, GrupoDaConversa, ResultadoDoRegistro
from contracts.proposta import MotivoDePessoa, Proposta
from contracts.provedor_de_modelo import CodigoDaFalhaDoModelo, PedidoAoModelo, RespostaDoModelo
from core.autorizacao import api as autorizacao
from core.base.api import transacao
from core.conversas import api as conversas
from core.conversas.tests.apoio import Relogio
from core.organizacao import api as organizacao

banco = pytest.mark.banco

A, B = apoio.CONTA_A, apoio.CONTA_B
CANAL = CanalRef(tenant_id=A, id="canal-0001")
PERGUNTA = "Quanto custa a torta grande?"
UM_TURNO: tuple[Any, ...] = ((CHAMADA_FICTICIA,), PROPOSTA_FICTICIA)


class Fatos(RegistroDeFatosFalso):
    def __init__(self) -> None:
        super().__init__()
        self.vistos: list[FatoDeMedicao] = []

    def registrar(self, contexto: TenantContext, fato: FatoDeMedicao) -> ResultadoDoRegistro:
        resultado = super().registrar(contexto, fato)
        if resultado is ResultadoDoRegistro.REGISTRADO:
            self.vistos.append(fato)
        return resultado

    def tipos(self) -> list[str]:
        return [fato.tipo for fato in self.vistos]


class ProvedorComMeio(ProvedorFalso):
    """Roda `durante` enquanto o modelo "pensa"."""

    durante: Any = None

    def completar(self, pedido: PedidoAoModelo) -> RespostaDoModelo:
        if self.durante is not None:
            durante, self.durante = self.durante, None
            durante()
        return super().completar(pedido)


@dataclass
class Copiloto:
    servico: apoio.Cenario
    publicacao: Publicacao
    provedor: ProvedorFalso
    fatos: Fatos = field(default_factory=Fatos)
    paradas: NotasParadasEmMemoria = field(default_factory=NotasParadasEmMemoria)
    transcricao: TranscricaoDoCanal | None = None
    outras: dict[CanalRef, LigacaoDoCopiloto] = field(default_factory=dict)

    def ligar(
        self, fracao: float = 0.0, *, modelo_ligado: Any = lambda: True, **limites: Any
    ) -> Atendimento:
        """Um processo novo do serviço, com o copiloto no canal da conta A."""
        self.servico.atendimento = Atendimento(
            self.servico.engine,
            [i.ligar() for i in (self.servico.a, self.servico.b)],
            chaves=self.servico.chaves,
            coletor=self.servico.alertas.append,
            relogio=self.servico.relogio,
            marcas=self.servico.marcas,
            copiloto={
                CANAL: LigacaoDoCopiloto(
                    escopo=self.publicacao.escopo,
                    bot_id=self.publicacao.bot,
                    fracao_sem_sugestao=fracao,
                    pack=PackFalso(),
                    destino=conversas.ProvedorLigado("fake", "sao-paulo", 0),
                    provedor=self.provedor,
                    modelo_ligado=modelo_ligado,
                    transcricao=self.transcricao,
                ),
                **self.outras,
            },
            notas_paradas=self.paradas,
            medicao=self.fatos,
            limites=LimitesDoAtendimento(**limites),
        )
        return self.servico.atendimento

    def chegou(self, texto: str = PERGUNTA) -> None:
        self.servico.a.cliente_escreve(texto=texto)
        self.servico.volta(A)

    @property
    def publicadas(self) -> list[dict[str, Any]]:
        return self.servico.a.enviadas

    def motivos(self) -> list[str]:
        return [motivo for _, motivo in self.servico.motivos()]


def montar_copiloto(servico: apoio.Cenario, provedor: ProvedorFalso, conta: str = A) -> Copiloto:
    """Loja, crachá do bot, catálogo e configuração publicados na conta."""
    titular, bot = uuid.uuid4(), uuid.uuid4()
    with transacao(servico.engine, conta) as tx:
        marca = organizacao.criar_marca(tx, "Marca")
        empresa = organizacao.criar_empresa(tx, "Empresa XXXX")
        loja = organizacao.criar_loja(tx, empresa, "Loja", "America/Sao_Paulo")
        organizacao.ligar_marca_a_loja(tx, loja, marca)
        autorizacao.criar_titular_da_conta(tx, titular)
        cracha = autorizacao.conceder_cracha(
            tx, titular, bot, autorizacao.Papel.BOT, autorizacao.Escopo.loja(loja)
        )
    publicacao = Publicacao(
        servico.engine,
        servico.admin,
        servico.chaves,
        Relogio(),
        escopo_ficticio(conta, str(loja), str(marca)),
        titular,
        bot,
        cracha,
    )
    publicacao.publicar_catalogo(None)
    publicacao.publicar_configuracao(None)
    return Copiloto(servico, publicacao, provedor)


@pytest.fixture
def montar(cenario: apoio.Fabrica) -> Any:
    def com(provedor: ProvedorFalso, **ligacao: Any) -> Copiloto:
        copiloto = montar_copiloto(cenario(), provedor)
        copiloto.ligar(**ligacao)
        return copiloto

    return com


# --- Aceite 1: a sugestão sai como nota privada, sem resposta automática -------------------------


@banco
def test_mensagem_gera_sugestao_em_nota_privada_sem_resposta_automatica(montar: Any) -> None:
    c = montar(ProvedorFalso(*UM_TURNO))
    c.chegou()
    [nota] = c.publicadas
    assert nota["private"] is True and "R$ 22,00" in nota["content"]
    assert c.servico.operacoes(A) == ["aceita"]
    assert c.fatos.tipos() == ["conversa_atribuida", "sugestao_elegivel", "sugestao_exibida"]
    assert {fato.grupo for fato in c.fatos.vistos} == {GrupoDaConversa.COM_SUGESTAO}
    assert len({fato.conversa for fato in c.fatos.vistos}) == 1
    c.servico.volta(A)
    assert len(c.publicadas) == 1 and len(c.fatos.vistos) == 3
    assert c.motivos() == []


@banco
def test_a_conta_sem_copiloto_segue_com_a_resposta_fixa(montar: Any) -> None:
    c = montar(ProvedorFalso(*UM_TURNO))
    c.servico.a.cliente_escreve(texto=PERGUNTA)
    c.servico.b.cliente_escreve(texto=PERGUNTA)
    c.servico.volta()
    [nota], [resposta] = c.publicadas, c.servico.b.enviadas
    assert nota["private"] is True and resposta["private"] is False
    assert "R$" not in resposta["content"]
    assert [fato.tenant_id for fato in c.fatos.vistos] == [A, A, A]
    assert (
        c.servico.consulta(
            "SELECT count(*) FROM core.conversas_conversa WHERE tenant_id = :t", t=B
        )[0][0]
        == 1
    )


@banco
def test_cartao_recebe_so_o_aviso_e_nao_vai_ao_modelo(montar: Any) -> None:
    c = montar(ProvedorFalso())
    c.chegou("meu cartão é 4111 1111 1111 1111")  # número de teste publicado
    [aviso] = c.publicadas
    assert aviso["private"] is False and "4111" not in aviso["content"]
    assert c.provedor.pedidos == []


@banco
def test_aviso_de_cartao_que_falha_alerta_sem_desfazer_o_turno(
    montar: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = montar(ProvedorFalso())

    def quebra(*_: object) -> None:
        raise RuntimeError("defeito ao montar o aviso")

    monkeypatch.setattr(c.servico.atendimento, "_responder", quebra)
    c.chegou("meu cartão é 4111 1111 1111 1111")  # número de teste publicado
    assert c.publicadas == [] and "resposta_nao_montada" in c.motivos()
    assert c.servico.consulta("SELECT count(*) FROM core.conversas_turno")[0][0] == 1


# --- Aceite 2: o grupo sem sugestão não recebe nota, nem em repetição ou recuperação -------------


@banco
def test_grupo_sem_sugestao_nao_gera_nota_nem_depois_de_reiniciar(montar: Any) -> None:
    c = montar(ProvedorFalso(), fracao=1.0)
    c.chegou()
    c.servico.volta(A)  # o aviso repetido do mesmo recado
    c.chegou("E a pequena?")
    # Processo novo, com outra fração: o grupo sorteado continua.
    c.ligar(fracao=0.0)
    c.servico.relogio.avancar(timedelta(minutes=2))
    c.chegou("Ainda aí?")
    assert c.publicadas == [] and c.provedor.pedidos == []
    assert c.servico.operacoes(A) == []
    assert c.fatos.tipos() == ["conversa_atribuida"] + ["sugestao_elegivel"] * 3
    assert {fato.grupo for fato in c.fatos.vistos} == {GrupoDaConversa.SEM_SUGESTAO}


# --- Pessoa no controle --------------------------------------------------------------------------


@banco
def test_atendente_que_assume_antes_nao_recebe_nota(montar: Any) -> None:
    c = montar(ProvedorFalso())
    c.servico.a.cliente_escreve(texto=PERGUNTA)
    c.servico.a.atendente_responde()
    c.servico.volta(A)
    assert c.publicadas == [] and c.provedor.pedidos == []


@banco
def test_atendente_que_assume_com_o_modelo_pensando_nao_recebe_nota(montar: Any) -> None:
    provedor = ProvedorComMeio(*UM_TURNO)
    c = montar(provedor)

    def assume() -> None:
        c.servico.a.atendente_responde()
        c.servico.atendimento.varrer(A)

    provedor.durante = assume
    c.chegou()
    assert c.publicadas == [] and c.servico.operacoes(A) == []
    assert c.fatos.tipos() == ["conversa_atribuida"]


# --- Chamado ao atendente (ADR-133) ---------------------------------------------------------------


@banco
def test_caso_de_pessoa_chama_o_atendente_em_nota_privada(montar: Any) -> None:
    c = montar(ProvedorFalso(Proposta(pessoa=MotivoDePessoa.SEGURANCA)))
    c.chegou("A torta tem leite? Tenho alergia.")
    [nota] = c.publicadas
    assert nota["private"] is True
    assert nota["content"].startswith(chamado.COMECO) and "alergia" in nota["content"]
    assert c.motivos() == ["copiloto_pessoa"]
    assert c.fatos.tipos() == ["conversa_atribuida", "sugestao_elegivel"]
    c.servico.volta(A)
    assert len(c.publicadas) == 1


@banco
def test_mensagem_sem_texto_chama_o_atendente_sem_modelo(montar: Any) -> None:
    c = montar(ProvedorFalso())
    c.chegou("")
    [nota] = c.publicadas
    assert nota["private"] is True and nota["content"] == chamado.SEM_TEXTO
    assert c.provedor.pedidos == [] and c.motivos() == ["copiloto_pessoa"]


@banco
def test_chamado_que_falha_nao_desfaz_o_turno(montar: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    c = montar(ProvedorFalso())

    def quebra(*_: object) -> None:
        raise RuntimeError("defeito ao montar o chamado")

    monkeypatch.setattr(c.servico.atendimento, "_por_nota", quebra)
    c.chegou("")
    assert c.publicadas == [] and c.motivos() == ["copiloto_pessoa"]
    assert c.servico.consulta("SELECT count(*) FROM core.conversas_turno")[0][0] == 1


@banco
def test_atendente_no_controle_nao_recebe_chamado(montar: Any) -> None:
    provedor = ProvedorComMeio(Proposta(pessoa=MotivoDePessoa.RECLAMACAO))
    c = montar(provedor)

    def assume() -> None:
        c.servico.a.atendente_responde()
        c.servico.atendimento.varrer(A)

    provedor.durante = assume
    c.chegou()
    assert c.publicadas == [] and c.servico.operacoes(A) == []


@banco
def test_canal_parado_nao_enfileira_chamado(montar: Any) -> None:
    c = montar(ProvedorFalso())
    c.paradas.parar(CANAL)
    c.chegou()
    assert c.publicadas == [] and c.servico.operacoes(A) == []


@banco
def test_canal_que_para_com_o_modelo_pensando_alerta_a_sugestao_perdida(montar: Any) -> None:
    provedor = ProvedorComMeio(PROPOSTA_FICTICIA)
    c = montar(provedor)
    provedor.durante = lambda: c.paradas.parar(CANAL)
    c.chegou()
    assert c.publicadas == [] and c.servico.operacoes(A) == ["falhou"]
    assert "recusado" in c.motivos()


@banco
def test_chamado_que_falha_depois_do_modelo_nao_desfaz_o_turno(
    montar: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    provedor = ProvedorComMeio(Proposta(pessoa=MotivoDePessoa.RECLAMACAO))
    c = montar(provedor)

    def quebra(*_: object) -> None:
        raise RuntimeError("defeito ao montar o chamado")

    monkeypatch.setattr(c.servico.atendimento, "_por_nota", quebra)
    c.chegou()
    assert c.publicadas == [] and c.motivos() == ["copiloto_pessoa"]
    assert c.servico.consulta("SELECT count(*) FROM core.conversas_turno")[0][0] == 1


@banco
def test_grupo_sem_sugestao_recebe_o_chamado_da_midia(montar: Any) -> None:
    c = montar(ProvedorFalso(), fracao=1.0)
    c.chegou()  # sorteia a conversa para o grupo sem sugestão
    assert c.publicadas == []
    c.servico.relogio.avancar(timedelta(minutes=2))
    c.chegou("")
    [nota] = c.publicadas
    assert nota["private"] is True and nota["content"] == chamado.SEM_TEXTO


# --- Falhas --------------------------------------------------------------------------------------


@banco
def test_modelo_fora_do_ar_alerta_e_chama_o_atendente(montar: Any) -> None:
    c = montar(ProvedorFalso(CodigoDaFalhaDoModelo.INDISPONIVEL))
    c.chegou()
    [nota] = c.publicadas
    assert nota["private"] is True and nota["content"] == chamado.SEM_SUGESTAO
    assert "sugestao_exibida" not in c.fatos.tipos()
    assert c.motivos() == ["copiloto_sem_modelo"]


@banco
def test_nota_que_sai_publica_alerta_e_para_as_notas_do_canal(montar: Any) -> None:
    c = montar(ProvedorFalso(*UM_TURNO, *UM_TURNO))
    chatwoot = c.servico.a.chatwoot
    criar = chatwoot._criar
    chatwoot._criar = lambda conversa, corpo: criar(conversa, corpo | {"private": False})
    c.chegou()
    assert c.paradas.parada(CANAL)
    assert "nota_exposta" in c.motivos()
    assert c.servico.operacoes(A) == ["falhou"]
    assert "sugestao_exibida" not in c.fatos.tipos()
    chatwoot._criar = criar
    pedidos, enviadas = len(c.provedor.pedidos), len(c.publicadas)
    c.ligar()  # o registro das notas paradas não se perde com o processo
    c.chegou("E a pequena?")
    assert len(c.publicadas) == enviadas and len(c.provedor.pedidos) == pedidos


def _tres_notas_na_fila(c: Copiloto) -> None:
    for conversa in (1, 2, 3):
        c.servico.a.cliente_escreve(conversa=conversa, texto=PERGUNTA)
    c.servico.atendimento.varrer(A)
    for _ in range(3):
        c.servico.atendimento.responder_turnos(A)
    assert c.servico.operacoes(A) == ["pendente"] * 3 and c.publicadas == []


def _expor_toda_nota(c: Copiloto) -> None:
    chatwoot = c.servico.a.chatwoot
    criar = chatwoot._criar
    chatwoot._criar = lambda conversa, corpo: criar(conversa, corpo | {"private": False})  # type: ignore[method-assign]


@banco
def test_nota_exposta_segura_as_que_ja_estavam_na_fila(montar: Any) -> None:
    c = montar(ProvedorFalso(*UM_TURNO, *UM_TURNO, *UM_TURNO))
    _tres_notas_na_fila(c)
    _expor_toda_nota(c)
    c.servico.atendimento.despachar(A)
    assert len(c.publicadas) == 1
    assert c.servico.operacoes(A) == ["falhou"] * 3


@banco
def test_notas_na_fila_nao_saem_depois_de_reiniciar_com_o_canal_parado(montar: Any) -> None:
    c = montar(ProvedorFalso(*UM_TURNO, *UM_TURNO, *UM_TURNO))
    _tres_notas_na_fila(c)
    c.paradas.parar(CANAL)
    c.ligar().despachar(A)
    assert c.publicadas == []
    assert c.servico.operacoes(A) == ["falhou"] * 3


@banco
def test_resultado_desconhecido_e_reconciliado_sem_repetir_a_nota(montar: Any) -> None:
    c = montar(ProvedorFalso(*UM_TURNO))
    c.servico.a.tempo_esgotado = "depois"  # o Chatwoot cria a nota e a resposta se perde
    c.chegou()
    assert c.servico.operacoes(A) == ["desconhecida"]
    assert "sugestao_exibida" not in c.fatos.tipos()
    c.servico.a.tempo_esgotado = None
    c.servico.relogio.avancar(timedelta(minutes=2))
    c.servico.volta(A)
    assert c.servico.operacoes(A) == ["aceita"]
    assert len(c.publicadas) == 1
    assert c.fatos.tipos().count("sugestao_exibida") == 1


@banco
def test_falha_no_registro_dos_fatos_nao_derruba_o_turno(montar: Any) -> None:
    c = montar(ProvedorFalso(*UM_TURNO))

    def quebra(*_: object) -> ResultadoDoRegistro:
        raise RuntimeError("registro fora do ar")

    c.fatos.registrar = quebra
    c.chegou()
    assert len(c.publicadas) == 1 and c.servico.operacoes(A) == ["aceita"]


@banco
def test_nota_nao_e_resposta_e_a_espera_do_cliente_alerta(montar: Any) -> None:
    c = montar(ProvedorFalso(*UM_TURNO))
    c.chegou()
    c.servico.relogio.avancar(timedelta(minutes=6))
    c.servico.atendimento.varrer(A)
    c.servico.atendimento.vigiar(A)
    c.servico.atendimento.entregar_alertas(A)
    assert "espera_vencida" in c.motivos()


# --- Montagem ------------------------------------------------------------------------------------


@banco
def test_copiloto_sem_registro_de_notas_paradas_nao_monta(montar: Any) -> None:
    c = montar(ProvedorFalso())
    ligacao = LigacaoDoCopiloto(
        escopo=c.publicacao.escopo,
        bot_id=c.publicacao.bot,
        fracao_sem_sugestao=0,
        pack=PackFalso(),
        destino=conversas.ProvedorLigado("fake", "sao-paulo", 0),
        provedor=c.provedor,
    )
    for copiloto, paradas in (
        ({CANAL: ligacao}, None),
        ({CanalRef(tenant_id=A, id="canal-9999"): ligacao}, NotasParadasEmMemoria()),
    ):
        with pytest.raises(ValueError):
            Atendimento(
                c.servico.engine,
                [c.servico.a.ligar()],
                chaves=c.servico.chaves,
                coletor=c.servico.alertas.append,
                relogio=c.servico.relogio,
                marcas=c.servico.marcas,
                copiloto=copiloto,
                notas_paradas=paradas,
            )


def test_notas_paradas_sobrevivem_ao_processo_e_so_religam_por_uma_pessoa(tmp_path: Path) -> None:
    pasta = tmp_path / "notas-paradas"
    with pytest.raises(ValueError):  # pasta que não está lá é volume não montado, não canal livre
        NotasParadasEmArquivo(pasta)
    pasta.mkdir()
    outro = CanalRef(tenant_id=B, id="canal-0001")
    registro = NotasParadasEmArquivo(pasta)
    assert not registro.parada(CANAL)
    assert registro.parar(CANAL)
    assert NotasParadasEmArquivo(pasta).parada(CANAL)
    assert not NotasParadasEmArquivo(pasta).parada(outro)
    [arquivo] = pasta.iterdir()
    arquivo.unlink()
    assert not NotasParadasEmArquivo(pasta).parada(CANAL)
    # A pasta some com o processo no ar: tudo parado, e o que não se grava é avisado.
    pasta.rmdir()
    assert registro.parada(outro)
    pasta.write_text("", encoding="utf-8")
    assert not registro.parar(outro) and registro.parada(outro)
