<!--
ARQUIVO: plano técnico da onda 3 da F0 (primeira conversa ponta a ponta), no formato C.O.R.D.A.

TIPO DE DOCUMENTO:
- plano de implementação em ondas curtas, continuação de plano-f0-corda.md
- quadro de tarefas, dependências, critérios de aceite e os prompts operacionais da onda 3, que
  os cartões de `docs/equipes/tarefas/` citam pelo título

AUTORIDADE:
- alta para a ordem de execução da onda 3 da F0
- subordinado a docs/decisoes.md (por quê) e a docs/arquitetura/README.md (como funciona)

DOCUMENTOS PAIS:
- [plano-f0-corda.md](plano-f0-corda.md)
- [divisao-por-fase.md](divisao-por-fase.md)
- [criterios-piloto.md](criterios-piloto.md)
- [../MAPA.md](../MAPA.md)

COMPLEMENTO:
- [plano-f0-entrada-por-leitura.md](plano-f0-entrada-por-leitura.md): o que falta até a C0.9 (ADR-110)

QUANDO USAR:
- para planejar e delegar qualquer tarefa da onda 3
- para saber o que a onda 3 não faz

POR QUE ELE EXISTE:
- o plano das ondas 0 a 2 parou de propósito antes da primeira conversa ponta a ponta e dizia que a
  onda 3 seria escrita com o que as ondas anteriores ensinassem (ADR-70, ADR-77). Este documento
  usa esse aprendizado: o Chatwoot é o transporte (ADR-96), o schema tem RLS provada, a observação
  mínima existe e o saneamento de dado pessoal está em `main`.
-->

# C.O.R.D.A. · F0, onda 3

## C · Contexto

Estado ao fim das ondas 1 e 2, em `main` com o CI verde e a suíte completa passando com Postgres 16:

- **Decisões tomadas:** camada de dados e topologia (ADR-94), privacidade e número de cartão
  (ADR-95), Chatwoot como transporte do piloto, com condições (ADR-96). A ADR-01 foi recusada e a
  C0.14 (`HumanInbox`) não será executada.
- **Código do core:** `core/base` (sessão com `SET LOCAL`, UUIDv7, executor de migrations),
  `core/organizacao` (seis tabelas com RLS forçada), `core/observabilidade` (spans sem dado pessoal)
  e as duas peças puras do projeto base já nos módulos (`conhecimento` e `conversas`).
- **Contratos:** dinheiro, conta, classificação, canal e mídia, privacidade. `ChannelTransport` v1 e
  o fake `TransporteFalso` passam na suíte de contrato do kit X0.3.
