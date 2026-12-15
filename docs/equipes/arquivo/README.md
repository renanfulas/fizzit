# Arquivo da pasta de equipes

Documentos que cumpriram o papel e ficam só como histórico. Nada aqui é fonte de regra, plano,
estado ou autorização: o que vale hoje está em [`docs/MAPA.md`](../../MAPA.md),
[`docs/decisoes.md`](../../decisoes.md), [`docs/arquitetura/README.md`](../../arquitetura/README.md),
[`divisao-por-fase.md`](../divisao-por-fase.md) e no registro
[`estado-tarefas.yaml`](../estado-tarefas.yaml).

| Documento | O que foi | Por que saiu |
| --- | --- | --- |
| [`correcao-arquitetura-codex.md`](correcao-arquitetura-codex.md) | Registro da correção de arquitetura feita pela equipe Codex antes do primeiro commit, com a exceção de dono autorizada | Correções viraram ADRs, guia e testes; o registro descreve um estado anterior ao repositório |
| [`higiene-repositorio-codex.md`](higiene-repositorio-codex.md) | Checagem de arquivos, conteúdo público e pacote Python antes do primeiro commit | As guardas viraram testes (`tests/test_repository_hygiene.py`, `tests/test_distribution.py`); regras no `AGENTS.md` e no protocolo |
| [`kit-multiagentes.md`](kit-multiagentes.md) | Instruções de instalação do kit das duas equipes e de partida da F0 | Kit aplicado e F0 em andamento; o mapa de arquivos e equipes vive no `AGENTS.md`, no `CLAUDE.md`, no `.codex/LIDER.md` e no `equipes.yaml` |

## Quando arquivar

Arquive um documento de `docs/equipes/` quando nenhum script o lê, nenhuma tarefa aberta depende dele
e o conteúdo vigente já está nos docs mestres. Mova com `git mv`, ajuste os links e acrescente uma
linha nesta tabela no mesmo PR.

Os planos da F0 ([`plano-f0-corda.md`](../plano-f0-corda.md) e
[`plano-f0-onda3.md`](../plano-f0-onda3.md)) continuam fora do arquivo enquanto a F0 tiver tarefa
aberta: `scripts/contexto.py` tira deles os prompts dos cartões. Vêm para cá no fechamento da F0, junto
com a troca da lista de planos no gerador de contexto.
