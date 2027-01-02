<!--
ARQUIVO: plano para destravar o fim da onda 3 da F0, no formato C.O.R.D.A.

TIPO DE DOCUMENTO:
- plano de implementação em duas frentes, complemento de plano-f0-onda3.md
- quadro de tarefas, dependências, aceite, destino das issues e prompts que os cartões de
  `docs/equipes/tarefas/` citam pelo título

AUTORIDADE:
- alta para a ordem das tarefas C0.19 a C0.23, X0.4a, X0.7 e X0.8
- subordinado a docs/decisoes.md (por quê) e a docs/arquitetura/README.md (como funciona)

DOCUMENTOS PAIS:
- [plano-f0-onda3.md](plano-f0-onda3.md)
- [divisao-por-fase.md](divisao-por-fase.md)
- [../decisoes.md](../decisoes.md) (ADR-110, ADR-111 e ADR-112)

QUANDO USAR:
- para delegar qualquer tarefa que falta até a C0.9
- para saber por que uma issue da entrada, do saneador ou do cassete foi fechada

POR QUE ELE EXISTE:
- a C0.9 esperava cinco issues de entrada e o saneador e o cassete abriam uma issue nova a cada
  correção. As duas travas têm a mesma causa: o código tentava prever tudo o que pode chegar. Este
  plano troca previsão por leitura e por não registrar o texto.
-->

# C.O.R.D.A. · F0, entrada por leitura e fim do saneador

## C · Contexto

Estado em 2026-12-22, `main@8d4d9e1`, CI verde com Postgres:

- **Pronto:** entrada durável, outbox, controle bot/humano e transporte do Chatwoot existem e têm
  teste. Nada está ligado no `bootstrap/`.
