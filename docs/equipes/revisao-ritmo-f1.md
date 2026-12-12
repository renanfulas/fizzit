# Revisão do ritmo para preparar a F1

Snapshot histórico consultado em 2026-12-11: `origin/main@2f7b32d`, plano F1 em `0a15c2f` e corpo vigente do
issue de sincronia #16. Snapshot anterior do PR #82: `main@f6a82a1`, head `e067b4b`. Este documento registra a análise e as melhorias aplicadas ao roteiro Codex;
o status vigente continua no issue de sincronia e no registro canônico de tarefas. A ordem técnica
e os aceites ficam no [plano F1](plano-f1-corda.md), sob as ADRs e o guia de arquitetura.

## O que o histórico mostra

| Evidência | O que já foi feito | Consequência para o próximo trabalho |
| --- | --- | --- |
| `0d20c36`, `20acff4` | Integração da onda 2 e duas peças do projeto base | Evoluir os módulos existentes; o core já tem implementação |
| `ce6988c`, `7a3c17e`, `49a900b`, `c84623a` | Cifra/contatos/credenciais, rotas e quarentena | Reutilizar contratos e camada de dados com suas restrições |
| `f7e937e`, `b970fc7`, `2f7b32d` | Outbox, ingress/worker/controle e alertas duráveis integrados | A F1 consome esses caminhos; integração de código não libera o bootstrap |
| `15ed438`, `5916065`, `0a15c2f` | Plano preparatório F1 e ajustes das notas privadas | Continuar a branch existente antes de produzir outro plano |
| `3745633` e PR #61 | Semáforo e validação das dependências | Usar `--situacao` junto do estado canônico, conferindo também gates externos |
| `1cf350f`, PR #56 | Testes paralelos com isolamento de banco por worker | Usar paralelismo opcional já disponível, mantendo os testes de banco no CI |
| `4daa0c9`, PR #53 | Regeneração resolve conflitos restritos aos blocos gerados | Regenerar depois de integrar a base; texto manual ainda exige resolução humana |
| `5b7c864`, `9e137a9`, `33b7874`, `4742c29` | Correções após revisão de privacidade/observabilidade | Preparar casos negativos de fronteira antes da revisão reduz ajustes tardios |
| `4c65d89`, `96e7485`, `97821e5`, `d4247bd` | Revisão detectou falha do coletor, confirmação fora do módulo e vazamento por exceção | Aceites devem cobrir falha de infraestrutura e caminhos de erro, além do resultado esperado |

O checkout inicial desta sessão estava 177 commits atrás da `main` consultada e não continha o
plano F1. A busca nas refs/worktrees encontrou a preparação já existente. Isso explica a inclusão
da conferência de base no guia do líder; não é evidência de perda de código nem de uma F0 vazia.

## Melhorias aplicadas e próximas ações

| Ajuste | Onde entra | Como conferir se ajuda | Custo ou limite |
| --- | --- | --- | --- |
| Conferir branch, worktree e histórico completo antes da busca local | `.codex/LIDER.md`, início da tarefa | Passagem informa base e reutiliza plano/branch já existente | Pequena leitura inicial; exige atualizar refs quando houver rede |
| Publicar contratos em fatias pelo consumidor | Plano F1, C1.1 a C1.4 | Consumidor começa após sua própria dependência, sem esperar lote completo | Mais PRs pequenos; um dono de escrita em `contracts/` |
| Definir dono de testes, docs e migrations junto com código | Roteiro do líder e recortes F1 | Menos agentes alteram os mesmos arquivos | Paralelismo limitado por arquivos e dependências reais |
| Preparar casos de falha no cartão de risco alto | Prompts e aceites do plano F1 | Menos rodadas de correção por risco já conhecido | Aceites iniciais custam tempo; não substituem revisão de segurança |
| Atualizar quadro/estado no PR da entrega | Roteiro do líder, por equipe dona | Dependência concluída não espera PR posterior só de status | Pendências bloqueadoras impedem conclusão; semáforo não dispensa gate operacional |
| Reservar capacidade para revisão de PR pronto | Roteiro do líder e ondas F1 | Menor espera entre implementação e revisão cruzada | Pode reduzir temporariamente a quantidade de implementação simultânea |
| Usar testes da fatia durante edição, suíte exigida antes do PR | Roteiro do líder | Retorno rápido durante edição e evidência completa no envio | Paralelismo opcional depende do ambiente; nenhum check do CI é removido |

Esses ganhos são hipóteses de processo; não há medição que sustente percentual de aceleração.
Registrar no issue de sincronia, por onda, o tempo da primeira entrega revisável até a integração,
a espera por revisão, as rodadas de correção e os bloqueios por dependência. Usar dados técnicos
agregados; custo e tempo pessoal do operador ficam na instalação privada.

## Ordem para destravar o desenvolvimento

1. Resolver os bloqueios vigentes da F0 com os donos e os cartões já existentes. Na consulta de
   #16, R3/X0.4, P0.2/X0.6 e os gates pré-bootstrap continuam pendentes; a lista completa e suas
   evidências ficam no issue. Não marcar R3 concluída apenas porque os prompts foram atualizados.
2. A equipe Claude reconcilia o estado de C0.6/C0.4d e as descrições antigas dos docs com os merges
   e ressalvas. Codex não muda a conclusão da outra equipe. A marcação de X0.3b em outra branch
   também precisa respeitar o bloqueio #74 que consta na sincronia vigente.
3. O integrador registra o commit que passou o gate F0. Depois executa C1.0: o gerador já lê dois
   planos F0, mas ainda não registra o plano F1. Acrescentar suporte e cartões na mesma entrega,
   com regressões de prompt/anexo ausente e bloqueio de dependências/decisões.
4. Publicar primeiro C1.1 com exemplo de carga e erro. Liberar X1.1/C1.5 enquanto o produtor
   termina os outros contratos. X1.2 espera também a interface de pack; X1.3 espera a saída privada
   e X0.4. Não contornar os contratos ausentes por imports entre pastas.
5. Integrar a primeira sugestão privada com medição ativa; estabilizar todos os aceites F1a antes
   de iniciar F1b. O período mínimo de observação começa após a versão estável.

Não há mudança de arquitetura nem ADR nova nesta revisão. Uma decisão necessária ao contrato
das notas privadas ou ao catálogo de tools segue o fluxo vigente, com produtor e manifesto reais.

## Validação da preparação

Como esta entrega muda documentação e instruções de trabalho, a verificação cobre docs, links,
ADRs, contexto, donos de pasta, sintaxe TOML das instruções e dados sensíveis. Esses comandos não
validam o agente, o provedor, a sandbox, o catálogo nem a observação F1b. O resultado efetivo fica
na passagem desta entrega; bloqueios existentes do semáforo continuam explícitos.

Ajuste de prompt sugerido: antes de declarar plano, contrato ou entrega ausente, conferir refs e
worktrees e registrar a base; distinguir código integrado, conclusão canônica e gate operacional.
