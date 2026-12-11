# Pedidos para fechar a F0 e liberar a F1

Preparados em 2026-12-11, inicialmente contra `main@a08e50d`, depois de consultar o corpo vigente
de #16, #25 e #74, e atualizados após o merge de #77 em `main@0ca6b38`. São rascunhos de
encaminhamento por dono; os issues existentes continuam sendo a
fonte de status. Antes de executar, conferir o head e a situação atual para não repetir trabalho
que outra equipe integrou. Não há declaração de F0 concluída neste documento.

## O que a equipe Codex resolveu nesta passagem

- A conclusão original de X0.3 passa a constar no estado canônico, com evidência do PR #7. Ela
  é distinta da evolução de segurança X0.3b; o bloqueio #74 desta última permanece.
- R3 passa a ser dependência explícita dos cartões X0.4/X0.6, além da instrução operacional.
  O semáforo continua bloqueando mesmo depois de reconhecer X0.3. Nenhum status R3 foi criado.
- O incremento X0.3 consome pelo executor Codex os casos de `InterpretadorDeEvento` publicados
  no PR #76. Testes com dados sintéticos não equivalem a implementar o conector ou ensaiar Meta.

## Pedido 1 · scanner e encerramento das ondas 1 e 2

**Destino:** Claude · responsável pelo scanner, com revisão de segurança. Usar o issue #74,
relacionando #25 e #16; não abrir duplicata.

**Falta:** fechar os dois P1 já reproduzidos no scanner M7 e reunir as evidências de R3.

**Exemplo mínimo:** um número fora da exceção fictícia é acusado; um WAMID reconstruído de JSON
com escapes continua sendo acusado. Usar entradas sintéticas/geradas nos testes, sem gravar
identificadores reais.

**Aceite:** exceção de telefone restrita e documentada; scanner cobre a representação JSON;
regressões, CI e revisão de segurança aprovados. Depois, o dono Codex revalida X0.3b e registra
sua conclusão; o integrador registra R3 no estado canônico com evidência e atualiza #16.

**Precisão do marco R3:** o plano F0 fala em fechar o issue de sincronia das ondas 1 e 2, mas
#16 hoje acompanha também a onda 3. Registrar o encerramento das ondas 1 e 2 no corpo vigente
e o estado do marco, sem exigir fechar toda a sincronia F0 antes de construir X0.4. Se isso
exigir ajuste do plano/protocolo, fazê-lo com os donos e a revisão prevista, sem liberar pelo
silêncio ou pelo PR do cassete. Codex não considera o marco aprovado nesta passagem.

**Bloqueia:** R3 → X0.4; X0.6 também precisa de P0.2. Até a evidência, o conector não começa.

## Pedido 2 · consumir a interpretação publicada e fechar gates do core

**Destino:** Claude · `core/entrada`, `core/conversas`, `core/envio`, `core/efeitos`, integração
e revisão de segurança. Usar #46/#54/#64/#67/#69/#70/#78 e PR #77 conforme o escopo real.

**Contrato:** `InterpretadorDeEvento`/`MensagemRecebida` v1, `MensagemInvalida`, `blindar`,
`resumo_para_log`, constantes e kit já publicados pelo PR #76. Não é pedido para republicar.

**Falta e aceite por fronteira:**

