"""O guia de arquitetura (docs/arquitetura/README.md) precisa bater com o código e com as decisões.

Agentes de IA usam o guia para decidir onde e como mudar o código; estes testes impedem que ele
perca seções, cite decisões inexistentes, desenhe diagramas quebrados ou aponte para módulos que
não existem.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))

import check_docs  # noqa: E402

GUIA = RAIZ / "docs" / "arquitetura" / "README.md"

SECOES_OBRIGATORIAS = [
    "## 1. Regras que não se quebram",
    "## 2. System design",
    "### 2.1 Contexto",
    "### 2.2 Contêineres e processos",
    "### 2.3 Mensagem de entrada até a resposta",
    "### 2.4 Pedido pago no piloto",
    "### 2.5 Falhas e o que o sistema faz",
    "## 3. Pastas e fronteiras",
    "## 4. Módulos e camadas do core",
    "## 5. Onde cada coisa entra",
    "## 6. Escala",
    "## 7. Pontos em aberto",
    "## 8. Como manter este guia",
]
TIPOS_MERMAID = {"flowchart", "sequenceDiagram", "stateDiagram-v2", "classDiagram", "erDiagram"}


def texto() -> str:
    return GUIA.read_text(encoding="utf-8")


def secao(titulo: str, conteudo: str | None = None) -> str:
    """Conteúdo entre o título dado e o próximo título de nível igual ou maior."""
    conteudo = texto() if conteudo is None else conteudo
    nivel = len(titulo) - len(titulo.lstrip("#"))
    inicio = conteudo.index(titulo + "\n") + len(titulo) + 1
    proximo = re.compile(rf"^#{{1,{nivel}}} ", re.M).search(conteudo, inicio)
    return conteudo[inicio : proximo.start() if proximo else len(conteudo)]


def linhas_de_tabela(trecho: str) -> list[list[str]]:
    linhas = [linha for linha in trecho.splitlines() if linha.startswith("|")]
    return [
        [celula.strip() for celula in linha.strip("|").split("|")]
        for linha in linhas[2:]  # pula cabeçalho e separador
    ]


def diagramas(conteudo: str) -> list[str]:
    return re.findall(r"```mermaid\n(.*?)```", conteudo, re.S)


def test_blocos_gerados_batem_com_o_codigo() -> None:
    assert check_docs.verificar_arquitetura() == []


def test_bloco_desatualizado_e_detectado(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    copia = tmp_path / "README.md"
    copia.write_text(
        texto().replace("| 1 | `core/conversas/` |", "| 1 | `core/antigo/` |"), encoding="utf-8"
    )
    monkeypatch.setattr(check_docs, "ARQUITETURA", copia)
    assert check_docs.verificar_arquitetura() != []


def test_secoes_obrigatorias_presentes_e_em_ordem() -> None:
    conteudo = texto()
    posicoes = []
    for titulo in SECOES_OBRIGATORIAS:
        assert f"\n{titulo}\n" in conteudo, f"seção ausente: {titulo}"
        posicoes.append(conteudo.index(f"\n{titulo}\n"))
    assert posicoes == sorted(posicoes), "seções fora de ordem"


def test_toda_regra_que_nao_se_quebra_cita_adr() -> None:
    regras = re.split(r"\n(?=\d+\. )", secao("## 1. Regras que não se quebram").strip())
    numeradas = [regra for regra in regras if re.match(r"\d+\. ", regra)]
    assert len(numeradas) >= 10
    sem_adr = [regra.splitlines()[0] for regra in numeradas if "ADR-" not in regra]
    assert not sem_adr, f"regras sem decisão de origem: {sem_adr}"


def test_toda_falha_tem_comportamento_e_adr() -> None:
    linhas = linhas_de_tabela(secao("### 2.5 Falhas e o que o sistema faz"))
    assert linhas
    for falha, comportamento, decisao in linhas:
        assert falha and comportamento, falha
        assert "ADR-" in decisao, f"falha sem decisão: {falha}"


def test_diagramas_mermaid_bem_formados() -> None:
    conteudo = texto()
    assert conteudo.count("```") % 2 == 0, "bloco de código sem fechamento"
    blocos = diagramas(conteudo)
    assert len(blocos) >= 4, "system design precisa de contexto, contêineres e fluxos"
    for bloco in blocos:
        tipo = bloco.split(maxsplit=1)[0]
        assert tipo in TIPOS_MERMAID, f"tipo de diagrama desconhecido: {tipo}"
        assert "\t" not in bloco


@pytest.mark.parametrize(
    "bloco",
    ["flowchart LR\n  a --> b\n", "sequenceDiagram\n  a->>b: oi\n"],
)
def test_diagrama_valido_e_reconhecido(bloco: str) -> None:
    assert diagramas(f"```mermaid\n{bloco}```\n") == [bloco]


def test_pastas_de_codigo_aparecem_nas_fronteiras() -> None:
    fronteiras = secao("## 3. Pastas e fronteiras")
    ausentes = [p for p in check_docs.PASTAS_DE_CODIGO if f"`{p}/`" not in fronteiras]
    assert not ausentes, f"pastas de código fora do guia: {ausentes}"


def test_caminhos_de_modulo_citados_existem() -> None:
    declarados = {m for camada in check_docs.camadas_do_core() for m in camada}
    citados = set(re.findall(r"core/([a-z_]+)/", texto()))
    inexistentes = sorted(citados - declarados)
    assert not inexistentes, f"o guia cita módulos que não existem: {inexistentes}"


def test_todo_modulo_tem_responsabilidade_descrita() -> None:
    camadas = secao("## 4. Módulos e camadas do core")
    assert "(sem descrição)" not in camadas
    assert "(pasta ausente)" not in camadas


def test_guia_de_decisao_aponta_para_decisoes() -> None:
    linhas = linhas_de_tabela(secao("## 5. Onde cada coisa entra"))
    assert linhas
    sem_leitura = [acao for acao, _, leia in linhas if "ADR-" not in leia]
    assert not sem_leitura, f"entradas do guia sem decisão para ler: {sem_leitura}"


def test_pontos_em_aberto_dizem_o_que_bloqueiam() -> None:
    linhas = linhas_de_tabela(secao("## 7. Pontos em aberto"))
    assert linhas
    incompletos = [ponto for ponto, situacao, bloqueia in linhas if not (situacao and bloqueia)]
    assert not incompletos, f"pontos em aberto sem situação ou bloqueio: {incompletos}"