- **Falta uma peça sem dono:** ninguém implementa o autenticador nem o interpretador do Chatwoot.
- **Defeito na `main` (#194):** o transporte grava o marcador em `source_id`. O Chatwoot entende
  que a mensagem já veio do canal e não a entrega. O recibo diz `enviada` e o cliente não recebe.
- **Webhook não basta:** o Chatwoot não repete webhook de conta nem de caixa. Um aviso perdido vira
  cliente sem resposta, e o vigia atual não vê, porque só olha o que já entrou.
- **Saneador e cassete:** dez issues e três PRs abertos, nenhum consumidor em produção.

## O · Objetivo

1. Nenhuma mensagem de cliente se perde em silêncio: ou tem resposta, ou tem alerta.
2. O bot não fala por cima de um humano, fora a fresta de milissegundos aceita na ADR-110.
3. A resposta chega ao WhatsApp uma vez, e um timeout se resolve por leitura.
4. O ciclo de issues do saneador e do cassete acaba, sem perder proteção de dado pessoal.
5. A C0.9 passa a depender de uma lista curta e fechada.

## R · Riscos

| Risco | Mitigação |
| --- | --- |
| O comportamento do Chatwoot foi lido no código público (v4.20.3), não ensaiado com WhatsApp | Ensaio na X0.6 antes de produção (lista no fim deste plano); nada liga em produção antes |
| Humano responde entre a conferência e o envio | Limite aceito na ADR-110: milissegundos, uma mensagem. Pelo app do celular a fresta é maior, porque o eco demora a chegar ao Chatwoot (ADR-107); medir na X0.6 |
| Token revogado ou Chatwoot fora: a varredura para | Alerta de varredura parada por outro canal (ADR-84), com teste |
| Carga na API do Chatwoot | Uma varredura por minuto e por instalação, páginas de 25, teto de páginas por rodada; o que sobrar fica para a próxima, sem avançar a marca |
| Resposta acima do limite do cliente HTTP (64 MiB) | Listar sempre com página; não usar filtro que devolva tudo de uma vez |
| Conversa muda só por saudação automática e o cliente fica sem resposta | A conferência conta só mensagem de cliente e de humano |
| Remover o saneador deixa passar um log com texto | O teste de estrutura entra **antes** da remoção, no mesmo PR (C0.22) |

## D · Direção

### Como fica o caminho da mensagem

1. **Aviso.** O webhook do Chatwoot chega, é autenticado e só diz qual conversa olhar. O corpo não
   vira envelope.
2. **Leitura.** O Fizzit lê a última página da conversa e grava cada mensagem de cliente que ainda
   não tem. A deduplicação de hoje (`UNIQUE` por conta e índice do evento) já absorve a repetição.
3. **Varredura.** A cada minuto, lê as conversas alteradas desde a marca. A marca só avança na
   transação que grava as mensagens: se cair no meio, repete.
4. **Resposta.** O registro da resposta guarda o id da última mensagem vista.
5. **Conferência.** Antes do POST, o conector olha a conversa, que ele já consulta hoje. Se há
   mensagem nova de cliente ou de humano, recusa, nada é enviado e o core decide de novo.
6. **Segunda rede.** A lista de conversas sem resposta do próprio Chatwoot recupera o que escapou e
   alerta o que passou do prazo.

O modelo em `tests/test_modelo_entrada_por_leitura.py` percorre todas as ordens de eventos de cada
cenário. Com as cinco proteções, só sobra a fresta aceita; sem qualquer uma delas, há quebra.

### O que respeitar

- **Idempotência não muda.** Quem impede a repetição é a chave da outbox. Resposta cancelada só dá
  lugar a outra, com chave e origem novas, depois de encerrada sem envio.
- **O core não conhece o Chatwoot.** Ele lê por contrato e por capacidade declarada (ADR-07).
- **Rede fora da transação** (ADR-89): ler primeiro, gravar depois, em transação curta.
- **O telefone continua no envelope, cifrado.** O id do contato no Chatwoot é campo a mais.

### O que NÃO fazer

- Apagar a quarentena: ela serve a canal que só manda webhook.
- Reenviar porque a leitura não achou o marcador. Sem prova de ausência, alerta (ADR-108).
- Usar o status do Chatwoot para decidir quem está no controle (ADR-96, condição 4).
- Corrigir mais um caso do saneador ou do cassete: a ADR-112 remove os dois.

## A · Ações

### Frente A · Da mensagem à resposta (caminho crítico)

| ID | Tarefa | Quem | Depende de | Aceite resumido |
| --- | --- | --- | --- | --- |
| X0.4a | Tirar o marcador do `source_id` (#194) | `dev_conectores` (Codex) | — | POST sem `source_id`; timeout depois da entrega é achado pelo marcador, com uma entrega só |
| C0.19 | Contrato de leitura de conversas e campos opcionais | `arquiteto-contratos` | — | Fake e casos reprovam leitor que pula mensagem ou esconde o autor |
| X0.7 | Aviso e leitura do Chatwoot | `dev_conectores` (Codex) | C0.19, X0.4a | Passa nos casos do contrato, sem rede; confere antes do POST |
| C0.20 | Entrada por leitura no core | `dev-core` | C0.19 | Aviso perdido, repetido ou fora de ordem dá um envelope por mensagem |
| C0.21 | Conferência e nova resposta no core | `dev-core` | C0.19, C0.20 | Conversa que mudou não recebe resposta velha nem fica sem resposta |
| C0.9 | Ligar tudo no `bootstrap/` | integrador | X0.4a, X0.7, C0.20, C0.21 | Mensagem entra e recebe a resposta fixa uma vez, inclusive sem webhook |
| E3 | Evals de integridade | `engenheiro-evals` | C0.9 | Os cenários do modelo rodam contra o código real |

X0.4a e C0.19 começam já, em paralelo. Depois, X0.7 e C0.20 em paralelo. C0.21 vem depois da C0.20.
C0.19, C0.20, C0.21, X0.4a, X0.7 e C0.9 estão na `main` (PRs #196, #200, #201, #198, #206 e #212). A E3 (PR #216)
e a C0.24 (PRs #217 e #218) fecham a frente: o bot não responde mais a réplica do cliente depois do
atendente (#215).

### Frente B · Fim do ciclo do saneador (não bloqueia a C0.9)

| ID | Tarefa | Quem | Depende de | Aceite resumido |
| --- | --- | --- | --- | --- |
| C0.23 | Cartão pela forma visual (ADR-111, #116) | `arquiteto-contratos` | — | CVV e validade colados não vazam; limites aceitos têm teste que os documenta |
| C0.22 | Trava de log e remoção do saneador (ADR-112) | `dev-core` | — (ADR-112 aceita em 2026-12-22) | A trava reprova log com texto livre; suíte verde sem o saneador |
| X0.8 | Remover o cassete (ADR-112) | `testador_contratos` (Codex) | — (ADR-112 aceita em 2026-12-22) | Suíte de conectores verde só com resposta sintética |

A C0.22 está na `main` (PR #197). A C0.22 e a X0.8 não têm ordem entre si: o cassete não importa o saneador do core. O arquivo de casos
compartilhados (`contracts/examples/saneamento.py`) só é usado pelo core e sai na C0.22.

### O que o contrato acrescenta (C0.19)

Tudo opcional e compatível com o v1; o nome final é do `arquiteto-contratos`:

- **Em `MensagemRecebida`:** id do contato para responder. Hoje `remetente` traz o telefone e o
  transporte do Chatwoot exige o id do contato, então toda resposta seria recusada.
- **Em `Envio`:** id da última mensagem vista, fixado no registro da operação como os outros campos.
- **Código de recusa** "conversa mudou", definitivo: prova que nada foi enviado.
- **Capacidade declarada** de conferir antes de enviar. Canal que não confere diz isso; o core não
  presume.
- **Porta de leitura**, só consulta (ADR-88): listar conversas alteradas, listar conversas que
  esperam resposta e ler as mensagens de uma conversa. Cada mensagem traz id, horário em que foi
  escrita e autor (cliente, humano, bot ou automática).

### Cuidados que já custaram erro

1. **Horário.** O envelope usa a hora em que chegou ao Fizzit. Na leitura, vale a hora em que o
   cliente escreveu; senão mensagem antiga parece nova.
2. **Primeira varredura.** Precisa de um ponto de partida gravado. Sem ele, o bot responderia ao
   histórico inteiro. Mensagem que já tem resposta posterior de humano não é respondida.
3. **Corpo canônico.** O que se grava da mensagem lida tem só campos fixos. O Chatwoot muda outros
   campos sozinho, e o resumo diferente dispararia o alerta `colisao`.
4. **Última vista, não última tratada.** Comparar com a última tratada gera laço sem fim.
5. **Relê a página inteira.** Uma mensagem pode ficar visível depois de outra mais nova.
6. **Humano esvazia a fila.** A leitura tira dela o que ele já respondeu, e o turno em andamento
   encontra a mensagem fora da fila ao concluir: é rotina, não erro. Leia `ultima_vista` antes da
   fila; ao contrário, a resposta do humano contaria como vista.
   Ele também assume a conversa até encerrar o atendimento (C0.24; ADR-115).
7. **Releia antes de refazer.** A mensagem devolvida à fila pode já ter resposta de humano, vista por
   uma leitura anterior. A releitura volta até a última mensagem que o turno viu, não até a última
   leitura.
8. **Releia logo.** Na C0.9, leia `conversas_a_reler` depois de cada volta do despachante; a varredura
   sozinha faria o cliente esperar até um minuto.

### Destino das issues e dos PRs

Fechar é ato da pessoa que orienta o projeto, quando a tarefa da coluna entrar na `main`.

| Issue ou PR | O que acontece |
| --- | --- |
| #194 | Resolvida pela X0.4a |
| #69 | Fechada em 2026-12-23: A2 e A3 estão na `main` (6ff400f e a7abd50) |
| #46 | Para o Chatwoot, cota de entrada sem conta, leitura da quarentena, teto do corpo e cota entre processos deixam de bloquear. Ficam na C0.9: rota só de consulta, destino dos alertas, traceback sem corpo e GRANTs mínimos |
| #70 | A5 sai (a leitura deduplica pelo id da mensagem no Chatwoot); A6 e A7 entram na C0.20; A8 (retenção) antes do primeiro cliente real |
| #88 | B5 deixa de bloquear o Chatwoot; I3 (exclusão e exportação de conta) antes do primeiro cliente real |
| #94 | Fechada em 2026-12-23: o alerta `colisao` falso saiu com a C0.20, e o resto, que não bloqueia, passou para a #88 |
| #116 | A detecção é a C0.23. A mensagem fixa de segurança (`core.conversas.api.aviso_de_cartao`) e o eval dela (`evals/core/test_cartao_no_chat.py`) existem, e a C0.9 responde com o aviso. Falta a frase do pagamento vir da configuração da empresa; hoje é fixa (Pix) |
| #20, #160, #161, #162, #163, #176, #177, #178, #187, #188 | Encerradas pela C0.22 |
| #156, #164, #172, #185 e PRs #173, #174, #186 | Encerrados pela X0.8 |
| PR #184 | Independente deste plano; só espera o merge |

### Antes de produção: ensaio com WhatsApp de teste (X0.6, depende de P0.2)

Pedido à equipe Codex: acrescentar ao cartão X0.6, nesta ordem.

1. A resposta criada pela API chega ao WhatsApp, e o marcador ainda está em `content_attributes`
   depois da entrega.
2. Mensagem do cliente muda a data de alteração da conversa e a põe na lista de sem resposta.
3. Resposta de humano pelo Chatwoot e pelo app do celular aparece na conferência; medir a demora.
4. Saudação automática não conta como resposta de humano.
5. Derrubar o webhook por dez minutos: nenhuma mensagem fica sem resposta nem alerta.

Um "não" nos itens 1 a 3 reabre a ADR-110.

## Prompts operacionais

As [regras comuns da onda 3](plano-f0-onda3.md#regras-comuns-da-onda-3) valem para todos. A C0.19
usa o prompt "contrato novo da onda 3"; a C0.23, o de "ajuste de contrato publicado".

### `dev_conectores` · Chatwoot por aviso e leitura (X0.4a, X0.7)

```text
Papel: dev de conectores da equipe Codex.

Missão: X0.4a, mover o marcador do envio para `content_attributes`; X0.7, autenticar o aviso do
Chatwoot e implementar a porta de leitura do contrato da C0.19, com a conferência antes do POST.

Contexto: pacote da tarefa, issue #194 (evidência no código público do Chatwoot e aceites),
connectors/AGENTS.md, connectors/chatwoot/ e o contrato publicado.

Regras obrigatórias:
- O POST nunca leva `source_id`. O marcador continua opaco e derivado da chave de idempotência.
- O cliente falso dos testes segue o Chatwoot real: com `source_id` não entrega; depois de
  entregar, grava ali o id do canal.
- Listagem sempre paginada; resposta truncada ou acima do limite é falha de leitura, nunca lista
  vazia.
- A conferência usa a consulta da conversa que já existe antes do POST. Se a última mensagem for
  automática ou do próprio bot, leia a página antes de decidir.
- Conversa que mudou é recusa definitiva com nada enviado; falha ao conferir não é "não mudou".
- Nada de telefone, texto ou WAMID em log, trace ou erro.

Formato de saída: conector, testes sem rede, README com os limites e bloco de passagem.

Critério de qualidade: casos do contrato verdes contra o conector e o fake; ruff, mypy e
lint-imports limpos.

Se faltar algo: comportamento do Chatwoot não comprovado fica documentado como não verificado.
Campo que o contrato não oferece vira pedido de contrato, nunca atalho.
```

### `dev_conectores` · Encerramento por uma pessoa no Chatwoot (X0.9)

```text
A X0.9 entrou no PR #236. Para conferir a entrega, use os casos de leitura e os testes
sintéticos de connectors/chatwoot/tests/test_leitura.py com o contrato de contracts/leitura.py.

- Confira se o leitor devolve Encerramento na posição da atividade, inclusive entre páginas.
  Exija a frase de resolução por uma pessoa e o nome exato de alguém da equipe. A frase
  do contato não vale, mesmo com nome igual. Resolução por tempo, pelo próprio Fizzit,
  por robô ou por regra também não vale. Falha ao consultar a equipe é falha de leitura.
- Releia a conversa depois de mudar o nome de quem resolveu. Sem reconhecer o nome, o leitor
  omite o encerramento. A mensagem anterior mantém ID, autor, hora e posição.
- Simule a exclusão de uma resposta do celular. Confira se ela mantém o ID, a autoria humana
  e a posição. Compare a hora lida com e sem external_created_at. O core decide quem atende
  (ADR-115). Na P0.2, confira primeiro se o eco na caixa de WhatsApp traz external_created_at.
  Compare created_at e a hora lida antes e depois de apagar a mensagem no painel. Se houver
  hora externa, confira também se ela foi preservada (#256).

Use dados fictícios, sem rede. Não registre nomes, texto ou identificadores pessoais em logs.
```

### `dev-core` · entrada por leitura e conferência (C0.20, C0.21)

```text
Papel: dev do core da equipe Claude, numa worktree própria.

Missão: C0.20, gravar mensagens lidas do canal como envelopes, com varredura e marca durável;
C0.21, guardar a última mensagem vista na resposta e refazer a resposta quando a conversa mudou.

Contexto: pacote da tarefa, ADR-110, o modelo em tests/test_modelo_entrada_por_leitura.py (o
desenho que o código precisa cumprir), core/entrada/README.md e a seção "Cuidados que já custaram
erro" deste plano.

Regras obrigatórias:
- Reaproveite envelope, deduplicação, worker e outbox. A leitura é outra porta de entrada, não
  outro caminho até o turno.
- Rede fora da transação. A marca da varredura avança na mesma transação das mensagens.
- `recebido_em` da mensagem lida é a hora em que o cliente escreveu.
- Resposta nova só depois de a anterior estar encerrada sem envio, com chave e origem novas.
  Resultado desconhecido nunca vira resposta nova: reconcilia ou alerta (ADR-50).
- O core não cita canal pelo nome. Canal que não confere continua funcionando como hoje.
- Tabela nova com prefixo do módulo dono, tenant_id, RLS forçada e classe de dado.

Formato de saída: código, migration, testes (com marcador `banco` onde houver SQL), README do
módulo atualizado e bloco de passagem.

Critério de qualidade: cada quebra do modelo tem um teste contra Postgres real que falha sem a
proteção correspondente.

Se faltar algo: campo que o contrato não oferece bloqueia e volta ao arquiteto-contratos.
```

### `dev-core` · trava de log e remoção do saneador (C0.22)

```text
Papel: dev do core da equipe Claude, numa worktree própria.

Missão: garantir por teste de estrutura que texto livre não chega a log, trace nem erro, e então
remover o saneador de texto livre (ADR-112).

Contexto: pacote da tarefa, ADR-112, core/base/README.md, tests/test_core_modulos.py e
tests/test_architecture_guards.py.

Regras obrigatórias:
- Primeiro commit: a trava, verde na `main` atual e com casos que ela reprova. Segundo: a remoção.
- A trava lê a árvore do código, sem lista de palavras: `print`, logger e traceback fora de
  `core/observabilidade` e `cli` reprovam.
- `redigir_cartoes`, índice cego, cifra e a lista de atributos de span não mudam.
- Teste que só existia para o saneador sai junto; teste de outro assunto fica.

Formato de saída: trava, remoção, docs vivos e lista das issues que a pessoa pode fechar.

Critério de qualidade: suíte inteira verde, com os testes `banco`; nenhuma citação a `sanear_texto`
fora de decisões e changelog.

Se faltar algo: consumidor novo do saneador bloqueia a tarefa.
```

### `testador_contratos` · remoção do cassete (X0.8)

```text
Papel: testador de contratos da equipe Codex.

Missão: remover o cassete HTTP e os testes dele (ADR-112), mantendo o verificador de contrato.

Contexto: pacote da tarefa, ADR-112, connectors/_testing/ e quem o importa.

Regras obrigatórias:
- `verificar_contrato` e `verificar_interpretador` ficam como estão.
- Teste de conector que usava o cassete passa a usar resposta sintética escrita à mão, com dado
  fictício.
- O scanner do repositório e a higiene de fixtures continuam cobrindo a pasta.

Formato de saída: remoção, README do kit atualizado, docs vivos e lista dos PRs e issues que a
pessoa pode encerrar.

Critério de qualidade: suíte de connectors verde, sem rede e sem arquivo de gravação.

Se faltar algo: ensaio que dependa de gravação real bloqueia a tarefa.
```

## Failure checks

- Alguém propõe confiar só no webhook porque "nunca falhou": rode o modelo sem a varredura.
- A C0.9 volta a esperar uma issue fora da lista acima: a issue precisa dizer qual dos seis critérios
  do `AGENTS.md` ela quebra no caminho do Chatwoot.
- Aparece um disfarce novo de cartão: confira os limites aceitos da ADR-111 antes de abrir issue.
- O alerta dispara toda hora sem cliente esperando: o prazo ou o filtro de autor está errado; não
  desligue o alerta.

## Fórmula curta

O webhook avisa, a leitura confirma, a conferência segura a resposta velha e a lista de espera cobra
o que faltou. O texto do cliente não vai para o log, então não precisa ser limpo.
