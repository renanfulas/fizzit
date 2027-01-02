"""Pacote por tarefa: regras obrigatórias e decisões necessárias à execução.

Uso:
    python scripts/contexto.py C0.4a            # imprime o pacote da tarefa
    python scripts/contexto.py --listar         # lista os cartões e o tamanho de cada pacote
    python scripts/contexto.py --verificar      # valida todos os cartões e o orçamento

O pacote é montado a partir dos docs que já existem, em fatias com identidade estável:

1. Parte fixa, igual para toda tarefa e sempre no começo (aproveita o cache de prompt): AGENTS.md
   integral e as regras que não se quebram do guia.
2. O cartão da tarefa (docs/equipes/tarefas/<ID>.yaml) e o prompt dela no plano da fase.
3. As decisões da tarefa e as produzidas por suas dependências, com substituições e ampliações
   transitivas em texto completo, sem repetir nem truncar regras obrigatórias.
4. O AGENTS.md completo e as regras completas das pastas que a tarefa edita, inclusive listas
   numeradas e regras sem ADR. Uma decisão de dependência pendente bloqueia a geração executável.
5. As linhas do guia de arquitetura que o cartão cita, as camadas do core e os pontos em aberto
   que tocam a tarefa.

A seleção é por metadados (cartão, status das ADRs, ADRs citadas em cada regra), não por
semelhança de texto: regra obrigatória entra mesmo sem palavra em comum com a tarefa.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

RAIZ = Path(__file__).resolve().parents[1]
TAREFAS = RAIZ / "docs" / "equipes" / "tarefas"
# Prompts e anexos são procurados em todos os planos da fase, na ordem abaixo.
PLANOS = (
    RAIZ / "docs" / "equipes" / "plano-f0-corda.md",
    RAIZ / "docs" / "equipes" / "plano-f0-onda3.md",
    RAIZ / "docs" / "equipes" / "plano-f0-entrada-por-leitura.md",
    RAIZ / "docs" / "equipes" / "plano-f1-corda.md",
    RAIZ / "docs" / "equipes" / "plano-f2-corda.md",
    RAIZ / "docs" / "equipes" / "plano-f3-corda.md",
)
GUIA = RAIZ / "docs" / "arquitetura" / "README.md"
DECISOES = RAIZ / "docs" / "decisoes.md"
AGENTS = RAIZ / "AGENTS.md"
ESTADOS_TAREFAS = RAIZ / "docs" / "equipes" / "estado-tarefas.yaml"

# O bloco obrigatório completo (AGENTS + regras locais + decisões vigentes) passou a substituir
# o recorte antigo. O limite é explícito e nunca autoriza truncar esse bloco.
ORCAMENTO_TOKENS = 18000
CAMPOS_OBRIGATORIOS = (
    "id",
    "titulo",
    "onda",
    "equipe",
    "agente",
    "modelo",
    "risco",
    "depende_de",
    "prompt",
    "pode_editar",
    "adrs",
    "aceite",
    "comandos",
    "pare_se",
)
# Listas de texto do schema: tipo errado (ex.: "" no lugar de []) não pode passar em silêncio.
CAMPOS_LISTA_OBRIGATORIOS = ("depende_de", "pode_editar", "adrs", "aceite", "comandos", "pare_se")
CAMPOS_LISTA_OPCIONAIS = ("guia", "anexos", "modulos")
MODELOS = {"forte", "padrao", "barato"}
RISCOS = {"alto", "normal"}
ADR = re.compile(r"ADR-(\d+)")
LINHA_ADR = re.compile(r"\|\s*ADR-(\d+)\s*\|[^|]*\|\s*([^|]+?)\s*\|\s*(.+?)\s*\|\s*(.*?)\s*\|\s*$")


def texto_dos_planos() -> str:
    return "\n\n".join(p.read_text(encoding="utf-8") for p in PLANOS)


def tokens(texto: str) -> int:
    """Estimativa conservadora para português: cerca de 3,5 caracteres por token."""
    return int(len(texto) / 3.5) + 1


# ---------- leitura dos docs em fatias ----------


def secao(texto: str, titulo: str) -> str:
    """Conteúdo de um título markdown até o próximo título de nível igual ou maior."""
    linhas = texto.splitlines()
    nivel = len(titulo) - len(titulo.lstrip("#"))
    for i, linha in enumerate(linhas):
        if linha.strip() == titulo:
            fim = len(linhas)
            for j in range(i + 1, len(linhas)):
                m = re.match(r"^(#+) ", linhas[j])
                if m and len(m.group(1)) <= nivel:
                    fim = j
                    break
            return "\n".join(linhas[i + 1 : fim]).strip()
    raise KeyError(f"título não encontrado: {titulo}")


def secao_por_prefixo(texto: str, prefixo: str) -> str:
    for linha in texto.splitlines():
        if linha.startswith(prefixo):
            return secao(texto, linha.strip())
    raise KeyError(f"título não encontrado: {prefixo}")


def linhas_de_tabela(trecho: str) -> list[list[str]]:
    linhas = [linha for linha in trecho.splitlines() if linha.startswith("|")]
    return [[c.strip() for c in linha.strip("|").split("|")] for linha in linhas[2:]]


def topicos(texto: str) -> list[str]:
    """Divide uma lista markdown em tópicos de primeiro nível (com as linhas de continuação)."""
    blocos: list[str] = []
    atual: list[str] = []
    for linha in texto.splitlines():
        if linha.startswith("- "):
            if atual:
                blocos.append("\n".join(atual))
            atual = [linha]
        elif atual and (linha.startswith("  ") or not linha.strip()) and linha.strip():
            atual.append(linha)
        elif atual:
            blocos.append("\n".join(atual))
            atual = []
    if atual:
        blocos.append("\n".join(atual))
    return blocos


@dataclass
class Decisao:
    numero: int
    status: str
    texto: str

    @property
    def id(self) -> str:
        return f"ADR-{self.numero:02d}"

    @property
    def substituida_por(self) -> str | None:
        m = re.match(r"Substituída pela (ADR-\d+)", self.status)
        return m.group(1) if m else None

    @property
    def ampliacoes(self) -> list[str]:
        if self.substituida_por:
            return []
        return [f"ADR-{int(n):02d}" for n in ADR.findall(self.status)]

    @property
    def resumo(self) -> str:
        primeira = re.split(r"(?<=\.)\s", self.texto, maxsplit=1)[0]
        return primeira if len(primeira) <= 220 else primeira[:217] + "..."


def decisoes() -> dict[str, Decisao]:
    resultado: dict[str, Decisao] = {}
    for linha in DECISOES.read_text(encoding="utf-8").splitlines():
        m = LINHA_ADR.match(linha)
        if m:
            d = Decisao(int(m.group(1)), m.group(2), m.group(3))
            resultado[d.id] = d
    return resultado


def vigente(adr: str, todas: dict[str, Decisao]) -> str:
    vistas: set[str] = set()
    while True:
        if adr not in todas:
            raise ValueError(f"decisão referenciada não existe: {adr}")
        if adr in vistas:
            raise ValueError(f"ciclo de substituição de decisões em {adr}")
        vistas.add(adr)
        substituta = todas[adr].substituida_por
        if not substituta:
            return adr
        adr = substituta


def fechamento_decisoes(adrs: list[str], todas: dict[str, Decisao]) -> list[str]:
    """Inclui texto vigente e ampliações transitivas, uma vez por decisão."""
    resultado: list[str] = []

    def visitar(adr: str) -> None:
        atual = vigente(adr, todas)
        if atual in resultado:
            return
        resultado.append(atual)
        for ampliacao in todas[atual].ampliacoes:
            visitar(ampliacao)

    for adr in adrs:
        visitar(adr)
    return resultado


def donos() -> dict[str, list[str]]:
    dados = yaml.safe_load((RAIZ / "equipes.yaml").read_text(encoding="utf-8"))
    resultado: dict[str, list[str]] = {
        nome: list(e["caminhos"]) for nome, e in dados["equipes"].items()
    }
    resultado["compartilhados"] = [c["caminho"] for c in dados.get("compartilhados", [])]
    return resultado


# ---------- cartões ----------


@dataclass
class Cartao:
    dados: dict[str, Any]
    arquivo: Path
    erros: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return str(self.dados.get("id", self.arquivo.stem))


class ContextoBloqueado(ValueError):
    """Dependência ainda não publicou a decisão necessária à execução."""


def lista_de_textos(valor: Any) -> list[str]:
    """Lista só de textos; qualquer outro tipo vira vazio (o validar() já reporta o erro)."""
    if isinstance(valor, list) and all(isinstance(item, str) for item in valor):
        return valor
    return []


def produtoras_de_decisao(cartao: Cartao, todos: dict[str, Cartao]) -> set[str]:
    """Descobre produtoras também pelas dependências transitivas dos cartões."""
    produtoras: set[str] = set()
    visitadas = {cartao.id}

    def visitar(tarefa: str) -> None:
        if tarefa in visitadas or tarefa not in todos:
            return
        visitadas.add(tarefa)
        dependencia = todos[tarefa]
        if dependencia.dados.get("produz_decisoes") is True:
            produtoras.add(tarefa)
        for anterior in lista_de_textos(dependencia.dados.get("depende_de")):
            visitar(anterior)

    for tarefa in lista_de_textos(cartao.dados.get("depende_de")):
        visitar(tarefa)
    return produtoras


def bloqueios(cartao: Cartao, todos: dict[str, Cartao]) -> list[str]:
    return [
        f"{produtora} ainda não publicou decisoes_produzidas"
        for produtora in sorted(produtoras_de_decisao(cartao, todos))
        if not todos[produtora].dados.get("decisoes_produzidas")
    ]


def decisoes_das_dependencias(cartao: Cartao, todos: dict[str, Cartao]) -> list[str]:
    resultado = []
    for produtora in sorted(produtoras_de_decisao(cartao, todos)):
        saidas = todos[produtora].dados.get("decisoes_produzidas")
        if not isinstance(saidas, list) or not all(isinstance(adr, str) for adr in saidas):
            raise ValueError(f"{produtora}: decisoes_produzidas deve ser lista de ADRs")
        resultado.extend(saidas)
    return resultado


def cartoes() -> dict[str, Cartao]:
    resultado = {}
    for arquivo in sorted(TAREFAS.glob("*.yaml")):
        try:
            dados = yaml.safe_load(arquivo.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as erro:
            dados = {"id": arquivo.stem, "_erro_yaml": str(erro).splitlines()[0]}
        cartao = Cartao(dados, arquivo)
        resultado[cartao.id] = cartao
    return resultado


def estados_tarefas() -> dict[str, dict[str, Any]]:
    """Lê o registro explícito de tarefas concluídas ou dispensadas."""
    if not ESTADOS_TAREFAS.is_file():
        return {}
    dados = yaml.safe_load(ESTADOS_TAREFAS.read_text(encoding="utf-8")) or {}
    if not isinstance(dados, dict):
        raise ValueError("o registro canônico precisa ser um objeto YAML")
    tarefas = dados.get("tarefas", {})
    if not isinstance(tarefas, dict):
        raise ValueError("o campo tarefas do registro canônico precisa ser um objeto")
    return tarefas


def validar(cartao: Cartao, todos: dict[str, Cartao], todas: dict[str, Decisao]) -> list[str]:
    d = cartao.dados
    if "_erro_yaml" in d:
        return [f"YAML inválido: {d['_erro_yaml']}"]
    erros = [f"falta o campo '{c}'" for c in CAMPOS_OBRIGATORIOS if c not in d]
    if erros:
        return erros
    tipos_escalares = {
        "id": str,
        "titulo": str,
        "onda": int,
        "equipe": str,
        "agente": str,
        "modelo": str,
        "risco": str,
        "prompt": str,
    }
    for campo, tipo in tipos_escalares.items():
        valor = d[campo]
        if not isinstance(valor, tipo) or (tipo is int and isinstance(valor, bool)):
            esperado = "um inteiro" if tipo is int else "texto"
            erros.append(f"{campo} deve ser {esperado}")
    for campo in (*CAMPOS_LISTA_OBRIGATORIOS, *(c for c in CAMPOS_LISTA_OPCIONAIS if c in d)):
        if not isinstance(d[campo], list) or not all(isinstance(i, str) for i in d[campo]):
            erros.append(f"{campo} deve ser uma lista de textos")
    if erros:
        return erros
    if cartao.arquivo.stem != d["id"]:
        erros.append(f"o arquivo deve se chamar {d['id']}.yaml")
    if d["modelo"] not in MODELOS:
        erros.append(f"modelo deve ser um de {sorted(MODELOS)}")
    if d["risco"] not in RISCOS:
        erros.append(f"risco deve ser um de {sorted(RISCOS)}")
    if d["risco"] == "alto" and not d["aceite"]:
        erros.append("tarefa de risco alto precisa listar os testes de aceite")
    for adr in d["adrs"]:
        if adr not in todas:
            erros.append(f"cita {adr}, que não existe")
    if "produz_decisoes" in d and not isinstance(d["produz_decisoes"], bool):
        erros.append("produz_decisoes deve ser booleano")
    for campo in ("decisoes_produzidas", "requer_decisoes_de"):
        if campo in d and (
            not isinstance(d[campo], list) or not all(isinstance(item, str) for item in d[campo])
        ):
            erros.append(f"{campo} deve ser uma lista de referências")
            return erros
    if d.get("decisoes_produzidas") and d.get("produz_decisoes") is not True:
        erros.append("decisoes_produzidas exige produz_decisoes: true")
    if d.get("produz_decisoes") is True and "decisoes_produzidas" not in d:
        erros.append("produtora precisa declarar decisoes_produzidas, mesmo pendente")
    for adr in d.get("decisoes_produzidas", []):
        if adr not in todas:
            erros.append(f"decisão produzida {adr} não existe")
        else:
            try:
                atual = vigente(adr, todas)
                if not todas[atual].status.startswith("Aceita"):
                    erros.append(f"decisão produzida {adr} ainda não está aceita")
            except ValueError as erro:
                erros.append(str(erro))
    produtoras = produtoras_de_decisao(cartao, todos)
    declaradas = set(d.get("requer_decisoes_de", []))
    if produtoras - declaradas:
        erros.append("falta requer_decisoes_de: " + ", ".join(sorted(produtoras - declaradas)))
    if declaradas - produtoras:
        erros.append(
            "requer_decisoes_de não é dependência produtora: "
            + ", ".join(sorted(declaradas - produtoras))
        )
    try:
        recebidas = decisoes_das_dependencias(cartao, todos)
    except ValueError as erro:
        erros.append(str(erro))
        recebidas = []
    for adr in recebidas:
        if adr not in todas:
            erros.append(f"dependência produziu {adr}, que não existe")
        else:
            try:
                atual = vigente(adr, todas)
                if not todas[atual].status.startswith("Aceita"):
                    erros.append(f"decisão da dependência {adr} ainda não está aceita")
            except ValueError as erro:
                erros.append(str(erro))
    if not erros:
        try:
            fechamento_decisoes([*d["adrs"], *recebidas], todas)
        except ValueError as erro:
            erros.append(str(erro))
    plano = texto_dos_planos()
    for dep in d["depende_de"]:
        if dep not in todos and dep not in plano:
            erros.append(f"depende de {dep}, que não é cartão nem aparece no plano")
    try:
        if not secao(plano, f"### {d['prompt']}"):
            erros.append(f"prompt '{d['prompt']}' aponta para uma seção sem conteúdo no plano")
    except KeyError:
        erros.append(f"prompt '{d['prompt']}' não é título do plano")
    for anexo in d.get("anexos", []):
        try:
            secao(plano, anexo)
        except KeyError:
            erros.append(f"anexo '{anexo}' não é título do plano")
    linhas_guia = {
        linha[0]
        for linha in linhas_de_tabela(secao_por_prefixo(GUIA.read_text(encoding="utf-8"), "## 5. "))
    }
    for titulo in d.get("guia", []):
        if titulo not in linhas_guia:
            erros.append(f"linha do guia '{titulo}' não existe na seção 5")
    permitidos = donos()
    equipe = permitidos.get(d["equipe"], []) + permitidos["compartilhados"]
    outras = [
        p
        for nome, caminhos in permitidos.items()
        if nome not in (d["equipe"], "compartilhados")
        for p in caminhos
    ]
    for caminho in d["pode_editar"]:
        da_equipe = any(caminho.startswith(p) for p in equipe)
        # Pelo equipes.yaml, arquivo que não casa com nada pertence ao integrador (equipe claude).
        sem_dono = d["equipe"] == "claude" and not any(caminho.startswith(p) for p in outras)
        if not (da_equipe or sem_dono):
            erros.append(f"'{caminho}' não pertence à equipe {d['equipe']} nem é compartilhado")
    return erros


# ---------- montagem do pacote ----------


def parte_fixa() -> str:
    agents = AGENTS.read_text(encoding="utf-8")
    guia = GUIA.read_text(encoding="utf-8")
    return "\n\n".join(
        [
            "## Parte fixa (igual para toda tarefa)",
            "### Regras universais obrigatórias (`AGENTS.md` integral)\n\n" + agents.strip(),
            "### Regras que não se quebram\n\n" + secao_por_prefixo(guia, "## 1. "),
        ]
    )


def bloco_cartao(d: dict[str, Any]) -> str:
    def lista(chave: str) -> str:
        return "\n".join(f"- {item}" for item in d.get(chave) or []) or "- nenhum"

    return "\n\n".join(
        [
            f"## Cartão da tarefa {d['id']}",
            f"**{d['titulo']}** · onda {d['onda']} · equipe {d['equipe']} · "
            f"agente `{d['agente']}` · "
            f"modelo {d['modelo']} · risco {d['risco']}",
            "**Depende de:** " + (", ".join(d["depende_de"]) or "nada"),
            "**Pode editar** (fora disso, pare e peça):\n\n" + lista("pode_editar"),
            "**Aceite** (testes que precisam passar):\n\n" + lista("aceite"),
            "**Comandos antes do PR:**\n\n" + lista("comandos"),
            "**Pare e devolva quando:**\n\n" + lista("pare_se"),
        ]
    )


def bloco_decisoes(adrs: list[str], todas: dict[str, Decisao]) -> tuple[str, set[str]]:
    incluidas = fechamento_decisoes(adrs, todas)
    partes = ["## Decisões da tarefa (texto vigente)"]
    for adr in incluidas:
        d = todas[adr]
        partes.append(f"### {adr} · {d.status}\n\n{d.texto}")
    return "\n\n".join(partes), set(incluidas)


def bloco_regras_da_pasta(caminhos: list[str], adrs: set[str]) -> str:
    # As regras locais são obrigatórias por escopo de edição, não por menção a uma ADR.
    del adrs
    pastas = sorted({c.split("/")[0] for c in caminhos})
    partes = []
    for pasta in pastas:
        arquivo = RAIZ / pasta / "AGENTS.md"
        if not arquivo.is_file():
            continue
        partes.append(
            f"### `{pasta}/AGENTS.md` (integral e obrigatório)\n\n"
            + arquivo.read_text(encoding="utf-8").strip()
        )
    if not partes:
        return ""
    return "## Regras da pasta\n\n" + "\n\n".join(partes)


def cita(texto: str, termo: str) -> bool:
    """Termo inteiro: ADR-11 não casa com ADR-112, nem X0.4 com X0.4a."""
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(termo)}(?![A-Za-z0-9])", texto) is not None


def bloco_guia(d: dict[str, Any], adrs: set[str]) -> str:
    guia = GUIA.read_text(encoding="utf-8")
    partes = []
    linhas = linhas_de_tabela(secao_por_prefixo(guia, "## 5. "))
    escolhidas = [linha for linha in linhas if linha[0] in set(d.get("guia", []))]
    if escolhidas:
        partes.append(
            "### Onde cada coisa entra\n\n| Se você vai... | Faça em | Leia antes |\n"
            "| --- | --- | --- |\n"
            + "\n".join("| " + " | ".join(linha) + " |" for linha in escolhidas)
        )
    if d.get("modulos"):
        camadas = secao_por_prefixo(guia, "## 4. ")
        tabela = "\n".join(linha for linha in camadas.splitlines() if linha.startswith("|"))
        partes.append("### Camadas do core\n\n" + tabela)
    termos = {d["id"], *d["depende_de"], *(d.get("modulos") or []), *adrs}
    abertos = [
        linha
        for linha in linhas_de_tabela(secao_por_prefixo(guia, "## 7. "))
        if any(cita(" ".join(linha), termo) for termo in termos)
    ]
    if abertos:
        partes.append(
            "### Pontos em aberto que tocam a tarefa (não construa em cima)\n\n"
            + "\n".join(f"- {a[0]}: {a[1]} Bloqueia: {a[2]}." for a in abertos)
        )
    return "## Guia de arquitetura\n\n" + "\n\n".join(partes) if partes else ""


def montar(cartao: Cartao, *, previa: bool = False) -> str:
    d = cartao.dados
    todas = decisoes()
    todos = cartoes()
    todos[cartao.id] = cartao
    erros = validar(cartao, todos, todas)
    if erros:
        raise ValueError("; ".join(erros))
    pendencias = bloqueios(cartao, todos)
    if pendencias and not previa:
        raise ContextoBloqueado("; ".join(pendencias))
    decisoes_txt, diretas = bloco_decisoes(
        [*d["adrs"], *decisoes_das_dependencias(cartao, todos)], todas
    )
    plano = texto_dos_planos()
    prompt = secao(plano, f"### {d['prompt']}")
    anexos = "\n\n".join(
        f"### {a.lstrip('#').strip()}\n\n{secao(plano, a)}" for a in d.get("anexos", [])
    )
    partes = [
        "# Pacote de contexto",
        "Leia o pacote inteiro: regras universais e locais são integrais; as decisões listadas "
        "incluem suas ampliações vigentes. Contratos, código e anexos explicitados pela tarefa "
        "continuam sendo entradas obrigatórias; o recorte não substitui documentos não incluídos.",
        parte_fixa(),
        bloco_cartao(d),
        ("## BLOQUEADO — prévia não executável\n\n" + "\n".join(f"- {p}" for p in pendencias))
        if pendencias
        else "",
        "## Prompt da tarefa\n\n" + prompt,
        ("## Trechos do plano\n\n" + anexos) if anexos else "",
        decisoes_txt,
        bloco_regras_da_pasta(list(d["pode_editar"]), diretas),
        bloco_guia(d, diretas),
    ]
    texto = "\n\n".join(p for p in partes if p).rstrip() + "\n"
    tamanho = tokens(texto)
    if tamanho > ORCAMENTO_TOKENS:
        raise ValueError(
            f"pacote obrigatório com {tamanho} tokens excede o orçamento de "
            f"{ORCAMENTO_TOKENS}; ajuste o escopo ou orçamento, sem truncar regras"
        )
    return texto + f"\n<!-- tamanho estimado: {tokens(texto)} tokens -->\n"


def verificar() -> list[str]:
    todos = cartoes()
    todas = decisoes()
    erros = []
    if not todos:
        erros.append("nenhum cartão em docs/equipes/tarefas/")
    for cartao in todos.values():
        for erro in validar(cartao, todos, todas):
            erros.append(f"{cartao.arquivo.name}: {erro}")
        if not validar(cartao, todos, todas):
            try:
                montar(cartao, previa=True)
            except ValueError as erro:
                erros.append(f"{cartao.arquivo.name}: {erro}")
    return erros


def indicios_github(cartao: Cartao) -> list[str]:
    """Retorna PRs potencialmente relacionados; nunca determina conclusão da tarefa."""
    try:
        # Sem `FIZZIT_GITHUB_REPO` (`dono/repo`), o `gh` usa o remote do checkout em `RAIZ`.
        repo = os.environ.get("FIZZIT_GITHUB_REPO", "").strip()
        processo = subprocess.run(
            [
                "gh",
                *(["-R", repo] if repo else []),
                "pr",
                "list",
                "--state",
                "all",
                "--limit",
                "300",
                "--json",
                "number,title,state,headRefName,url",
            ],
            cwd=RAIZ,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
            check=True,
        )
        prs = json.loads(processo.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as erro:
        return [f"GitHub indisponível: {erro}"]
    identificador = re.compile(rf"(?<![A-Za-z0-9]){re.escape(cartao.id)}(?![A-Za-z0-9])", re.I)
    relacionados = [
        pr
        for pr in prs
        if identificador.search(pr.get("title", ""))
        or identificador.search(pr.get("headRefName", ""))
    ]
    if not relacionados:
        return [
            "nenhum PR relacionado encontrado (indício incompleto; não prova ausência de trabalho)"
        ]
    return [
        f"PR #{pr['number']} · {pr['state']} · {pr['title']} · {pr['url']}" for pr in relacionados
    ]


def equipe_esperada(tarefa: str, todos: dict[str, Cartao]) -> str | None:
    """Dona da tarefa: a equipe do cartão; sem cartão (marco do plano), o integrador."""
    if tarefa in todos:
        equipe = todos[tarefa].dados.get("equipe")
        return equipe if isinstance(equipe, str) else None
    return "claude"


def situacao(cartao: Cartao, todos: dict[str, Cartao], todas: dict[str, Decisao]) -> list[str]:
    """Semáforo de autorização; seção 7 é tratada como bloqueio documental explícito."""
    erros = validar(cartao, todos, todas)
    motivos = [f"cartão inválido: {erro}" for erro in erros]
    motivos.extend(bloqueios(cartao, todos))
    try:
        registro = estados_tarefas()
    except (OSError, ValueError, yaml.YAMLError) as erro:
        registro = {}
        motivos.append(f"registro canônico de status inválido: {erro}")
    for adr in lista_de_textos(cartao.dados.get("adrs")):
        if adr not in todas:
            continue
        try:
            atual = vigente(adr, todas)
        except ValueError as erro:
            motivos.append(f"referência ADR inválida: {erro}")
            continue
        if not todas[atual].status.startswith("Aceita"):
            motivos.append(f"ADR citada ainda não aceita: {atual} ({todas[atual].status})")
    dependencias = lista_de_textos(cartao.dados.get("depende_de"))
    for dependencia in dependencias:
        if dependencia in todos:
            erros_dependencia = validar(todos[dependencia], todos, todas)
            if erros_dependencia:
                motivos.append(
                    f"cartão da dependência {dependencia} inválido: " + "; ".join(erros_dependencia)
                )
        entrada = registro.get(dependencia)
        estado = entrada.get("estado") if isinstance(entrada, dict) else None
        evidencias = entrada.get("evidencias") if isinstance(entrada, dict) else None
        equipe_do_registro = entrada.get("equipe") if isinstance(entrada, dict) else None
        if isinstance(entrada, dict) and equipe_do_registro != equipe_esperada(dependencia, todos):
            motivos.append(
                f"dependência {dependencia}: equipe '{equipe_do_registro}' no registro canônico "
                "não é a dona da tarefa"
            )
        elif estado not in {"concluida", "dispensada"}:
            motivos.append(f"dependência {dependencia} sem status canônico concluida/dispensada")
        elif (
            not isinstance(evidencias, list)
            or not evidencias
            or not all(isinstance(item, str) and item.strip() for item in evidencias)
        ):
            motivos.append(f"dependência {dependencia} sem evidência no registro canônico")
    guia = GUIA.read_text(encoding="utf-8")
    alvos = {cartao.id, *dependencias}
    for linha in linhas_de_tabela(secao_por_prefixo(guia, "## 7. ")):
        conteudo = " ".join(linha)
        bloqueia = linha[2] if len(linha) > 2 else ""
        if not any(cita(bloqueia, alvo) for alvo in alvos):
            continue
        situacao_ponto = linha[1] if len(linha) > 1 else ""
        citadas = [f"ADR-{int(numero):02d}" for numero in ADR.findall(situacao_ponto)]
        pendentes: list[str] = []
        aceitas: list[str] = []
        for adr in citadas:
            try:
                atual = vigente(adr, todas)
            except ValueError:
                pendentes.append(adr)
                continue
            if todas[atual].status.startswith("Aceita"):
                aceitas.append(atual)
            else:
                pendentes.append(atual)
        if pendentes:
            motivos.append(f"ponto em aberto da seção 7: {conteudo}")
        elif aceitas:
            motivos.append(
                "inconsistência documental: seção 7 ainda bloqueia a tarefa, embora "
                f"{', '.join(aceitas)} esteja aceita"
            )
        elif not citadas:
            motivos.append(f"ponto em aberto da seção 7: {conteudo}")
    return list(dict.fromkeys(motivos))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("tarefa", nargs="?", help="id do cartão, por exemplo C0.4a")
    parser.add_argument("--listar", action="store_true")
    parser.add_argument("--verificar", action="store_true")
    parser.add_argument("--situacao", action="store_true", help="mostra bloqueios e indícios de PR")
    parser.add_argument("--github", action="store_true", help="consulta PRs como indício opcional")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    if args.verificar:
        erros = verificar()
        for erro in erros:
            print(f"ERRO: {erro}")
        if not erros:
            todos = cartoes()
            print("ok: estrutura e orçamento atual dos cartões válidos.")
            for cartao in todos.values():
                for motivo in bloqueios(cartao, todos):
                    print(f"BLOQUEADO: {cartao.id}: {motivo}; prévia sem essa decisão futura.")
        return 1 if erros else 0
    todos = cartoes()
    if args.situacao:
        if not args.tarefa:
            parser.error("--situacao exige o ID do cartão")
        if args.tarefa not in todos:
            print(f"ERRO: não há cartão {args.tarefa} em docs/equipes/tarefas/", file=sys.stderr)
            return 1
        cartao = todos[args.tarefa]
        motivos = situacao(cartao, todos, decisoes())
        print(f"{cartao.id}: {'BLOQUEADA' if motivos else 'LIBERADA'}")
        for motivo in motivos:
            print(f"- {motivo}")
        if args.github:
            print("Indícios de PR (não são critério de conclusão da tarefa):")
            for indicio in indicios_github(cartao):
                print(f"- {indicio}")
        return 3 if motivos else 0
    if args.listar or not args.tarefa:
        for cartao in todos.values():
            d = cartao.dados
            try:
                pacote = montar(cartao, previa=True)
            except ValueError as falha:
                print(f"ERRO: {cartao.id}: {falha}", file=sys.stderr)
                return 1
            estado = (
                "BLOQUEADO (prévia incompleta)" if bloqueios(cartao, todos) else "contexto completo"
            )
            print(
                f"{cartao.id:10} {tokens(pacote):6} tokens  {estado}  "
                f"{d.get('agente', '?'):20} {d.get('titulo', '')}"
            )
        return 0
    if args.tarefa not in todos:
        print(f"ERRO: não há cartão {args.tarefa} em docs/equipes/tarefas/", file=sys.stderr)
        return 1
    cartao = todos[args.tarefa]
    erros = validar(cartao, todos, decisoes())
    if erros:
        for erro in erros:
            print(f"ERRO: {cartao.arquivo.name}: {erro}", file=sys.stderr)
        return 1
    try:
        pacote = montar(cartao)
    except ValueError as falha:
        print(f"ERRO: {cartao.id}: {falha}", file=sys.stderr)
        return 1
    print(pacote)
    return 0


if __name__ == "__main__":
    sys.exit(main())
