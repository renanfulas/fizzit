# Kit multi-agentes — equipe Claude + equipe Codex

> **Arquivado em 2026-12-15.** Registro histórico: não é fonte de regra, plano nem estado. O que vale hoje está nos docs mestres ([`MAPA`](../../MAPA.md), [`decisoes`](../../decisoes.md), [`arquitetura`](../../arquitetura/README.md)).

Estrutura para duas equipes de agentes trabalharem em paralelo no repositório do Fizzit sem
pisar uma na outra. O kit já está aplicado na raiz deste repositório.

## O que tem aqui

| Caminho | Para quê | Lido por |
| --- | --- | --- |
| `AGENTS.md` | Regras comuns: princípio, fronteiras, código, migrations, commits, bloqueios, passagem | Codex direto; Claude via `CLAUDE.md` |
| `CLAUDE.md` | Guia da equipe Claude (integrador e subagentes) | Claude Code |
| `.codex/LIDER.md` | Guia do líder da equipe Codex | Codex (o prompt de partida manda ler) |
| `equipes.yaml` | Dono de cada pasta, prefixo de branch | Pessoas, agentes e CI |
| `contracts/`, `core/`, `connectors/`, `packs/`, `learning/` `AGENTS.md` | Regras de cada pasta | Codex automaticamente; Claude pela instrução do `CLAUDE.md` |
| `.claude/agents/*.md` | 5 subagentes da equipe Claude | Claude Code |
| `.codex/agents/*.toml` | 5 agentes da equipe Codex | Codex com multi-agente ligado |
| `docs/equipes/protocolo.md` | Contratos, issues, branches, revisão cruzada, conflitos | As duas equipes |
| `docs/equipes/divisao-por-fase.md` | Quem faz o quê de F0 a F6; F0 detalhada com prompts de partida | As duas equipes |
| `scripts/check_ownership.py` + `.github/workflows/ownership.yml` | CI que barra PR fora das pastas da equipe | GitHub Actions |
| `.github/ISSUE_TEMPLATE/`, `.github/PULL_REQUEST_TEMPLATE.md` | Modelos de tarefa, pedido de contrato e PR | GitHub |

## As equipes

- **Equipe Claude** (Claude Code): integrador (sessão principal) + `arquiteto-contratos`, `dev-core`,
  `engenheiro-evals`, `revisor-seguranca`, `revisor-cruzado`. Dona de `core/`, `contracts/`,
  `cli/`, `deploy/`, `evals/core/`, CI e raiz.
- **Equipe Codex**: líder (sessão principal) + `dev_conectores`, `dev_packs`, `dev_aprendizado`,
  `testador_contratos`, `revisor_cruzado`. Dona de `connectors/`, `packs/`, `learning/`,
  `evals/packs/`, `deploy/chatwoot/`.

## Configurar os subagentes do Codex

As versões locais atuais do Codex habilitam subagentes por padrão e descobrem os arquivos TOML de
`.codex/agents/`. Cada arquivo declara `name`, `description` e `developer_instructions`, como os
agentes deste kit. Peça ao líder para delegar as tarefas independentes com os papéis definidos.
Fonte: [documentação oficial de subagentes](https://learn.chatgpt.com/docs/agent-configuration/subagents).

Se precisar ajustar a concorrência, a configuração atual usa a seção `[agents]`. Exemplo opcional
para até três subagentes abertos, além da sessão principal:

```toml
[agents]
enabled = true
max_concurrent_threads_per_session = 3
```

Use o arquivo de configuração do usuário ou `.codex/config.toml` de um projeto confiável. Confira a
[referência oficial de configuração](https://learn.chatgpt.com/docs/config-file/config-reference)
para a versão instalada e respeite os limites efetivos apresentados pelas ferramentas da sessão.
O kit não altera a configuração da máquina nem pressupõe disponibilidade em todo cliente ou conta.
As instruções dos agentes definem responsabilidades; permissões e sandbox vêm da sessão principal.

## Como começar a F0

1. Resolva os pré-requisitos da F0 em `docs/equipes/divisao-por-fase.md`.
2. Traga o código do projeto base como snapshot limpo, sem histórico (C0.1); o kit já está na raiz.
3. Crie os rótulos `equipe:claude`, `equipe:codex`, `fase:F0`…`fase:F6`, `contrato`, `bloqueado`,
   `seguranca`, `excecao-dono` e `sem-impacto-em-docs`, e o issue `Sincronia F0`.
4. Abra uma sessão do Claude Code e uma do Codex na raiz do repo e cole os prompts de partida.
5. Você aprova os merges. Nenhum agente faz merge.

## Verificar o script de donos

```bash
python scripts/check_ownership.py --branch codex/f1-sheets --files connectors/google_sheets/client.py
python scripts/check_ownership.py --branch codex/f1-sheets --files core/kernel/rascunho.py   # deve falhar
```
