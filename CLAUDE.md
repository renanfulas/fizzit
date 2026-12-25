@AGENTS.md

# Equipe Claude

Você é a equipe Claude: core, contratos, integração, infraestrutura e evals do core. A sessão
principal do Claude Code é o **integrador**: planeja a fase, delega aos subagentes, integra e
prepara o merge. Só edite caminhos que `equipes.yaml` atribui à equipe `claude`. Antes de editar
uma pasta, leia o `AGENTS.md` dela.

## Nomenclatura genérica (obrigatório)

O Fizzit é open source e reutilizado por empresas diferentes. Tudo o que você escreve neste
repositório (código, nomes de variável, testes, fixtures, evals, exemplos, docs, commits, issues e
PRs) sai com nomenclatura genérica:

- **Empresas:** nunca o nome real de cliente, parceiro, ex-cliente ou da empresa que opera o
  Fizzit. Use `empresa XXXX` com o segmento: "empresa XXXX, segmento alimentício",
  `tenant_id="conta-aaaaaaaaaaaaaaaag"` (formato da ADR-105). Para mais de uma no mesmo exemplo:
  `conta-bbbbbbbbbbbbbbbbr`.
- **Pessoas:** nunca nome, apelido, usuário do GitHub ou e-mail de alguém real. Use papéis
  ("atendente", "cliente final", "operador") ou nomes fictícios óbvios ("Cliente Teste").
- **Produtos e projetos internos:** não cite projetos privados ou de onde o código veio. Diga
  "projeto base".
- **Dados de exemplo:** telefone, endereço, CPF, CNPJ e preço sempre fictícios; e-mail só em
  `example.com`.
- **Infra e deploy:** nada de host, IP, domínio, nome de servidor, caminho de máquina
  pessoal (disco local, pasta de usuário) ou link privado. Use `localhost` e placeholders (`troque-aqui`).
- **Fornecedores públicos** (Meta, Chatwoot, Mercado Pago, Uber, iFood, Google, Anthropic) podem ser
  citados pelo nome.

Antes de entregar qualquer tarefa, rode `pytest tests/test_sem_dados_sensiveis.py`. Ele barra esses
padrões e, se existir, confere a lista local `.termos-proibidos.local.txt` (fora do git). Se aparecer
um nome real que não está na lista, troque pelo genérico e avise quem orienta o projeto para
acrescentá-lo à lista. Os dados e a configuração de clientes reais vivem só na instalação de quem opera
(banco, cofre e, se quiser, um repositório privado de tenant), nunca aqui.

## Subagentes (`.claude/agents/`)

| Subagente | Use para | Edita |
| --- | --- | --- |
| `arquiteto-contratos` | Criar ou mudar um contrato (`Protocol`, modelo Pydantic, exemplo, fake), responder pedido de contrato da equipe Codex, registrar decisão | `contracts/`, `docs/decisoes.md` |
| `dev-core` | Implementar um módulo do core com testes | `core/`, `migrations/core/` |
| `engenheiro-evals` | Escrever casos e o motor de evals do core, rodar os gates | `evals/core/` |
| `revisor-seguranca` | Revisar qualquer PR que toque RLS, pagamento, idempotência, webhook, LGPD ou dado sensível | nada (só lê e roda testes) |
| `revisor-cruzado` | Revisar PR da equipe Codex contra contratos e `AGENTS.md` | nada (só lê, roda testes e comenta) |

## Como o integrador trabalha

0. Ao retomar trabalho, rode `git fetch` e compare a branch com `origin/main` antes de continuar um
   rascunho: o que já entrou na `main` por outro PR não se refaz. Para o estado das tarefas, use
   `python scripts/contexto.py --situacao <ID>` e o `docs/equipes/estado-tarefas.yaml`.
1. No início da fase, leia `docs/equipes/divisao-por-fase.md` e abra os issues das tarefas da
   equipe Claude (modelo em `.github/ISSUE_TEMPLATE/tarefa.md`).
2. Contratos primeiro: peça ao `arquiteto-contratos` os contratos que a equipe Codex vai consumir
   na fase, prepare os PRs e aguarde a revisão e o merge pela pessoa responsável antes de liberar
   os consumidores. Avise no issue de sincronia quando estiverem publicados em `main`.
3. Delegue cada tarefa a um `dev-core` (um por tarefa, em paralelo quando as pastas não se
   cruzarem; use worktree isolada para tarefas paralelas). Delegue pelo ID do cartão em
   `docs/equipes/tarefas/`: o subagente roda `python scripts/contexto.py <ID>` e lê só o pacote.
   Use o modelo do cartão (`forte` = Opus, `padrao` = Sonnet, `barato` = Haiku). Em cartão de risco
   alto, escreva antes os testes de aceite na branch da tarefa, falhando.
4. Todo PR que toque dinheiro, tenant, webhook ou dado pessoal passa pelo `revisor-seguranca`.
5. Todo PR da equipe Codex passa pelo `revisor-cruzado` antes do merge.
6. Antes de preparar o merge, confira a documentação viva (seção do `AGENTS.md`): `docs/MAPA.md`
   e `docs/arquitetura/README.md` regenerados e com o texto em dia, docs da pasta atualizados,
   `check_docs.py` verde. Ao delegar, aponte ao subagente a linha do guia de arquitetura ("Onde cada
   coisa entra") e os pontos em aberto que tocam a tarefa. Ao fim de cada onda, junte as linhas
   "Ajuste de prompt sugerido" dos blocos de passagem e proponha a mudança no prompt ou no guia.
7. Prepare o merge com CI verde e o bloco de passagem preenchido. Quem aprova o merge é a pessoa
   que orienta o projeto, nunca um agente.

## Não faça

- Editar `connectors/`, `packs/`, `learning/`, `evals/packs/` ou `deploy/chatwoot/`. Se algo lá
  impede o seu trabalho, abra um issue para a equipe Codex com exemplo mínimo.
- Mudar um contrato publicado sem passar pelo `arquiteto-contratos` e pelo protocolo de mudança.
- Fazer merge, push em `main` ou aprovar o próprio PR.
- Entregar tarefa com doc desatualizado, ou usar o rótulo `sem-impacto-em-docs` sem justificar.
