"""Mensagem que a interpretação recusa vira item de quarentena na própria conta (ADR-100, 1(a)).

- Na borda: `EmQuarentena(motivo="interpretacao")` e 200 só depois do commit da cópia (ADR-02,
  ADR-71); `tenant_id` da conta da rota; corpo, id do evento e índice cego com a chave da conta
  (ADR-11, ADR-98); alerta durável `interpretacao` com referência ao item, sem corpo nem id.
- Se a cópia não persiste (backlog, taxa, limites ausentes, erro do banco): 429 ou 503, nunca 200;
  nada fica, nem o alerta durável; sai o alerta agregado `interpretacao` e o do motivo.
- Backlog e taxa por conta e por namespace, fora do orçamento da célula: uma conta cheia não
  impede a cópia da outra (ADR-06).
- Repetir e reprocessar não duplicam; o item não existe para outra conta (RLS); reprocesso segue o
  protocolo do #78; retenção da conta e descarte sem conteúdo com alerta durável `descarte`.
- Banco: `motivo` amarra a pseudo-conta a `sem_rota` e a conta real a `interpretacao`;
  `core.entrada_evento` segue recusando a pseudo-conta.

Dados fictícios: `conta-aaaaaaaaaaaaaaaag`, `conta-bbbbbbbbbbbbbbbbr`, "Cliente Teste", ids
sintéticos e marcadores montados em tempo de execução.
"""

from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any, cast

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError

from contracts.interpretacao import MensagemRecebida
from contracts.rotas import OrigemAutenticada
from core.entrada import api
from core.entrada.tests.apoio import ChavesSobDemanda, CifraFalsa
from core.entrada.tests.apoio_ingress import (
    INBOX_A,
    INBOX_B,
    NS_A,
    NS_B,
    A,
    B,
    contar,
    limites_da_conta,
    linhas,
    montar,
    pendentes,
    receber,
    requisicao,
    wamid_sintetico,
)

ORIGEM_A = OrigemAutenticada(namespace=NS_A, conexao=INBOX_A)
ORIGEM_B = OrigemAutenticada(namespace=NS_B, conexao=INBOX_B)
MARCADOR = "MARCADOR-" + "VENENO-CONTA"


def _veneno(numero: int = 1) -> bytes:
    """Corpo que o interpretador do teste não lê (não é JSON), com o marcador."""
    return f"{MARCADOR}-{numero:04d}".encode()


def _alertas(ingress: Any) -> dict[tuple[str, Any], int]:
    return {(a.motivo, a.origem): a.quantidade for a in ingress.entrada.drenar_alertas()}


def _duraveis(engine: Engine, conta: str) -> list[Any]:
    from core.base.api import transacao
    from core.efeitos.api import listar_alertas_pendentes

    with transacao(engine, conta, somente_leitura=True) as tx:
        return listar_alertas_pendentes(tx, modulo=api.MODULO_DO_ALERTA)


def _itens(engine: Engine, ingress: Any, conta: str, origem: OrigemAutenticada) -> list[Any]:
    from core.base.api import transacao

    with transacao(engine, conta, somente_leitura=True) as tx:
        return list(ingress.entrada.listar_quarentena_da_conta(tx, origem))


class _LeTudo:
    """O conector já corrigido: lê qualquer corpo como uma mensagem fictícia."""

    def __init__(self) -> None:
        self.chamadas = 0

    def interpretar(self, origem: OrigemAutenticada, conteudo: bytes) -> MensagemRecebida:
        self.chamadas += 1
        return MensagemRecebida(
            conversa="conversa-0001",
            remetente="remetente-0001",
            id_mensagem=wamid_sintetico(f"corrigido-{self.chamadas}"),
            texto="Cliente Teste",
            midias=(),
        )