- **Entregas Codex das ondas 1 e 2:** X0.1, X0.2, X0.3, X0.3a e X0.5 estão integradas, e a
  implementação da X0.3b também (PRs #19 e #57). Os prompts não citam mais testes adiados: desde a
  R2 a suíte roda inteira.
- **Ondas 1 e 2 fechadas (R3, 2026-12-15):** os dois P1 do scanner foram corrigidos na `main`
  com regressões (PR #105, #74), a Codex revalidou a X0.3b em `main@422c648` (PR #100) e o
  integrador registrou o marco no estado canônico.
- **Pendências externas:** aprovação do número de teste e da sandbox da Meta (P0.2); provedor do
  Postgres gerenciado, custo e tempo de restauração medido (C0.13).
- **Pendências de decisão:** bandeiras de primeiro dígito 7 a 9 e cartão colado ao CVV (ADR-95);
  dono da amostragem na cauda e formato do id de conta (issue de observabilidade); camada do
  saneamento de dado pessoal (issue do saneamento).

## O · Objetivo

Provar uma conversa de teste durável, isolada, rastreada e recuperável, sem modelo de linguagem:

1. **Entrada durável.** Uma mensagem de teste que chega pelo Chatwoot é autenticada, limitada,
   gravada num envelope dentro de uma transação curta e só então confirmada (200 depois do commit).
   Repetir a entrega não duplica o turno.
2. **Turno determinístico.** O worker processa a conversa em ordem, uma de cada vez, e produz uma
   resposta fixa montada pelo servidor (nenhum texto vem do modelo; ADR-24, ADR-69).
3. **Envio uma vez só.** A resposta passa pela outbox com chave de idempotência e sai pelo
   `ChannelTransport` sobre o Chatwoot. Timeout é resultado desconhecido: o conector consulta e
   reconcilia antes de reenviar (ADR-50, ADR-68, ADR-96).
4. **Um trace liga tudo.** O id de correlação nasce na entrada e aparece no envelope, na fila, no
   turno, na outbox e no envio, sem dado pessoal (ADR-85).
5. **Isolamento e recuperação provados.** Duas contas fictícias passam pelo mesmo caminho sem se ver;
   o ensaio de restauração mede RPO e RTO contra `criterios-piloto.md` e não repete efeito.

Nada além disso entra na onda 3.

## R · Riscos

1. **Perguntas 1 a 5 do spike ainda não verificadas.** O id original da Meta, botões e listas,
   template fora da janela, autenticação das chamadas e a troca `pending` e `open` dependem da
   sandbox da Meta. Se uma falhar, a ADR-96 é reaberta. Mitigação: ensaiar no início da onda (X0.6),
   antes de qualquer tarefa que dependa delas virar código de produção.
2. **Envio duplicado ao cliente.** O Chatwoot não deduplica a criação de mensagem (7d). Mitigação:
   reconciliação por leitura antes de reenviar, teste de duplicidade e de timeout no aceite da X0.4.
3. **Prazo externo no caminho crítico.** P0.2 e o provedor do Postgres não dependem do código.
   Mitigação: tarefas que não dependem deles andam primeiro; as que dependem ficam marcadas.
4. **Dado pessoal em log, trace ou fixture.** O saneamento, a lista de permissão de atributos e o
   cassete têm limites documentados. Mitigação: nada de texto livre sem passar por `redigir_cartoes`
   e pelo saneamento, nunca em campo estruturado, e o revisor de segurança em todo PR de entrada.
5. **Plataforma antes do piloto.** Células, agências, console, jornadas e aprendizado seguem fora.
6. **Isolamento do Chatwoot compartilhado.** A 6a foi parcial: uma instalação por empresa até o
   isolamento dos objetos usados ser comprovado (ADR-96, condição 3).
7. **Concorrência e controle bot/humano.** Duas mensagens da mesma conversa em paralelo, ou resposta
   do bot com um humano na conversa, violam critérios bloqueadores. Mitigação: worker por conversa e
   versão de controle no envio (ADR-54, ADR-58, ADR-66).
8. **Teste que passa por construção.** Fuzz que sorteia só dentro da implementação não prova
   cobertura (lição da tabela de bandeira). Mitigação: lista de referência independente e fuzz
   diferencial contra a versão anterior nas tarefas de sanitização e de entrada.

## D · Direção

### Tese central

Fechar o caminho mais curto e mais estreito que prova os seis critérios bloqueadores do
`AGENTS.md` numa conversa de teste: entrar, virar turno, responder uma vez, ser rastreado, ser
recuperado. O modelo de linguagem, o rascunho, o pagamento e a entrega começam na F1 em diante.

### O que respeitar

- As regras que não se quebram do [guia de arquitetura](../arquitetura/README.md), as fronteiras do
  `AGENTS.md` e as condições da ADR-96.
- Um cenário por PR, com teste, docs vivos e bloco de passagem. Cartão de tarefa por ID e pacote
  de contexto completo antes de delegar (`python scripts/contexto.py <ID>`, ADR-93).
- Risco alto (dinheiro, tenant, webhook, dado pessoal): testes de aceite escritos antes na branch,
  falhando, e `revisor-seguranca` antes do merge. PR da outra equipe passa pela revisão cruzada.
- Cada tarefa lê só o que o cartão e o guia pedem; contrato publicado só muda por pedido de contrato.

### O que NÃO fazer na onda 3

- Modelo de linguagem, tools, rascunho, kernel, pagamento, Pix, entrega, jornadas, aprendizado,
  packs e Langfuse (F1 em diante; ADR-86, ADR-88).
- Espelho da conversa pela Meta, `HumanInbox` e C0.14 (ADR-96 os dispensa).
- Mais de uma célula, troca de vínculo, particionamento, console, descoberta de plugins.
- Canal Meta direto no core. O canal do piloto é o Chatwoot; a Meta Cloud API entra pelo Chatwoot.
- Produção real: nenhum tráfego de cliente antes de P0.2, do perfil e do orçamento registrados
  (C0.13) e dos ensaios deste plano.

### Contrato alvo ao fim da onda 3

- Uma mensagem de teste entra por um Chatwoot de desenvolvimento, vira envelope durável, vira turno,
  gera uma resposta fixa que sai uma vez e fica registrada com o recibo, para duas contas fictícias.
- Um trace do OpenTelemetry liga entrada, fila, turno, outbox e envio, sem dado pessoal.
- Queda e repetição não perdem nem duplicam entrada ou envio; resultado desconhecido é reconciliado.
- `criterios-piloto.md` com RPO, RTO, latência do ingress e espera da fila medidos, sem aprovar o que
  não foi medido.

## A · Ações

Tamanho: P (um agente, um PR), M (um agente, PRs encadeados) e G (precisa de aceites escritos
antes e revisão de segurança). Não há datas: as estimativas dependem do ritmo de revisão da pessoa
que orienta o projeto e dos prazos externos.

### Onda 3a · Fechar as pendências e liberar as portas (em paralelo)

| ID | Tarefa | Quem | Depende de | Tam. | Aceite |
| --- | --- | --- | --- | --- | --- |
| R3 | Fechar as ondas 1 e 2: mesclar o cassete (X0.3) e o spike (X0.1, X0.2); atualizar os prompts que citam testes adiados | Codex, integrador revisa | revisão cruzada e de segurança | P | `main` com X0.1 a X0.3 e X0.5 entregues; pendências do X0.3b/#74 revalidadas; prompts de testes adiados atualizados; evidência de R3 registrada no #16 e no estado canônico, sem exigir fechar o índice F0 inteiro **Concluída em 2026-12-15** (PR #105 e revalidação Codex no PR #100). |
| D3 | Decisões da pessoa que orienta o projeto: provedor e orçamento do Postgres, bandeiras 7 a 9 e CVV (ADR-95), dono da amostragem na cauda e formato do id de conta, camada do saneamento | Pessoa que orienta; integrador registra | — | P | Cada decisão vira ADR ou issue fechado; C0.13 deixa de ter pendência de provedor |
| X0.6 | Ensaiar as perguntas 1 a 5 e 4b do spike com a sandbox da Meta e o Chatwoot de desenvolvimento | `dev_conectores` (Codex) | P0.2 aprovado, R3 | M | `docs/spikes/chatwoot.md` com sim, não ou não verificado e evidência; qualquer "não" reabre a ADR-96 e para as tarefas que dependem |
| X0.4 | `ChannelTransport` v1 sobre o Chatwoot, sem espelhamento paralelo | `dev_conectores` (Codex) | ADR-96, C0.2, R3 | G | Testes de contrato sem rede contra fake e conector; `Recibo.id_externo` curto e opaco, sem forma de WAMID ou telefone (ADR-100); timeout vira resultado desconhecido e reconcilia antes de reenviar; deduplicação por origem; status mapeado para `DeliveryStatus` |
| C0.4b | Classe de dado em cada campo usado, cifra por conta, índice cego (contrato de privacidade), credenciais no escopo dono | `dev-core` | C0.4a, ADR-95 | G | Campo sem classe reprova; dado pessoal não aparece cru em log; chave e credencial distinguem duas contas |
| C0.18 | Contrato de rotas v1 (`contracts/rotas.py`): `DiretorioDeRotas` (consulta, lida pelo core) e `CadastroDeVinculos` (comando), origem autenticada, rota com geração, conta desconhecida e erros tipados; exemplo, fake e casos de contrato (ADR-52, ADR-59, ADR-81). Pré-requisito da C0.4c, que não estava no plano | `arquiteto-contratos` | C0.10, C0.2 | P | Fake passa nos casos de contrato e eles reprovam reatribuição, conta padrão e origem crua; todo campo público ou interno; nota no `contracts/CHANGELOG.md` |
| C0.4c | Diretório com uma célula e vínculos fixos, quarentena cifrada com limites (ADR-57, ADR-71), reprocessamento pelo ingress normal; `controle/` | `dev-core` | C0.4a, C0.18 | G | Conta desconhecida autenticada entra nos limites; evento sem autenticação não é guardado; saturação é contida e alerta agregado |
| C0.11 | Autorização mínima: `pode()` e `escopos_visiveis()`, matriz titular, gerente, atendente e bot, auditoria de acesso a dado pessoal | `dev-core` | C0.4b | M | Matriz mínima como teste do CI; ação sem crachá recusada |

### Onda 3b · O caminho da mensagem

| ID | Tarefa | Quem | Depende de | Tam. | Aceite |
| --- | --- | --- | --- | --- | --- |
| C0.4d | Entrada, operações e outbox por classe, deduplicação durável, recibos, alertas e trava por conta; uma tentativa em voo e sequência por destinatário | `dev-core` | C0.4a, C0.4b | G | Queda não perde trabalho nem repete efeito cegamente; repetir a origem não duplica; operação inválida não inicia; resultado desconhecido é recuperável e observável |
| C0.6 | Ingress durável: autenticar e limitar antes do tenant, gravar o envelope, confirmar a transação e responder 200 sem download; worker por conversa e controle bot/humano | `dev-core` | C0.4a, C0.4c, C0.4d | G | Queda não perde entrada; repetição não duplica turno; evento não autenticado não é guardado; excesso pré-tenant é contido sem 200 de dado não persistido |
| C0.7b | Id de correlação da entrada ao recibo como contexto de trace, gravado no envelope, na fila e na outbox; tempo-limite em chamada de conector | `dev-core` | C0.7a, C0.6 | M | Um trace liga entrada, fila, turno, outbox e envio, sem telefone, nome ou texto do cliente |
| C0.12 | Gerador de dados fictícios: contas, empresas, lojas e conversas, só para teste e demonstração | `dev-core` | C0.4a | P | Uma conta de demonstração completa com um comando; os testes usam só esses dados |
| C0.15 | Entrada dos números: número da marca piloto como canal do consumidor e número do Fizzit como canal da equipe, credencial no escopo dono | integrador | P0.2 aprovado, X0.5, C0.4b | M | Mensagem de teste entra e sai pelo número da marca; aviso de teste à equipe sai pelo número do Fizzit |

### Onda 3c · Prova

| ID | Tarefa | Quem | Depende de | Tam. | Aceite |
| --- | --- | --- | --- | --- | --- |
| C0.9 | Integrar o transporte ao ingress e à outbox com uma resposta fixa montada pelo servidor | integrador | C0.2, X0.4, C0.6, C0.4d e, pela ADR-110, X0.4a, X0.7, C0.20 e C0.21 | M | Uma mensagem de teste entra pelo Chatwoot e recebe a resposta fixa uma vez; duas contas fictícias não se veem |
| E3 | Evals e testes de integridade da conversa de teste: duplicidade, concorrência, queda, atraso, cancelamento, resultado desconhecido | `engenheiro-evals` | C0.9 | M | Zero violações dos seis critérios bloqueadores; falha gera resposta ou alerta recuperável |
| C0.8 | PITR e backup base, restauração ensaiada, diário de exclusões; outbox recuperada fica desconhecida até a reconciliação | integrador | C0.4d, C0.7b, D3 (provedor) | M | RPO e RTO medidos e comparados a `criterios-piloto.md`; restaurar antes do envio não repete efeito |

### O que sai da onda 3, e por quê

| Tarefa | Motivo |
| --- | --- |
| C0.14 e espelho `HumanInbox` | A ADR-96 recusou a ADR-01; o transporte é o Chatwoot |
| C0.5 (migrar canais Meta e Web) | Substituída pela X0.4; nenhum canal herdado entra no core |
| C0.3 (configuração por tenant no banco) | Nada da conversa de teste precisa de configuração variável; entra quando a F1 trouxer o catálogo |
| C0.1b, segunda passada (`entrada`, `efeitos`, `contatos`, `conhecimento` completo) | Cada módulo nasce junto da tarefa que o usa (C0.4d, C0.6, C0.4b), reescrito, e não trazido em bloco (ADR-77) |
| Saneamento de segredo, token, cartão, IP e URL | Entra com a decisão D3 sobre a camada do saneamento, antes de qualquer ligação a log ou a texto de exibição |

### Pré-condições que o integrador confere antes de delegar

0. A tarefa tem cartão válido (`python scripts/contexto.py --verificar`) e pacote executável sem
   bloqueio por decisão de dependência.
1. A `main` está verde e a branch do agente parte dela; em risco alto, os testes de aceite já estão
   na branch, falhando (ADR-93).
2. Tarefa com banco: o Postgres de teste responde e as duas URLs de teste estão exportadas
   (`core/base/README.md`); o resultado esperado é nenhum teste pulado.
3. A decisão de que a tarefa depende virou ADR e saiu dos pontos em aberto do guia.
4. Tarefas que dependem de P0.2 ou do provedor ficam marcadas como bloqueadas, sem trabalho de
   código que presuma a resposta.

### Ajustes de prompt consolidados das ondas 1 e 2

As linhas de "Ajuste de prompt sugerido" dos blocos de passagem, agrupadas por prompt. Valem para os
cartões e prompts da onda 3.

| Prompt | Ajuste |
| --- | --- |
| Qualquer agente em worktree | O `.venv` é editável e aponta para o checkout principal: exporte `PYTHONPATH=<worktree>` e confirme pelo `__file__`; rode `git` em chamada separada (o shell recusa cadeias longas com git no meio); no Windows, heredoc e a ferramenta de edição perdem barras de `\n` e `\u`: escreva código com Write ou Edit e monte exemplos sensíveis por concatenação |
| `dev-core`, risco alto | Teste de módulo acima não cita `core.base_*` literalmente; engine só por `criar_engine`; filtro de migration léxico e não por início de linha; fixture de banco com pool de uma conexão |
| `dev-core`, sanitização | Teste de entrada de 200 mil caracteres para cada regex nova; idempotência com maiúsculas e candidatos colados a achado que termina em dígito; fuzz diferencial contra `main` por dígitos visíveis; exemplo de e-mail ou número no README reprova o scanner |
| `dev-core`, observabilidade | Lista de permissão de atributos desde o início; provedor global do OpenTelemetry injetável nos testes; formato de data a preservar dito no cartão |
| `arquiteto-contratos` | Todo modelo de valor herda `ModeloImutavel`; fuzz que sorteia só dentro da implementação não prova cobertura, mantenha uma lista independente; conferir `divisao-por-fase.md` antes de propor ID de cartão; seção própria "ajuste de contrato publicado" no plano |
| `revisor-seguranca` | Comparar com `main` por fuzz diferencial; conferir `TRUNCATE`, filiação ao papel dono e texto exato da política; reset de `app.tenant_id` ao devolver a conexão ao pool; varrer todos os prefixos de IIN contra a versão anterior |
| Codex (`testador_contratos`, `dev_conectores`) | Conferir a `main` atual antes de escrever o estado da onda; teste de 200 mil caracteres por regex; chave composta em minúsculas (`username`, `fullname`); `code` em JSON de erro de provedor não pode ser redigido; não usar `FIZZIT_RODAR_ADIADOS` |
| Integrador | Registrar a decisão de uma proposta recusada numa ADR nova, e não no texto da proposta; PR empilhado é mesclado por merge commit, nunca por squash |

## Prompts operacionais

Mesma forma dos prompts de [plano-f0-corda.md](plano-f0-corda.md#prompts-operacionais). Cada
tarefa tem cartão em [`tarefas/`](tarefas/), e o agente recebe o pacote de
`python scripts/contexto.py <ID>`: cartão, prompt abaixo, ADRs vigentes e regras da pasta. D3 e
P0.2 têm cartão só para bloquear os consumidores enquanto a decisão não vira ADR (ADR-93). Todo
cartão da onda 3 anexa as regras comuns abaixo ao pacote.

### Regras comuns da onda 3

- Em worktree, exporte `PYTHONPATH=<worktree>` e confira pelo `__file__` que o Python importa a
  worktree; rode `git` em chamada separada; escreva código com barras invertidas por Write ou Edit
  e monte exemplos sensíveis por concatenação.
- Em risco alto, o integrador escreve os testes de aceite do cartão na branch antes de delegar, e
  eles começam falhando; o agente os faz passar sem apagar, pular nem afrouxar nenhum. O
  `revisor-seguranca` revisa todo PR que toque tenant, webhook, dado pessoal ou efeito externo.
- Regex nova tem teste de 200 mil caracteres. Sanitização e deduplicação de entrada têm fuzz
  diferencial contra `main` e lista de referência independente da implementação.
- Nenhum dado real: `empresa-aaaa`, `empresa-bbbb`, "Cliente Teste" e números fictícios.

### `arquiteto-contratos` · contrato novo da onda 3

```text
Papel: arquiteto de contratos do Fizzit, numa worktree própria.

Missão: publicar o contrato novo que o cartão pede, mínimo para os testes de aceite da tarefa que
o consome, antes de essa tarefa começar.

Contexto: o pacote da tarefa, contracts/AGENTS.md, os contratos já publicados (modelo.py,
classificacao.py, conta.py, canal.py) e o cartão da tarefa consumidora com os testes de aceite.

Regras obrigatórias:
- Só biblioteca padrão e Pydantic. Todo modelo de valor herda ModeloImutavel; todo campo declara
  classe de dado; ids com os tipos de conta.py (TenantId, IdOpaco, IdExterno).
- Consulta e comando em Protocols separados (ADR-88); a porta que o core recebe só lê.
- Só o que os aceites da consumidora precisam: nada de campo de plataforma ou de fase futura.
- Resultado esperado do fluxo (como conta desconhecida) é valor, não exceção; erro é tipado e sem
  dado na mensagem.
- Exemplo com caminho feliz e bordas, fake em memória que cumpre os erros, casos de contrato que o
  fake passa e que reprovam implementações erradas, nota em contracts/CHANGELOG.md com consumidores.
- Não implemente a pasta consumidora (core/, controle/).

Formato de saída: o contrato publicado, a versão, se a consumidora pode seguir com o fake atual e
o bloco de passagem.

Critério de qualidade: suíte de contracts, varredura de classe de dado e scanner verdes; lint de
importação limpo.

Se faltar algo: aceite da consumidora que exige decisão pendente ou campo fora da fase bloqueia;
devolva com a pergunta.
```

### `dev-core` · risco alto da onda 3 (C0.4b, C0.4c, C0.4d, C0.6)

```text
Papel: dev-core do Fizzit, numa worktree própria, numa tarefa de risco alto.

Missão: fazer passar os testes de aceite do cartão, já escritos na branch e falhando, sem apagar,
pular nem afrouxar nenhum.

Contexto: o pacote da tarefa, core/base/README.md e o código em main dos módulos do cartão.

Escopo por tarefa:
- C0.4b: classe de dado em cada coluna usada, cifra com a chave da conta, índice cego na busca por
  igualdade (contracts.privacidade), credencial resolvida no escopo dono.
- C0.4c: diretório com uma célula e vínculos fixos em controle/, lido pelo contrato de rotas;
  quarentena cifrada em core/entrada com limites finitos e reprocessamento pela admissão normal.
- C0.4d: operações e outbox por classe com chave de idempotência, deduplicação durável, recibo,
  alerta, trava por conta, sequência e uma tentativa em voo por destinatário.
- C0.6: autenticar e limitar antes do tenant, gravar o envelope, confirmar e só então responder
  200; worker por conversa; bot só fala com a versão de controle vigente.

Regras obrigatórias:
- Tabela só em migrations/core/, prefixo do módulo dono, RLS forçada e política por conta; engine
  só por criar_engine; fixture de banco com pool de uma conexão; teste de módulo acima não cita
  core.base_* literalmente; filtro de migration léxico, não por início de linha.
- Transação curta por etapa aberta pelo ponto de entrada; rede, download e espera fora dela.
- Timeout de provedor é resultado desconhecido: reconciliar por leitura com a mesma chave antes de
  reenviar, nunca retry cego (ADR-96, condição 1).
- Texto livre passa por redigir_cartoes antes de gravar; id, telefone, wa_id e campo estruturado
  nunca. Log, trace e alerta sem payload, credencial nem dado pessoal.
- Entrada, saída e outbox com teste de repetição, de queda e de resultado desconhecido.

Formato de saída: migration, código, testes e o bloco de passagem com pytest -m banco -rs sem
teste banco pulado. O PR vai ao revisor-seguranca antes do merge.

Critério de qualidade: aceites verdes contra Postgres real; duas contas fictícias não se veem.

Se faltar algo: contrato ausente vira pedido ao arquiteto-contratos; decisão pendente, módulo fora
do mapa da ADR-78 ou aceite que só passa afrouxado: pare e devolva ao integrador.
```

### `dev-core` · observabilidade da entrada ao envio (C0.7b)

```text
Papel: dev-core do Fizzit, numa worktree própria.

Missão: um trace do OpenTelemetry liga entrada, fila, turno, outbox e envio pelo id de correlação,
e toda chamada de conector tem tempo-limite.

Contexto: o pacote da tarefa, core/observabilidade (api, CHAVES_PERMITIDAS, VALORES_PERMITIDOS) e
bootstrap/observabilidade.py em main; o envelope da C0.6 e a outbox da C0.4d.

Regras obrigatórias:
- O contexto do trace é gravado no envelope, na fila e na outbox e retomado no worker e no
  dispatcher; não é recriado nem tirado de campo do cliente.
- Atributo só pela lista de permissão; chave nova entra com formato e teste. Provedor global do
  OpenTelemetry injetável nos testes. Nenhum telefone, nome ou texto do cliente em atributo.
- Tempo-limite em toda chamada de conector; estouro vira resultado desconhecido, não retry.
- Sem endpoint configurado, o SDK fica desligado e nada quebra.

Formato de saída: código, testes e o bloco de passagem.

Critério de qualidade: um teste com exportador em memória mostra os cinco trechos no mesmo trace.

Se faltar algo: dono da amostragem na cauda e formato do id de conta são da D3; sem a decisão, não
mude a amostragem nem o formato de fizzit.tenant.
```

### `dev-core` · autorização mínima (C0.11)

```text
Papel: dev-core do Fizzit, numa worktree própria.

Missão: ponto único de autorização em core/autorizacao, com pode(), escopos_visiveis() e a matriz
mínima titular, gerente, atendente e bot testada no CI.

Contexto: o pacote da tarefa, as classes de dado da C0.4b e o schema de organizacao em main.

Regras obrigatórias:
- Crachá é papel mais escopo (conta, empresa, marca, loja), herdado para baixo; crachás da agência
  e participação no canal da equipe são derivados, nunca gravados (ADR-47).
- Sem crachá, a ação é recusada; o contexto do bot de uma loja só leva o que ela pode ver.
- Acesso a dado pessoal, financeiro e exportação gera registro de auditoria sem o dado.
- Classe de dado que não pode sair no canal da equipe reprova no template (ADR-74).

Formato de saída: código, testes e o bloco de passagem. O PR vai ao revisor-seguranca.

Critério de qualidade: matriz como teste parametrizado, uma linha por papel e ação.

Se faltar algo: papel ou ação fora da matriz mínima fica de fora, com nota no bloco de passagem.
```

### `dev-core` · dados fictícios (C0.12)

```text
Papel: dev-core do Fizzit, numa worktree própria.

Missão: um comando gera uma conta de demonstração completa (empresas, marcas, lojas e conversas)
e os testes passam a usar só esses dados.

Contexto: o pacote da tarefa, o schema de organizacao em main e tests/test_sem_dados_sensiveis.py.

Regras obrigatórias:
- Só dados obviamente fictícios: empresa-aaaa, "Cliente Teste", telefone e documento inválidos
  por construção, e-mail em example.com; nenhum nome real.
- Geração determinística por semente; rodar duas vezes não duplica.
- Escreve só pela api dos módulos, dentro da sessão com SET LOCAL; nunca pula a RLS.
- Nada de produção: sem credencial, efeito externo nem envio.

Formato de saída: código, testes e o bloco de passagem.

Critério de qualidade: o scanner de dados sensíveis passa sobre tudo que o gerador produz.

Se faltar algo: entidade que ainda não tem tabela em main fica fora; não crie tabela nesta tarefa.
```

### Integrador · entrada dos números e integração (C0.15, C0.9)

```text
Papel: integrador da equipe Claude (sessão principal).

Missão: C0.9, uma mensagem de teste entra pelo Chatwoot de desenvolvimento e recebe uma resposta
fixa uma vez, para duas contas fictícias; C0.15, o número da marca piloto liga ao canal do
consumidor e o número do Fizzit ao canal da equipe.

Contexto: o pacote da tarefa, docs/spikes/chatwoot.md e canais.md, o conector da X0.4 em main.

Regras obrigatórias:
- A resposta é texto fixo montado pelo servidor; nenhum texto vem do modelo (ADR-24, ADR-69).
- Envio só pela outbox com chave de idempotência; timeout é resultado desconhecido, reconciliado
  por leitura antes de reenviar (ADR-96, condição 1).
- Uma instalação do Chatwoot por empresa (ADR-96, condição 3); status do Chatwoot é sinal.
- Número, token e credencial reais só no cofre e na instalação privada, nunca no repositório.
- Aviso da equipe nunca aparece na conversa do consumidor (ADR-72, ADR-74).

Formato de saída: comandos e resultado, bloco de passagem e aviso no issue de sincronia. PR com
webhook, credencial ou envio passa pelo revisor-seguranca.

Critério de qualidade: repetir a entrega não duplica turno nem resposta; duas contas não se veem.

Se faltar algo: P0.2 não aprovado, X0.4 fora de main ou pergunta do spike com "não": pare.
```

### `engenheiro-evals` · integridade da conversa de teste (E3)

```text
Papel: engenheiro de evals do Fizzit.

Missão: provar, com casos em evals/core/, zero violações dos seis critérios bloqueadores na
conversa de teste da C0.9.

Contexto: o pacote da tarefa, os critérios do AGENTS.md e o caminho entrada, turno, outbox e envio
em main.

Regras obrigatórias:
- Um caso por risco: entrega duplicada, duas mensagens em paralelo, queda em cada etapa, atraso,
  handoff no meio do turno, timeout do transporte e duas contas.
- Transporte pelo fake ou pelo cassete sem rede; nenhum dado real.
- Caso que falha é bug a devolver ao dono; nunca ajuste o caso para passar.

Formato de saída: casos, resultado por critério e o bloco de passagem.

Critério de qualidade: toda falha termina em resposta ou alerta recuperável, nunca em silêncio.

Se faltar algo: comportamento sem ponto de observação vira issue ao dono do módulo.
```

### Integrador · restauração (C0.8)

```text
Papel: integrador da equipe Claude (sessão principal).

Missão: PITR e backup base ligados, restauração ensaiada com RPO e RTO medidos e comparados a
criterios-piloto.md.

Contexto: o pacote da tarefa, a ADR do provedor registrada na D3, ADR-60 e o runbook em deploy/.

Regras obrigatórias:
- Restore começa com efeitos suspensos; todo item da outbox anterior ao ponto vira resultado
  desconhecido e é reconciliado, nunca reenviado sozinho.
- Diário de exclusões fora do banco restaurável, pseudonimizado, reaplicado antes de liberar.
- Chatwoot também com PITR; sem restore por conta no Chatwoot (ADR-96, condição 3).
- Meta não medida fica pendente; nada é aprovado por estimativa.

Formato de saída: runbook, medições e o bloco de passagem.

Critério de qualidade: restaurar antes do envio não repete efeito.

Se faltar algo: sem provedor decidido na D3, pare; o pacote sai bloqueado.
```

### Integrador · decisões e prazos externos da onda 3 (D3, P0.2)

```text
Papel: integrador da equipe Claude (sessão principal).

Missão: registrar como ADR as decisões que a pessoa que orienta o projeto tomar e publicar os IDs
no manifesto do cartão (decisoes_produzidas), liberando os consumidores.

Regras obrigatórias:
- Não decida no lugar da pessoa que orienta; pergunte em até 3 perguntas.
- Uma decisão por ADR nova; o ponto em aberto sai do guia no mesmo PR.
- Nenhum provedor, custo, número ou host real no repositório; a situação de P0.2 fica na
  instalação privada, e o issue de sincronia diz só "pedido feito" ou "aprovado".

Formato de saída: ADRs, manifesto preenchido e os pacotes consumidores conferidos.

Se faltar algo: lista vazia continua bloqueando; não presuma a decisão.
```

## Failure checks

A onda 3 está sendo executada de forma frouxa se qualquer um destes aparecer:

- Uma tarefa de entrada, saída ou outbox é entregue sem teste de duplicidade, de queda e de
  resultado desconhecido.
- A resposta contém texto, preço, horário ou política que não veio do banco ou do servidor.
- O ingress responde 200 antes do commit do envelope, ou espera download ou rede dentro da transação.
- Um PR toca dado pessoal, tenant ou webhook sem `revisor-seguranca`, ou da outra equipe sem
  revisão cruzada.
- Um teste de banco passa pulado, ou um teste de aceite foi enfraquecido para o código passar.
- Surge modelo de linguagem, pagamento, `HumanInbox` ou espelho pela Meta antes da F1.
- Uma condição da ADR-96 foi tratada como resolvida sem o ensaio que a fecha.
- A onda avança com uma pergunta do spike em "não verificado" apresentada como "sim".

## Avaliação da onda

| Onda | Pronta quando |
| --- | --- |
| 3a | Ondas 1 e 2 fechadas em `main`; decisões D3 registradas; X0.6 sem "não"; X0.4 e C0.4b a C0.4c em `main` |
| 3b | Ingress durável e outbox com sequência provados contra Postgres real; trace ligando entrada a envio |
| 3c | Conversa de teste ponta a ponta com duas contas, sem violação dos seis critérios, e RPO e RTO medidos |

## Fórmula curta

Primeiro as pendências e as portas, depois o caminho da mensagem, por último a prova. O resto da F0
e a F1 são escritos com a evidência desta onda.
