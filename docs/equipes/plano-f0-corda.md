<!--
ARQUIVO: plano técnico dos primeiros passos da F0, no formato C.O.R.D.A., com os prompts
operacionais das duas equipes de agentes.

TIPO DE DOCUMENTO:
- plano de implementação em ondas curtas
- prompts operacionais reutilizáveis (Claude Code e Codex)

AUTORIDADE:
- alta para a ordem de execução das ondas 0 a 2 da F0
- subordinado a docs/decisoes.md (por quê) e a docs/arquitetura/README.md (como funciona)

DOCUMENTOS PAIS:
- [../MAPA.md](../MAPA.md)
- [../arquitetura/README.md](../arquitetura/README.md)
- [divisao-por-fase.md](divisao-por-fase.md)
- [criterios-piloto.md](criterios-piloto.md)

QUANDO USAR:
- para começar a F0 sem inflar escopo
- para delegar uma tarefa das ondas 0 a 2 a um agente com um prompt pronto

POR QUE ELE EXISTE:
- 85 decisões e nenhuma linha de core: o risco agora é construir plataforma antes de provar o
  caminho mais curto. Este plano para de propósito na onda 2; a onda 3 é escrita com o que as
  ondas 1 e 2 ensinarem (ADR-70, ADR-77).
-->

# C.O.R.D.A. · F0, primeiros passos

## C · Contexto

- O repositório tem estrutura, regras das duas equipes, 85 decisões, o guia de arquitetura e o
  esqueleto dos 17 módulos do core. Não tem código de produto nem commit.
- A equipe é uma pessoa mais agentes: a equipe Claude (core, contratos, integração) e a equipe Codex
  (conectores, packs, aprendizado), cada uma dona das próprias pastas (`equipes.yaml`).
- O piloto é uma empresa XXXX, segmento alimentício, atendida por WhatsApp.
- Dependências externas têm prazo que não controlamos: verificação na Meta, números, Tech Provider,
  aprovação de templates, sandbox de pagamento.

Visão das fases (detalhe de tarefas e aceites em [`divisao-por-fase.md`](divisao-por-fase.md)):

| Fase | Entrega em uma linha | Neste plano |
| --- | --- | --- |
| F0 · Fundação | Conversa de teste durável, isolada, rastreada e recuperável | Ondas 0 a 2 em detalhe |
| F1 · Copiloto | Agente por portas de consulta injetadas, modelo fora de transações e catálogo; 14 dias de observação (ADR-86, ADR-88, ADR-89) | Não detalhado |
| F2 · Pedido e Pix | Aceite antes do Pix, outbox com recuperação e início do preparo autenticado, idempotente e validado no estado atual (ADR-90 a ADR-92) | Não detalhado |
| F3 · Entrega | Um provedor de entrega com plano B | Não detalhado |
| F4 · Jornadas | Eventos, opt-in, holdout | Não detalhado |
| F5 · Aprendizado | Upsell e recompra com gate de dados | Não detalhado |
| F6 · Clínica | Segundo segmento, só com demanda | Não detalhado |

## O · Objetivo

Chegar ao fim da onda 2 com quatro coisas provadas, nada além:

1. O repositório tem histórico: commit inicial na `main` e mudanças só por PR (ADR-77).
2. As decisões que travam o primeiro schema estão tomadas: camada de dados, topologia dos bancos,
   dono do canal (spike) e capacidades reais dos canais.
3. O primeiro schema existe com RLS forçada, provada contra Postgres real no CI (ADR-42, ADR-83).
4. Um trace do OpenTelemetry nasce numa requisição e atravessa o código instrumentado, sem dado
   pessoal (ADR-85).

## R · Riscos

1. **Plataforma antes do piloto.** Construir células, agências, plugins ou jornadas agora consome a
   única pessoa e não prova nada do piloto.
2. **Spike que derruba o desenho.** Se o Chatwoot não servir como espelho, a ADR-01 muda; por isso
   nada de inbox é implementado antes do X0.1.
3. **Prazo externo no caminho crítico.** Meta e Tech Provider podem levar semanas; começam na onda 0.
4. **Teste vazio.** Teste de RLS que roda sem banco passa sem provar nada; por isso a ADR-83.
5. **Agente fora da pasta.** Um agente que corrige "rapidinho" a pasta da outra equipe quebra o
   histórico de donos; o CI de donos reprova.
6. **Reuso que vira reescrita.** O projeto base é de uma conta só; trazer tudo de uma vez arrasta
   código que a chave `(tenant_id, id)` e a RLS vão reescrever.

## D · Direção

### Tese central

Provar o caminho mais curto e mais estreito: decidir o que trava o schema, criar o schema com RLS
provada e um trace limpo. Todo o resto espera a evidência dessas ondas.

### O que respeitar

- As regras que não se quebram do [guia de arquitetura](../arquitetura/README.md) e as fronteiras do
  `AGENTS.md`.
- Um cenário por PR, com teste, docs vivos e bloco de passagem.
- Pontos em aberto do guia: nada é construído em cima deles antes da decisão.

### O que NÃO fazer nas ondas 0 a 2

- Kernel, rascunho, pagamento, entrega, jornadas, aprendizado, packs.
- Mais de uma célula, troca de vínculo, particionamento, console, descoberta de plugins.
- Integração com inbox antes do resultado do spike.
- Trazer o projeto base inteiro: só o que a fatia da onda 2 usa, já dentro dos módulos da ADR-78.
- Hospedar Langfuse ou qualquer serviço novo antes da escolha registrada na C0.13.

### Contrato alvo ao fim da onda 2

- `main` com CI verde, incluindo um job com Postgres de serviço.
- `core/organizacao` e `core/base` com as primeiras tabelas prefixadas, RLS forçada e testes `banco`
  provando isolamento entre duas contas fictícias.
- `core/observabilidade` com a API do OpenTelemetry e o `bootstrap/` ligando o SDK só quando há
  endpoint configurado.
- Contratos mínimos publicados (`ChannelTransport` v1 e tipos base de domínio) com fakes e changelog.
- Spike do Chatwoot e levantamento de canais entregues em `docs/spikes/`.