def _corrigir_conector(ingress: Any, chaves: dict[str, Any]) -> _LeTudo:
    leitor = _LeTudo()
    ingress.envelopes = api.Envelopes(chaves=ChavesSobDemanda(chaves), interpretador=leitor)
    ingress.entrada._entregar = ingress.envelopes.entregar
    return leitor


# ---------------------------------------------------------------------------------------------
# Borda
# ---------------------------------------------------------------------------------------------


@pytest.mark.banco
def test_mensagem_venenosa_vira_item_cifrado_na_conta_com_alerta_duravel(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    ingress = montar(chaves)
    resposta = receber(banco_ingress, ingress, requisicao("evento-veneno-0001", _veneno()))
    assert resposta.resultado == api.EmQuarentena(motivo="interpretacao")
    assert resposta.status == 200
    assert contar(engine_admin, "entrada_evento") == 0
    assert contar(engine_admin, "entrada_envelope") == 0
    with engine_admin.connect() as con:
        [linha] = con.execute(
            text(
                "SELECT tenant_id, motivo, conteudo_cifrado, expira_em FROM core.entrada_quarentena"
            )
        ).all()
    assert linha.tenant_id == A and linha.motivo == "interpretacao"
    # Não é a cifra da pseudo-conta: é a chave da conta.
    assert not bytes(linha.conteudo_cifrado).startswith(CifraFalsa.PREFIXO)
    # Retenção da conta (30 dias no apoio), não o prazo curto da quarentena sem conta (24 h).
    assert linha.expira_em == ingress.relogio() + timedelta(days=30)

    [item] = _itens(banco_ingress, ingress, A, ORIGEM_A)
    assert item.motivo == "interpretacao" and item.conta == A
    assert item.id_evento == "evento-veneno-0001"
    [alerta] = _duraveis(banco_ingress, A)
    assert alerta.modulo == "entrada" and alerta.motivo == "interpretacao"
    assert alerta.referencia == item.id and alerta.acao is None and alerta.classe is None
    # Nada do corpo nem do id do evento em claro em tabela nenhuma da entrada ou dos alertas.
    for texto in [*linhas(engine_admin, "entrada_"), *linhas(engine_admin, "efeitos_alerta")]:
        assert MARCADOR not in texto and "evento-veneno" not in texto
    alertas = _alertas(ingress)
    assert alertas == {("interpretacao", ORIGEM_A): 1}
    assert MARCADOR not in repr(alertas) and MARCADOR not in repr(resposta)


@pytest.mark.banco
def test_repetir_nao_duplica_item_nem_alerta_duravel(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    ingress = montar(chaves)
    req = requisicao("evento-veneno-0002", _veneno(2))
    resultados = [receber(banco_ingress, ingress, req) for _ in range(3)]
    assert [r.resultado for r in resultados] == [
        api.EmQuarentena(motivo="interpretacao"),
        api.Duplicada(),
        api.Duplicada(),
    ]
    assert all(r.status == 200 for r in resultados)
    assert contar(engine_admin, "entrada_quarentena") == 1
    assert len(_duraveis(banco_ingress, A)) == 1
    # Mesmo id de evento com outro corpo: ACK sem item novo e alerta `colisao`.
    _alertas(ingress)
    outro = receber(banco_ingress, ingress, requisicao("evento-veneno-0002", _veneno(3)))
    assert outro.resultado == api.Duplicada()
    assert contar(engine_admin, "entrada_quarentena") == 1
    assert _alertas(ingress) == {("interpretacao", ORIGEM_A): 1, ("colisao", ORIGEM_A): 1}


@pytest.mark.banco
def test_colisao_na_quarentena_da_conta_da_200_e_alerta_duravel_sem_gravar_o_corpo_novo(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    """Issue #88, B4: mesmo id do evento com outro corpo. O ACK (200) e a política do corpo novo
    (não é gravado) não mudam; o alerta `colisao` passa a ser durável, com referência ao item
    guardado, sem corpo nem id do evento."""
    from core.entrada.infra.cifra import decifrar_conteudo_da_conta

    ingress = montar(chaves)
    primeiro = receber(banco_ingress, ingress, requisicao("evento-veneno-0050", _veneno(50)))
    assert primeiro.resultado == api.EmQuarentena(motivo="interpretacao")
    [item] = _itens(banco_ingress, ingress, A, ORIGEM_A)
    _alertas(ingress)

    colisao = receber(banco_ingress, ingress, requisicao("evento-veneno-0050", _veneno(51)))
    assert colisao.resultado == api.Duplicada() and colisao.status == 200
    assert colisao.resultado.quarentena_id is None
    assert contar(engine_admin, "entrada_quarentena") == 1
    [guardado] = _itens(banco_ingress, ingress, A, ORIGEM_A)
    conteudo = decifrar_conteudo_da_conta(chaves[A], guardado.conteudo_cifrado, linha=item.id)
    assert _veneno(50) in conteudo and _veneno(51) not in conteudo
    duraveis = _duraveis(banco_ingress, A)
    assert [(a.modulo, a.motivo, a.referencia) for a in duraveis] == [
        ("entrada", "interpretacao", item.id),
        ("entrada", "colisao", item.id),
    ]
    assert all(a.acao is None and a.classe is None for a in duraveis)
    assert _alertas(ingress) == {("interpretacao", ORIGEM_A): 1, ("colisao", ORIGEM_A): 1}
    for texto in [*linhas(engine_admin, "entrada_"), *linhas(engine_admin, "efeitos_alerta")]:
        assert MARCADOR not in texto and "evento-veneno" not in texto
    # Repetir o corpo guardado não é colisão: nenhum alerta durável novo.
    igual = receber(banco_ingress, ingress, requisicao("evento-veneno-0050", _veneno(50)))
    assert igual.resultado == api.Duplicada()
    assert len(_duraveis(banco_ingress, A)) == 2
    # Outra colisão do mesmo item, com o alerta anterior ainda à espera, não grava mais um.
    receber(banco_ingress, ingress, requisicao("evento-veneno-0050", _veneno(52)))
    assert len(_duraveis(banco_ingress, A)) == 2
    # O alerta durável é da conta: outra conta não o vê.
    assert _duraveis(banco_ingress, B) == []


@pytest.mark.banco
def test_item_nao_existe_para_outra_conta(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import CifraIlegivel, transacao
    from core.entrada.infra.cifra import decifrar_conteudo_da_conta

    ingress = montar(chaves)
    receber(banco_ingress, ingress, requisicao("evento-veneno-0003", _veneno()))
    [item] = _itens(banco_ingress, ingress, A, ORIGEM_A)
    # B não vê o item, nem pela origem de A (RLS).
    assert _itens(banco_ingress, ingress, B, ORIGEM_A) == []
    with transacao(banco_ingress, B, somente_leitura=True) as tx:
        assert tx.execute(text("SELECT count(*) FROM core.entrada_quarentena")).scalar_one() == 0
    # A pseudo-conta da célula também não o vê, e a listagem da conta recusa a pseudo-conta.
    entrada = ingress.entrada
    with transacao(banco_ingress, entrada.conta_da_quarentena, somente_leitura=True) as tx:
        assert entrada.listar_quarentena(tx, ORIGEM_A) == []
        with pytest.raises(api.ContaDaTransacaoDivergente):
            entrada.listar_quarentena_da_conta(tx, ORIGEM_A)
    # A chave de outra conta não abre o conteúdo.
    with pytest.raises(CifraIlegivel):
        decifrar_conteudo_da_conta(chaves[B], item.conteudo_cifrado, linha=item.id)
    assert MARCADOR.encode() in decifrar_conteudo_da_conta(
        chaves[A], item.conteudo_cifrado, linha=item.id
    )
    # Apagar na transação de B: o item de A não é alcançado.
    recibo = api.Admitida(quarentena_id=item.id)
    with transacao(banco_ingress, B) as tx, pytest.raises(api.ContaDaTransacaoDivergente):
        entrada.apagar_da_quarentena(tx, item, resultado=recibo)
    from dataclasses import replace

    forjado = replace(item, conta=B)
    with transacao(banco_ingress, B) as tx:
        assert entrada.apagar_da_quarentena(tx, forjado, resultado=recibo) is False
    assert contar(engine_admin, "entrada_quarentena") == 1
    # A mesma mensagem venenosa em B vira item de B, separado.
    req_b = requisicao("evento-veneno-0003", _veneno(), namespace=NS_B, conexao=INBOX_B)
    assert receber(banco_ingress, ingress, req_b).resultado == api.EmQuarentena(
        motivo="interpretacao"
    )
    assert [i.id for i in _itens(banco_ingress, ingress, A, ORIGEM_A)] == [item.id]
    assert len(_itens(banco_ingress, ingress, B, ORIGEM_B)) == 1


# ---------------------------------------------------------------------------------------------
# Reprocesso (protocolo do #78)
# ---------------------------------------------------------------------------------------------


@pytest.mark.banco
def test_reprocesso_com_o_conector_corrigido_admite_uma_vez_e_apaga_a_copia(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao

    ingress = montar(chaves)
    receber(banco_ingress, ingress, requisicao("evento-veneno-0004", _veneno()))
    [item] = _itens(banco_ingress, ingress, A, ORIGEM_A)

    # Ainda venenosa: `Recusada("interpretacao")`, a cópia fica, nada novo é gravado.
    entrada = ingress.entrada
    passo = entrada.preparar_reprocesso(item)
    assert passo is not None and passo.conta == A
    with transacao(banco_ingress, A) as tx:
        recusada = entrada.gravar(tx, passo)
    assert recusada == api.Recusada("interpretacao")
    with transacao(banco_ingress, A) as tx, pytest.raises(api.ReprocessoNaoConfirmado):
        entrada.apagar_da_quarentena(tx, item, resultado=recusada)
    # Nem o recibo com o id do próprio item: este já é a cópia da conta, a única que existe.
    proprio = api.EmQuarentena(motivo="interpretacao", quarentena_id=item.id)
    with transacao(banco_ingress, A) as tx, pytest.raises(api.ReprocessoNaoConfirmado):
        entrada.apagar_da_quarentena(tx, item, resultado=proprio)
    assert contar(engine_admin, "entrada_quarentena") == 1
    assert len(_duraveis(banco_ingress, A)) == 1

    # Conector corrigido: admite uma vez; reprocessar de novo dá `Duplicada`.
    _corrigir_conector(ingress, chaves)
    passo = entrada.preparar_reprocesso(item)
    assert passo is not None
    with transacao(banco_ingress, A) as tx:
        primeiro = entrada.gravar(tx, passo)
    with transacao(banco_ingress, A) as tx:
        segundo = entrada.gravar(tx, passo)
    assert type(primeiro) is api.Admitida and primeiro.quarentena_id == item.id
    assert type(segundo) is api.Duplicada and segundo.quarentena_id == item.id
    assert contar(engine_admin, "entrada_envelope") == 1
    assert contar(engine_admin, "entrada_evento") == 1
    assert len(pendentes(banco_ingress, chaves, A)) == 1
    with transacao(banco_ingress, A) as tx:
        assert entrada.apagar_da_quarentena(tx, item, resultado=primeiro) is True
    with transacao(banco_ingress, A) as tx:
        assert entrada.apagar_da_quarentena(tx, item, resultado=segundo) is False
    assert contar(engine_admin, "entrada_quarentena") == 0
    # A repetição do provedor depois disso é `Duplicada` pela deduplicação da conta.
    repetida = receber(banco_ingress, ingress, requisicao("evento-veneno-0004", _veneno()))
    assert repetida.resultado == api.Duplicada()
    assert contar(engine_admin, "entrada_envelope") == 1
    assert contar(engine_admin, "entrada_quarentena") == 0


@pytest.mark.banco
def test_reprocesso_sem_rota_para_a_conta_do_item_devolve_none(
    banco_ingress: Engine, chaves: dict[str, Any]
) -> None:
    ingress = montar(chaves)
    receber(banco_ingress, ingress, requisicao("evento-veneno-0005", _veneno()))
    [item] = _itens(banco_ingress, ingress, A, ORIGEM_A)
    # A origem deixa de levar à conta (o diretório falso não desvincula: o teste tira a rota).
    ingress.diretorio._rotas.pop(ORIGEM_A)
    assert ingress.entrada.preparar_reprocesso(item) is None
    ingress.relogio.avancar(timedelta(days=31))
    assert ingress.entrada.preparar_reprocesso(item) is None


# ---------------------------------------------------------------------------------------------
# A cópia que não persiste: nunca 200
# ---------------------------------------------------------------------------------------------


def _sem_copia(engine_admin: Engine) -> None:
    assert contar(engine_admin, "entrada_quarentena") == 0
    assert contar(engine_admin, "entrada_evento") == 0
    assert contar(engine_admin, "efeitos_alerta") == 0


@pytest.mark.banco
@pytest.mark.parametrize(
    ("ajuste", "motivo", "status"),
    [
        ({"backlog_por_namespace": 1}, "backlog_namespace", 429),
        ({"backlog_por_conta": 1}, "backlog_conta", 503),
        ({"taxa_por_namespace": 1}, "taxa_namespace", 429),
        ({"taxa_por_conta": 1}, "taxa_conta", 429),
    ],
)
def test_limite_da_conta_recusa_sem_200_e_nao_afeta_outra_conta(
    banco_ingress: Engine,
    engine_admin: Engine,
    chaves: dict[str, Any],
    ajuste: dict[str, int],
    motivo: str,
    status: int,
) -> None:
    apertado = limites_da_conta(**ajuste)
    folgado = limites_da_conta()
    ingress = montar(chaves, quarentena_da_conta=lambda c: apertado if c == A else folgado)
    primeiro = receber(banco_ingress, ingress, requisicao("evento-veneno-0010", _veneno(10)))
    assert primeiro.resultado == api.EmQuarentena(motivo="interpretacao")
    _alertas(ingress)
    segundo = receber(banco_ingress, ingress, requisicao("evento-veneno-0011", _veneno(11)))
    assert segundo.resultado == api.Recusada(cast(Any, motivo))
    assert segundo.status == status
    assert contar(engine_admin, "entrada_quarentena") == 1
    assert len(_duraveis(banco_ingress, A)) == 1
    assert _alertas(ingress) == {("interpretacao", ORIGEM_A): 1, (motivo, ORIGEM_A): 1}
    # A repetição do item que já está guardado segue com ACK, mesmo com o limite cheio.
    repetido = receber(banco_ingress, ingress, requisicao("evento-veneno-0010", _veneno(10)))
    assert repetido.resultado == api.Duplicada()
    # Outra conta tem limites próprios: a cópia dela persiste.
    req_b = requisicao("evento-veneno-0012", _veneno(12), namespace=NS_B, conexao=INBOX_B)
    assert receber(banco_ingress, ingress, req_b).resultado == api.EmQuarentena(
        motivo="interpretacao"
    )
    assert contar(engine_admin, "entrada_quarentena") == 2


@pytest.mark.banco
@pytest.mark.parametrize("configuracao", ["ausente", "falha", "outro_tipo"])
def test_sem_limites_da_conta_recusa_503_e_alerta(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any], configuracao: str
) -> None:
    def falha(_conta: str) -> Any:
        raise RuntimeError(MARCADOR)

    fonte = {
        "ausente": None,
        "falha": falha,
        "outro_tipo": lambda _conta: {"retencao": timedelta(days=30)},
    }[configuracao]
    ingress = montar(chaves, quarentena_da_conta=fonte)
    resposta = receber(banco_ingress, ingress, requisicao("evento-veneno-0020", _veneno(20)))
    assert resposta.resultado == api.Recusada("quarentena_indisponivel")
    assert resposta.status == 503
    _sem_copia(engine_admin)
    alertas = _alertas(ingress)
    assert alertas == {("interpretacao", ORIGEM_A): 1, ("quarentena_indisponivel", ORIGEM_A): 1}
    assert MARCADOR not in repr(alertas) + repr(resposta)


@pytest.mark.banco
def test_erro_do_banco_na_copia_desfaz_so_a_copia_e_recusa_503(
    banco_ingress: Engine,
    engine_admin: Engine,
    chaves: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core.entrada.infra import repositorio

    original = repositorio.inserir_na_quarentena

    def quebrar(tx: Connection, *args: Any, **kwargs: Any) -> bool:
        original(tx, *args, **kwargs)  # grava e depois falha: o ponto de salvamento desfaz
        tx.execute(text("SELECT 1 / 0"))
        return True

    monkeypatch.setattr(repositorio, "inserir_na_quarentena", quebrar)
    # Taxa 1 por conta e por namespace (issue #88, B2): sem a devolução, a segunda tentativa daria
    # `taxa_namespace` em vez da cópia.
    uma = limites_da_conta(taxa_por_conta=1, taxa_por_namespace=1)
    ingress = montar(chaves, quarentena_da_conta=lambda _conta: uma)
    resposta = receber(banco_ingress, ingress, requisicao("evento-veneno-0030", _veneno(30)))
    assert resposta.resultado == api.Recusada("quarentena_indisponivel")
    assert resposta.status == 503
    assert resposta.resultado.__class__ is api.Recusada
    _sem_copia(engine_admin)
    assert _alertas(ingress) == {
        ("interpretacao", ORIGEM_A): 1,
        ("quarentena_indisponivel", ORIGEM_A): 1,
    }
    # A taxa consumida pela cópia que falhou foi devolvida: com o banco de volta, a cópia entra.
    monkeypatch.setattr(repositorio, "inserir_na_quarentena", original)
    de_novo = receber(banco_ingress, ingress, requisicao("evento-veneno-0030", _veneno(30)))
    assert de_novo.resultado == api.EmQuarentena(motivo="interpretacao")
    # E a taxa de 1 vale: a cópia seguinte, na mesma janela, é recusada.
    outra = receber(banco_ingress, ingress, requisicao("evento-veneno-0031", _veneno(31)))
    assert outra.resultado == api.Recusada("taxa_namespace")


@pytest.mark.banco
@pytest.mark.parametrize("configuracao", ["ausente", "falha", "backlog_cheio"])
def test_repeticao_de_item_guardado_tem_ack_mesmo_sem_limites_da_conta(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any], configuracao: str
) -> None:
    """Issue #88, B3: a deduplicação vem antes dos limites da conta. Se a configuração some (ou o
    backlog enche) depois de o item estar guardado, a repetição do provedor recebe `Duplicada`
    com 200, não 503; um evento novo segue recusado."""

    def falha(_conta: str) -> Any:
        raise RuntimeError(MARCADOR)

    req = requisicao("evento-veneno-0060", _veneno(60))
    primeiro = receber(banco_ingress, montar(chaves), req)
    assert primeiro.resultado == api.EmQuarentena(motivo="interpretacao")
    fonte = {
        "ausente": None,
        "falha": falha,
        "backlog_cheio": lambda _conta: limites_da_conta(backlog_por_conta=1),
    }[configuracao]
    # Outro processo, com a configuração da conta já sem os limites.
    ingress = montar(chaves, quarentena_da_conta=fonte)
    repetido = receber(banco_ingress, ingress, req)
    assert repetido.resultado == api.Duplicada() and repetido.status == 200
    assert contar(engine_admin, "entrada_quarentena") == 1
    assert len(_duraveis(banco_ingress, A)) == 1
    novo = receber(banco_ingress, ingress, requisicao("evento-veneno-0061", _veneno(61)))
    esperado = "backlog_conta" if configuracao == "backlog_cheio" else "quarentena_indisponivel"
    assert novo.resultado == api.Recusada(cast(Any, esperado)) and novo.status == 503
    assert contar(engine_admin, "entrada_quarentena") == 1


# ---------------------------------------------------------------------------------------------
# Retenção e descarte
# ---------------------------------------------------------------------------------------------


@pytest.mark.banco
def test_descarte_no_vencimento_sem_conteudo_com_alerta_duravel(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao

    ingress = montar(chaves)
    receber(banco_ingress, ingress, requisicao("evento-veneno-0040", _veneno(40)))
    [item] = _itens(banco_ingress, ingress, A, ORIGEM_A)
    entrada = ingress.entrada
    # O prazo curto da quarentena sem conta (24 h) não vale para o item da conta.
    ingress.relogio.avancar(timedelta(days=2))
    with transacao(banco_ingress, entrada.conta_da_quarentena) as tx:
        assert entrada.descartar_vencidas(tx) == []
    with transacao(banco_ingress, A) as tx:
        assert entrada.descartar_vencidas_da_conta(tx) == []
    assert contar(engine_admin, "entrada_quarentena") == 1
    # Vencido: some da listagem e do reprocesso mesmo antes do descarte.
    ingress.relogio.avancar(timedelta(days=29))
    assert _itens(banco_ingress, ingress, A, ORIGEM_A) == []
    assert entrada.preparar_reprocesso(item) is None
    with transacao(banco_ingress, A) as tx:
        [registro] = entrada.descartar_vencidas_da_conta(tx)
    assert registro.origem == ORIGEM_A and registro.id_evento == "evento-veneno-0040"
    with transacao(banco_ingress, A) as tx:
        assert entrada.descartar_vencidas_da_conta(tx) == []
    assert contar(engine_admin, "entrada_quarentena") == 0
    with engine_admin.connect() as con:
        [descarte] = con.execute(
            text("SELECT tenant_id, motivo FROM core.entrada_quarentena_descarte")
        ).all()
    assert tuple(descarte) == (A, "interpretacao")
    duraveis = _duraveis(banco_ingress, A)
    assert [(a.motivo, a.referencia) for a in duraveis] == [
        ("interpretacao", item.id),
        ("descarte", item.id),
    ]
    for texto in [*linhas(engine_admin, "entrada_"), *linhas(engine_admin, "efeitos_alerta")]:
        assert MARCADOR not in texto and "evento-veneno" not in texto
    assert ("descarte", ORIGEM_A) in _alertas(ingress)
    # O descarte da conta não roda na pseudo-conta.
    with (
        transacao(banco_ingress, entrada.conta_da_quarentena) as tx,
        pytest.raises(api.ContaDaTransacaoDivergente),
    ):
        entrada.descartar_vencidas_da_conta(tx)


# ---------------------------------------------------------------------------------------------
# Banco: motivo, CHECK e classe
# ---------------------------------------------------------------------------------------------


def _inserir(con: Connection, tabela: str, conta: str, motivo: str) -> None:
    colunas = {
        "tenant_id": conta,
        "id": os.urandom(16).hex(),
        "namespace": NS_A,
        "conexao": INBOX_A,
        "id_evento_cifrado": b"\x01",
        "id_evento_indice": "v1:" + os.urandom(32).hex(),
        "recebido_em": "2027-01-04T12:00:00+00:00",
    }
    if tabela == "entrada_quarentena":
        colunas.update(
            conteudo_cifrado=b"\x01", resumo=b"\x00" * 32, expira_em="2027-01-05T12:00:00+00:00"
        )
    elif tabela == "entrada_quarentena_descarte":
        colunas["descartado_em"] = "2027-01-05T12:00:00+00:00"
    else:
        colunas["resumo"] = b"\x00" * 32
    if motivo:
        colunas["motivo"] = motivo
    nomes = ", ".join(colunas)
    valores = ", ".join(f"CAST(:{n} AS uuid)" if n == "id" else f":{n}" for n in colunas)
    con.execute(text(f"INSERT INTO core.{tabela} ({nomes}) VALUES ({valores})"), colunas)


@pytest.mark.banco
@pytest.mark.parametrize("tabela", ["entrada_quarentena", "entrada_quarentena_descarte"])
def test_banco_amarra_a_conta_ao_motivo(
    banco_ingress: Engine, engine_admin: Engine, tabela: str
) -> None:
    pseudo = api.conta_da_quarentena("celula-0001")
    for conta, motivo in ((A, "sem_rota"), (A, ""), (pseudo, "interpretacao"), (A, "outro")):
        with engine_admin.connect() as con, pytest.raises(IntegrityError):
            _inserir(con, tabela, conta, motivo)
    with engine_admin.begin() as con:
        _inserir(con, tabela, A, "interpretacao")
        _inserir(con, tabela, pseudo, "sem_rota")
        _inserir(con, tabela, pseudo, "")  # padrão `sem_rota`


@pytest.mark.banco
def test_evento_segue_recusando_a_pseudo_conta_e_motivo_tem_classe(
    banco_ingress: Engine, engine_admin: Engine
) -> None:
    from core.base.api import classes_das_colunas

    with engine_admin.connect() as con, pytest.raises(IntegrityError):
        _inserir(con, "entrada_evento", api.conta_da_quarentena("celula-0001"), "")
    with engine_admin.connect() as con:
        classes = classes_das_colunas(con)
    assert classes[("entrada_quarentena", "motivo")] == "interna"
    assert classes[("entrada_quarentena_descarte", "motivo")] == "interna"


def test_limites_da_conta_validam_e_repr_sem_dado() -> None:
    for campo in ("backlog_por_conta", "backlog_por_namespace", "taxa_por_conta"):
        for invalido in (0, -1, True, 1.5):
            with pytest.raises(ValueError):
                limites_da_conta(**{campo: invalido})
    with pytest.raises(ValueError):
        limites_da_conta(retencao=timedelta(0))
    assert codigos_sem_200()


def codigos_sem_200() -> bool:
    from typing import get_args

    return all(
        api.codigo_http(api.Recusada(motivo)) != 200 for motivo in get_args(api.MotivoDeRecusa)
    )


@pytest.mark.banco
def test_dois_reprocessos_ao_mesmo_tempo_admitem_uma_vez(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import criar_engine, transacao

    ingress = montar(chaves)
    receber(banco_ingress, ingress, requisicao("evento-veneno-0060", _veneno(60)))
    [item] = _itens(banco_ingress, ingress, A, ORIGEM_A)
    _corrigir_conector(ingress, chaves)
    passo = ingress.entrada.preparar_reprocesso(item)
    assert passo is not None

    url = banco_ingress.url.render_as_string(hide_password=False)
    engines = [criar_engine(url, pool_size=1, max_overflow=0, pool_timeout=10) for _ in range(2)]
    largada = threading.Barrier(2)

    def reprocessar(engine: Engine) -> type:
        with transacao(engine, A) as tx:
            largada.wait(timeout=10)
            return type(ingress.entrada.gravar(tx, passo))

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            resultados = list(pool.map(reprocessar, engines))
    finally:
        for engine in engines:
            engine.dispose()

    assert sorted(r.__name__ for r in resultados) == ["Admitida", "Duplicada"]
    assert contar(engine_admin, "entrada_envelope") == 1
    assert contar(engine_admin, "entrada_evento") == 1
