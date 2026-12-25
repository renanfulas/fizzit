"""Achados da revisão de segurança do PR #44 (C0.4c): cada teste falha sem a correção."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text

from contracts.canal import CanalRef
from contracts.fakes.rotas import DiretorioFalso, origem_ficticia
from contracts.rotas import OrigemAutenticada, RotaResolvida
from core.base.api import CifraIlegivel, transacao
from core.entrada.api import (
    MAXIMO_CREDENCIAL,
    Admitida,
    ContaDaTransacaoDivergente,
    ConteudoDivergente,
    Duplicada,
    EmQuarentena,
    Entrada,
    EventoAutenticado,
    ItemDaQuarentena,
    Preparado,
    QuarentenaVencida,
    Recusada,
    RequisicaoDeEntrada,
    ResultadoDaEntrada,
)
from core.entrada.tests.apoio import (
    CELULA,
    INICIO,
    NS,
    SEGREDOS,
    AutenticadorFalso,
    Cena,
    ChavesSobDemanda,
    CifraFalsa,
    SoResolver,
    cena,
    limites,
    requisicao,
)

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
CANAL_A = CanalRef(tenant_id=A, id="canal-0001")
TABELAS = ("entrada_evento", "entrada_quarentena", "entrada_quarentena_descarte")


@pytest.fixture
def banco(engine_app: Engine, engine_admin: Engine) -> Iterator[Engine]:
    lista = ", ".join(f"core.{t}" for t in TABELAS)
    with engine_admin.connect() as con:
        con.execute(text(f"TRUNCATE {lista}"))
    yield engine_app


def _receber(atual: Cena, engine: Engine, pedido: RequisicaoDeEntrada) -> ResultadoDaEntrada:
    passo = atual.entrada.preparar(pedido)
    if isinstance(passo, Recusada):
        return passo
    with transacao(engine, passo.conta) as tx:
        return atual.entrada.gravar(tx, passo)


def _contar(admin: Engine, tabela: str) -> int:
    with admin.connect() as con:
        return int(con.execute(text(f"SELECT count(*) FROM core.{tabela}")).scalar_one())


def _alertas(atual: Cena) -> dict[tuple[str, OrigemAutenticada | None], int]:
    return {(a.motivo, a.origem): a.quantidade for a in atual.entrada.drenar_alertas()}


# -- M1: o id do evento usado na deduplicação é o autenticado -------------------------------


@dataclass
class AutenticadorAssinado:
    """HMAC do segredo do namespace sobre origem e corpo; o id do evento sai do corpo assinado."""

    chamadas: int = 0

    @staticmethod
    def assinar(namespace: str, conexao: str, corpo: bytes) -> bytes:
        material = namespace.encode() + b"\x1f" + conexao.encode() + b"\x1f" + corpo
        return hmac.new(SEGREDOS[namespace], material, hashlib.sha256).hexdigest().encode()

    def autenticar(self, requisicao: RequisicaoDeEntrada) -> EventoAutenticado | None:
        self.chamadas += 1
        if requisicao.namespace not in SEGREDOS:
            return None
        esperada = self.assinar(requisicao.namespace, requisicao.conexao, requisicao.corpo)
        if not hmac.compare_digest(requisicao.credencial, esperada):
            return None
        return EventoAutenticado(
            origem=OrigemAutenticada(namespace=requisicao.namespace, conexao=requisicao.conexao),
            id_evento=str(json.loads(requisicao.corpo)["id"]),
        )


@pytest.mark.banco
def test_id_alegado_trocado_com_a_mesma_credencial_nao_admite_de_novo(
    banco: Engine, engine_admin: Engine
) -> None:
    origem = origem_ficticia("inbox-0001", namespace=NS)
    atual = cena(DiretorioFalso(vinculos=[(origem, CANAL_A)]))
    fonte = ChavesSobDemanda()
    atual = replace(
        atual,
        entrada=Entrada(
            celula=CELULA,
            diretorio=SoResolver(atual.diretorio),
            autenticador=AutenticadorAssinado(),
            cifra=CifraFalsa(),
            chaves=fonte,
            limites=limites(),
            relogio=atual.relogio,
            entregar=atual.entregas,
        ),
    )
    corpo = b'{"id": "evento-0001", "content": "Cliente Teste"}'
    credencial = AutenticadorAssinado.assinar(NS, "inbox-0001", corpo)
    resultados = [
        _receber(atual, banco, requisicao(alegado, corpo=corpo, credencial=credencial))
        for alegado in ("alegado-0001", "alegado-0002", "alegado-0003")
    ]
    assert [type(r) for r in resultados] == [Admitida, Duplicada, Duplicada]
    assert [e.id_evento for _, e in atual.entregas.feitas] == ["evento-0001"]
    from core.entrada.infra.id_evento import decifrar_id

    with engine_admin.connect() as con:
        ids = [
            decifrar_id(
                fonte(A), bytes(r.id_evento_cifrado), tabela=b"core.entrada_evento", linha=r.id
            )
            for r in con.execute(text("SELECT id, id_evento_cifrado FROM core.entrada_evento"))
        ]
    assert ids == ["evento-0001"]
    assert ("colisao", origem) not in _alertas(atual)


class AutenticadorAntigo:
    """Devolve só a origem, sem o id autenticado (o Protocol anterior): não autentica."""

    def autenticar(self, requisicao: RequisicaoDeEntrada) -> object:
        return OrigemAutenticada(namespace=requisicao.namespace, conexao=requisicao.conexao)


class AutenticadorDeIdRuim:
    def autenticar(self, requisicao: RequisicaoDeEntrada) -> EventoAutenticado:
        origem = OrigemAutenticada(namespace=requisicao.namespace, conexao=requisicao.conexao)
        return EventoAutenticado(origem=origem, id_evento="id com espaço")


def _entrada(autenticador: Any) -> Entrada:
    atual = cena()
    return Entrada(
        celula=CELULA,
        diretorio=SoResolver(atual.diretorio),
        autenticador=autenticador,
        cifra=CifraFalsa(),
        chaves=ChavesSobDemanda(),
        limites=limites(),
        relogio=atual.relogio,
        entregar=atual.entregas,
    )


def test_autenticacao_sem_o_id_do_evento_ou_com_id_fora_do_formato_nao_passa() -> None:
    assert _entrada(AutenticadorAntigo()).preparar(requisicao("e-1")) == Recusada("nao_autenticada")
    assert _entrada(AutenticadorDeIdRuim()).preparar(requisicao("e-1")) == Recusada("invalida")


# -- M2: mesmo (namespace, id_evento) com conteúdo diferente dá alerta `colisao` -------------


@pytest.mark.banco
@pytest.mark.parametrize("conexao", ["inbox-0100", "inbox-0001"], ids=["conta", "quarentena"])
def test_mesmo_id_com_conteudo_diferente_e_duplicada_com_alerta_de_colisao(
    banco: Engine, engine_admin: Engine, conexao: str
) -> None:
    conhecida = origem_ficticia("inbox-0100", namespace=NS)
    atual = cena(DiretorioFalso(vinculos=[(conhecida, CANAL_A)]))
    origem = origem_ficticia(conexao, namespace=NS)
    primeiro = _receber(atual, banco, requisicao("e-1", conexao=conexao, corpo=b"primeiro"))
    assert isinstance(primeiro, Admitida | EmQuarentena)
    atual.entrada.drenar_alertas()
    # A mesma entrega repetida (retry do provedor) é Duplicada silenciosa.
    igual = _receber(atual, banco, requisicao("e-1", conexao=conexao, corpo=b"primeiro"))
    assert isinstance(igual, Duplicada)
    assert _alertas(atual) == {}
    # O mesmo par com outro conteúdo: não entra, ACK, e alerta agregado sem payload.
    outro = _receber(atual, banco, requisicao("e-1", conexao=conexao, corpo=b"MARCADOR-OUTRO"))
    assert isinstance(outro, Duplicada) and outro.ack is True
    alertas = atual.entrada.drenar_alertas()
    assert [(a.motivo, a.origem, a.quantidade) for a in alertas] == [("colisao", origem, 1)]
    assert all("MARCADOR" not in repr(a) and "e-1" not in repr(a) for a in alertas)
    assert len(atual.entregas.feitas) == (1 if conexao == "inbox-0100" else 0)
    tabela = "entrada_evento" if conexao == "inbox-0100" else "entrada_quarentena"
    assert _contar(engine_admin, tabela) == 1


# -- M4: item vencido não é listado nem reprocessado, mesmo sem o descarte rodar -------------


@pytest.mark.banco
def test_item_vencido_nao_lista_nem_reprocessa_sem_o_descarte(
    banco: Engine, engine_admin: Engine
) -> None:
    atual = cena(retencao=timedelta(hours=1))
    origem = origem_ficticia("inbox-0001", namespace=NS)
    assert isinstance(_receber(atual, banco, requisicao("e-1")), EmQuarentena)
    atual.diretorio.vincular(origem, CANAL_A)
    entrada = atual.entrada
    with transacao(banco, entrada.conta_da_quarentena) as tx:
        (item,) = entrada.listar_quarentena(tx, origem)
    assert item.expira_em == INICIO + timedelta(hours=1)
    passo = entrada.preparar_reprocesso(item)
    assert passo is not None and passo.expira_em == item.expira_em

    # O relógio passa do prazo e o descarte ainda não rodou.
    atual.relogio.avancar(hours=1)
    with transacao(banco, entrada.conta_da_quarentena) as tx:
        assert entrada.listar_quarentena(tx, origem) == []
    assert entrada.preparar_reprocesso(item) is None
    # O `Preparado` obtido antes do prazo também não grava depois dele.
    with pytest.raises(QuarentenaVencida), transacao(banco, passo.conta) as tx:
        entrada.gravar(tx, passo)
    assert atual.entregas.feitas == []
    assert _contar(engine_admin, "entrada_evento") == 0
    assert _contar(engine_admin, "entrada_quarentena") == 1  # o descarte é quem apaga


# -- B1: `Preparado` só vai para a conta da rota ---------------------------------------------


def test_preparado_recusa_conta_diferente_da_rota() -> None:
    conhecida = origem_ficticia("inbox-0100", namespace=NS)
    atual = cena(DiretorioFalso(vinculos=[(conhecida, CANAL_A)]))
    para_a = atual.entrada.preparar(requisicao("e-1", conexao="inbox-0100"))
    para_quarentena = atual.entrada.preparar(requisicao("e-2"))
    assert isinstance(para_a, Preparado) and isinstance(para_quarentena, Preparado)
    with pytest.raises(ValueError):
        replace(para_a, conta=B)
    with pytest.raises(ValueError):
        replace(para_a, conta=atual.entrada.conta_da_quarentena)
    with pytest.raises(ValueError):
        replace(para_quarentena, conta=B)


@pytest.mark.banco
def test_gravar_confere_a_rota_mesmo_com_preparado_adulterado(
    banco: Engine, engine_admin: Engine
) -> None:
    conhecida = origem_ficticia("inbox-0100", namespace=NS)
    atual = cena(DiretorioFalso(vinculos=[(conhecida, CANAL_A)]))
    passo = atual.entrada.preparar(requisicao("e-1", conexao="inbox-0100"))
    assert isinstance(passo, Preparado)
    object.__setattr__(passo, "conta", B)  # contorna o __post_init__
    with pytest.raises(ContaDaTransacaoDivergente), transacao(banco, B) as tx:
        atual.entrada.gravar(tx, passo)
    assert _contar(engine_admin, "entrada_evento") == 0
    assert atual.entregas.feitas == []


# -- B3: credencial enorme é recusada antes de autenticar ------------------------------------


def test_credencial_enorme_nao_chega_ao_autenticador() -> None:
    atual = cena()
    enorme = requisicao("e-1", credencial=b"c" * 10_000_000)
    assert atual.entrada.preparar(enorme) == Recusada("tamanho")
    assert atual.autenticador.chamadas == 0
    no_limite = requisicao("e-1", credencial=b"c" * MAXIMO_CREDENCIAL)
    assert atual.entrada.preparar(no_limite) == Recusada("nao_autenticada")
    assert atual.autenticador.chamadas == 1
    um_acima = requisicao("e-1", credencial=b"c" * (MAXIMO_CREDENCIAL + 1))
    assert atual.entrada.preparar(um_acima) == Recusada("tamanho")
    assert atual.autenticador.chamadas == 1


# -- B4: cifrado divergente ou ilegível no reprocesso gera alerta agregado ------------------


class CifraQuebrada(CifraFalsa):
    def decifrar(self, dado: bytes) -> bytes:
        raise CifraIlegivel("cifrado não abre com esta chave")


def _item(origem: OrigemAutenticada, id_evento: str, cifrado: bytes) -> ItemDaQuarentena:
    return ItemDaQuarentena(
        id=uuid.uuid4(),
        origem=origem,
        id_evento=id_evento,
        recebido_em=INICIO,
        expira_em=INICIO + timedelta(hours=1),
        conteudo_cifrado=cifrado,
    )


def test_conteudo_divergente_ou_ilegivel_no_reprocesso_gera_alerta() -> None:
    from core.entrada.dominio.envelope import empacotar

    origem = origem_ficticia("inbox-0001", namespace=NS)
    atual = cena(DiretorioFalso(vinculos=[(origem, CANAL_A)]))
    marcador = b"MARCADOR-" + b"DIVERGENTE-0001"
    de_outra_linha = CifraFalsa().cifrar(empacotar(origem, "evento-0002", marcador))
    with pytest.raises(ConteudoDivergente):
        atual.entrada.preparar_reprocesso(_item(origem, "evento-0001", de_outra_linha))
    alertas = atual.entrada.drenar_alertas()
    assert [(a.motivo, a.origem, a.quantidade) for a in alertas] == [
        ("conteudo_divergente", origem, 1)
    ]
    assert all(marcador.decode() not in repr(a) and "evento" not in repr(a) for a in alertas)

    quebrada = Entrada(
        celula=CELULA,
        diretorio=SoResolver(atual.diretorio),
        autenticador=AutenticadorFalso(),
        cifra=CifraQuebrada(),
        chaves=ChavesSobDemanda(),
        limites=limites(),
        relogio=atual.relogio,
        entregar=atual.entregas,
    )
    with pytest.raises(CifraIlegivel):
        quebrada.preparar_reprocesso(_item(origem, "evento-0001", b"x"))
    assert [(a.motivo, a.quantidade) for a in quebrada.drenar_alertas()] == [
        ("conteudo_divergente", 1)
    ]


# -- Diretório que devolve a rota de outra origem -------------------------------------------


def test_rota_de_outra_origem_nao_e_aceita() -> None:
    pedida = origem_ficticia("inbox-0001", namespace=NS)
    outra = origem_ficticia("inbox-0002", namespace=NS)

    class DiretorioTrocado:
        def resolver(self, consultada: object) -> object:
            return RotaResolvida(
                origem=outra,
                tenant_id=A,
                canal=CANAL_A,
                celula=CELULA,
                vinculo="vinculo-0001",
                geracao=1,
            )

    atual = cena()
    entrada = Entrada(
        celula=CELULA,
        diretorio=DiretorioTrocado(),  # type: ignore[arg-type]
        autenticador=AutenticadorFalso(),
        cifra=CifraFalsa(),
        chaves=ChavesSobDemanda(),
        limites=limites(),
        relogio=atual.relogio,
        entregar=atual.entregas,
    )
    passo = entrada.preparar(requisicao("e-1", conexao=pedida.conexao))
    assert isinstance(passo, Preparado)
    assert passo.rota is None and passo.conta == entrada.conta_da_quarentena
    item = _item(pedida, "e-1", b"qualquer")
    assert entrada.preparar_reprocesso(item) is None


# -- COLLATE "C" nas colunas de origem e id do evento ----------------------------------------


@pytest.mark.banco
def test_origem_e_id_do_evento_com_colacao_c_e_comparacao_exata(
    banco: Engine, engine_admin: Engine
) -> None:
    with engine_admin.connect() as con:
        linhas = con.execute(
            text(
                "SELECT c.relname, a.attname, co.collname, co.collisdeterministic "
                "FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "JOIN pg_collation co ON co.oid = a.attcollation "
                "WHERE n.nspname = 'core' AND c.relname LIKE 'entrada\\_%' "
                "AND a.attname IN ('namespace', 'conexao', 'id_evento_indice') "
                "AND c.relkind = 'r'"
            )
        ).all()
    # 9 da C0.4c (evento, quarentena, descarte) e 2 do envelope da C0.6 (namespace e o id do
    # evento, que desde o issue #54 só existe como índice cego, `id_evento_indice`).
    assert len(linhas) == 11
    assert {(str(r[2]), bool(r[3])) for r in linhas} == {("C", True)}
    # Igualdade exata: ids que só diferem por maiúscula são eventos diferentes.
    conhecida = origem_ficticia("inbox-0100", namespace=NS)
    atual = cena(DiretorioFalso(vinculos=[(conhecida, CANAL_A)]))
    for id_evento in ("evento-a", "EVENTO-A", "Evento-A"):
        assert isinstance(
            _receber(atual, banco, requisicao(id_evento, conexao="inbox-0100")), Admitida
        )
    assert _contar(engine_admin, "entrada_evento") == 3