## A · Ações

### Onda 0 · Terreno (sem código de produto)

| ID | Tarefa | Quem | Aceite |
| --- | --- | --- | --- |
| P0.1 | Commit inicial na `main` com identidade genérica | Pessoa que orienta, com o integrador | CI verde na `main`; nada fora do repositório entrou |
| P0.2 | Pedidos com prazo externo: portfólio do operador verificado, número do operador e número em espera, pedido de Tech Provider, número de teste, sandbox do Mercado Pago (ADR-72, ADR-84) | Pessoa que orienta | Situação registrada na instalação privada; o issue de sincronia diz só "pedido feito" ou "aprovado" |
| P0.3 | Issues da F0 e issue de sincronia abertos com o modelo de tarefa | Integrador e líder Codex | Cada tarefa das ondas 1 e 2 tem issue, dono e aceite |

### Onda 1 · Decisões que travam o schema (em paralelo)

| ID | Tarefa | Quem | Depende de | Aceite |
| --- | --- | --- | --- | --- |
| X0.1 | Spike do Chatwoot (sete perguntas, inbox do tipo API) | `dev_conectores` (Codex) | P0.1 | `docs/spikes/chatwoot.md` com sim ou não por pergunta e evidência |
| X0.5 | Levantamento de canais, grupos, coexistência do app com a API e caminho para conectar o número de outra empresa | `dev_conectores` (Codex) | P0.1 | `docs/spikes/canais.md`; o que não foi verificado fica marcado |
| X0.3 | Kit de testes de contrato com replay sem rede | `testador_contratos` (Codex) | P0.1 | Roda no CI sem rede contra os fakes |
| C0.13 | Camada de dados, transações curtas por etapa, topologia, papéis sem superusuário/`BYPASSRLS`/posse, migrations, `FIZZIT_TEST_DATABASE_URL`, classificação, hospedagem do Langfuse e Postgres no CI | Integrador (Claude) | P0.1 | Decisão publicada e retirada da seção 7; manifesto `decisoes_produzidas` do cartão aponta as ADRs vigentes e os pacotes dependentes são verificados (ADR-93); dependências no `pyproject.toml`; prova mínima de RLS no CI, marcador `banco`, papel da aplicação |
| C0.1a | Inventário do projeto base mapeado para os módulos da ADR-78, sem trazer código | Integrador (Claude) | P0.1 | Tabela módulo de origem → módulo do core → trazer agora, depois ou nunca |
| C0.2 e C0.10 | `ChannelTransport` v1 e tipos base mínimos (`Money`, referências da conta, `TenantContext`) | `arquiteto-contratos` (Claude) | X0.5 antes do merge | Contratos, exemplos, fakes e changelog em `main`; aviso no issue de sincronia |

Ponto de sincronia: o X0.5 sai antes do merge do C0.2; a C0.13 sai antes da onda 2.

#### Perguntas do spike X0.1

Cada item tem resposta própria (sim, não ou não verificado), com evidência. "Conta do Chatwoot" é a conta dentro do Chatwoot, uma por empresa cliente.

| # | Pergunta | Sim quando | Decisões |
| --- | --- | --- | --- |
| 1 | O bot recebe cada mensagem pela Agent Bot API com o id original do WhatsApp? | O mesmo id da Meta chega em 100% das mensagens, inclusive na reentrega | ADR-02, ADR-71 |
| 2 | O bot envia botões e listas do WhatsApp pelo Chatwoot e recebe o id da opção clicada? | Chega o id da opção, não só o texto | ADR-07 |
| 3 | O Chatwoot envia template aprovado da Meta pela API, com variáveis, fora da janela? | Status entregue com as variáveis certas | ADR-62 |
| 4a | As chamadas do Chatwoot ao bot e aos webhooks são autenticáveis? | Assinatura verificável, ou token secreto em rede privada; chamada forjada é recusada | ADR-71 |
| 4b | Quanto o Chatwoot acrescenta à latência? | Acréscimo p95 de até 1,5 s (10% da meta de 15 s de resposta de texto em [`criterios-piloto.md`](criterios-piloto.md)), medido com pelo menos 200 mensagens | ADR-35 |
| 5 | A troca entre `pending` e `open` serve de handoff e de devolução ao bot, inclusive com mensagem do cliente no meio da troca? | O bot para de receber em `open` e volta em `pending`, sem mensagem perdida | ADR-54, ADR-58, ADR-66 |
| 6a | Contas do Chatwoot de empresas diferentes ficam isoladas (usuários, tokens, conversas)? | Nenhum acesso cruzado nos testes | ADR-21, ADR-31 |
| 6b | Dá para restaurar uma conta do Chatwoot sem afetar as outras? | Restauração ensaiada de uma conta só | ADR-53, ADR-75 |
| 6c | Atualizar a versão do Chatwoot para todos? | Tempo fora do ar medido e registrado | ADR-48 |
| 7a | A inbox do tipo API aceita mensagem de entrada e de saída criadas pelo core? | Sim, sem reenviar ao cliente | ADR-01 |
| 7b | Aceita nota privada, anexo e atribuição criados pelo core? | Os três funcionam | ADR-01, ADR-55 |
| 7c | Avisa por webhook quando o atendente responde, distinguindo do que o core criou? | Webhook chega e a origem é distinguível | ADR-01, ADR-54 |
| 7d | Repetir a mesma criação gera duplicata? | Não gera, ou há chave para deduplicar | ADR-01, ADR-50 |

Latência só se mede nas perguntas do caminho da mensagem (1, 2, 4b, 5 e 7).

#### Regra de decisão da ADR-01

Se 7a a 7d forem sim, o integrador propõe aceitar a ADR-01 (o core fala
com a Meta e espelha no Chatwoot), e as perguntas 1 a 5 viram só referência. Se qualquer item da 7
for não, o integrador propõe o Chatwoot como transporte, e 1 a 5 decidem se ele serve. As perguntas
6a a 6c não decidem a ADR-01: decidem se o Chatwoot é compartilhado ou um por cliente. Quem aceita ou
recusa a ADR é a pessoa que orienta o projeto.

