"""O core usa o contrato de interpretação publicado (`contracts.interpretacao` v1).

- A `api` reexporta a porta, a mensagem, o erro e as constantes do contrato, sem cópia própria.
- O core aplica `blindar` ao interpretador recebido, sem confiar que o conector o fez: um
  interpretador **cru** que levanta `ValidationError` do Pydantic ou `RuntimeError` com o corpo
  vira `MensagemInvalida` do contrato sem cadeia; na borda, nenhum evento nem envelope, a cópia
  fica cifrada na quarentena da conta com 200 depois do commit (ADR-100) e sai o alerta agregado
  sem corpo. `MemoryError` passa, sem o corpo.
- A chamada ao interpretador é medida contra `TEMPO_LIMITE_DO_INTERPRETADOR` e, acima dele, sai o
  alerta `interpretacao_lenta`, mesmo com a entrega inteira abaixo do teto da `Entrada`.
- O fake publicado (`contracts.fakes.interpretacao.InterpretadorFalso`) passa pela borda inteira.

Dados fictícios: `conta-aaaaaaaaaaaaaaaag`, "Cliente Teste", WAMID sintético e marcadores montados
em tempo de execução.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, cast

import pytest
from pydantic import BaseModel
from sqlalchemy import Engine

import contracts.interpretacao as contrato
from contracts.fakes.interpretacao import InterpretadorFalso as InterpretadorDoContrato
from contracts.fakes.interpretacao import corpo_ficticio
from contracts.rotas import OrigemAutenticada
from core.entrada import api
from core.entrada.tests.apoio import ChavesSobDemanda
from core.entrada.tests.apoio_ingress import (
    INBOX_A,
    NS_A,
    A,
    InterpretadorFalso,
    contar,
    corpo,
    linhas,
    montar,
    pendentes,
    receber,
    requisicao,
    wamid_sintetico,
)

ORIGEM_A = OrigemAutenticada(namespace=NS_A, conexao=INBOX_A)
MARCADOR = "MARCADOR-" + "CRU-0001"


def _alertas(ingress: Any) -> dict[tuple[str, Any], int]:
    return {(a.motivo, a.origem): a.quantidade for a in ingress.entrada.drenar_alertas()}


def _cadeia(erro: BaseException) -> list[BaseException]:
    vistas: list[BaseException] = []
    atual: BaseException | None = erro
    while atual is not None and atual not in vistas:
        vistas.append(atual)
        atual = atual.__cause__ or atual.__context__
    return vistas


def _trocar_envelopes(ingress: Any, chaves: dict[str, Any], **opcoes: Any) -> None:
    ingress.envelopes = api.Envelopes(chaves=ChavesSobDemanda(chaves), **opcoes)
    ingress.entrada._entregar = ingress.envelopes.entregar


def _evento(ingress: Any, conteudo: bytes) -> Any:
    return api.EventoAdmitido(
        rota=cast(Any, ingress.diretorio.resolver(ORIGEM_A)),
        id_evento="evento-cru-0001",
        corpo=conteudo,
        recebido_em=ingress.relogio(),
        atrasado=False,
    )


# ---------------------------------------------------------------------------------------------
# A api reexporta o contrato
# ---------------------------------------------------------------------------------------------


def test_api_reexporta_o_contrato_sem_copia() -> None:
    for nome in (
        "InterpretadorDeEvento",
        "MensagemRecebida",
        "MensagemInvalida",
        "ErroDeInterpretacao",
        "TEMPO_LIMITE_DO_INTERPRETADOR",
        "TAMANHO_DE_REFERENCIA",
    ):
        assert getattr(api, nome) is getattr(contrato, nome), nome
    from core.entrada.dominio import mensagem

    for nome in ("MensagemRecebida", "MensagemInvalida", "InterpretadorDeEvento"):
        assert not hasattr(mensagem, nome), f"cópia provisória de {nome} ainda no domínio"
    # A hierarquia mudou: o erro do contrato não é `ValueError` (Pydantic o embrulharia).
    assert not issubclass(api.MensagemInvalida, ValueError)


def test_mensagem_do_contrato_imutavel_e_midias_em_lista_so_por_json() -> None:
    campos: dict[str, Any] = {
        "conversa": "conversa-0001",
        "remetente": "remetente-0001",
        "id_mensagem": wamid_sintetico("imutavel-01"),
        "texto": "Cliente Teste",
    }
    mensagem = api.MensagemRecebida(**campos)
    with pytest.raises(TypeError):
        mensagem.texto = "outro"
    with pytest.raises(api.MensagemInvalida):
        api.MensagemRecebida(**campos, midias=["midia-0001"])  # type: ignore[arg-type]
    import json

    lida = api.MensagemRecebida.model_validate_json(
        json.dumps({**campos, "midias": ["midia-0001"]})
    )
    assert lida.midias == ("midia-0001",)


# ---------------------------------------------------------------------------------------------
# O core aplica `blindar`: interpretador cru com o corpo na exceção
# ---------------------------------------------------------------------------------------------


class _Modelo(BaseModel):
    numero: int


class _Cru:
    """Interpretador do conector **sem** `blindar`, que vaza o corpo na exceção."""

    def __init__(self, modo: str) -> None:
        self.modo = modo

    def interpretar(self, origem: OrigemAutenticada, conteudo: bytes) -> Any:
        texto = conteudo.decode()
        if self.modo == "pydantic":
            _Modelo.model_validate({"numero": texto})  # ValidationError com input_value
        if self.modo == "runtime":
            raise RuntimeError(texto)
        if self.modo == "subclasse":

            class _Vazada(contrato.MensagemInvalida):
                def __str__(self) -> str:
                    return texto

            erro = _Vazada("corpo")
            erro.args = (texto,)
            raise erro
        if self.modo == "memoria":
            raise MemoryError(texto)
        return MARCADOR  # objeto fora do contrato


@pytest.mark.banco
@pytest.mark.parametrize("modo", ["pydantic", "runtime", "subclasse", "fora"])
def test_core_blinda_interpretador_cru_sem_cadeia_com_o_corpo(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any], modo: str
) -> None:
    from core.base.api import transacao

    ingress = montar(chaves)
    _trocar_envelopes(ingress, chaves, interpretador=_Cru(modo))
    # Direto no `entregar`: só `MensagemInvalida` exata do contrato, sem cadeia e sem o corpo.
    with pytest.raises(contrato.MensagemInvalida) as erro, transacao(banco_ingress, A) as tx:
        ingress.envelopes.entregar(tx, _evento(ingress, MARCADOR.encode()))
    assert type(erro.value) is contrato.MensagemInvalida
    assert erro.value.__cause__ is None and erro.value.__context__ is None
    for excecao in _cadeia(erro.value):
        texto = repr(excecao) + str(excecao) + repr(excecao.args)
        assert "CRU-0001" not in texto
    resumo = contrato.resumo_para_log(erro.value)
    assert resumo in ("MensagemInvalida:corpo", "MensagemInvalida:-")
    assert "CRU" not in resumo

    # Pela borda: nenhum evento nem envelope; a cópia cifrada na quarentena da conta (ADR-100)
    # e o alerta agregado sem corpo nem id.
    resposta = receber(banco_ingress, ingress, requisicao("evento-cru-0001", MARCADOR.encode()))
    assert resposta.resultado == api.EmQuarentena(motivo="interpretacao")
    assert resposta.status == 200
    assert contar(engine_admin, "entrada_evento") == 0
    assert contar(engine_admin, "entrada_envelope") == 0
    assert contar(engine_admin, "entrada_quarentena") == 1
    assert all("CRU-0001" not in linha for linha in linhas(engine_admin, "entrada_"))
    alertas = _alertas(ingress)
    assert alertas == {("interpretacao", ORIGEM_A): 1}
    assert "CRU" not in repr(alertas) and "evento-cru" not in repr(alertas)


@pytest.mark.banco
def test_memory_error_do_interpretador_passa_sem_o_corpo(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao

    ingress = montar(chaves)
    _trocar_envelopes(ingress, chaves, interpretador=_Cru("memoria"))
    with pytest.raises(MemoryError) as erro, transacao(banco_ingress, A) as tx:
        ingress.envelopes.entregar(tx, _evento(ingress, MARCADOR.encode()))
    assert erro.value.args == ()
    assert erro.value.__cause__ is None and erro.value.__context__ is None
    # Pela borda, não vira `Recusada`: sobe ao ponto de entrada, que desfaz a transação.
    with pytest.raises(MemoryError):
        receber(banco_ingress, ingress, requisicao("evento-cru-0002", MARCADOR.encode()))
    assert contar(engine_admin, "entrada_evento") == 0
    assert contar(engine_admin, "entrada_envelope") == 0
    assert all("CRU-0001" not in linha for linha in linhas(engine_admin, "entrada_"))


# ---------------------------------------------------------------------------------------------
# Tempo-limite do interpretador
# ---------------------------------------------------------------------------------------------


class _Cronometro:
    """Relógio monotônico controlado; o interpretador do teste o avança."""

    def __init__(self) -> None:
        self.agora = 0.0

    def __call__(self) -> float:
        return self.agora


@pytest.mark.banco
def test_interpretacao_acima_do_tempo_limite_alerta_sem_mudar_o_resultado(
    banco_ingress: Engine, chaves: dict[str, Any]
) -> None:
    limite = contrato.TEMPO_LIMITE_DO_INTERPRETADOR
    cronometro = _Cronometro()
    bom = InterpretadorFalso()
    passo = [limite.total_seconds() * 2]

    class _Lento:
        def interpretar(self, origem: OrigemAutenticada, conteudo: bytes) -> Any:
            cronometro.agora += passo[0]
            return bom.interpretar(origem, conteudo)

    # O teto da entrega inteira fica alto: só a medida da interpretação pode alertar.
    ingress = montar(chaves, teto_da_interpretacao=timedelta(hours=1))
    _trocar_envelopes(ingress, chaves, interpretador=_Lento(), cronometro=cronometro)
    lento = requisicao("evento-lento-0001", corpo(id_mensagem=wamid_sintetico("lento-1")))
    assert isinstance(receber(banco_ingress, ingress, lento).resultado, api.Admitida)
    assert _alertas(ingress) == {("interpretacao_lenta", ORIGEM_A): 1}

    # Exatamente no limite não alerta (só acima dele).
    passo[0] = limite.total_seconds()
    no_limite = requisicao("evento-limite-0001", corpo(id_mensagem=wamid_sintetico("lim-1")))
    assert isinstance(receber(banco_ingress, ingress, no_limite).resultado, api.Admitida)
    assert _alertas(ingress) == {}
    assert len(pendentes(banco_ingress, chaves, A)) == 2


@pytest.mark.banco
def test_entregar_devolve_a_duracao_da_interpretacao(
    banco_ingress: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao

    cronometro = _Cronometro()
    bom = InterpretadorFalso()

    class _Medido:
        def interpretar(self, origem: OrigemAutenticada, conteudo: bytes) -> Any:
            cronometro.agora += 0.25
            return bom.interpretar(origem, conteudo)

    ingress = montar(chaves)
    _trocar_envelopes(ingress, chaves, interpretador=_Medido(), cronometro=cronometro)
    conteudo = corpo(id_mensagem=wamid_sintetico("duracao-1"))
    with transacao(banco_ingress, A) as tx:
        duracao = ingress.envelopes.entregar(tx, _evento(ingress, conteudo))
    assert duracao == timedelta(seconds=0.25)


# ---------------------------------------------------------------------------------------------
# O fake publicado pela borda inteira
# ---------------------------------------------------------------------------------------------


@pytest.mark.banco
def test_fake_do_contrato_pela_borda(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    ingress = montar(chaves)
    fake = InterpretadorDoContrato()
    _trocar_envelopes(ingress, chaves, interpretador=fake)
    mensagem = corpo_ficticio(
        id_mensagem=wamid_sintetico("fake-0001"), texto="Cliente Teste", midias=("midia-0001",)
    )
    status = corpo_ficticio(evento="status", id_mensagem=wamid_sintetico("fake-0002"))
    invalido = ("{" + MARCADOR).encode()
    assert isinstance(
        receber(banco_ingress, ingress, requisicao("evento-fake-1", mensagem)).resultado,
        api.Admitida,
    )
    assert isinstance(
        receber(banco_ingress, ingress, requisicao("evento-fake-2", status)).resultado,
        api.Admitida,
    )
    recusa = receber(banco_ingress, ingress, requisicao("evento-fake-3", invalido))
    assert recusa.resultado == api.EmQuarentena(motivo="interpretacao") and recusa.status == 200
    assert fake.chamadas == 3
    [envelope] = pendentes(banco_ingress, chaves, A)
    assert envelope.texto == "Cliente Teste"
    assert envelope.id_mensagem == wamid_sintetico("fake-0001")
    assert envelope.midias == ("midia-0001",)
    assert contar(engine_admin, "entrada_evento") == 2
    assert contar(engine_admin, "entrada_captura") == 1