| Referência | Próxima entrega | Aceite verificável |
| --- | --- | --- |
| #69 A1/A4 + PR #76/#77 | Migrar a porta provisória do core para o contrato publicado e concluir os alertas | #77 já recusa/alerta falha do interpretador. Falta conferir destino durável e medir apenas a chamada: o alerta atual inclui espera de trava e gravação (B6). Limite de 100 ms para até 256 KiB, erros sem corpo/cadeia |
| #54 + PR #77 | Reunir evidência de fechamento e condições de operação da cifra/índice | #77 já trouxe migrations e implementação em `entrada_evento`, `entrada_quarentena`, `entrada_quarentena_descarte` e `entrada_envelope`. Conferir aplicação, deduplicação na rotação e pseudo-conta, WAMID ausente de log/trace. Não reimplementar; registrar as limitações de implantação/rotação documentadas antes do uso |
| #67 | Impedir WAMID cru no recibo/id externo da outbox | Envio/reconciliação recusam sem eco antes de persistir/devolver; classificação e migration coerentes; regressões com Postgres |
| #64 | Conferir cumprimento da ADR-99 e guarda estrutural de SAVEPOINT | Aplicação só usa o ponto de salvamento oferecido por core/base; teste negativo reprova caminho fora da fronteira; ADR-99 já existe, não criar outra por repetição |
| #46 | Completar proteção da entrada e ligação operacional | Cotas e backlog por namespace/célula compartilhados entre processos, HMAC do resumo, teto HTTP antes da leitura, retenção/jobs, privilégios mínimos e consulta de rotas sem comandos |
| #69/#70 e PR #77 | Concluir integração operacional e ressalvas depois do código integrado | #77 já acrescenta recuo/falhas, vigilância e controle por classe; não repetir. Ligar alertas ao destino durável, resolver destino de mensagem venenosa e limites B1/B3/B4/B6/B7, ordem/dedup/retenção e identidade conforme os issues e README vigentes |
| #78 | Vincular reprocesso ao item da quarentena antes de ligar o job correspondente | Resultado forjado ou de outro item não apaga a cópia; recibo vincula o item; corrigir o texto de B7 conforme os alertas realmente emitidos |
| Integração operacional dos alertas #63 | Concluir ligação dos outros módulos e observação do coletor | Medir pendentes por idade e tentativas, deduplicar pelo id do alerta, alertar por outro canal se o coletor permanecer indisponível e definir retenção; o merge #72 não liga essas partes |

O estado deve distinguir código já integrado, ressalva aceita e gate ainda aberto. #77 foi
integrado em `0ca6b38`; seu README enumera os limites remanescentes. Não ligar rota/worker para produzir a
evidência desta revisão. A ligação segue C0.9, depois dos pré-requisitos.

**Consumidor Codex:** X0.4 precisa da porta real e de leitura de reconciliação com visibilidade
ensaiada. A suíte do interpretador já fornece amostras e casos de pureza/tempo; reusar pelo kit
Codex. GET vazio após timeout não prova que o envio não aconteceu.

### Pedido de contrato complementar · finalidade do índice do evento

**Destino:** Claude · arquiteto-contratos e consumidor `core/entrada`; acompanhar em #54/#46.

**Contrato:** `indice_cego` v1, enum `FinalidadeDoIndice`.

**Falta:** publicar `ID_EVENTO` com o valor `id_evento` e normalização identidade. Na base atual,
`core/entrada/infra/id_evento.py` ainda calcula HMAC provisório com essa finalidade; não há valor
correspondente no enum publicado. Não usar normalização de telefone nem redigir o id.

**Exemplo mínimo:** para chave/versão e id sintético iguais, a API publicada deve produzir
exatamente o índice atual do core. Um caractere diferente do id muda o índice. Nenhum exemplo
usa WAMID real e nenhum erro/log contém o valor.

**Aceite:** exemplos, teste de vetor independente e changelog no contrato; prova de equivalência
byte a byte ao índice provisório para versões vivas; consumidor migrado pela equipe Claude sem
quebrar deduplicação ou rotação. Codex consome o contrato publicado, sem copiar a HMAC do core.

**Bloqueia:** encerramento do adaptador provisório e comprovação do gate de deduplicação; não é
pedido para recriar as migrations já integradas em #77.

## Pedido 3 · tarefas F0 que podem avançar sem sandbox

**Destino:** Claude · integrador/dev-core, com seus cartões existentes. Criar somente issues
que ainda não existirem, depois de conferir a sincronia; manter um cenário por PR.

| Cartão | Trabalho pendente na base consultada | Aceite e dependência |
| --- | --- | --- |
| C0.11 | `core/autorizacao` ainda é esqueleto | `pode()` e `escopos_visiveis()`, matriz titular/gerente/atendente/bot, conta/loja isoladas e auditoria sem o dado; depende de C0.4b e revisão de segurança |
| C0.12 | Comando de demonstração ainda não foi implementado | Uma semente produz dados fictícios idempotentes só nas tabelas existentes; repetição não duplica; não criar import de core para CLI/bootstrap |
| C0.7b | Correlação persistida ponta a ponta ainda pendente | Trace nasce no servidor e atravessa envelope/fila/turno/outbox/envio; nenhum campo pessoal; timeout vira desconhecido. Reconciliar primeiro o estado canônico de C0.6 com #71 e suas ressalvas |
| C0.9 | Bootstrap ainda não liga entrada, turno e despacho | Depois de X0.4 e dos gates do core: resposta fixa uma vez, duas contas isoladas, tomada humana bloqueia bot e falha alerta |
| E3 | Ensaios da conversa integrada dependem de C0.9 | Duplicidade, concorrência, queda por etapa, atraso, handoff e timeout com zero violação bloqueadora; fake/cassete sem rede não substitui o ensaio externo aplicável |

