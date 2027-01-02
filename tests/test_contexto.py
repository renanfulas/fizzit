"""Pacotes de contexto e cartões de tarefa (scripts/contexto.py).

As regras universais e locais são obrigatórias e integrais. Decisões de dependências e ampliações
vigentes não podem sumir para caber no orçamento nem deixar tarefa incompleta parecer executável.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))

import contexto  # noqa: E402


def test_todos_os_cartoes_sao_validos_e_cabem_no_orcamento() -> None:
    assert contexto.verificar() == []


def test_parte_fixa_vem_antes_da_tarefa() -> None:
    pacote = contexto.montar(contexto.cartoes()["C0.13"])
    fixa = pacote.index("## Parte fixa")
    assert fixa < pacote.index("## Cartão da tarefa") < pacote.index("## Decisões da tarefa")


def test_parte_fixa_e_identica_entre_tarefas() -> None:
    todos = contexto.cartoes()
    # O prefixo idêntico precisa começar no primeiro caractere para o cache de prompt funcionar.
    fixas = {
        contexto.montar(c, previa=True).split("## Cartão da tarefa")[0] for c in todos.values()
    }
    assert len(fixas) == 1, "a parte fixa muda entre tarefas e perde o cache de prompt"


@pytest.mark.parametrize(("antiga", "vigente"), [("ADR-46", "ADR-54"), ("ADR-40", "ADR-52")])
def test_adr_substituida_vira_a_vigente(antiga: str, vigente: str) -> None:
    assert contexto.vigente(antiga, contexto.decisoes()) == vigente


def test_ampliacoes_transitivas_entram_integrais_sem_duplicar() -> None:
    final = "Regra completa " + "detalhe " * 40 + "fim obrigatório."
    todas = {
        "ADR-01": contexto.Decisao(1, "Aceita (ampliada pela ADR-02)", "Origem."),
        "ADR-02": contexto.Decisao(2, "Aceita (corrigida pela ADR-03)", "Meio."),
        "ADR-03": contexto.Decisao(3, "Aceita (ampliada pela ADR-01)", final),
    }
    bloco, incluidas = contexto.bloco_decisoes(["ADR-01", "ADR-03"], todas)
    assert incluidas == set(todas)
    assert final in bloco
    assert bloco.count("### ADR-03") == 1


def test_regras_locais_numeradas_e_sem_adr_nao_sao_descartadas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    regras = "# Regras\n\n1. Não divulgar conteúdo privado.\n2. Validar origem.\n\nRegra sem ADR.\n"
    (tmp_path / "core").mkdir()
    (tmp_path / "core/AGENTS.md").write_text(regras, encoding="utf-8")
    monkeypatch.setattr(contexto, "RAIZ", tmp_path)
    bloco = contexto.bloco_regras_da_pasta(["core/kernel/"], set())
    assert regras.strip() in bloco


def test_regras_universais_nao_dependem_de_titulo_selecionado(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    arquivo = tmp_path / "AGENTS.md"
    regra = "# Regras comuns\n\n## Regra nova obrigatória\n\n1. Negar escopo ausente.\n"
    arquivo.write_text(regra, encoding="utf-8")
    monkeypatch.setattr(contexto, "AGENTS", arquivo)
    assert regra.strip() in contexto.parte_fixa()


def test_spike_traz_as_perguntas_e_a_regra_de_decisao() -> None:
    pacote = contexto.montar(contexto.cartoes()["X0.1"])
    assert "Perguntas do spike X0.1" in pacote
    assert "Regra de decisão da ADR-01" in pacote


@pytest.mark.parametrize("ausente", ["ADR-99", "ADR-02"])
def test_referencia_ausente_ou_ciclo_de_substituicao_falha(ausente: str) -> None:
    todas = {
        "ADR-01": contexto.Decisao(1, f"Substituída pela {ausente}", "Antiga."),
        "ADR-02": contexto.Decisao(2, "Substituída pela ADR-01", "Ciclo."),
    }
    with pytest.raises(ValueError):
        contexto.fechamento_decisoes(["ADR-01"], todas)


def cartao_minimo(**mudancas: Any) -> dict[str, Any]:
    dados: dict[str, Any] = {
        "id": "T0.1",
        "titulo": "teste",
        "onda": 1,
        "equipe": "claude",
        "agente": "dev-core",
        "modelo": "padrao",
        "risco": "normal",
        "depende_de": [],
        "guia": [],
        "prompt": "`dev-core` · C0.4a (primeiro schema com RLS)",
        "pode_editar": ["core/organizacao/"],
        "adrs": ["ADR-78"],
        "aceite": ["um teste"],
        "comandos": ["pytest"],
        "pare_se": ["algo"],
    }
    dados.update(mudancas)
    return dados


@pytest.fixture
def dependencias_de_decisao(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, contexto.Cartao]:
    produtor = contexto.Cartao(
        cartao_minimo(
            id="D0.1", produz_decisoes=True, decisoes_produzidas=[], pode_editar=["docs/"]
        ),
        tmp_path / "D0.1.yaml",
    )
    intermediario = contexto.Cartao(
        cartao_minimo(id="I0.1", depende_de=[produtor.id], requer_decisoes_de=[produtor.id]),
        tmp_path / "I0.1.yaml",
    )
    consumidor = contexto.Cartao(
        cartao_minimo(
            depende_de=[intermediario.id], requer_decisoes_de=[produtor.id], adrs=["ADR-07"]
        ),
        tmp_path / "T0.1.yaml",
    )
    todos = {cartao.id: cartao for cartao in (produtor, intermediario, consumidor)}
    monkeypatch.setattr(contexto, "cartoes", lambda: todos)
    return todos


def test_decisao_pendente_bloqueia_tambem_consumidor_transitivo(
    dependencias_de_decisao: dict[str, contexto.Cartao],
) -> None:
    consumidor = dependencias_de_decisao["T0.1"]
    assert contexto.validar(consumidor, dependencias_de_decisao, contexto.decisoes()) == []
    with pytest.raises(contexto.ContextoBloqueado, match="D0.1"):
        contexto.montar(consumidor)
    assert "BLOQUEADO — prévia não executável" in contexto.montar(consumidor, previa=True)


def test_decisao_publicada_entra_sem_copiar_lista_estatica_para_consumidor(
    dependencias_de_decisao: dict[str, contexto.Cartao], monkeypatch: pytest.MonkeyPatch
) -> None:
    todas = contexto.decisoes()
    todas["ADR-999"] = contexto.Decisao(999, "Aceita", "Camada escolhida e papéis definidos.")
    monkeypatch.setattr(contexto, "decisoes", lambda: todas)
    dependencias_de_decisao["D0.1"].dados["decisoes_produzidas"] = ["ADR-999"]
    pacote = contexto.montar(dependencias_de_decisao["T0.1"])
    assert "### ADR-999" in pacote
    assert todas["ADR-999"].texto in pacote
    assert "BLOQUEADO" not in pacote


def test_decisao_de_dependencia_inexistente_nao_gera_pacote(
    dependencias_de_decisao: dict[str, contexto.Cartao],
) -> None:
    dependencias_de_decisao["D0.1"].dados["decisoes_produzidas"] = ["ADR-999"]
    with pytest.raises(ValueError, match="ADR-999"):
        contexto.montar(dependencias_de_decisao["T0.1"])


def test_proposta_publicada_ainda_nao_libera_o_consumidor(
    dependencias_de_decisao: dict[str, contexto.Cartao], monkeypatch: pytest.MonkeyPatch
) -> None:
    todas = contexto.decisoes()
    todas["ADR-999"] = contexto.Decisao(999, "Proposta", "Escolha ainda sem aprovação.")
    monkeypatch.setattr(contexto, "decisoes", lambda: todas)
    dependencias_de_decisao["D0.1"].dados["decisoes_produzidas"] = ["ADR-999"]
    with pytest.raises(ValueError, match="ainda não está aceita"):
        contexto.montar(dependencias_de_decisao["T0.1"])


def test_consumidor_precisa_declarar_a_dependencia_que_produz_decisao(
    dependencias_de_decisao: dict[str, contexto.Cartao],
) -> None:
    consumidor = dependencias_de_decisao["T0.1"]
    consumidor.dados.pop("requer_decisoes_de")
    with pytest.raises(ValueError, match="requer_decisoes_de"):
        contexto.montar(consumidor)


def test_orcamento_insuficiente_falha_sem_entregar_regra_truncada(
    dependencias_de_decisao: dict[str, contexto.Cartao], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(contexto, "ORCAMENTO_TOKENS", 1)
    with pytest.raises(ValueError, match="sem truncar regras"):
        contexto.montar(dependencias_de_decisao["D0.1"])


def test_cli_distingue_catalogo_valido_de_pacote_executavel_bloqueado(
    dependencias_de_decisao: dict[str, contexto.Cartao], capsys: pytest.CaptureFixture[str]
) -> None:
    assert contexto.main(["--verificar"]) == 0
    assert "BLOQUEADO: T0.1" in capsys.readouterr().out
    assert contexto.main(["T0.1"]) == 1
    captura = capsys.readouterr()
    assert captura.out == ""
    assert "D0.1" in captura.err


def test_situacao_distingue_inconsistencia_de_ponto_aberto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cartao = contexto.Cartao(cartao_minimo(id="X0.4", adrs=["ADR-96"]), tmp_path / "X0.4.yaml")
    todas = {"ADR-96": contexto.Decisao(96, "Aceita", "Chatwoot escolhido.")}
    guia = tmp_path / "arquitetura.md"
    guia.write_text(
        "## 7. Pontos em aberto\n\n| Ponto | Situação | Bloqueia |\n| --- | --- | --- |\n"
        "| Canal | ADR-96 aceita | X0.4; canal |\n| Outro | ADR-30 proposta | LIC.1 |\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(contexto, "GUIA", guia)
    monkeypatch.setattr(contexto, "validar", lambda *_: [])
    assert "inconsistência documental" in contexto.situacao(cartao, {cartao.id: cartao}, todas)[0]

    cartao.dados["id"] = "LIC.1"
    cartao.dados["adrs"] = ["ADR-30"]
    todas["ADR-30"] = contexto.Decisao(30, "Proposta", "Licença pendente.")
    assert any(
        "ponto em aberto" in motivo
        for motivo in contexto.situacao(cartao, {cartao.id: cartao}, todas)
    )


def test_situacao_bloqueia_dependencia_sem_estado_explicito(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cartao = contexto.Cartao(cartao_minimo(depende_de=["D0.2"]), tmp_path / "T0.1.yaml")
    dependencia = contexto.Cartao(cartao_minimo(id="D0.2"), tmp_path / "D0.2.yaml")
    todos = {cartao.id: cartao, dependencia.id: dependencia}
    monkeypatch.setattr(contexto, "validar", lambda *_: [])
    monkeypatch.setattr(contexto, "estados_tarefas", lambda: {})
    assert any(
        "D0.2 sem status canônico" in motivo for motivo in contexto.situacao(cartao, todos, {})
    )
    for evidencias in ([], [None], [""], ["  "], [None, "fonte"]):
        monkeypatch.setattr(
            contexto,
            "estados_tarefas",
            lambda e=evidencias: {
                "D0.2": {"estado": "concluida", "equipe": "claude", "evidencias": e}
            },
        )
        assert any(
            "D0.2 sem evidência" in motivo for motivo in contexto.situacao(cartao, todos, {})
        )
    monkeypatch.setattr(
        contexto,
        "estados_tarefas",
        lambda: {"D0.2": {"estado": "concluida", "equipe": "claude", "evidencias": ["teste"]}},
    )
    assert not any(
        "D0.2 sem status canônico" in motivo for motivo in contexto.situacao(cartao, todos, {})
    )


def test_registro_canonico_migra_precondicao_e_cartoes_concluidos() -> None:
    registro = contexto.estados_tarefas()
    assert registro["P0.1"]["estado"] == "concluida"
    assert registro["C0.10"]["estado"] == "concluida"
    assert registro["C0.13"]["estado"] == "concluida"
    assert all(
        registro[identificador]["evidencias"] for identificador in ("P0.1", "C0.10", "C0.13")
    )


def test_situacao_libera_dependencia_plan_only_com_status_canonico(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cartao = contexto.Cartao(cartao_minimo(depende_de=["P0.1"]), tmp_path / "T0.1.yaml")
    monkeypatch.setattr(
        contexto,
        "estados_tarefas",
        lambda: {
            "P0.1": {"estado": "concluida", "equipe": "claude", "evidencias": ["main CI verde"]}
        },
    )
    monkeypatch.setattr(contexto, "validar", lambda *_: [])
    guia = tmp_path / "arquitetura.md"
    guia.write_text(
        "## 7. Pontos em aberto\n\n| Ponto | Situação | Bloqueia |\n| --- | --- | --- |\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(contexto, "GUIA", guia)
    assert not contexto.situacao(cartao, {cartao.id: cartao}, {})


@pytest.mark.parametrize("dependencia", ["C0.10", "C0.13"])
def test_situacao_usa_status_canonico_para_cartoes_concluidos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dependencia: str
) -> None:
    cartao = contexto.Cartao(cartao_minimo(depende_de=[dependencia]), tmp_path / "T0.1.yaml")
    monkeypatch.setattr(
        contexto,
        "estados_tarefas",
        lambda: {
            dependencia: {"estado": "concluida", "equipe": "claude", "evidencias": ["docs/MAPA.md"]}
        },
    )
    monkeypatch.setattr(contexto, "validar", lambda *_: [])
    guia = tmp_path / "arquitetura.md"
    guia.write_text(
        "## 7. Pontos em aberto\n\n| Ponto | Situação | Bloqueia |\n| --- | --- | --- |\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(contexto, "GUIA", guia)
    assert not contexto.situacao(cartao, {cartao.id: cartao}, {})


def test_situacao_bloqueia_adr_direta_em_proposta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cartao = contexto.Cartao(cartao_minimo(adrs=["ADR-30"]), tmp_path / "T0.1.yaml")
    monkeypatch.setattr(contexto, "validar", lambda *_: [])
    guia = tmp_path / "arquitetura.md"
    guia.write_text(
        "## 7. Pontos em aberto\n\n| Ponto | Situação | Bloqueia |\n| --- | --- | --- |\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(contexto, "GUIA", guia)
    motivos = contexto.situacao(
        cartao, {cartao.id: cartao}, {"ADR-30": contexto.Decisao(30, "Proposta", "Pendente.")}
    )
    assert any("ADR citada ainda não aceita: ADR-30" in motivo for motivo in motivos)


def test_situacao_prioriza_adr_proposta_em_linha_com_adrs_aceita_e_proposta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cartao = contexto.Cartao(cartao_minimo(id="X0.4", adrs=["ADR-96"]), tmp_path / "X0.4.yaml")
    todas = {
        "ADR-96": contexto.Decisao(96, "Aceita", "Decidida."),
        "ADR-30": contexto.Decisao(30, "Proposta", "Pendente."),
    }
    guia = tmp_path / "arquitetura.md"
    guia.write_text(
        "## 7. Pontos em aberto\n\n| Ponto | Situação | Bloqueia |\n| --- | --- | --- |\n"
        "| Canal X0.4 | ADR-96 aceita; ADR-30 proposta | implementação X0.4 |\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(contexto, "GUIA", guia)
    monkeypatch.setattr(contexto, "validar", lambda *_: [])
    motivos = contexto.situacao(cartao, {cartao.id: cartao}, todas)
    assert any("ponto em aberto da seção 7" in motivo for motivo in motivos)
    assert not any("inconsistência documental" in motivo for motivo in motivos)


@pytest.mark.parametrize(
    ("ponto", "entra"),
    [("ADR-11 pendente", True), ("ADR-112 proposta", False), ("espera a X0.4a", False)],
)
def test_ponto_em_aberto_so_entra_no_pacote_com_o_termo_inteiro(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ponto: str, entra: bool
) -> None:
    guia = tmp_path / "arquitetura.md"
    guia.write_text(
        "## 5. Onde cada coisa entra\n\n## 7. Pontos em aberto\n\n"
        "| Ponto | Situação | Bloqueia |\n| --- | --- | --- |\n"
        f"| Assunto | {ponto} | Outra tarefa |\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(contexto, "GUIA", guia)
    bloco = contexto.bloco_guia(cartao_minimo(id="X0.4", adrs=["ADR-11"]), {"ADR-11"})
    assert ("Assunto" in bloco) is entra


def test_situacao_so_considera_alvo_na_coluna_bloqueia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cartao = contexto.Cartao(cartao_minimo(id="X0.4", adrs=["ADR-96"]), tmp_path / "X0.4.yaml")
    todas = {"ADR-96": contexto.Decisao(96, "Aceita", "Decidida.")}
    guia = tmp_path / "arquitetura.md"
    guia.write_text(
        "## 7. Pontos em aberto\n\n| Ponto | Situação | Bloqueia |\n| --- | --- | --- |\n"
        "| Licença | X0.4 cita ADR-96 | Publicar repositório público |\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(contexto, "GUIA", guia)
    monkeypatch.setattr(contexto, "validar", lambda *_: [])
    assert not contexto.situacao(cartao, {cartao.id: cartao}, todas)


def test_situacao_ciclo_de_substituicao_adr_vira_bloqueio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cartao = contexto.Cartao(cartao_minimo(adrs=["ADR-01"]), tmp_path / "T0.1.yaml")
    todas = {
        "ADR-01": contexto.Decisao(1, "Substituída pela ADR-02", "Anterior."),
        "ADR-02": contexto.Decisao(2, "Substituída pela ADR-01", "Anterior."),
    }
    monkeypatch.setattr(contexto, "estados_tarefas", lambda: {})
    motivos = contexto.situacao(cartao, {cartao.id: cartao}, todas)
    assert any("ciclo de substituição" in motivo for motivo in motivos)


def test_situacao_cli_nao_declara_conclusao_por_pr_merged(
    dependencias_de_decisao: dict[str, contexto.Cartao],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    todos = dependencias_de_decisao
    todos["T0.1"].dados["depende_de"] = []
    monkeypatch.setattr(contexto, "situacao", lambda *_: [])
    monkeypatch.setattr(contexto, "indicios_github", lambda *_: ["PR #4 · MERGED · teste"])
    assert contexto.main(["--situacao", "T0.1", "--github"]) == 0
    saida = capsys.readouterr().out
    assert "PR #4 · MERGED" in saida
    assert "tarefa concluída" not in saida.lower()


@pytest.mark.parametrize("repo", ["", "dono-exemplo/fizzit"])
def test_consulta_github_usa_o_checkout_ou_o_repo_configurado(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: str
) -> None:
    cartao = contexto.Cartao(cartao_minimo(), tmp_path / "T0.1.yaml")
    monkeypatch.setattr(contexto, "RAIZ", tmp_path)
    monkeypatch.setenv("FIZZIT_GITHUB_REPO", repo)
    chamada: dict[str, Any] = {}

    def run(*args: Any, **kwargs: Any) -> Any:
        chamada.update(args=args, kwargs=kwargs)
        payload = '[{"number":4,"title":"T0.1","state":"MERGED",'
        payload += '"headRefName":"x","url":"u"}]'
        return subprocess.CompletedProcess(args[0], 0, payload, "")

    monkeypatch.setattr("contexto.subprocess.run", run)
    assert contexto.indicios_github(cartao)[0].startswith("PR #4")
    comando = chamada["args"][0]
    # Sem repositório fixo no código: o `gh` lê o remote do checkout, ou usa o configurado.
    assert (comando[1:3] == ["-R", repo]) if repo else ("-R" not in comando)
    assert chamada["kwargs"]["cwd"] == tmp_path


@pytest.mark.parametrize(
    ("mudancas", "trecho_do_erro"),
    [
        ({}, None),
        ({"adrs": ["ADR-999"]}, "ADR-999"),
        ({"pode_editar": ["connectors/whatsapp/"]}, "não pertence"),
        ({"modelo": "gigante"}, "modelo"),
        ({"risco": "alto", "aceite": []}, "risco alto"),
        ({"prompt": "prompt que não existe"}, "não é título"),
        ({"guia": ["Linha inexistente"]}, "linha do guia"),
        ({"depende_de": ["Z9.9"]}, "Z9.9"),
    ],
)
def test_cartao_quebrado_e_recusado(
    tmp_path: Path, mudancas: dict[str, Any], trecho_do_erro: str | None
) -> None:
    cartao = contexto.Cartao(cartao_minimo(**mudancas), tmp_path / "T0.1.yaml")
    erros = contexto.validar(cartao, contexto.cartoes(), contexto.decisoes())
    if trecho_do_erro is None:
        assert erros == []
    else:
        assert any(trecho_do_erro in erro for erro in erros), erros


@pytest.mark.parametrize(
    "campo", ["adrs", "depende_de", "pode_editar", "aceite", "comandos", "pare_se"]
)
@pytest.mark.parametrize("valor", ["", "texto", None, 0, {"a": 1}, [1]])
def test_campo_de_lista_com_tipo_errado_invalida_o_cartao(
    tmp_path: Path, campo: str, valor: Any
) -> None:
    cartao = contexto.Cartao(cartao_minimo(**{campo: valor}), tmp_path / "T0.1.yaml")
    erros = contexto.validar(cartao, {cartao.id: cartao}, contexto.decisoes())
    assert any(campo in erro and "lista" in erro for erro in erros)


def test_cartao_com_listas_vazias_como_texto_nunca_sai_liberado(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cartao = contexto.Cartao(cartao_minimo(adrs="", depende_de=""), tmp_path / "T0.1.yaml")
    monkeypatch.setattr(contexto, "cartoes", lambda: {cartao.id: cartao})
    assert contexto.situacao(cartao, {cartao.id: cartao}, contexto.decisoes())
    assert contexto.main(["--situacao", "T0.1"]) != 0
    assert "LIBERADA" not in capsys.readouterr().out


def test_situacao_bloqueia_registro_de_estado_com_equipe_que_nao_e_a_dona(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dependencia = contexto.Cartao(
        cartao_minimo(id="D0.1", equipe="codex", pode_editar=["connectors/"]),
        tmp_path / "D0.1.yaml",
    )
    consumidor = contexto.Cartao(cartao_minimo(depende_de=["D0.1"]), tmp_path / "T0.1.yaml")
    todos = {c.id: c for c in (dependencia, consumidor)}
    monkeypatch.setattr(contexto, "validar", lambda *_: [])
    monkeypatch.setattr(
        contexto,
        "estados_tarefas",
        lambda: {"D0.1": {"estado": "concluida", "equipe": "claude", "evidencias": ["x"]}},
    )
    motivos = contexto.situacao(consumidor, todos, {})
    assert any("D0.1" in m and "não é a dona" in m for m in motivos)


@pytest.mark.parametrize("campo", ["adrs", "depende_de"])
@pytest.mark.parametrize("valor", [None, 1, "", "texto", {"a": 1}, [1], [None]])
def test_cli_situacao_com_lista_invalida_bloqueia_sem_excecao(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    campo: str,
    valor: Any,
) -> None:
    cartao = contexto.Cartao(cartao_minimo(**{campo: valor}), tmp_path / "T0.1.yaml")
    monkeypatch.setattr(contexto, "cartoes", lambda: {cartao.id: cartao})
    assert contexto.main(["--situacao", "T0.1"]) == 3
    saida = capsys.readouterr().out
    assert "T0.1: BLOQUEADA" in saida
    assert "LIBERADA" not in saida
    assert f"{campo} deve ser uma lista" in saida


@pytest.mark.parametrize("valor", [None, 1, "", {"a": 1}])
def test_cartao_de_dependencia_com_lista_invalida_nao_derruba_o_semaforo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    valor: Any,
) -> None:
    quebrada = contexto.Cartao(cartao_minimo(id="D0.1", depende_de=valor), tmp_path / "D0.1.yaml")
    consumidor = contexto.Cartao(cartao_minimo(depende_de=["D0.1"]), tmp_path / "T0.1.yaml")
    monkeypatch.setattr(contexto, "cartoes", lambda: {c.id: c for c in (quebrada, consumidor)})
    monkeypatch.setattr(
        contexto,
        "estados_tarefas",
        lambda: {"D0.1": {"estado": "concluida", "equipe": "claude", "evidencias": ["teste"]}},
    )
    assert contexto.main(["--situacao", "T0.1"]) == 3
    saida = capsys.readouterr().out
    assert "T0.1: BLOQUEADA" in saida
    assert "cartão da dependência D0.1 inválido" in saida
    assert "depende_de deve ser uma lista de textos" in saida


@pytest.mark.parametrize("campo", ["modelo", "risco"])
@pytest.mark.parametrize("valor", [[], {}, None])
def test_cli_situacao_bloqueia_tipo_escalar_invalido_sem_excecao(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    campo: str,
    valor: Any,
) -> None:
    cartao = contexto.Cartao(cartao_minimo(**{campo: valor}), tmp_path / "T0.1.yaml")
    monkeypatch.setattr(contexto, "cartoes", lambda: {cartao.id: cartao})
    assert contexto.main(["--situacao", "T0.1"]) == 3
    saida = capsys.readouterr().out
    assert "T0.1: BLOQUEADA" in saida
    assert f"{campo} deve ser texto" in saida


TITULO_VAZIO = "`testador` · T0.1 · Título sem conteúdo"


@pytest.mark.parametrize(
    "plano",
    [
        f"### {TITULO_VAZIO}\n### Título seguinte\nMissão de outro cartão.",
        f"## Prompts\n\n### {TITULO_VAZIO}\n",
        f"### {TITULO_VAZIO}\n   \n\t\n## Outra parte\nTexto.",
    ],
    ids=["titulos-seguidos", "fim-do-arquivo", "so-espacos"],
)
def test_prompt_sem_conteudo_recusa_o_cartao_e_a_geracao(
    plano: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cartao = contexto.Cartao(cartao_minimo(prompt=TITULO_VAZIO), tmp_path / "T0.1.yaml")
    todos = {cartao.id: cartao}
    todas = contexto.decisoes()
    monkeypatch.setattr(contexto, "cartoes", lambda: todos)
    monkeypatch.setattr(contexto, "texto_dos_planos", lambda: plano)

    erro = f"prompt '{TITULO_VAZIO}' aponta para uma seção sem conteúdo no plano"
    assert contexto.validar(cartao, todos, todas) == [erro]
    assert contexto.verificar() == [f"T0.1.yaml: {erro}"]
    with pytest.raises(ValueError, match="sem conteúdo"):
        contexto.montar(cartao, previa=True)
    capsys.readouterr()
    contexto.main(["--situacao", "T0.1"])
    assert "T0.1: BLOQUEADA" in capsys.readouterr().out


def test_prompt_com_conteudo_continua_valido(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cartao = contexto.Cartao(cartao_minimo(prompt=TITULO_VAZIO), tmp_path / "T0.1.yaml")
    todos = {cartao.id: cartao}
    monkeypatch.setattr(contexto, "cartoes", lambda: todos)
    monkeypatch.setattr(
        contexto, "texto_dos_planos", lambda: f"### {TITULO_VAZIO}\nMissão preenchida."
    )

    assert contexto.validar(cartao, todos, contexto.decisoes()) == []
    assert "Missão preenchida." in contexto.montar(cartao, previa=True)
