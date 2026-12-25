"""Aceite da C1.6: registro de decisão cifrado com a chave da conta e com retenção."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from contracts.catalogo import EscopoDoCatalogo
from contracts.fakes.catalogo import AUTOR_FICTICIO, escopo_ficticio
from contracts.fakes.pack import PackFalso
from contracts.fakes.provedor_de_modelo import (
    CHAMADA_FICTICIA,
    MODELO_FICTICIO,
    PROPOSTA_FICTICIA,
    USO_FICTICIO,
)
from contracts.pack import Sugestao
from contracts.privacidade import MARCADOR_CARTAO
from contracts.provedor_de_modelo import (
    ChamadasDoModelo,
    CodigoDaFalhaDoModelo,
    FalaDoCliente,
    RespostaDaFerramenta,
)
from core.base.api import (
    ChaveDaConta,
    ChaveDeOutraConta,
    CifraIlegivel,
    chave_da_conta,
    criar_chave_da_conta,
    transacao,
)
from core.configuracao import api as configuracao
from core.kernel import api
from core.kernel.api import DecisaoDoCopiloto
from core.organizacao import api as organizacao

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
AGORA = datetime(2026, 12, 24, 12, tzinfo=UTC)
FALA = "Quero a torta de MARCADOR-DA-FALA"
SUGESTAO = "Temos a torta MARCADOR-DA-SUGESTAO"
CARTAO = "4111111111111111"  # número de teste publicado


class _Cofre:
    def __init__(self) -> None:
        self.guardadas: dict[str, bytes] = {}

    def ler(self, conta: str) -> bytes | None:
        return self.guardadas.get(conta)

    def gravar_se_ausente(self, conta: str, embrulhada: bytes) -> bool:
        return self.guardadas.setdefault(conta, embrulhada) is embrulhada

    def apagar(self, conta: str) -> None:
        self.guardadas.pop(conta, None)


def _chave(conta: str) -> ChaveDaConta:
    cofre, mestra = _Cofre(), os.urandom(32)
    criar_chave_da_conta(cofre, mestra, conta)
    return chave_da_conta(cofre, mestra, conta)


@pytest.fixture(scope="module")
def chaves() -> dict[str, ChaveDaConta]:
    return {A: _chave(A), B: _chave(B)}


def _publicado(engine: Engine, conta: str = A, *, retencao: int = 30) -> EscopoDoCatalogo:
    """Escopo novo com a versão 1 da configuração publicada."""
    conteudo = configuracao.ConfiguracaoDoCopiloto(
        provedor="fake",
        regiao="sao-paulo",
        retencao_no_provedor_em_dias=0,
        modelo=MODELO_FICTICIO,
        maximo_de_tokens=500,
        prazo_em_segundos=5,
        maximo_de_chamadas=4,
        instrucoes="Interprete a fala.",
        pack=configuracao.fixar_pack(PackFalso().manifesto),
        ferramentas=configuracao.fixar_ferramentas(PackFalso().manifesto),
        informacoes=(),
        retencao_da_decisao_em_dias=retencao,
    )
    autor = AUTOR_FICTICIO
    with transacao(engine, conta) as tx:
        marca = organizacao.criar_marca(tx, "Marca")
        empresa = organizacao.criar_empresa(tx, "Empresa XXXX")
        loja = organizacao.criar_loja(tx, empresa, "Loja", "America/Sao_Paulo")
        organizacao.ligar_marca_a_loja(tx, loja, marca)
        escopo = escopo_ficticio(conta, str(loja), str(marca))
        candidata = configuracao.registrar_candidata(tx, escopo, conteudo, autor=autor)
        for tipo in configuracao.TipoDeVerificacao:
            configuracao.registrar_verificacao(
                tx, escopo, candidata, tipo, aprovada=True, evidencia="ensaio-0001", autor=autor
            )
        configuracao.publicar(tx, escopo, candidata, esperada=None, autor=autor)
    return escopo


def _decisao(**mudancas: Any) -> DecisaoDoCopiloto:
    campos: dict[str, Any] = {
        "mensagens": (
            FalaDoCliente(texto=FALA),
            ChamadasDoModelo(chamadas=(CHAMADA_FICTICIA,)),
            RespostaDaFerramenta(chamada=CHAMADA_FICTICIA.id, conteudo='{"itens":[]}'),
        ),
        "modelo": MODELO_FICTICIO,
        "uso": USO_FICTICIO,
        "proposta": PROPOSTA_FICTICIA,
        "resposta": Sugestao(texto=SUGESTAO),
    }
    return DecisaoDoCopiloto(**{**campos, **mudancas})


def _registrar(
    engine: Engine,
    chave: ChaveDaConta,
    escopo: EscopoDoCatalogo,
    turno: uuid.UUID,
    decisao: DecisaoDoCopiloto | None = None,
    *,
    conversa: uuid.UUID | None = None,
    versao: int = 1,
    agora: datetime = AGORA,
) -> bool:
    with transacao(engine, escopo.tenant_id) as tx:
        return api.registrar_decisao(
            tx,
            chave,
            turno=turno,
            conversa=conversa or turno,
            escopo=escopo,
            configuracao_versao=versao,
            decisao=decisao or _decisao(),
            agora=agora,
        )


def _ler(
    engine: Engine, chave: ChaveDaConta, turno: uuid.UUID, agora: datetime = AGORA
) -> api.DecisaoRegistrada | None:
    with transacao(engine, chave.conta, somente_leitura=True) as tx:
        return api.ler_decisao(tx, chave, turno, agora=agora)


# --- Conteúdo ------------------------------------------------------------------------------------


def test_proposta_e_falha_nao_vem_juntas_nem_resposta_sem_proposta() -> None:
    falha = CodigoDaFalhaDoModelo.TEMPO_ESGOTADO
    with pytest.raises(ValidationError):
        _decisao(falha=falha)
    with pytest.raises(ValidationError):
        _decisao(proposta=None)
    assert _decisao(proposta=None, resposta=None, falha=falha).falha is falha


def test_repr_nao_mostra_fala_nem_sugestao() -> None:
    assert "MARCADOR" not in repr(_decisao())


# --- Cifra ---------------------------------------------------------------------------------------


@pytest.mark.banco
def test_registro_fica_cifrado_e_so_abre_com_a_chave_da_conta(
    engine_app: Engine, chaves: dict[str, ChaveDaConta]
) -> None:
    escopo, turno = _publicado(engine_app), uuid.uuid4()
    assert _registrar(engine_app, chaves[A], escopo, turno)
    with transacao(engine_app, A, somente_leitura=True) as tx:
        linha = tx.execute(
            text("SELECT d.*, d::text AS tudo FROM core.kernel_decisao d WHERE turno_id = :i"),
            {"i": turno},
        ).one()
    for trecho in ("MARCADOR-DA-FALA", "MARCADOR-DA-SUGESTAO", MODELO_FICTICIO):
        assert trecho.encode() not in bytes(linha.conteudo)
        assert trecho not in linha.tudo and trecho.encode().hex() not in linha.tudo

    aberta = _ler(engine_app, chaves[A], turno)
    assert aberta is not None
    assert aberta.conteudo == _decisao()
    assert (aberta.escopo, aberta.configuracao_versao) == (escopo, 1)
    # Outra chave da mesma conta não abre; a de outra conta nem chega à tabela.
    with pytest.raises(CifraIlegivel):
        _ler(engine_app, _chave(A), turno)
    with pytest.raises(ChaveDeOutraConta), transacao(engine_app, A) as tx:
        api.ler_decisao(tx, chaves[B], turno, agora=AGORA)
    assert _ler(engine_app, chaves[B], turno) is None


@pytest.mark.banco
def test_cifrado_de_um_turno_nao_abre_em_outro(
    engine_app: Engine, chaves: dict[str, ChaveDaConta]
) -> None:
    escopo, turno, copia = _publicado(engine_app), uuid.uuid4(), uuid.uuid4()
    _registrar(engine_app, chaves[A], escopo, turno)
    colunas = "conversa_id, marca_id, loja_id, configuracao_versao, conteudo, registrada_em"
    with transacao(engine_app, A) as tx:
        tx.execute(
            text(
                f"INSERT INTO core.kernel_decisao (tenant_id, turno_id, {colunas}, expira_em) "
                f"SELECT tenant_id, :novo, {colunas}, expira_em "
                "FROM core.kernel_decisao WHERE turno_id = :i"
            ),
            {"novo": copia, "i": turno},
        )
    with pytest.raises(CifraIlegivel):
        _ler(engine_app, chaves[A], copia)


@pytest.mark.banco
def test_cartao_escrito_pelo_modelo_ou_pelo_pack_nao_e_gravado(
    engine_app: Engine, chaves: dict[str, ChaveDaConta]
) -> None:
    escopo, turno = _publicado(engine_app), uuid.uuid4()
    chamada = CHAMADA_FICTICIA.model_copy(update={"argumentos": f'{{"termo":"{CARTAO}"}}'})
    decisao = _decisao(
        mensagens=(
            FalaDoCliente(texto="Oi"),
            ChamadasDoModelo(chamadas=(chamada,)),
            RespostaDaFerramenta(chamada=chamada.id, conteudo="{}"),
        ),
        resposta=Sugestao(texto=f"{'x' * 3980} {CARTAO}"),  # o marcador não cabe inteiro
    )
    assert _registrar(engine_app, chaves[A], escopo, turno, decisao)
    assert not _registrar(engine_app, chaves[A], escopo, turno, decisao)
    aberta = _ler(engine_app, chaves[A], turno)
    assert aberta is not None
    gravado = aberta.conteudo.model_dump_json()
    assert CARTAO not in gravado and MARCADOR_CARTAO in gravado


# --- Retenção ------------------------------------------------------------------------------------


@pytest.mark.banco
def test_vencida_nao_se_le_e_e_apagada_em_lotes(
    engine_app: Engine, chaves: dict[str, ChaveDaConta]
) -> None:
    curta, longa = _publicado(engine_app, retencao=10), _publicado(engine_app, retencao=20)
    da_b = _publicado(engine_app, B, retencao=10)
    vencidas, viva, alheia = [uuid.uuid4() for _ in range(3)], uuid.uuid4(), uuid.uuid4()
    # Data própria do teste: nenhum registro dos outros testes vence nela.
    antes = AGORA - timedelta(days=1000)
    for turno in vencidas:
        _registrar(engine_app, chaves[A], curta, turno, agora=antes)
    _registrar(engine_app, chaves[A], longa, viva, agora=antes)
    _registrar(engine_app, chaves[B], da_b, alheia, agora=antes)

    prazo = antes + timedelta(days=10)
    na_vespera = _ler(engine_app, chaves[A], vencidas[0], prazo - timedelta(seconds=1))
    assert na_vespera is not None and na_vespera.expira_em == prazo
    assert _ler(engine_app, chaves[A], vencidas[0], prazo) is None

    def ha_vencida(antes_de: datetime) -> bool:
        with transacao(engine_app, A, somente_leitura=True) as tx:
            return api.ha_decisao_vencida(tx, antes=antes_de)

    assert not ha_vencida(prazo) and ha_vencida(prazo + timedelta(seconds=1))
    apagadas = []
    for _ in range(3):
        with transacao(engine_app, A) as tx:
            apagadas.append(api.apagar_decisoes_vencidas(tx, agora=prazo, lote=2))
    assert apagadas == [2, 1, 0]
    assert not ha_vencida(prazo + timedelta(seconds=1))
    assert _ler(engine_app, chaves[A], vencidas[0], antes) is None
    assert _ler(engine_app, chaves[A], viva, prazo) is not None
    assert _ler(engine_app, chaves[B], alheia, antes) is not None


@pytest.mark.banco
def test_decisao_sem_configuracao_publicada_e_recusada(
    engine_app: Engine, chaves: dict[str, ChaveDaConta]
) -> None:
    escopo, turno = _publicado(engine_app), uuid.uuid4()
    with pytest.raises(api.ConfiguracaoNaoPublicada):
        _registrar(engine_app, chaves[A], escopo, turno, versao=2)
    assert _ler(engine_app, chaves[A], turno) is None


# --- Um registro por turno, que não muda ---------------------------------------------------------


@pytest.mark.banco
def test_repetir_o_turno_conserva_o_primeiro_registro(
    engine_app: Engine, chaves: dict[str, ChaveDaConta]
) -> None:
    escopo, turno = _publicado(engine_app), uuid.uuid4()
    assert _registrar(engine_app, chaves[A], escopo, turno)
    primeira = _ler(engine_app, chaves[A], turno)
    depois = AGORA + timedelta(hours=1)
    assert not _registrar(engine_app, chaves[A], escopo, turno, agora=depois)
    with pytest.raises(api.DecisaoDivergente):
        _registrar(engine_app, chaves[A], escopo, turno, _decisao(resposta=None))
    with pytest.raises(api.DecisaoDivergente):
        _registrar(engine_app, chaves[A], escopo, turno, conversa=uuid.uuid4())
    assert _ler(engine_app, chaves[A], turno) == primeira
    with pytest.raises(DBAPIError, match="não se altera"), transacao(engine_app, A) as tx:
        tx.execute(text("UPDATE core.kernel_decisao SET expira_em = expira_em + interval '1 day'"))


@pytest.mark.banco
def test_rls_esconde_o_registro_de_outra_conta(
    engine_app: Engine, chaves: dict[str, ChaveDaConta]
) -> None:
    escopo, turno = _publicado(engine_app), uuid.uuid4()
    _registrar(engine_app, chaves[A], escopo, turno)
    alvo = {"i": turno}
    with transacao(engine_app, B) as tx:
        onde = "core.kernel_decisao WHERE turno_id = :i"
        assert tx.execute(text(f"SELECT count(*) FROM {onde}"), alvo).scalar_one() == 0
        assert tx.execute(text(f"DELETE FROM {onde}"), alvo).rowcount == 0
    assert _ler(engine_app, chaves[A], turno) is not None


@pytest.mark.banco
def test_rls_recusa_gravar_o_registro_em_nome_de_outra_conta(engine_app: Engine) -> None:
    escopo = _publicado(engine_app)
    with pytest.raises(DBAPIError, match="row-level security"), transacao(engine_app, B) as tx:
        tx.execute(
            text(
                "INSERT INTO core.kernel_decisao (tenant_id, turno_id, conversa_id, marca_id, "
                "loja_id, configuracao_versao, conteudo, registrada_em, expira_em) VALUES "
                "(:t, :u, :u, :m, :l, 1, 'x', now(), now() + interval '1 day')"
            ),
            {"t": A, "u": uuid.uuid4(), "m": escopo.marca.id, "l": escopo.loja.id},
        )