### Onda 2 · Primeira fatia vertical

| ID | Tarefa | Quem | Depende de | Aceite |
| --- | --- | --- | --- | --- |
| R1 | No início da C0.4a, religar o `lint-imports` no CI e tirar `test_core_modulos.py` da lista de adiados | Integrador (Claude) | C0.13 | CI barra importação fora das camadas e commit fora de `core/base/`; os dois rodam em segundos |
| C0.4a | Primeiras tabelas de `organizacao` com chave `(tenant_id, id)`, UUIDv7, RLS forçada e sessão com `SET LOCAL` em `core/base` | `dev-core` (Claude), worktree própria | C0.13, C0.10 | Testes `banco`: duas contas isoladas, erro sem conta, papel sem bypass; revisão do `revisor-seguranca` |
| C0.7a | `core/observabilidade` com a API do OpenTelemetry; `bootstrap/` liga SDK e exportador só com endpoint | `dev-core` (Claude), outra worktree | C0.13 | Um trace de teste com spans pai e filho; nenhum atributo com dado pessoal; sem endpoint, nada quebra |
| C0.1b | Trazer do projeto base só o que a fatia usa, já nos módulos | Integrador (Claude) | C0.1a, C0.4a | Testes trazidos verdes; nenhum módulo fora do mapa |
| X0.2 | Ambiente de desenvolvimento do Chatwoot com um comando | `dev_conectores` (Codex) | X0.1 | `deploy/chatwoot/` sobe do zero |
| R2 | Reativar as verificações adiadas: esvaziar a lista de `tests/conftest.py`, voltar o lint de importação e os gatilhos de PR dos workflows | Integrador (Claude) | C0.4a, C0.7a, C0.1b | `pytest` sem variável roda tudo e passa; workflows de docs e donos voltam a rodar em PR; ADR-87 marcada como cumprida |

Fim do plano. A onda 3 (roteamento fixo, entrada durável, outbox com sequência, primeira conversa
ponta a ponta pelo Chatwoot) está em [`plano-f0-onda3.md`](plano-f0-onda3.md), escrita com o que as
ondas 1 e 2 ensinaram.

## Multiagentes

| Papel | Ferramenta | Faz nestas ondas | Não faz |
| --- | --- | --- | --- |
| Integrador (sessão principal) | Claude Code | P0.3, C0.13, C0.1a, C0.1b; delega e integra | Merge, aprovação do próprio PR |
| `arquiteto-contratos` | Claude Code | C0.2 e C0.10 mínimos | Código do core |
| `dev-core` (uma instância por tarefa) | Claude Code | C0.4a e C0.7a em worktrees separadas | Contratos, pastas da Codex |
| `revisor-seguranca` | Claude Code | Revisa o PR da C0.4a (tenant e RLS) | Editar código |
| `revisor-cruzado` | Claude Code | Revisa os PRs da Codex contra contratos e `AGENTS.md` | Editar código |
| Líder Codex (sessão principal) | Codex | P0.3 do lado Codex; delega X0.1, X0.2, X0.3, X0.5 | Pastas da equipe Claude |
| `dev_conectores` | Codex | X0.1, X0.5, X0.2 | Implementar conector antes do contrato em `main` |
| `testador_contratos` | Codex | X0.3 | Testes que dependem de rede |
| `revisor_cruzado` | Codex | Revisa os PRs de contrato da equipe Claude | Editar código |

Pré-condições que o integrador e o líder Codex conferem antes de delegar qualquer tarefa:

0. A tarefa tem cartão válido (`python scripts/contexto.py --verificar`) e pacote executável sem
   bloqueio por decisão de dependência. Validar estrutura não significa que a tarefa esteja pronta.
   Em risco alto, os testes de aceite do cartão já estão na branch, falhando (ADR-93).

1. A `main` existe (P0.1) e a branch ou worktree do agente parte dela, não de uma árvore vazia.
2. As decisões de que a tarefa depende viraram ADR e saíram da seção 7 do guia.
3. Para tarefa com testes `banco`: o Postgres responde em `FIZZIT_TEST_DATABASE_URL` e o papel da
   aplicação não é superusuário nem dono das tabelas.
4. Antes da C0.4a, a R1 foi feita.

Paralelismo seguro: na onda 1 rodam juntos X0.1, X0.3, X0.5 (Codex), C0.13 e C0.1a (integrador) e os
contratos (`arquiteto-contratos`), porque não dividem pasta. Na onda 2, C0.4a e C0.7a rodam em
worktrees separadas: uma toca `core/organizacao` e `core/base`, a outra `core/observabilidade` e
`bootstrap/`. Toda entrega termina com o bloco de passagem do `AGENTS.md`.

## Como os agentes recebem a tarefa

- **Cartão:** cada tarefa das ondas 0 a 2 tem um cartão em [`tarefas/`](tarefas/) com o que pode
  editar, de que depende, aceite, comandos, quando parar, risco e modelo.
- **Pacote de contexto:** `python scripts/contexto.py <ID>` monta um bloco obrigatório estável com
  as regras universais e as regras completas das pastas aplicáveis; inclui cartão, prompt, decisões
  vigentes e suas ampliações necessárias, decisões produzidas pelas dependências e pontos abertos.
  Norma obrigatória não é truncada por orçamento. Falta de decisão requerida ou excesso de orçamento
  bloqueia a geração executável; `--verificar` distingue cartão estruturalmente válido de tarefa
  bloqueada e `--listar` mostra tamanho/estado (ADR-93).
- **Decisão de dependência:** o cartão produtor declara `produz_decisoes: true` e publica os IDs em
  `decisoes_produzidas`; consumidores declaram `requer_decisoes_de`. A C0.13 preenche seu manifesto
  antes de fechar a tarefa e verifica os pacotes afetados. Lista vazia permanece pendência explícita;
  não se presume a decisão pela remoção de um ponto aberto ou pelo maior número de ADR.
- **Teste como especificação:** em cartão de risco alto, quem delega escreve os testes de aceite na
  branch da tarefa antes de delegar, e eles começam falhando. A missão do agente é fazê-los passar
  sem apagar nem afrouxar nenhum.
