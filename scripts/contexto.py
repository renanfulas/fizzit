"""Pacote de contexto por tarefa: o que um agente lê antes de trabalhar, e nada além.

Uso:
    python scripts/contexto.py C0.4a            # imprime o pacote da tarefa
    python scripts/contexto.py --listar         # lista os cartões e o tamanho de cada pacote
    python scripts/contexto.py --verificar      # valida todos os cartões e o orçamento

O pacote é montado a partir dos docs que já existem, em fatias com identidade estável:

1. Parte fixa, igual para toda tarefa e sempre no começo (aproveita o cache de prompt): o
   princípio, os critérios que bloqueiam, as fronteiras de pasta e as regras que não se quebram.
2. O cartão da tarefa (docs/equipes/tarefas/<ID>.yaml) e o prompt dela no plano da fase.
3. As decisões da tarefa com o texto vigente: ADR substituída é trocada pela que a substituiu, e as
   ADRs que ampliam ou corrigem as citadas entram em uma linha, para o agente saber que existem.
4. As regras do AGENTS.md das pastas que a tarefa edita, só as que citam as decisões da tarefa.
5. As linhas do guia de arquitetura que o cartão cita, as camadas do core e os pontos em aberto
   que tocam a tarefa.

A seleção é por metadados (cartão, status das ADRs, ADRs citadas em cada regra), não por
semelhança de texto: regra obrigatória entra mesmo sem palavra em comum com a tarefa.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

RAIZ = Path(__file__).resolve().parents[1]
TAREFAS = RAIZ / "docs" / "equipes" / "tarefas"
PLANO = RAIZ / "docs" / "equipes" / "plano-f0-corda.md"
GUIA = RAIZ / "docs" / "arquitetura" / "README.md"
DECISOES = RAIZ / "docs" / "decisoes.md"
AGENTS = RAIZ / "AGENTS.md"

ORCAMENTO_TOKENS = 9000
CAMPOS_OBRIGATORIOS = (
    "id", "titulo", "onda", "equipe", "agente", "modelo", "risco", "depende_de", "prompt",
    "pode_editar", "adrs", "aceite", "comandos", "pare_se",
)
MODELOS = {"forte", "padrao", "barato"}
RISCOS = {"alto", "normal"}
ADR = re.compile(r"ADR-(\d+)")
LINHA_ADR = re.compile(
    r"\|\s*ADR-(\d+)\s*\|[^|]*\|\s*([^|]+?)\s*\|\s*(.+?)\s*\|\s*(.*?)\s*\|\s*$"
)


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
            return "\n".join(linhas[i + 1:fim]).strip()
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
    vistas = set()
    while todas[adr].substituida_por and adr not in vistas:
        vistas.add(adr)
        adr = todas[adr].substituida_por or adr
    return adr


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


def validar(cartao: Cartao, todos: dict[str, Cartao], todas: dict[str, Decisao]) -> list[str]:
    d = cartao.dados
    if "_erro_yaml" in d:
        return [f"YAML inválido: {d['_erro_yaml']}"]
    erros = [f"falta o campo '{c}'" for c in CAMPOS_OBRIGATORIOS if c not in d]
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
    plano = PLANO.read_text(encoding="utf-8")
    for dep in d["depende_de"]:
        if dep not in todos and dep not in plano:
            erros.append(f"depende de {dep}, que não é cartão nem aparece no plano")
    try:
        secao(plano, f"### {d['prompt']}")
    except KeyError:
        erros.append(f"prompt '{d['prompt']}' não é título do plano")
    for anexo in d.get("anexos", []):
        try:
            secao(plano, anexo)
        except KeyError:
            erros.append(f"anexo '{anexo}' não é título do plano")
    linhas_guia = {linha[0] for linha in linhas_de_tabela(secao_por_prefixo(
        GUIA.read_text(encoding="utf-8"), "## 5. "))}
    for titulo in d.get("guia", []):
        if titulo not in linhas_guia:
            erros.append(f"linha do guia '{titulo}' não existe na seção 5")
    permitidos = donos()
    equipe = permitidos.get(d["equipe"], []) + permitidos["compartilhados"]
    outras = [p for nome, caminhos in permitidos.items()
              if nome not in (d["equipe"], "compartilhados") for p in caminhos]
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
    fronteiras = secao(agents, "## Fronteiras de pasta")
    tabela = "\n".join(linha for linha in fronteiras.splitlines() if linha.startswith("|"))
    return "\n\n".join([
        "## Parte fixa (igual para toda tarefa)",
        "### Princípio que não se negocia\n\n" + secao(agents, "## Princípio que não se negocia"),
        "### Critérios que bloqueiam qualquer entrega\n\n"
        + secao(agents, "## Critérios que bloqueiam qualquer entrega"),
        "### Fronteiras de pasta\n\n" + tabela,
        "### Regras que não se quebram\n\n" + secao_por_prefixo(guia, "## 1. "),
    ])


def bloco_cartao(d: dict[str, Any]) -> str:
    def lista(chave: str) -> str:
        return "\n".join(f"- {item}" for item in d.get(chave) or []) or "- nenhum"

    return "\n\n".join([
        f"## Cartão da tarefa {d['id']}",
        f"**{d['titulo']}** · onda {d['onda']} · equipe {d['equipe']} · agente `{d['agente']}` · "
        f"modelo {d['modelo']} · risco {d['risco']}",
        "**Depende de:** " + (", ".join(d["depende_de"]) or "nada"),
        "**Pode editar** (fora disso, pare e peça):\n\n" + lista("pode_editar"),
        "**Aceite** (testes que precisam passar):\n\n" + lista("aceite"),
        "**Comandos antes do PR:**\n\n" + lista("comandos"),
        "**Pare e devolva quando:**\n\n" + lista("pare_se"),
    ])


def bloco_decisoes(adrs: list[str], todas: dict[str, Decisao]) -> tuple[str, set[str]]:
    diretas: list[str] = []
    for adr in adrs:
        atual = vigente(adr, todas)
        if atual not in diretas:
            diretas.append(atual)
    partes = ["## Decisões da tarefa (texto vigente)"]
    for adr in diretas:
        d = todas[adr]
        partes.append(f"### {adr} · {d.status}\n\n{d.texto}")
    relacionadas: list[str] = []
    for adr in diretas:
        for outra in todas[adr].ampliacoes:
            atual = vigente(outra, todas)
            if atual not in diretas and atual not in relacionadas:
                relacionadas.append(atual)
    if relacionadas:
        partes.append(
            "### Decisões que ampliam ou corrigem as de cima (abra só se tocar a tarefa)\n\n"
            + "\n".join(f"- {a}: {todas[a].resumo}" for a in relacionadas)
        )
    return "\n\n".join(partes), set(diretas)


def bloco_regras_da_pasta(caminhos: list[str], adrs: set[str]) -> str:
    pastas = sorted({c.split("/")[0] for c in caminhos})
    partes = []
    for pasta in pastas:
        arquivo = RAIZ / pasta / "AGENTS.md"
        if not arquivo.is_file():
            continue
        escolhidos = [t for t in topicos(arquivo.read_text(encoding="utf-8"))
                      if adrs & {f"ADR-{int(n):02d}" for n in ADR.findall(t)}]
        if escolhidos:
            partes.append(f"### `{pasta}/AGENTS.md` (regras ligadas a estas decisões)\n\n"
                          + "\n".join(escolhidos))
    if not partes:
        return ""
    return "## Regras da pasta\n\n" + "\n\n".join(partes)


def bloco_guia(d: dict[str, Any], adrs: set[str]) -> str:
    guia = GUIA.read_text(encoding="utf-8")
    partes = []
    linhas = linhas_de_tabela(secao_por_prefixo(guia, "## 5. "))
    escolhidas = [linha for linha in linhas if linha[0] in set(d.get("guia", []))]
    if escolhidas:
        partes.append("### Onde cada coisa entra\n\n| Se você vai... | Faça em | Leia antes |\n"
                      "| --- | --- | --- |\n"
                      + "\n".join("| " + " | ".join(linha) + " |" for linha in escolhidas))
    if d.get("modulos"):
        camadas = secao_por_prefixo(guia, "## 4. ")
        tabela = "\n".join(linha for linha in camadas.splitlines() if linha.startswith("|"))
        partes.append("### Camadas do core\n\n" + tabela)
    termos = {d["id"], *d["depende_de"], *(d.get("modulos") or []), *adrs}
    abertos = [linha for linha in linhas_de_tabela(secao_por_prefixo(guia, "## 7. "))
               if any(termo in " ".join(linha) for termo in termos)]
    if abertos:
        partes.append("### Pontos em aberto que tocam a tarefa (não construa em cima)\n\n"
                      + "\n".join(f"- {a[0]}: {a[1]} Bloqueia: {a[2]}." for a in abertos))
    return "## Guia de arquitetura\n\n" + "\n\n".join(partes) if partes else ""


def montar(cartao: Cartao) -> str:
    d = cartao.dados
    todas = decisoes()
    decisoes_txt, diretas = bloco_decisoes(list(d["adrs"]), todas)
    plano = PLANO.read_text(encoding="utf-8")
    prompt = secao(plano, f"### {d['prompt']}")
    anexos = "\n\n".join(f"### {a.lstrip('#').strip()}\n\n{secao(plano, a)}"
                         for a in d.get("anexos", []))
    partes = [
        "# Pacote de contexto",
        "Leia este pacote inteiro antes de começar. Ele substitui a leitura de `AGENTS.md`, do "
        "guia e de `docs/decisoes.md`; abra outro arquivo só quando o pacote apontar ou a tarefa "
        "exigir.",
        parte_fixa(),
        bloco_cartao(d),
        "## Prompt da tarefa\n\n" + prompt,
        ("## Trechos do plano\n\n" + anexos) if anexos else "",
        decisoes_txt,
        bloco_regras_da_pasta(list(d["pode_editar"]), diretas),
        bloco_guia(d, diretas),
    ]
    texto = "\n\n".join(p for p in partes if p).rstrip() + "\n"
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
            tamanho = tokens(montar(cartao))
            if tamanho > ORCAMENTO_TOKENS:
                erros.append(f"{cartao.arquivo.name}: pacote com {tamanho} tokens passa do "
                             f"orçamento de {ORCAMENTO_TOKENS}")
    return erros


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tarefa", nargs="?", help="id do cartão, por exemplo C0.4a")
    parser.add_argument("--listar", action="store_true")
    parser.add_argument("--verificar", action="store_true")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    if args.verificar:
        erros = verificar()
        for erro in erros:
            print(f"ERRO: {erro}")
        print("ok: cartões e pacotes válidos." if not erros else "")
        return 1 if erros else 0
    todos = cartoes()
    if args.listar or not args.tarefa:
        for cartao in todos.values():
            d = cartao.dados
            print(f"{cartao.id:10} {tokens(montar(cartao)):6} tokens  {d.get('agente', '?'):20} "
                  f"{d.get('titulo', '')}")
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
    print(montar(cartao))
    return 0


if __name__ == "__main__":
    sys.exit(main())