Atualizar os estados Claude no mesmo PR das respectivas entregas, com evidências. Esta passagem
Codex não muda a conclusão da outra equipe nem corrige seu quadro sem a revisão dela.

## Pedido 4 · decisões externas e recuperação

**Destino:** pessoa responsável pela instalação; Claude registra D3/P0.2, integra e ensaia;
Codex executa X0.6 quando liberado.

- **P0.2:** registrar, por item, aprovação de sandbox/número de teste e acesso autorizado.
  Decisão real entra no manifesto do cartão produtor; credenciais ficam no cofre privado.
  Sem isso, X0.6 e C0.15 continuam bloqueadas. Método/resultado das perguntas 1–5/4b fica no spike;
  não verificado não aprova capacidade.
- **D3:** registrar provedor Postgres com PITR, orçamento, condições de restore e decisões de
  observabilidade/saneamento ainda aplicáveis. Não inventar cotação nem declarar decisão só por
  existir ADR-94. Rever #13/#20/#30/#38 pelos seus gates antes do uso operacional pertinente.
- **C0.8:** depois de D3 e C0.7b, produzir runbook e ensaio com RPO/RTO medidos, restore suspenso,
  reconciliação sem reenvio e diário externo de exclusões reaplicado. Incluir Chatwoot, chaves
  e mídia. Resultado agregado e anonimizado no repo; dados e custos privados ficam na instalação.

## Pedido 5 · transição à F1 após gate F0

**Destino:** Claude · integrador e arquiteto-contratos; Codex consome as portas publicadas.

1. Registrar no issue de sincronia o commit que cumpriu o gate F0, com ensaios e pendências
   resolvidas/explicitamente tratadas. Um merge isolado não aprova a fase.
2. Continuar o plano da branch `codex/f1-planejamento`, commit `fa7f1bd`, sem criar versão
   paralela: C1.0 registra o plano F1 no gerador e publica cartões com contexto completo.
3. Publicar por fatia `Catalog`/`Availability` e porta de carga; `Proposta`/pack/tools com
   escopo do servidor; saída privada e controle humano resolvidos; fatos versionados de medição.
   Cada fatia traz exemplo de consumo, fake, erro negativo, testes e changelog antes do consumidor.
4. A saída privada não está no `ChannelTransport` v1. Definir a porta sem recriar `HumanInbox`,
   sem contornar a ADR-58 e com desconhecido/reconciliação. Holdout por conversa não recebe nota.
5. Declarar decisões realmente produzidas e dependências transitivas nos cartões. Só então
   liberar X1.1–X1.5 por contrato e pasta; nada de tipos paralelos em conectores ou packs.

## Passagem de trabalho a preencher no encaminhamento

```text
Fase e tarefa: F0 · X0.3 e preparação dos pedidos de fechamento
Branch e commit: codex/f0-pureza-interpretador (base atualizada com main@0ca6b38)
Arquivos: connectors/_testing/**, cartões/quadro Codex, estado e docs da passagem
Cenário demonstrado: casos publicados executados pelo kit Codex; R3 continua bloqueando consumidores
Comandos e resultado: pytest -q -n 2 → 2677 passed, 189 skipped localmente; mypy (243 fontes), ruff, lint-imports, contexto, docs e ownership passaram
Contratos usados: InterpretadorDeEvento v1, ChannelTransport v1
Docs: MAPA e guia regenerados; pedidos preparados por dono e issue existente
Pendências: R3/#74, P0.2 e gates do core/recuperação; F1 não iniciada
Precisa da outra equipe: pedidos 1 a 5 acima, respeitando suas dependências
Ajuste de prompt sugerido: consumir o kit publicado antes de criar outro; conferir main durante trabalho paralelo
```