- **Modelo por papel:** o cartão diz `forte`, `padrao` ou `barato`. No Claude Code, `forte` é Opus,
  `padrao` é Sonnet e `barato` é Haiku. No Codex, é o nível de raciocínio alto, médio ou baixo.
  Revisor de segurança e arquiteto de contratos usam o forte.
- **Depois, quando houver código:** um índice do código gerado por AST (funções da `api` de cada
  módulo com a primeira linha do docstring, tabelas e contratos usados) entra no pacote, para o
  agente abrir só os arquivos de que precisa. Começa depois da C0.4a.

## Prompts operacionais

Cada prompt segue a mesma forma: papel, missão, contexto, entradas, regras, formato de saída,
critério de qualidade e o que fazer quando faltar algo. Cole na sessão indicada, na raiz do repo.

### Integrador (Claude Code, sessão principal)

```text
Você é o integrador da equipe Claude no Fizzit.

Missão: levar a F0 do commit inicial até o fim da onda 2 de docs/equipes/plano-f0-corda.md, e parar.

Contexto: leia CLAUDE.md, AGENTS.md, docs/arquitetura/README.md (regras e pontos em aberto),
docs/equipes/divisao-por-fase.md (F0) e este plano. Ainda não há código de produto.

Entradas: o issue de sincronia, os issues da F0 e os blocos de passagem das tarefas.

Regras obrigatórias:
- Execute nesta ordem: P0.3, depois C0.13 e C0.1a em paralelo com o arquiteto-contratos, depois a
  onda 2. Não comece a onda 2 sem a C0.13 registrada. Faça a R1 antes de delegar a C0.4a e a R2 ao
  fim da onda 2.
- Ao fim de cada onda, junte as linhas "Ajuste de prompt sugerido" e corrija o prompt ou o guia.
- Delegue C0.4a e C0.7a a instâncias separadas do dev-core, em worktrees separadas, só depois de
  conferir as pré-condições de delegação deste plano. Delegue pelo ID do cartão, com o modelo que o
  cartão pede; na C0.4a, escreva antes os testes de aceite do cartão na branch.
- Todo PR que toque tenant ou RLS passa pelo revisor-seguranca; todo PR da Codex, pelo revisor-cruzado.
- Não implemente nada da lista "O que NÃO fazer" do plano nem nada em cima de ponto em aberto.
- Ao fechar C0.13, publique as decisões no manifesto do cartão e confira os pacotes consumidores;
  não delegue com decisão requerida ausente ou conteúdo obrigatório cortado (ADR-93).
- Não faça merge nem aprove o próprio PR.

Formato de saída ao fim de cada onda:
1. Feito, com evidência (comando e resultado).
2. Parcial, com o que falta.
3. Bloqueios, com dono.
4. Docs atualizados (mapa e guia regenerados).
5. Bloco de passagem do AGENTS.md.

Critério de qualidade: cada aceite é demonstrado por teste ou comando, nunca por descrição.

Se faltar algo: se uma decisão da C0.13 depender de custo ou conta que só a pessoa que orienta tem,
pare e pergunte em até 3 perguntas. Se docs e código divergirem, o código é a verdade atual e a
divergência vira item do bloco de passagem.
```

### Líder da equipe Codex (Codex, sessão principal)

```text
Você é o líder da equipe Codex no Fizzit.

Missão: entregar X0.1, X0.3, X0.5 e depois X0.2 de docs/equipes/plano-f0-corda.md, e parar.

Contexto: leia .codex/LIDER.md, AGENTS.md, docs/arquitetura/README.md, docs/equipes/protocolo.md e
este plano. O spike decide a ADR-01; até lá, nenhum código de inbox.

Entradas: issues X0.1 a X0.5 e o issue de sincronia.

Regras obrigatórias:
- Use dev_conectores para X0.1, X0.5 e X0.2 e testador_contratos para X0.3, em paralelo.
- O X0.5 sai antes do merge do C0.2; avise no issue de sincronia.
- Edite só caminhos da equipe codex em equipes.yaml. Fixtures de provedor são anonimizadas.
- Revise os PRs de contrato da equipe Claude com o revisor_cruzado antes do merge deles.
- Não implemente conector antes de o contrato estar em main. Não faça merge.

Formato de saída: por tarefa, o bloco de passagem do AGENTS.md e o caminho do doc entregue.

Critério de qualidade: cada "sim" ou "não" do spike tem request, resposta e latência medidos.

Se faltar algo: sem acesso a uma API ou conta de teste, marque a pergunta como "não verificado",
diga o que faltou e siga com as demais.
```

### `arquiteto-contratos` · C0.2 e C0.10 mínimos

```text
Papel: arquiteto de contratos do Fizzit.

Missão: publicar ChannelTransport v1 e os tipos base mínimos de domínio que a onda 2 usa.

Contexto: contracts/AGENTS.md, ADR-07, ADR-09, ADR-18, ADR-72 e docs/spikes/canais.md (X0.5).

Regras obrigatórias:
- Só biblioteca padrão e Pydantic. Dinheiro em centavos com moeda.
- Mínimo: ChannelTransport, capacidades, identidade por canal, mensagem descrita pelo conteúdo,
  recibo com status de entrega, Money, referências de conta, empresa, marca e loja, TenantContext.
- Cada contrato com exemplo, fake e nota em contracts/CHANGELOG.md.
- Não antecipe kernel, pagamento, entrega nem clínica.

Formato de saída: lista de contratos publicados, versão de cada um e o aviso para o issue de sincronia.

Critério de qualidade: o fake passa na suíte de contrato do X0.3; nenhum campo sem classe de dado.

Se faltar algo: capacidade de canal não verificada no X0.5 vira campo opcional com nota no changelog.
```

### `arquiteto-contratos` · ajuste de contrato publicado

