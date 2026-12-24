"""Gate da entrada antes de ligar a rota no `bootstrap/` (issues #54 e #69, achados A1 e A4).

- #54 (ADR-98): o id do evento fica só cifrado e pelo índice cego nas quatro tabelas da entrada,
  com classe `pessoal`; a deduplicação consulta todas as versões vivas do índice (reentrega com
  `v1` depois da troca para `v2` é recusada); nada do id em log nem em alerta.
- A1: mensagem venenosa (o interpretador falha) não grava nada, nunca recebe 200, gera o alerta
  agregado `interpretacao` a cada repetição e é contida pela cota da origem: não há loop silencioso.
- A4: qualquer exceção do interpretador vira `MensagemInvalida` genérica sem cadeia; entrega acima
  do teto gera `interpretacao_lenta`.

Dados fictícios: `conta-aaaaaaaaaaaaaaaag`, `conta-bbbbbbbbbbbbbbbbr`, WAMID sintético (menos de 24
caracteres depois de `wamid.`), marcadores montados em tempo de execução.
"""

from __future__ import annotations

import ast
import base64
import logging
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel
from sqlalchemy import Engine, text

from contracts.rotas import OrigemAutenticada
from core.entrada.api import (
    Admitida,
    Duplicada,
    EmQuarentena,
    Envelopes,
    MensagemInvalida,
    Recusada,
    VersoesDoIndice,
)
from core.entrada.tests.apoio import ChavesSobDemanda
from core.entrada.tests.apoio_ingress import (
    INBOX_A,
    INBOX_B,
    NS_A,
    NS_B,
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

MODULO = Path(__file__).resolve().parent.parent
TABELAS_COM_ID = (
    "entrada_evento",
    "entrada_quarentena",
    "entrada_quarentena_descarte",
    "entrada_envelope",
)
ORIGEM_A = OrigemAutenticada(namespace=NS_A, conexao=INBOX_A)


def _formas(valor: str) -> list[str]:
    return [valor, valor.encode().hex(), base64.b64encode(valor.encode()).decode()]


def _alertas(ingress: Any) -> dict[tuple[str, Any], int]:
    return {(a.motivo, a.origem): a.quantidade for a in ingress.entrada.drenar_alertas()}


# ---------------------------------------------------------------------------------------------
# #54: id do evento cifrado e deduplicado por índice cego
# ---------------------------------------------------------------------------------------------


def test_versoes_do_indice_validam() -> None:
    assert VersoesDoIndice().escrita == 1
    assert VersoesDoIndice((2, 1)).escrita == 2
    for invalido in ((), (0,), (1, 1), (True,), (70000,), [1]):
        with pytest.raises(ValueError):
            VersoesDoIndice(invalido)  # type: ignore[arg-type]


@pytest.mark.banco
def test_id_do_evento_so_cifrado_e_por_indice_com_classe_pessoal(
    banco_ingress: Engine,
    engine_admin: Engine,
    chaves: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.INFO, logger="sqlalchemy.engine")
    ingress = montar(chaves)
    # Um transporte que usasse o WAMID como id do evento (defesa em profundidade, ADR-98).
    conta_conhecida = wamid_sintetico("gate-conta-0001")
    sem_conta = wamid_sintetico("gate-quarent-01")
    assert isinstance(
        receber(banco_ingress, ingress, requisicao(conta_conhecida, corpo())).resultado, Admitida
    )
    req_q = requisicao(sem_conta, corpo(), conexao="inbox-sem-rota")
    assert isinstance(receber(banco_ingress, ingress, req_q).resultado, EmQuarentena)
    # Repetição: deduplicada pelo índice, na conta e na quarentena.
    assert isinstance(
        receber(banco_ingress, ingress, requisicao(conta_conhecida, corpo())).resultado, Duplicada
    )
    assert isinstance(receber(banco_ingress, ingress, req_q).resultado, Duplicada)
    assert contar(engine_admin, "entrada_evento") == 1
    assert contar(engine_admin, "entrada_envelope") == 1
    assert contar(engine_admin, "entrada_quarentena") == 1

    gravado = "\n".join(linhas(engine_admin, "entrada_"))
    for valor in (conta_conhecida, sem_conta):
        for forma in _formas(valor):
            assert forma not in gravado, "id do evento em claro numa tabela da entrada"
    registrado = "\n".join(r.getMessage() + repr(r.args) for r in caplog.records)
    alertas = repr(ingress.entrada.drenar_alertas())
    for valor in (conta_conhecida, sem_conta, "gate-conta", "gate-quarent"):
        assert valor not in registrado, "id do evento em log"
        assert valor not in alertas, "id do evento em alerta"

    with engine_admin.connect() as con:
        classes = {
            (str(r[0]), str(r[1])): str(r[2])
            for r in con.execute(
                text(
                    "SELECT c.relname, a.attname, col_description(c.oid, a.attnum) "
                    "FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'core' AND c.relname LIKE 'entrada\\_%' "
                    "AND a.attnum > 0 AND NOT a.attisdropped AND c.relkind = 'r'"
                )
            )
        }
        indices = [
            str(r[0])
            for tabela in ("entrada_evento", "entrada_quarentena", "entrada_envelope")
            for r in con.execute(text(f"SELECT id_evento_indice FROM core.{tabela}"))
        ]
    for tabela in TABELAS_COM_ID:
        assert (tabela, "id_evento") not in classes, f"{tabela} ainda tem id_evento em claro"
        assert classes[(tabela, "id_evento_cifrado")] == "classe:pessoal"
        assert classes[(tabela, "id_evento_indice")] == "classe:pessoal"
    assert len(indices) == 3 and all(i.startswith("v1:") and len(i) == 67 for i in indices)
    # Evento e envelope do mesmo id na conta têm o mesmo índice (segunda barreira); o da
    # quarentena sai da chave da pseudo-conta e de outro id.
    evento, quarentena, envelope = indices
    assert evento == envelope and quarentena != evento


@pytest.mark.banco
def test_reentrega_com_indice_v1_depois_da_troca_para_v2_recusada(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    """Critério de aceite do #54 (terceira revisão do PR #52): a dedup consulta todas as versões
    vivas, então a reentrega gravada em `v1` não entra de novo depois da troca para `v2`."""
    cofre = ChavesSobDemanda(chaves)  # o mesmo cofre para os três processos
    antes = montar(cofre, versoes=VersoesDoIndice((1,)))
    req = requisicao("evento-rotacao-0001", corpo(id_mensagem=wamid_sintetico("rot-1")))
    req_q = requisicao("evento-rotacao-0002", corpo(), conexao="inbox-sem-rota")
    assert isinstance(receber(banco_ingress, antes, req).resultado, Admitida)
    assert isinstance(receber(banco_ingress, antes, req_q).resultado, EmQuarentena)

    # Processo novo, já escrevendo v2 e ainda consultando v1 (segundo passo da rotação).
    depois = montar(cofre, versoes=VersoesDoIndice((2, 1)))
    assert isinstance(receber(banco_ingress, depois, req).resultado, Duplicada)
    assert isinstance(receber(banco_ingress, depois, req_q).resultado, Duplicada)
    assert contar(engine_admin, "entrada_evento") == 1
    assert contar(engine_admin, "entrada_envelope") == 1
    assert contar(engine_admin, "entrada_quarentena") == 1

    novo = requisicao("evento-rotacao-0003", corpo(id_mensagem=wamid_sintetico("rot-3")))
    assert isinstance(receber(banco_ingress, depois, novo).resultado, Admitida)
    with engine_admin.connect() as con:
        versoes = sorted(
            str(r[0]).split(":")[0]
            for r in con.execute(text("SELECT id_evento_indice FROM core.entrada_evento"))
        )
    assert versoes == ["v1", "v2"]
    # E o v2 também é visto por um processo que ainda escreve v1 mas já consulta v2 (passo 1).
    meio = montar(cofre, versoes=VersoesDoIndice((1, 2)))
    assert isinstance(receber(banco_ingress, meio, novo).resultado, Duplicada)


def test_entrada_nao_loga_e_so_instrumenta_pela_api_da_observabilidade() -> None:
    """Trace e log: o código de `core/entrada` (fora dos testes) não importa `logging` nem
    `opentelemetry` e não usa `print`; desde a C0.7b instrumenta só por
    `core.observabilidade.api` (o envelope grava o contexto do trace, ADR-06, ADR-85). O id do
    evento só pode sair por alerta agregado, que não o leva (ADR-98). O teste de que o conector
    não loga o WAMID é do gate do #46."""
    proibidos = ("logging", "opentelemetry", "print")
    permitido = "core.observabilidade.api"
    achados: list[str] = []
    for caminho in MODULO.rglob("*.py"):
        if "tests" in caminho.parts:
            continue
        arvore = ast.parse(caminho.read_text(encoding="utf-8"))
        for no in ast.walk(arvore):
            nomes: list[str] = []
            if isinstance(no, ast.Import):
                nomes = [a.name for a in no.names]
            elif isinstance(no, ast.ImportFrom) and no.module:
                nomes = [no.module]
            elif isinstance(no, ast.Call) and isinstance(no.func, ast.Name):
                nomes = [no.func.id]
            achados += [
                f"{caminho.name}: {n}" for n in nomes if any(n.startswith(p) for p in proibidos)
            ]
            achados += [
                f"{caminho.name}: {n}"
                for n in nomes
                if n.startswith("core.observabilidade") and n != permitido
            ]
    assert achados == []


# ---------------------------------------------------------------------------------------------
# A1 e A4: mensagem venenosa, cadeia de exceção sem o corpo e entrega lenta
# ---------------------------------------------------------------------------------------------


class _Modelo(BaseModel):
    numero: int


class _Venenoso:
    """Interpretador do conector que falha com o corpo na exceção, de vários jeitos."""

    def __init__(self, modo: str) -> None:
        self.modo = modo
        self.chamadas = 0

    def interpretar(self, origem: OrigemAutenticada, corpo: bytes) -> Any:
        self.chamadas += 1
        if self.modo == "pydantic":
            _Modelo.model_validate({"numero": corpo.decode()})  # ValidationError com input_value
        if self.modo == "runtime":
            raise RuntimeError(corpo.decode())
        if self.modo == "contexto":
            try:
                raise KeyError(corpo.decode())
            except KeyError as erro:
                raise ValueError("falhou") from erro
        return {"objeto": "fora do contrato", "corpo": corpo.decode()}


def _cadeia(erro: BaseException) -> list[BaseException]:
    vistas: list[BaseException] = []
    atual: BaseException | None = erro
    while atual is not None and atual not in vistas:
        vistas.append(atual)
        atual = atual.__cause__ or atual.__context__
    return vistas


def _com_interpretador(ingress: Any, chaves: dict[str, Any], interpretador: Any) -> None:
    ingress.envelopes = Envelopes(chaves=ChavesSobDemanda(chaves), interpretador=interpretador)
    ingress.entrada._entregar = ingress.envelopes.entregar


@pytest.mark.banco
@pytest.mark.parametrize("modo", ["pydantic", "runtime", "contexto", "fora"])
def test_nenhuma_excecao_da_cadeia_carrega_o_corpo(
    banco_ingress: Engine, chaves: dict[str, Any], modo: str
) -> None:
    from core.base.api import transacao
    from core.entrada.api import EventoAdmitido

    ingress = montar(chaves)
    _com_interpretador(ingress, chaves, _Venenoso(modo))
    marcador = "MARCADOR-" + "VENENO-0001"
    rota = ingress.diretorio.resolver(ORIGEM_A)
    evento = EventoAdmitido(
        rota=rota,  # type: ignore[arg-type]
        id_evento="evento-veneno-0001",
        corpo=marcador.encode(),
        recebido_em=ingress.relogio(),
        atrasado=False,
    )
    with pytest.raises(MensagemInvalida) as erro, transacao(banco_ingress, A) as tx:
        ingress.envelopes.entregar(tx, evento)
    assert erro.value.__cause__ is None and erro.value.__context__ is None
    for excecao in _cadeia(erro.value):
        assert type(excecao) is MensagemInvalida
        texto = repr(excecao) + str(excecao) + repr(excecao.args)
        assert marcador not in texto and "VENENO" not in texto


@pytest.mark.banco
def test_corpo_venenoso_repetido_fica_uma_vez_na_quarentena_da_conta_e_alerta(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    """Achado A1 do #69 e ADR-100: a mensagem venenosa vira um item da quarentena da própria
    conta e recebe 200 só depois do commit da cópia; cada repetição reinterpreta, sai o alerta
    `interpretacao` e dá `Duplicada`, sem item novo, evento nem envelope. A cota da origem
    contém as repetições (429), e outra origem segue admitindo. Depois da janela, mensagem boa
    da mesma origem entra."""
    ingress = montar(chaves, taxa_por_origem=3)
    venenoso = _Venenoso("runtime")
    bom = InterpretadorFalso()

    class _PorOrigem:
        def interpretar(self, origem: OrigemAutenticada, conteudo: bytes) -> Any:
            if b"VENENO" in conteudo:
                return venenoso.interpretar(origem, conteudo)
            return bom.interpretar(origem, conteudo)

    _com_interpretador(ingress, chaves, _PorOrigem())
    veneno = requisicao("evento-veneno-0001", b"MARCADOR-VENENO-0001")
    respostas = [receber(banco_ingress, ingress, veneno) for _ in range(5)]
    assert [r.resultado for r in respostas] == [
        EmQuarentena(motivo="interpretacao"),
        Duplicada(),
        Duplicada(),
        Recusada("taxa_origem"),
        Recusada("taxa_origem"),
    ]
    assert [r.status for r in respostas] == [200, 200, 200, 429, 429]
    assert venenoso.chamadas == 3, "a cota da origem não conteve a repetição"
    assert contar(engine_admin, "entrada_evento") == 0
    assert contar(engine_admin, "entrada_envelope") == 0
    assert contar(engine_admin, "entrada_quarentena") == 1
    assert all("VENENO" not in linha for linha in linhas(engine_admin, "entrada_"))

    alertas = _alertas(ingress)
    assert alertas[("interpretacao", ORIGEM_A)] == 3
    assert alertas[("taxa_origem", ORIGEM_A)] == 2
    assert "VENENO" not in repr(alertas) and "evento-veneno" not in repr(alertas)

    # Outra origem não é afetada; depois da janela, a origem A volta a admitir mensagem boa.
    outra = requisicao(
        "evento-0001",
        corpo(id_mensagem=wamid_sintetico("outra-1")),
        namespace=NS_B,
        conexao=INBOX_B,
    )
    assert isinstance(receber(banco_ingress, ingress, outra).resultado, Admitida)
    from datetime import timedelta

    ingress.relogio.avancar(timedelta(minutes=2))
    boa = requisicao("evento-0002", corpo(id_mensagem=wamid_sintetico("boa-1")))
    assert isinstance(receber(banco_ingress, ingress, boa).resultado, Admitida)
    assert len(pendentes(banco_ingress, chaves, A)) == 1


@pytest.mark.banco
def test_entrega_lenta_gera_alerta_sem_mudar_o_resultado(
    banco_ingress: Engine, chaves: dict[str, Any]
) -> None:
    from datetime import timedelta

    instante = [0.0]
    ingress = montar(
        chaves,
        cronometro=lambda: instante[0],
        teto_da_interpretacao=timedelta(milliseconds=200),
    )
    bom = InterpretadorFalso()

    class _Lento:
        def interpretar(self, origem: OrigemAutenticada, conteudo: bytes) -> Any:
            instante[0] += 1.0  # um segundo de CPU do conector, com a transação aberta
            return bom.interpretar(origem, conteudo)

    _com_interpretador(ingress, chaves, _Lento())
    req = requisicao("evento-lento-0001", corpo(id_mensagem=wamid_sintetico("lento-1")))
    assert isinstance(receber(banco_ingress, ingress, req).resultado, Admitida)
    assert _alertas(ingress) == {("interpretacao_lenta", ORIGEM_A): 1}

    _com_interpretador(ingress, chaves, bom)
    rapido = requisicao("evento-rapido-0001", corpo(id_mensagem=wamid_sintetico("rapido-1")))
    assert isinstance(receber(banco_ingress, ingress, rapido).resultado, Admitida)
    assert _alertas(ingress) == {}


@pytest.mark.banco
def test_reprocesso_venenoso_nao_apaga_a_unica_copia_da_quarentena(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    """M1 da revisão do gate: apagar a cópia da célula com uma `Recusada` (ou outro recibo que não
    confirma) é recusado e ela fica na quarentena. Com `Admitida`, o apagamento vale.

    Desde o #88 (B1), o reprocesso da mensagem venenosa da célula não dá mais `Recusada`: a cópia
    vai para a quarentena da conta e só o recibo dela (`EmQuarentena(motivo="interpretacao")`
    com o id do item) libera apagar a da célula. Cenário completo em
    `test_reprocesso_da_celula_venenoso.py`."""
    from core.base.api import transacao
    from core.entrada.api import ReprocessoNaoConfirmado
    from core.entrada.tests.apoio_ingress import CANAL_A

    ingress = montar(chaves)
    origem = OrigemAutenticada(namespace=NS_A, conexao="inbox-0009")
    for id_evento, conteudo in (
        ("evento-q-veneno", b"MARCADOR-VENENO-0002"),
        ("evento-q-bom", corpo(id_mensagem=wamid_sintetico("q-bom-1"))),
    ):
        req = requisicao(id_evento, conteudo, conexao="inbox-0009")
        assert isinstance(receber(banco_ingress, ingress, req).resultado, EmQuarentena)
    ingress.diretorio.vincular(origem, CANAL_A)
    bom = InterpretadorFalso()
    venenoso = _Venenoso("runtime")

    class _PorCorpo:
        def interpretar(self, de: OrigemAutenticada, conteudo: bytes) -> Any:
            alvo = venenoso if b"VENENO" in conteudo else bom
            return alvo.interpretar(de, conteudo)

    _com_interpretador(ingress, chaves, _PorCorpo())
    entrada = ingress.entrada
    with transacao(banco_ingress, entrada.conta_da_quarentena) as tx:
        itens = entrada.listar_quarentena(tx, origem)
    assert len(itens) == 2
    resultados = {}
    for item in itens:
        passo = entrada.preparar_reprocesso(item)
        assert passo is not None
        with transacao(banco_ingress, passo.conta) as tx:
            resultados[item.id_evento] = (item, entrada.gravar(tx, passo))
    item_v, resultado_v = resultados["evento-q-veneno"]
    item_b, resultado_b = resultados["evento-q-bom"]
    assert resultado_v == EmQuarentena(motivo="interpretacao") and isinstance(resultado_b, Admitida)
    assert resultado_v.quarentena_id == item_v.id
    for invalido in (None, "Admitida", Recusada("tamanho"), Recusada("interpretacao")):
        with (
            pytest.raises(ReprocessoNaoConfirmado),
            transacao(banco_ingress, entrada.conta_da_quarentena) as tx,
        ):
            entrada.apagar_da_quarentena(tx, item_v, resultado=invalido)
    with transacao(banco_ingress, entrada.conta_da_quarentena) as tx:
        assert entrada.apagar_da_quarentena(tx, item_b, resultado=resultado_b) is True
    # A venenosa segue na célula e já tem a cópia na conta.
    assert contar(engine_admin, "entrada_quarentena") == 2
    with transacao(banco_ingress, entrada.conta_da_quarentena) as tx:
        assert entrada.apagar_da_quarentena(tx, item_v, resultado=resultado_v) is True
    assert contar(engine_admin, "entrada_quarentena") == 1  # só a cópia da conta ficou


def test_registro_de_descarte_sem_id_do_evento_no_repr() -> None:
    """M2 da revisão do gate: o id do evento (dado pessoal, ADR-98) não aparece em `repr`/`str`."""
    from datetime import UTC, datetime

    from core.entrada.api import RegistroDeDescarte

    id_evento = wamid_sintetico("descarte-0001")
    registro = RegistroDeDescarte(
        origem=ORIGEM_A,
        id_evento=id_evento,
        recebido_em=datetime(2027, 1, 4, tzinfo=UTC),
        descartado_em=datetime(2027, 1, 5, tzinfo=UTC),
    )
    for texto in (repr(registro), str(registro), repr([registro]), f"{registro}"):
        assert id_evento not in texto and "descarte-0001" not in texto
    assert registro.id_evento == id_evento


class _FinalidadeIdEvento:
    """Faz o papel de `FinalidadeDoIndice.ID_EVENTO` (pedido de contrato), sem editar o contrato."""

    value = "id_evento"


@pytest.mark.parametrize("versao", [1, 2, 65535])
@pytest.mark.parametrize(
    "id_evento",
    [
        "evento-0001",
        wamid_sintetico("equivalencia-01"),
        "conversa:123/mensagem:456",
        "x" * 256,
        "ação-ñ-日本-" + "\U0001f600",
    ],
)
def test_indice_do_id_evento_igual_ao_indice_cego_do_contrato(
    versao: int, id_evento: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B2 da revisão do gate: o índice provisório de `infra/id_evento.py` é o mesmo que
    `contracts.privacidade.indice_cego` dará quando a finalidade `id_evento` existir com
    normalização identidade; a troca não muda nenhum índice gravado."""
    from contracts import privacidade
    from core.base.api import chave_do_indice
    from core.entrada.infra.id_evento import indice

    finalidade = _FinalidadeIdEvento()
    normalizadores: dict[Any, Any] = privacidade._NORMALIZADORES
    monkeypatch.setitem(normalizadores, finalidade, lambda valor: valor)
    chave = ChavesSobDemanda()("conta-aaaaaaaaaaaaaaaag")
    esperado = privacidade.indice_cego(
        finalidade,  # type: ignore[arg-type]
        id_evento,
        chave=chave_do_indice(chave, versao=versao),
        versao=versao,
    )
    assert indice(chave, id_evento, versao) == esperado
    assert esperado.startswith(f"v{versao}:")