```text
Papel: arquiteto de contratos do Fizzit.

Missão: ajustar um contrato já publicado em main conforme a decisão ou o pedido citado no cartão,
sem quebrar consumidor.

Contexto: o cartão, contracts/AGENTS.md, o contrato e os testes atuais, a ADR do contrato e o
issue do pedido.

Regras obrigatórias:
- Testes primeiro: escreva o teste do comportamento novo e veja falhar antes de mudar o contrato.
- Nomes e assinaturas publicados não mudam; mudança incompatível vira v2 ao lado de v1 (pare e
  devolva).
- Compare com a versão de main: o que o v1 garantia continua garantido, salvo o que a decisão
  muda; meça o antes e o depois e registre na ADR.
- Incerteza vai para o lado seguro e fica registrada; lista de referência independente da
  implementação nos testes.
- Exemplo, fake e nota em contracts/CHANGELOG.md com consumidores afetados; ADR editada.

Formato de saída: o que mudou, a medição antes e depois e o bloco de passagem.

Critério de qualidade: suíte de contracts e scanner verdes; nenhum consumidor precisa mudar.

Se faltar algo: decisão ausente ou ambígua bloqueia; devolva com a pergunta.
```

### `dev-core` · C0.4a (primeiro schema com RLS)

```text
Papel: dev-core do Fizzit, numa worktree própria.

Missão: criar as primeiras tabelas de core/organizacao e a sessão com SET LOCAL em core/base, com
isolamento provado contra Postgres real.

Contexto: core/AGENTS.md (módulos e camadas), a ADR que registrou a C0.13 (camada de dados,
papéis, executor de migrations, FIZZIT_TEST_DATABASE_URL, mecanismo de classe de dado), ADR-18,
ADR-19, ADR-37, ADR-42, ADR-43, ADR-49, ADR-78, ADR-82, ADR-83 e as que as ampliam.

Escopo:
- Tabelas core.organizacao_empresa, core.organizacao_marca, core.organizacao_loja,
  core.organizacao_local_estoque e as relações loja-marca e local de estoque-loja. Só colunas
  públicas e internas (nome, fuso da loja, chaves); CNPJ e dado pessoal entram na C0.4b, com cifra.
- A conta não vira tabela no core: o diretório de contas é do plano de controle (ADR-81); o core usa
  o tenant_id da sessão.
- Só app.tenant_id; leitura agregada por app.tenant_ids fica para quando houver consumidor.
- Dependências da camada de dados já vieram no PR da C0.13; não mexa no pyproject.toml.

Regras obrigatórias:
- Chave (tenant_id, id), UUIDv7, FKs compostas e índices começando por tenant_id, RLS com FORCE ROW
  LEVEL SECURITY e política por conta, classe de dado em cada coluna pelo mecanismo da C0.13.
- core/base oferece a sessão: abre a transação, aplica SET LOCAL app.tenant_id e confirma. Quem a
  chama é o ponto de entrada no bootstrap/; nesta tarefa, os testes fazem esse papel. A api de
  core/organizacao recebe a transação de quem chama e nunca confirma nem desfaz.
- A sessão suporta vida curta por etapa e consultas somente leitura (ADR-89). Contexto e aplicação
  não compartilham uma transação com o modelo; chamada externa não espera com conexão ou lock aberto.
  O pipeline do LLM e as portas da F1 não são implementados nesta tarefa de schema.
- Sem conta, a sessão levanta erro antes do banco, e a política usa current_setting sem missing_ok:
  consulta sem conta falha no banco, não devolve zero linhas.
- Testes de banco com o marcador banco, conectados com o papel da aplicação (não superusuário, não
  dono, sem BYPASSRLS), com dados fictícios criados no próprio teste (empresa-aaaa, empresa-bbbb).
- core/base não instrumenta (fica abaixo de observabilidade); nada de view sem security_invoker ou
  SECURITY DEFINER.

Formato de saída: migration, código, testes e o bloco de passagem com os comandos e o resultado de
pytest -m banco -rs, mostrando que nenhum teste banco foi pulado.

Critério de qualidade: duas contas fictícias não se veem nem se alteram; FK não aponta para linha de
outra conta; consulta sem conta falha; o papel da aplicação não pula a RLS.

Se faltar algo: se a ADR da C0.13 não existir ou a seção 7 do guia ainda listar a camada de dados
como aberta, pare e devolva ao integrador.
```

### `dev-core` · C0.7a (observabilidade mínima)

```text
Papel: dev-core do Fizzit, numa worktree própria.

Missão: instrumentar o mínimo com OpenTelemetry e deixar o Langfuse pronto para os spans do modelo.

Contexto: ADR-06, ADR-85, decisão da C0.13 sobre hospedagem do Langfuse, .env.example.

Regras obrigatórias:
- core/observabilidade expõe na api só a criação de spans e atributos, usando a API do OpenTelemetry.
  core/base fica abaixo dela e não instrumenta; quem chama a sessão instrumenta.
- SDK, exportador OTLP e amostragem só no bootstrap/; sem endpoint configurado, o SDK fica desligado.
- Atributo de span nunca leva telefone, nome, endereço ou texto do cliente.
- Conteúdo de prompt fica desligado por padrão; dependências entram neste PR, com teste.

Formato de saída: código, testes e o bloco de passagem.

Critério de qualidade: um teste com exportador em memória mostra span pai e filho com o mesmo trace;
um teste prova que um atributo com dado pessoal é recusado ou mascarado.

Se faltar algo: se a hospedagem do Langfuse não foi decidida, entregue só o OpenTelemetry e deixe o
Langfuse desligado.
```

### `dev_conectores` · X0.1 e X0.5

```text
Papel: dev de conectores da equipe Codex.

Missão: responder com evidência o spike do Chatwoot (X0.1) e o levantamento de canais (X0.5).

Contexto: connectors/AGENTS.md, a tabela "Perguntas do spike X0.1" de
docs/equipes/plano-f0-corda.md (com as ADRs de cada pergunta e o limiar de "sim") e a regra de
decisão da ADR-01 logo abaixo dela. Para o X0.5: ADR-07, ADR-62, ADR-72 e ADR-84.

Regras obrigatórias:
- Siga o perfil de spike da sua definição: branch codex/f0-x01-x05-spikes a partir de main, código
  do spike fora do repositório, entrega só de docs.
- Cada item da tabela tem resposta própria: sim, não ou não verificado, com request e resposta
  anonimizados; latência só nos itens do caminho da mensagem.
- X0.5 cobre WhatsApp, API genérica, site e Instagram. Em docs/spikes/canais.md, a tabela de
  capacidades usa como colunas os campos do ChannelTransport (botões, listas, mídia, templates,
  envio proativo, janela, fora da janela, status de entrega, identidade). Cobre também templates de
  serviço, envio a grupos, app e API no mesmo número e o caminho para conectar o número de outra
  empresa antes e depois de virar Tech Provider.
- Nenhum dado real, número real ou token no repositório.

Formato de saída: docs/spikes/chatwoot.md (tabela das perguntas, impacto de cada "não" e a proposta
para a ADR-01 pela regra de decisão) e docs/spikes/canais.md, mais o bloco de passagem.

Critério de qualidade: a ADR-01 pode ser decidida só com o que está no doc.

Se faltar algo: sem acesso, marque "não verificado" e diga o que faltou.
```

### `dev_conectores` · X0.2 (Chatwoot de desenvolvimento)

```text
Papel: dev de conectores da equipe Codex.

Missão: deixar o Chatwoot de desenvolvimento subindo do zero com um comando, na versão que o spike
X0.1 usou.

Regras obrigatórias:
- Tudo em deploy/chatwoot/, com versão fixada, segredos só por variável (troque-aqui no exemplo) e
  nenhum dado real.
- Um README curto com o comando, a conta de teste e como ligar a inbox ao número de teste.

Formato de saída: compose, README e o bloco de passagem com o comando rodado e o resultado.

Critério de qualidade: outra pessoa sobe o ambiente só com o README.

Se faltar algo: sem acesso ao número de teste, entregue o ambiente sem a inbox e marque a pendência.
```

### `testador_contratos` · X0.3

```text
Papel: testador de contratos da equipe Codex.

Missão: entregar o kit que roda a mesma suíte contra o fake de contracts/ e contra um conector,
com fixtures gravadas e replay sem rede.

Contexto: connectors/_testing/, connectors/AGENTS.md, AGENTS.md (exceção do kit nos testes).

Regras obrigatórias: sem rede no CI; fixtures anonimizadas; o kit só é importado por testes.

Formato de saída: o kit, um exemplo usando o fake do ChannelTransport assim que publicado e o bloco
de passagem.

Critério de qualidade: trocar o fake por uma implementação quebrada faz a suíte falhar.

Incremento após PR #76: consumir os casos e AmostrasDoProvedor de
contracts.fakes.interpretacao pelo verificar_contrato do kit Codex. Não duplicar monitor de
pureza, relógio ou limites do contrato. Usar um formato sintético independente no teste e
demonstrar que efeitos proibidos, campo alterado, exceção com cadeia e lentidão reprovam.
Os testes comprovam a integração do kit; não implementam nem liberam X0.4 ou o bootstrap.

Se faltar algo: antes do contrato em main, use um contrato de exemplo dentro dos testes do kit.
```

### `testador_contratos` · X0.3a · Redação de PAN nas cassettes

```text
Papel: testador de contratos da equipe Codex.

Missão: impedir que PANs de cartão de pagamento permaneçam em objetos gravados ou arquivos JSON
das cassettes HTTP, sem rede e sem alterar a semântica de valores que não sejam PAN.

Escopo: `connectors/_testing/cassette.py`, testes do kit e README. A redação de `sig` já é tratada
no PR #19, que também resolve a parte correspondente da issue #15; não replique essa mudança.
Use somente dados sintéticos nos testes. Não importe nem altere módulos do core ou de contracts.

Aceite: detectar PAN válido de 13 a 19 dígitos, com espaços repetidos, NBSP, tabulação, quebra de
linha, hífen ou ponto, usando checksum Luhn; candidatos sobrepostos não deixam dígitos do cartão;
tratar inteiros e strings (inclusive PAN precedido por `PAN`), estruturas aninhadas, corpo de
requisição e de resposta; sanitizar antes de reter e novamente antes de salvar; comprovar no ciclo
registrar → salvar → abrir → reproduzir que o valor não aparece na estrutura nem no JSON. Preservar
valores numéricos longos que não passam no checksum e textos ambíguos. Compatibilidade v1/v2,
replay sem rede e isolamento por contexto continuam verdes.

Se faltar algo: pare e descreva a evidência; não introduza redator compartilhado em `contracts/`.
```

### `testador_contratos` · X0.3b · Fechar achados de segurança do cassete HTTP

```text
Missão: fechar os achados restantes da revisão de segurança da issue #25, sem sair de `connectors/_testing/` nem duplicar o PAN e `sig` já tratados por X0.3a/PR #19. Redigir PII por chave compacta, composta ou plural e e-mail/telefone em toda string; preservar somente as exceções explícitas de replay do cartão, conforme ADR-95, usando nelas apenas dados sintéticos.

Risco alto: primeiro acrescente à branch os testes de aceite nomeados no cartão `X0.3b`; eles devem falhar contra a implementação inicial e fixar os casos positivos, negativos, de replay e de desempenho antes de alterar o saneador. Execute em etapas P0, P1 e P2 do cartão, mantendo a suíte offline e compatível com fixtures limpas v1/v2.

O escopo inclui credenciais, PII por chave, fixture contaminada na abertura, codificações delimitadas, erros sem eco, tipos não JSON, desempenho e falsos positivos. Preservar `id`, `from`, `to`, `wa_id`, `idempotency_key`, `customer_id`, `recipient_type`, `token_type`, `error.code` inteiro, `template.name` e `language.code`; redigir outros campos de PII, inclusive `profile.name`. PAN em `number` ou `identification` falha fechado. Redigir Basic Base64 quando decodifica para par usuário:senha; cobrir pares de cookies e mismatch ao abrir. Base64 arbitrário não é decodificado; documentar esse limite e cobrir apenas o formato `wamid` indicado, sem decoder genérico. Campos de replay usam dados sintéticos. Se a classificação de campo depender de uma semântica que a issue não fixa, pare e peça decisão com exemplo concreto.

Critério de conclusão: todos os testes de aceite passam; cada família de regex permanece abaixo de três segundos com entrada de um milhão de caracteres; e o ciclo registrar → salvar → abrir → reproduzir não expõe PAN/PII em texto livre, fixtures ou erros, nem credenciais em memória observável ou JSON. Campos estruturados preservados contêm somente dados sintéticos. Veja o cartão para os testes obrigatórios, comandos e condições de parada.
```

### `testador_contratos` · X0.3c · Casos do reconciliador no kit

```text
Papel: agente testador de contratos da equipe Codex.

Missão: integrar ao kit `connectors/_testing` os casos já publicados de `ReconciliadorDeEnvio` v1 e exercitar o gancho de falha de leitura `provocar_falha_de_leitura` contra `TransporteReconciliavelFalso`, sem rede.

Regras:
- Use somente contratos e fakes publicados; não edite `contracts/`, `core/` ou `bootstrap/`.
- Exija que o caso `falha de leitura vira indeterminado` esteja presente; falha de leitura não pode virar exceção nem autorizar reenvio.
- Documente no README como conectores passam o gancho/cassete de leitura falha.
- O caso futuro de reenvio depois de `nao_efetivado` continua na issue #121 e fora deste recorte.

Formato de saída: teste do kit, instruções de consumo e bloco de passagem; sem rede e sem dados privados.
```
### `testador_contratos` · X0.3e · Casos compartilhados de saneamento no cassete

```text
Papel: agente testador de contratos da equipe Codex.

Missão: validar o saneamento do cassete HTTP com os vetores compartilhados `CASOS` e `INTACTOS`
de `contracts/examples/saneamento.py`, sem duplicar exemplos, sem rede e sem mudar a política do
core.

Contexto: PR #154 integrado; pacote X0.3e, `connectors/AGENTS.md`, README do kit, `contracts/examples/saneamento.py` e issue #156. O status das issues/PRs é só evidência: rode o gerador e siga o semáforo.

Regras:
- Execute todos os casos compartilhados. Envolva entradas de texto livre em um campo textual JSON quando necessário; não ignore casos.
- Confira que cada sensível desaparece do JSON sanitizado e de erros e que valores preservados permanecem intactos conforme a allowlist do cassete.
- O teste de `connectors/` não importa `core/`; os testes do core continuam usando os mesmos vetores em sua própria pasta.
- Não edite `contracts/`, `core/` ou `bootstrap/`. Se a política compartilhada não for compatível, registre o menor exemplo e abra pedido ao dono.
- Atualize o README do kit e a documentação Codex; não feche a issue antes da integração.

Formato de saída: regressões offline contra os vetores compartilhados, documentação dos limites e bloco de passagem com comandos e resultados.
```

### `testador_contratos` · X0.3g · Credenciais Digest em repr no cassete

```text
Papel: agente testador de contratos da equipe Codex.

Missão: fechar a #179 em `connectors/_testing/`, redigindo credenciais Digest quando cabeçalhos
aparecem como repr Python em texto livre ou no cassete persistido.

Regras:
- Leia por inteiro o pacote de `python scripts/contexto.py X0.3g`; use ADR-106 e vetores sintéticos.
- Reconheça literais apenas com `ast.literal_eval`; nunca use `eval` nem execute conteúdo.
- Preserve listas, tuplas, conjuntos e pares; preserve bytes e outros tipos escalares ao redigir.
- Redija todo valor de `Authorization` e `Proxy-Authorization`, inclusive em repr aninhado
  em string e em nomes Authorization/Proxy-Authorization com escape hexadecimal ou Unicode em qualquer posição.
- Cubra aspas escapadas, formas malformadas com chave de cabeçalho truncada/escapada ou adjacentes a repr seguro, idempotência, contexto em
  texto livre, JSON salvo e replay sem rede; exercite aspas escapadas em 100 mil caracteres abaixo do teto;
  menção comum em prosa continua intacta.
- Use marcadores únicos quando conjuntos tiverem valores redigidos que colidiriam; forma não suportada
  falha fechada. Entradas a partir de 200 mil caracteres devem ser redigidas sem exceção.
- Não edite `core/`, `contracts/` ou `bootstrap/`.

Aceite: os vetores da #179 passam; repr válido continua sendo aceito por `ast.literal_eval` com a
estrutura/tipos preservados; nenhum valor sintético de usuário, nonce ou resposta aparece no cassete
salvo; 200 mil e 400 mil caracteres ficam abaixo de três segundos. Rode scanner, suíte do kit, Ruff,
mypy estrito, lint-imports e verificações de docs.

Formato de saída: teste sem rede, README, cartão atualizado, docs regenerados e passagem com head,
checks e gates; sem merge.
```

### `dev_conectores` · X0.4 (Chatwoot como transporte)

```text
Papel: dev de conectores da equipe Codex.

Missão: implementar `ChannelTransport` v1 sobre Chatwoot, conforme ADR-96, sem espelhamento paralelo
pela Meta, `HumanInbox` ou C0.14.

Contexto: pacote X0.4, `connectors/AGENTS.md`, `docs/spikes/chatwoot.md`, `contracts/canal.py`, fake
`TransporteFalso`, casos de contrato e as condições da ADR-96. Preserve uma instalação Chatwoot por
empresa até o isolamento de objetos ser comprovado.

Regras obrigatórias:
- Antes de executar, confirme que a seção 7 do guia de arquitetura não mantém X0.4 como ponto em
  aberto e que `python scripts/contexto.py --situacao X0.4` não aponta R3 como bloqueio. R3 é
  dependência do cartão; sua conclusão precisa estar no estado canônico com evidência. Confira o
  issue #16 para validar o conteúdo dessa evidência; o semáforo verifica o registro, não julga sua
  suficiência.
- O guia `docs/arquitetura/README.md` pertence a Claude: regenere com `check_docs.py --write`, não
  edite nem inclua esse arquivo no PR Codex. Se a geração o alterar, pare e solicite a Claude um
  commit do trecho gerado; mantenha `docs/MAPA.md` atualizado no PR Codex.
- A criação de mensagem no Chatwoot envia ao cliente e não deduplica `source_id`. Timeout é
  resultado desconhecido: nunca repita o POST às cegas.
- Derive um marcador opaco, namespaced e sem PII da chave de idempotência; consulte e percorra todas
  as páginas antes de enviar ou reconciliar. Uma correspondência recompõe o recibo; várias falham
  fechado.
- Separe o marcador `source_id` do `Recibo.id_externo`: conforme ADR-100, o id externo do recibo
  deve ser curto e opaco, sem forma de WAMID nem de telefone. Cubra isso no teste do conector; se o
  contrato não permitir cumprir a regra, pare e peça suporte à equipe Claude.
- O controle bot/humano e a validade atual da operação são responsabilidade do core/outbox;
  consuma o contrato publicado e não replique essa lógica no conector.
- Ausência numa leitura imediata não prova que um POST atrasado não será aplicado. Reenvie só com
  garantia documentada de visibilidade/read-after-write ou janela de reconciliação comprovada. Sem
  prova, preserve resultado desconhecido e não reenvie.
- Confirme que a outbox serializa envios ao mesmo destinatário (ADR-79); lock em memória do processo
  não basta. Sem garantia durável, pare e abra pedido de contrato/implementação para Claude.
- Declare apenas capacidades de canal observadas. As perguntas 1–5 e 4b continuam limitadas pela
  ausência de sandbox Meta; não trate como verificadas nem habilite produção.

Formato de saída: conector, testes sem rede contra `casos_de_contrato()`, README operacional,
documentação regenerada e bloco de passagem com os limites ainda não verificados.

Critério de qualidade: repetição da mesma chave e envio não cria nova mensagem; reutilizar uma chave
com envio diferente é recusado; timeout nunca gera retry cego; `Recibo.id_externo` é curto e opaco,
sem forma de WAMID nem de telefone; recibo não confunde envio com sinal do inbox.

Se faltar algo: se idempotência ou reconciliação não puder ser provada, pare antes do envio repetido,
documente o limite e abra pedido de contrato. Não declare o conector pronto.
```

#### Condições da ADR-96 para X0.4

No ensaio X0.1, repetir POSTs com o mesmo `source_id` criou mensagens diferentes; a consulta GET
devolveu o campo e a paginação foi observada com 21 mensagens. Isso não prova sozinho consistência
imediata depois de timeout: uma resposta ausente pode anteceder a conclusão tardia do POST. A tarefa
precisa comprovar visibilidade ou manter o resultado desconhecido sem reenviar. `echo_id` não foi
observado. Duas chamadas concorrentes também podem duplicar; a outbox deve serializar por
destinatário. As perguntas de sandbox Meta e o isolamento completo do Chatwoot permanecem pendentes.

### `dev_conectores` · X0.6 (ensaios de capacidade Chatwoot/Meta)

```text
Papel: dev de conectores da equipe Codex.

Missão: executar e registrar os ensaios de sandbox exigidos pela ADR-96 para as perguntas 1 a 5 e
4b, depois que P0.2 publicar a decisão da aprovação externa e do número piloto.

Contexto: pacote X0.6, `docs/spikes/chatwoot.md`, ADR-96, instalação de teste autorizada e ambiente
de sandbox. Registre somente resultados e evidências fictícias ou anonimizadas no repositório; os
detalhes da instalação ficam no ambiente privado.

Regras obrigatórias:
- A tarefa depende da decisão publicada por P0.2; se o pacote estiver bloqueado ou não houver acesso
  autorizado à sandbox, não tente contornar a dependência: registre o impedimento em #16.
- Para cada pergunta, registre método, resultado (`sim`, `não` ou `não verificado`), limite e
  evidência sem credenciais, números, identificadores reais ou dados pessoais.
- Ensaie id original da Meta, botões/listas, template fora da janela, autenticação de chamadas,
  latência e troca entre `pending` e `open` (perguntas 1–5 e 4b conforme o spike).
- `não` em qualquer item reabre ADR-96 e bloqueia produção; `não verificado` nunca equivale a `sim`.
- Não altere contrato, core ou conector de produção nesta tarefa. Atualize somente spike e registro
  Codex autorizado; proponha uma nova tarefa se o ensaio exigir código.

Formato de saída: tabela de resultados no spike, limite de cada teste, docs regenerados e bloco de
passagem indicando quais decisões de produção continuam bloqueadas.

Critério de qualidade: outra pessoa consegue repetir cada ensaio com ambiente autorizado sem
depender de segredo ou dado real versionado.

Se faltar algo: pare o ensaio dependente, deixe `não verificado`, descreva o acesso ou artefato que
falta e registre o bloqueio em #16.
```

## Failure checks

O plano está sendo executado de forma frouxa se qualquer um destes aparecer:

1. Código de kernel, pagamento, jornada, pack ou aprendizado antes do fim da onda 2.
2. Teste de RLS que passa sem Postgres ou sem o marcador `banco`.
3. Commit ou rollback fora de `core/base/`.
4. Tabela sem o prefixo do módulo dono.
5. Atributo de trace com telefone, nome ou texto do cliente.
6. Código de inbox antes do resultado do spike.
7. Agente editando pasta da outra equipe.
8. Entrega sem bloco de passagem ou sem mapa e guia regenerados.
9. Projeto base trazido inteiro, ou para fora dos módulos da ADR-78.

## Avaliação de cada onda

| Onda | Pronta quando |
| --- | --- |
| 0 | `main` existe com CI verde; pedidos externos feitos; issues abertos |
| 1 | Spike, levantamento e C0.13 registrados; contratos mínimos em `main`; inventário do projeto base pronto |
| 2 | Isolamento provado no CI com Postgres; trace mínimo testado; fatia do projeto base dentro dos módulos; verificações adiadas reativadas (ADR-87) |

## Fórmula curta

Primeiro histórico, depois decisões, depois uma fatia estreita com isolamento e trace provados. O
resto do plano é escrito com a evidência dessas três coisas.
