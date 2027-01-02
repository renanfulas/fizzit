# Arquitetura do Fizzit

Este é o guia de arquitetura para pessoas e agentes de IA: como o sistema funciona, onde cada coisa
entra e o que não pode ser quebrado. Ele resume decisões; não as cria.

- **Ordem de precedência.** Em conflito, vale a ADR mais recente em [`../decisoes.md`](../decisoes.md),
  depois este guia, depois o resto. Se achar um conflito, corrija este guia no mesmo PR.
- **Blocos gerados.** As camadas do core e as regras de importação abaixo saem do `pyproject.toml`
  e dos docstrings dos módulos (`python scripts/check_docs.py --write`). Não edite à mão.
- **O que existe hoje** está em [`../MAPA.md`](../MAPA.md); **por que é assim**, em
  [`../decisoes.md`](../decisoes.md). Este guia responde **como funciona e onde entra**.

## 1. Regras que não se quebram

Toda mudança respeita estas regras. Cada uma tem a decisão de origem e uma verificação ou ensaio.

1. O modelo só propõe: devolve IDs e intenções numa `Proposta`, e suas tools só leem, com escopo
   dado pelo servidor. O kernel decide e executa, e o servidor monta todo texto com preço, horário,
   prazo ou política. O agente recebe portas de consulta de `contracts/`, injetadas pelo
   `bootstrap/`, sem importar fachadas concretas que também escrevem (ADR-24, ADR-69, ADR-86, ADR-88).
2. Nenhuma ação executa sem a confirmação da revisão vigente do rascunho, feita por atualização
   condicional atômica, em qualquer canal (ADR-54, ADR-67).
3. A conta (`tenant_id`) é a fronteira: toda tabela de dados de conta tem `tenant_id`, RLS forçada
   e acesso só por sessão com `SET LOCAL app.tenant_id` (ADR-18, ADR-42, ADR-49).
4. Efeito externo só pela outbox: estado, intenção e chave de idempotência na mesma transação;
   timeout é resultado desconhecido, consultado antes de repetir (ADR-50, ADR-68).
5. Webhook é aviso, não verdade: grava, responde depois do commit e consulta o provedor antes de
   mudar estado (ADR-02, ADR-55, ADR-71).
6. Dinheiro é `int` em centavos com moeda e vai direto para a empresa da loja; o Fizzit não recebe,
   não segura e não divide (ADR-09, ADR-25, ADR-63).
7. Todo campo declara uma classe de dado; dado pessoal é cifrado com a chave da conta e nunca vai cru
   para log, trace ou evento de aprendizado. Busca por igualdade usa índice cego com chave por conta,
   e número de cartão (Luhn) nunca é gravado nem logado; o WAMID também é dado pessoal (ADR-11, ADR-37, ADR-74, ADR-95, ADR-98).
8. O bot não fala enquanto um humano tem a conversa: a tomada e a admissão de envio usam a mesma
   versão de controle (ADR-54, ADR-58, ADR-66).
9. O core não conhece segmento nem canal: nada de `if pack`, `if tenant` ou `if canal`; o core lê
   capacidades declaradas (ADR-07, ADR-17).
10. Dependências seguem a tabela de pastas e as camadas do core; quem precisa de algo que o contrato
    não oferece pede um contrato novo (ADR-78).
11. Modelo e rede nunca aguardam dentro de transação de banco: contexto, consultas e aplicação da
    proposta têm transações curtas distintas, com revalidação na escrita (ADR-89).
12. Aviso de pagamento é notificação. Iniciar preparo exige ação autenticada e idempotente que
    confira revisão, versão e estado atuais, pagamento e aceite; compete atomicamente com o
    cancelamento. Recibo anterior não vira autorização atual (ADR-90).
13. Canal compartilhado e link não autorizam: conta vem de referência assinada verificada;
    identidade, crachá e escopo se conferem antes de agir ou exibir (ADR-91, ADR-92; exceção: ADR-136).

## 2. System design

### 2.1 Contexto

```mermaid
flowchart LR
  consumidor([Consumidor]) <--> canal[Provedores de canal<br/>WhatsApp, site, API genérica]
  equipe([Equipe da loja]) <--> canal
  atendente([Atendente]) <--> inbox[Inbox humano<br/>Chatwoot, decisão do spike]
  canal <--> fizzit[Instalação do Fizzit]
  inbox <--> fizzit
  fizzit <--> pagamento[Pagamento<br/>Mercado Pago]
  fizzit <--> entrega[Entrega<br/>Uber Direct ou iFood]
  fizzit <--> llm[Provedor de LLM]
  fizzit <--> planilha[Planilha de catálogo]
  fizzit --> sistemas[Sistemas da loja<br/>eventos assinados]
```

- O consumidor fala com o número da marca, que pertence à empresa dona; a equipe da loja recebe
  avisos pelo número do operador da instalação (ADR-72).
- O número do operador atende várias contas e não escolhe o tenant de um comando. O servidor
  verifica a referência assinada e a identidade autenticada, resolve a conta, abre sua sessão e
  confere crachá/escopo atuais antes de acessar o pedido ou executar a ação (ADR-91).
- O dinheiro vai do consumidor direto para a empresa da loja, pelo provedor dela (ADR-25, ADR-45).
- Integrações de cliente usam os eventos de saída assinados (ADR-16).

### 2.2 Contêineres e processos

```mermaid
flowchart TB
  subgraph celula[Célula]
    web[api-web<br/>webhooks e API]
    turno[worker de turno]
    outbox[dispatcher da outbox]
    agendador[agendador de tarefas]
    db[(Postgres da célula<br/>dados das contas com RLS,<br/>entrada, filas e outbox)]
  end
  controle[(Plano de controle, código em controle/<br/>contas, células, vínculos de canal)]
  quarentena[(Quarentena de entrada<br/>schema core, pseudo-conta da célula,<br/>chave própria)]
  objetos[(Armazenamento de objetos<br/>diário de exclusões,<br/>arquivo do log)]
  cofre[(Cofre<br/>chaves mestras e credenciais)]
  inbox[Chatwoot<br/>com Postgres e Redis próprios]
  otel[Backend OTLP do operador<br/>traces e métricas técnicos]
  langfuse[Langfuse<br/>spans do agente e do modelo]

  web -->|grava envelope e tarefa| db
  web -->|sem rota válida| quarentena
  web -.->|cópia local das rotas,<br/>renovada em lote| controle
  turno --> db
  outbox --> db
  agendador --> db
  outbox -->|envio, cobrança, despacho,<br/>espelho, eventos| externos[Provedores externos]
  turno -->|áudio, transcrição e modelo| externos
  web & turno & outbox --> cofre
  web & turno & outbox & agendador -->|OpenTelemetry| otel
  turno -->|spans do modelo, mascarados| langfuse
  outbox --> inbox
```

| Processo | Faz | Escala por | Estado |
| --- | --- | --- | --- |
| `api-web` | Recebe webhooks de canal e de provedor, autentica, limita, deduplica, grava e responde depois do commit; serve a API | Réplicas sem estado | Nenhum além do banco |
| Worker de turno | Reivindica e lê contexto em transação curta; fora dela, baixa e transcreve o áudio, com prazo e sem guardar o arquivo (ADR-138), e chama o agente; aplica a proposta em nova transação com revalidação | Réplicas; vários turnos do copiloto por conta ao mesmo tempo, com teto (ADR-134) | Fila no Postgres; nenhum lock ou conexão retidos durante o modelo |
| Dispatcher da outbox | Admite tentativas, confere precondições e versão de controle, chama o provedor com chave de idempotência, reconcilia; uma tentativa em voo por destinatário (ADR-79) | Réplicas com reivindicação com prazo | Outbox e operações |
| Agendador | Vencimento de reserva e Pix, reconciliação, retenção, renovação das rotas, jornadas, leitura da planilha do catálogo | Uma instância ativa por tarefa | Tarefas agendadas no banco |

- Todos os processos são papéis do mesmo pacote, montados pelo `bootstrap/` e iniciados pela CLI.
  Rotas HTTP e workers chamam a `api` dos módulos do core (ADR-78); as tools do agente recebem só
  Protocols de consulta de `contracts/`, ligados a adaptadores de leitura pelo `bootstrap/` (ADR-88).
- A fila é o próprio Postgres da célula (proposta do plano: `SKIP LOCKED`); não há Redis nem fila
  externa no Fizzit. O Chatwoot traz o próprio Redis e Postgres.
- Bancos: core, plano de controle e Chatwoot são bancos lógicos separados, com PITR. A topologia
  (mesmo serviço gerenciado ou instalações separadas) é escolhida na C0.13 (ADR-65, ADR-70).
- Observabilidade: o código usa só a API do OpenTelemetry; o `bootstrap/` liga SDK, exportador OTLP e
  amostragem e um `ProcessadorSaneador` que reaplica a lista de permissão antes de exportar; o endpoint
  exige https fora de localhost. A amostragem do SDK é por razão: guardar sempre erros e turnos com
  efeito exige tail sampling no coletor; no piloto a amostragem é 100% e o coletor entra antes de escalar (ADR-104). O contexto do trace viaja gravado no envelope, na fila e na outbox, e é o id de
  correlação. Spans do agente e do modelo vão para o Langfuse, com conteúdo mascarado só quando a
  conta permite (ADR-06, ADR-85).
  Regras de código do core para a observabilidade (detalhe movido de `core/AGENTS.md`; teste
  em `core/observabilidade/tests/`):
  - Texto livre não sai do código para log, trace nem mensagem de erro: registra-se o id (ADR-112).
    A trava é `tests/test_trava_de_log.py`, que lê a árvore do código de produção e reprova log,
    `print`, traceback e o conteúdo de exceção; o que ela não vê está no docstring dela. Não há
    saneador de texto livre.
  - Tempo e tokens de cada chamada ao modelo saem também numa linha do log do atendimento, sem
    conteúdo, para medir latência e custo sem coletor ([`bootstrap/README.md`](../../bootstrap/README.md)).
  - Instrumente só por `core.observabilidade.api.iniciar_span(nome, atributos)`, que entrega um
    `SpanSeguro` (só `definir_atributo`, `definir_atributos` e `esta_gravando`); nunca o `Span` cru
    do OpenTelemetry, `record_exception`, `add_event` nem `update_name`. Nome do span em
    `[a-z0-9_.]`, sem dado do cliente (fora disso, `ValueError`).
  - Atributo por lista de permissão: só chaves de `api.CHAVES_PERMITIDAS` (prefixo `fizzit.` e as
    convenções do OTel listadas), cada uma com formato restrito; o resto é descartado. Texto de
    domínio (canal, etapa, resultado, motivo, módulo, operação, provedor, modo, estado,
    `gen_ai.operation.name`) só passa se estiver na lista fechada da chave em
    `api.VALORES_PERMITIDOS`: valor novo entra lá, com teste. Id (`fizzit.*_id`) só como UUID
    canônico em minúsculas, versão 4 ou 7 e variante RFC 4122. `fizzit.tenant` só com o id de
    conta da ADR-105 (aleatório, com verificador) ou `quarentena-<celula>`.
    `fizzit.pack` e `fizzit.capacidade` estão fora até terem lista fechada. Números: inteiro ou
    float com parte inteira de até 7 dígitos, status HTTP de 100 a 599, booleano. Chave nova entra
    na lista com formato e teste.
  - Defesa em profundidade: texto com `@` ou oito dígitos seguidos é mascarado, data inclusive
    (pode ser nascimento: não ponha data em id, rota nem rótulo). Só há duas exceções: UUID v4/v7
    em chave de id e, em `gen_ai.request.model`, o sufixo de data compacta do id de modelo
    (`claude-sonnet-4-5-20250929`, ano 2020 ou depois). Exceção grava só o tipo; `GeneratorExit` e
    `CancelledError` não marcam erro. Nem em `core/observabilidade/` o código de produção importa
    `opentelemetry.sdk` ou `opentelemetry.exporter` (`test_fronteira_sdk.py`).
  - SDK e exportador OTLP só em `bootstrap/observabilidade.py` (`configurar_observabilidade`),
    ligados apenas com `OTEL_EXPORTER_OTLP_ENDPOINT` em `https` (http só em host local), sem
    credencial na URL (segredo só por cabeçalho vindo do cofre, ADR-45) e sem espaço nem caractere
    de controle (conferidos antes do `urlsplit`). O `ProcessadorSaneador` reaplica o filtro antes
    do exportador e reconstrói o escopo de instrumentação só com nome e versão validados (sem
    `schema_url` nem atributos) e o resource só com `service.name` validado. O resource é montado
    explícito, nunca por `Resource.create`, que leria `OTEL_RESOURCE_ATTRIBUTES` e detectores do
    ambiente. A amostragem na origem é só por razão; guardar sempre erros e turnos com efeito
    (ADR-85) exige tail sampling no coletor; no piloto a amostragem é 100% (ADR-104). Langfuse segue
    desligado (ADR-94).

### 2.3 Mensagem de entrada até a resposta

```mermaid
sequenceDiagram
  autonumber
  participant P as Provedor do canal
  participant E as entrada (api-web)
  participant DB as Postgres da célula
  participant W as worker de turno
  participant A as agente
  participant Q as porta de consulta
  participant K as kernel
  participant O as dispatcher da outbox
  P->>E: webhook assinado
  E->>E: autentica, limita e resolve a conta pela rota local
  E->>DB: grava envelope e tarefa de captura, com deduplicação
  E-->>P: 200 depois do commit
  W->>DB: T1 curta: reivindicação durável e leitura de contexto, escopo e versões
  DB-->>W: commit de T1, sem conexão ou lock retidos
  W->>A: contexto imutável, filtrado pelos crachás, sem transação
  opt tool de leitura
    A->>Q: consulta tipada com escopo do servidor
    Q->>DB: transação curta somente leitura
    DB-->>Q: dados estruturados e transação encerrada
    Q-->>A: resultado limitado e tipado
  end
  A-->>W: Proposta com IDs e intenções
  W->>K: T2 curta: aplica proposta com versões esperadas
  K->>DB: revalida estado, revisão e autorização; grava alteração e outbox
  DB-->>W: commit de T2 ou conflito sem efeito
  O->>DB: reivindica a tentativa e confere precondições e controle
  O->>P: envia com chave de idempotência
  P-->>E: status de entrega
```

Sem conta conhecida ou com rota vencida, o envelope vai para a quarentena, no schema `core` sob a
pseudo-conta reservada `quarentena-<celula>`, cifrado e com prazo curto (ADR-57, ADR-71, ADR-97). Se o
modelo falhar, estiver lento ou o teto de gasto acabar, o turno segue por botões e listas (ADR-04).
No Chatwoot, o webhook só avisa (ADR-110): o Fizzit lê a conversa
pela API, e a mensagem lida é que vira envelope. Uma varredura por minuto cobre aviso perdido, e a
lista de conversas sem resposta do Chatwoot recupera e alerta o que escapou. Antes de enviar, o
conector confere se a conversa mudou; se mudou, nada sai, as mensagens voltam à fila, a conversa é
relida e o core decide de novo. Há uma resposta por vez em cada conversa, com limite de refeitas e
alerta. Tudo isso já está ligado em `bootstrap/atendimento`, por enquanto com uma resposta fixa do
servidor no lugar do modelo e só em ambiente de desenvolvimento (C0.9;
[`bootstrap/README.md`](../../bootstrap/README.md)).
Durante o turno, o agente consulta tools só de leitura; conta, loja e crachá vêm do servidor, e
todo ID que o modelo devolve é conferido contra esse escopo (ADR-86).
As consultas usam portas segregadas e transações curtas somente leitura. O modelo não recebe uma
sessão de banco; mudança de versão enquanto ele responde é revalidada na T2, sem aplicar proposta
antiga silenciosamente (ADR-88, ADR-89). O agente e essas etapas estão ligados ao atendimento, com
a sugestão em nota privada, só nos canais em que o arquivo de contas o pede (C1.7, C1.9;
[`bootstrap/README.md`](../../bootstrap/README.md)). Nota que sai pública para as notas do canal
até uma pessoa conferir (ADR-125).
O dispatcher ordena a submissão por destinatário, mas aceite pelo provedor não prova ordem de
entrega ou de visualização. Um envio com resultado desconhecido pode chegar depois do próximo,
inclusive após o prazo de reconciliação (ADR-79, ADR-90). A interface mostra o estado atual.
Só o ponto de entrada abre e confirma cada transação; APIs que acessam banco recebem a transação
daquela etapa. Orquestração do modelo ocorre fora delas (ADR-82, ADR-89).

### 2.4 Pedido pago no piloto

```mermaid
sequenceDiagram
  autonumber
  actor C as Consumidor
  participant F as Fizzit
  actor L as Equipe da loja
  participant MP as Mercado Pago
  F->>C: resumo e link da página da loja
  C->>F: abre o link e toca Confirmar pedido na revisão exibida
  F->>F: congela a revisão e reserva com prazo, de forma atômica
  F->>L: template de novo pedido pelo número do operador
  L->>F: toca aceitar
  F->>L: aguardando pagamento, não prepare
  F->>MP: cria a cobrança Pix pela outbox
  F->>C: Pix na página, com valor vindo do banco, e aviso na conversa
  MP-->>F: aviso de pagamento
  F->>MP: consulta o pagamento
  F->>L: pagamento confirmado, botão Iniciar preparo
  L->>F: inicia preparo com revisão e versão esperadas
  F->>F: autentica, autoriza e disputa estado atual com cancelamento
  F->>L: resultado da ação e estado atual do pedido
  F->>C: pedido confirmado
  Note over F,L: Sem aceite no prazo: lembrete, segundo contato, alerta e aviso ao cliente; nada é cobrado
  Note over F,MP: Pix vencido: fecha e consulta a cobrança antes de liberar a reserva
```

Decisões do fluxo: ADR-51, ADR-62, ADR-63, ADR-67, ADR-69, ADR-73, ADR-90, ADR-91,
ADR-122, ADR-136. Estados, ações e quem pode cada uma estão em `contracts/pedido.py`.

O link serve só para conferir e pagar; o pedido se monta na conversa. Como ele pode ser
encaminhado, a página não mostra nome, telefone nem endereço, e abri-la não confirma nem cobra. O
cartão vem depois do Pix, sempre na página do provedor (ADR-136). O padrão é o Mercado Pago, e a
empresa pode escolher outro por configuração (ADR-137). A página da loja roda em processo separado do
atendimento, e as defesas obrigatórias estão em
[`plano-f2-corda.md`](../equipes/plano-f2-corda.md). Do fluxo existem o pedido, a reserva, a
cobrança e o link, em `core/kernel`, `core/recursos` e `core/pagamentos`, e a página, em
`bootstrap/pagina`. Nada está ligado: faltam a montagem no atendimento e o conector do provedor.

O aviso de pagamento, mesmo recebido uma vez só, pode estar atrasado. A equipe inicia o preparo
somente após a ação no servidor: ela exige identidade/crachá válidos, revisão e versão de estado
esperadas, pedido ainda apto, aceite vigente e pagamento verificado. A transição usa a mesma
fronteira atômica do cancelamento. Se cancelar vencer, iniciar é recusado; se iniciar vencer,
cancelar segue o fluxo de pedido em preparo. Repetição usa a mesma chave de idempotência e retorna
o recibo histórico acompanhado do estado atual, sem nova execução nem nova autorização (ADR-90).

No canal da equipe, a referência assinada de comando contém conta, loja, pedido, revisão, ação,
versão esperada do estado e validade, vinculada à identidade autenticada a quem se destina. Depois de verificar assinatura,
validade e vínculo, o servidor resolve a conta, aplica `SET LOCAL` e consulta o crachá/escopo atuais
antes da operação. Não infere a loja pelo número compartilhado ou por texto livre; comando ambíguo
pede contexto (ADR-91).

Links para dados pessoais exigem sessão autenticada da identidade destinatária e revalidação do
crachá e do escopo na conta antes de consumir o token e mostrar dados. GET de prévia não consome o
token; o consumo é ação autenticada por POST. Encaminhamento, revogação e acesso de outra loja são
negados sem exibir dados. `Cache-Control: no-store` e redação de URLs em logs e traces reduzem retenção e vazamento;
não impedem cópia ou captura pelo destinatário autorizado (ADR-92).

### 2.5 Falhas e o que o sistema faz

| Falha | Comportamento | Decisão |
| --- | --- | --- |
| Webhook repetido ou fora de ordem | Deduplica pela origem; estado do provedor só avança | ADR-02, ADR-71 |
| Webhook do Chatwoot perdido | A varredura lê a conversa; passado o prazo sem resposta, alerta | ADR-110 |
| Varredura parada (credencial recusada, Chatwoot fora) | Marca não avança; alerta fora do WhatsApp; retoma de onde parou | ADR-84, ADR-110 |
| Configuração aponta para outra caixa do Chatwoot | A vigia compara o nome da caixa com o declarado na conta e alerta `caixa_divergente`, ou `caixa_nao_conferida` se não consegue lê-lo por 5 min; o atendimento segue na caixa configurada | ADR-84, ADR-110 |
| Cliente ou humano escreve antes de a resposta sair | Conferência recusa sem enviar; o core relê e decide de novo, até o limite; depois, alerta | ADR-110 |
| Relógio do Chatwoot adiantado | A resposta pode ser recusada como fora da janela; alerta `relogio_adiantado` | ADR-110 |
| Queda entre gravar e chamar o provedor | A outbox retoma a operação com a mesma chave | ADR-50 |
| Timeout depois de chamar o provedor | Resultado desconhecido; consulta antes de repetir; alerta se não der | ADR-50 |
| Envio que o sistema desistiu de tentar | Escalado com alerta; só o gerente reenvia ou descarta, com auditoria | ADR-131 |
| Canal recusa depois do recibo (Chatwoot `failed`) | O core relê o status de cada envio; falha ou leitura que não fecha no prazo alerta, sem reenvio. | ADR-116 |
| Endereço do pedido não chega depois da confirmação | O pedido segue confirmado; alerta `destino_nao_entregue` para a loja conferir (a entrega do alerta vem na C2.8) | ADR-136, ADR-140 |
| Contagem de estoque menor que o já reservado | O aceite é negado, com alerta, até a equipe recusar algum pedido; no preparo, o primeiro leva | ADR-69, ADR-140 |
| Pedido pago com a loja fechada ou o item pausado | O preparo não começa, com alerta para a loja (a entrega vem na C2.8) | ADR-69, ADR-140 |
| Carga de catálogo com linha inválida ou versão esperada antiga | Nada é publicado; a versão anterior segue valendo inteira | ADR-64, ADR-120 |
| Candidata do copiloto reprovada, modelo sem resposta ou simulação sem aprovação | Nada é publicado; vale a versão anterior, se houver | ADR-22, ADR-139 |
| Modelo fora, lento ou sem orçamento | Modo sem LLM por botões e listas | ADR-04 |
| Rota vencida ou conta desconhecida | Quarentena cifrada com limites e alerta | ADR-57, ADR-59, ADR-71 |
| Áudio sem transcrição no prazo | ACK não espera; o turno chama o atendente, com alerta | ADR-55, ADR-138 |
| Humano assume com envio em trânsito | Mensagens conversacionais antigas caem; efeitos válidos seguem | ADR-54, ADR-58, ADR-68 |
| Humano escreve no canal | O bot se cala na conversa; só volta quando uma pessoa encerra o atendimento. Cada mensagem dele e cada encerramento valem uma vez: registro que o provedor deixa de mostrar não faz o anterior valer de novo | ADR-115 |
| Ninguém assume a conversa | Aguardando humano com prazo e alerta | ADR-66 |
| Loja não aceita no prazo | Escalona, avisa o cliente e encerra sem cobrança | ADR-62, ADR-67 |
| Reserva vence com a cobrança aberta ou sem resposta | O recurso continua preso até a consulta ao provedor provar que ela fechou; a própria tabela recusa soltar | ADR-51 |
| Pix pago depois de o pedido encerrar | A varredura acha; o pedido não reabre. Vencido e sem recurso: devolve até o teto. O resto vai a uma pessoa | ADR-51, ADR-63, ADR-122 |
| Cobrança sem resposta do provedor | Busca pela chave antes de emitir outra; sem solução no prazo, encerra com alerta, aviso ao cliente e responsável, e segue lendo | ADR-51, ADR-123 |
| Banco e provedor discordam do dinheiro | A conferência diária abre exceção com alerta, nos dois sentidos; lista incompleta não conta como conferida | ADR-123 |
| Conta restaurada com cobranças | Não cobra nem devolve até ler a lista do provedor e uma pessoa resolver cada cobrança sem par | ADR-53, ADR-123 |
| Banco perdido | PITR, banco que voltou no tempo não envia (marca guardada fora dele), restore suspenso (efeitos travados), outbox restaurada em resultado desconhecido (lida no provedor, nunca reenviada sozinha), diário de exclusões reaplicado antes de liberar e reespelhamento; runbook em `deploy/restauracao/`, RPO e RTO pendentes até a instância da ADR-101 | ADR-53, ADR-60, ADR-75, ADR-101, ADR-118 |
| Mensagem anterior sem resposta do provedor | Segura só aquele destinatário até o prazo de reconciliação; depois segue com alerta | ADR-79 |
| Aviso antigo de pagamento chega após cancelamento | Aviso não autoriza preparo; ação no servidor recusa revisão/estado incompatíveis | ADR-90 |
| Iniciar preparo disputa com cancelar | Uma transição vence; repetição não reexecuta, e devolve recibo mais estado atual | ADR-90 |
| Comando do número compartilhado sem conta verificável | Não abre sessão de tenant por adivinhação; rejeita referência inválida ou pede contexto | ADR-91 |
| Link encaminhado, revogado ou aberto por outra identidade | Revalida sessão e crachá antes de consumo/exibição; nega sem expor dados | ADR-92 |
| Número do operador restringido | Ativa o número em espera; alerta ao operador fora do WhatsApp; pedido sem aceite segue o escalonamento | ADR-84 |

## 3. Pastas e fronteiras

| Pasta | Dono | Papel |
| --- | --- | --- |
| `contracts/` | claude | Portas: `Protocol`, modelos Pydantic, exemplos e fakes; só biblioteca padrão e Pydantic |
| `core/` | claude | Regra do produto, em módulos e camadas (seção 4) |
| `connectors/` | codex | Adaptadores de canal e de provedor; só importam `contracts/` |
| `packs/` | codex | Comportamento de segmento; só importam `contracts/` |
| `learning/` | codex | Aprendizado fora do caminho crítico; só importa `contracts/` |
| `bootstrap/` | claude | Ponto de montagem: liga core, conectores e packs pela configuração da conta; rotas e workers |
| `cli/` | claude | Comando `fizzit`; monta pelo `bootstrap/` |
| `controle/` | claude | Plano de controle: contas, células, vínculos de canal, agência, provisionamento; só importa `contracts/` |

Regras de importação aplicadas pelo `lint-imports` no CI:

<!-- gerado:inicio regras-de-importacao -->
- contracts não importa nenhuma outra pasta do repo
- core só importa contracts
- módulos do core seguem as camadas da ADR-78
- agente consulta por portas, sem fachadas de negócio (ADR-88)
- plano de controle só importa contracts (ADR-81)
- conectores só importam contracts
- packs só importam contracts
- conectores independentes entre si
- packs independentes entre si
- kit de contrato só é importado pelos testes
- fakes de contracts só são importados pelos testes
- código de aplicação não importa suítes de teste
- aprendizado só importa contracts
- cli monta pelo bootstrap, sem importar conectores, packs ou aprendizado direto
<!-- gerado:fim regras-de-importacao -->

## 4. Módulos e camadas do core

<!-- gerado:inicio camadas -->
| Camada | Módulo | Responsabilidade (docstring do módulo) |
| --- | --- | --- |
| 1 | `core/conversas/` | Worker do turno, histórico da conversa, handoff e estado aguardando humano. |
| 2 | `core/agente/` | Monta o contexto e devolve a Proposta do modelo; só leitura, sem efeito. |
| 3 | `core/kernel/` | Rascunho, revisão, confirmação, aceite da loja, execução de ações e registro de decisão. |
| 4 | `core/pagamentos/` | Cobrança, estorno e reconciliação com o provedor de pagamento. |
| 5 | `core/catalogo/` | Catálogo e dado operacional de venda: itens, preço, esgotado e validação de carga. |
| 5 | `core/conhecimento/` | Base de conhecimento para dúvidas abertas: políticas e perguntas frequentes. Nunca responde preço nem disponibilidade. |
| 5 | `core/entrada/` | Webhook e leitura de canal: autenticação, limites, deduplicação, roteamento e quarentena. |
| 5 | `core/envio/` | Controle bot/humano e sua versão, admissão de envio, status de entrega, templates e canal da equipe. |
| 6 | `core/midia/` | Áudio do cliente em texto, no turno, com prazo (ADR-138). |
| 6 | `core/contatos/` | Contato com uma identidade por canal, consentimento e opt-in de marketing. |
| 6 | `core/recursos/` | Recursos com dono configurável (estoque, agenda) e reserva atômica ligada à revisão. |
| 7 | `core/efeitos/` | Outbox, operações externas duráveis, eventos de domínio e registro de uso. |
| 8 | `core/configuracao/` | Publicação de comportamento e dado operacional versionado, com auditoria e volta. |
| 9 | `core/autorizacao/` | Crachás, pode() e escopos_visiveis(); contexto do bot passa por aqui. |
| 10 | `core/organizacao/` | Conta, empresa, marca, loja e local de estoque, ligados por relações. |
| 11 | `core/observabilidade/` | Spans sobre a API do OpenTelemetry, entregues só como `SpanSeguro`, com atributo por lista de permissão e id de correlação (`api.iniciar_span`, `api.definir_atributo`, `api.id_correlacao_atual`, `api.contexto_atual`, `api.retomar_contexto`). O SDK, o exportador OTLP, o saneador de spans e a amostragem ficam em `bootstrap/observabilidade.py` e só ligam com endpoint configurado. Amostragem: na origem é só `ParentBased(TraceIdRatioBased(OTEL_TRACES_SAMPLER_ARG))`, com padrão 100% no piloto (ADR-104), e `OTEL_TRACES_SAMPLER` é ignorada. Guardar sempre traces com erro e turnos com efeito (ADR-85) não cabe na amostragem da origem, que decide no início do trace: exige tail sampling no coletor. |
| 12 | `core/base/` | Sessão de banco com SET LOCAL, UUIDv7, relógio UTC e cifra por conta. |
<!-- gerado:fim camadas -->

- Um módulo importa só a `api` de módulo de camada inferior. De baixo para cima, só evento de
  domínio pela outbox, com o assinante registrado no `bootstrap/` (ADR-78).
- Dentro do módulo: `api.py` (interface pública), `dominio/` (regra pura, sem banco, web, HTTP nem
  SDK de provedor), `servicos/` (orquestração e transação) e `infra/` (SQL e clientes).
- Leitura do agente usa Protocols de consulta separados dos comandos, definidos em `contracts/`
  e injetados pelo `bootstrap/`. O agente não importa a `api.py` mista de catálogo ou recursos;
  os adaptadores de consulta não executam efeitos e recebem escopo e transação somente leitura.
  A fachada `api.py` continua válida para os outros consumidores, sem exigir novos esqueletos por
  módulo (ADR-88).
- Toda tabela do schema `core` começa com o nome do módulo dono e nenhum módulo toca tabela de outro.
- Só o ponto de entrada no `bootstrap/` abre e confirma cada transação, pela sessão de `core/base/`.
  APIs com acesso ao banco recebem a transação daquela etapa e nunca confirmam, desfazem nem abrem
  outra. T1 de contexto, consultas das tools e T2 de escrita têm vidas separadas; modelo e rede
  ficam fora delas (ADR-82, ADR-89).
- `tests/test_core_modulos.py` confere pastas, `api`, domínio puro, donos de tabela e commit só em
  `core/base/`.

## 5. Onde cada coisa entra

| Se você vai... | Faça em | Leia antes |
| --- | --- | --- |
| Fazer spike de um provedor | `docs/spikes/<assunto>.md`, com sim, não ou não verificado e evidência anonimizada; código do spike fora do repositório | ADR-01, ADR-70 |
| Integrar um canal novo | `connectors/<canal>/`, pelo `ChannelTransport` | ADR-07, `connectors/AGENTS.md` |
| Atender um segmento novo | `packs/<nome>/`, declarando capacidades | ADR-03, ADR-17, ADR-121, `packs/AGENTS.md` |
| Mudar uma regra de venda | `core/kernel/` (`dominio/`), com teste e caso de eval | ADR-54, ADR-67, ADR-69, ADR-122 |
| Chamar um provedor com efeito | Operação em `core/efeitos/` e chamada no conector; um só `Despachante` por processo | ADR-50, ADR-68, ADR-123; entrega: ADR-124 |
| Mexer em estoque, agenda ou reserva | `core/recursos/` | ADR-20, ADR-51, ADR-141 |
| Mexer em cobrança ou estorno | `core/pagamentos/` | ADR-25, ADR-51, ADR-63, ADR-123 |
| Mexer na página de pagamento da loja | Processo próprio no `bootstrap/`, sem a chave da conta e sem gravar na outbox: deixa um pedido de confirmação, que o atendimento executa pela `api` de `core/kernel/`; sem dado pessoal na tela e sem número de cartão | ADR-67, ADR-92, ADR-95, ADR-136 |
| Mandar mensagem à equipe da loja | `core/envio/`, por template e com dado mínimo; comando tem referência assinada e autorização atual, e aviso não libera preparo sozinho | ADR-62, ADR-72, ADR-73, ADR-74, ADR-90, ADR-91, ADR-92 |
| Mexer no áudio do cliente | `core/midia/`, pelas portas de `contracts/`; ordem das falas em `core/conversas/` | ADR-27, ADR-138 |
| Tratar handoff ou espera por humano | `core/conversas/`, tomada pela `api` de `core/envio/` | ADR-54, ADR-66, ADR-115 |
| Receber webhook de um provedor | `core/entrada/` | ADR-02, ADR-55, ADR-71, ADR-110 |
| Guardar dado pessoal | Classe de dado, cifra por conta, em `core/contatos/` quando for do consumidor; busca por igualdade por índice cego, cartão nunca gravado, WAMID cifrado e nunca cru em log | ADR-11, ADR-37, ADR-95, ADR-98 |
| Decidir quem vê o quê | `core/autorizacao/` (`pode()`, `escopos_visiveis()`) | ADR-21, ADR-47 |
| Mudar configuração ou dado operacional | `core/configuracao/` ou `core/catalogo/` | ADR-22, ADR-64 |
| Criar tabela | `migrations/core/`, prefixo do módulo dono, RLS forçada, classe de dado | ADR-37, ADR-42, ADR-49, ADR-78 |
| Agendar tarefa recorrente | Agendador no `bootstrap/`, chamando a `api` do módulo dono | ADR-78 |
| Escrever texto com preço, horário ou política | Montado pelo servidor a partir do banco, nunca pelo modelo | ADR-24, ADR-69 |
| Criar uma tool do agente | `core/agente/`, por Protocol de consulta de `contracts/` injetado pelo `bootstrap/`; escopo do servidor, transação curta somente leitura, tipos, limite e eval | ADR-86, ADR-88, ADR-89, ADR-121 |
| Instrumentar código | `core/observabilidade/` no core; API do OpenTelemetry nos conectores | ADR-06, ADR-85 |
| Ler rota de canal ou dado do plano de controle | Contrato de rotas em `contracts/`, implementado em `controle/` | ADR-52, ADR-81 |
| Escrever teste que precisa de banco | Marcador `banco`, contra Postgres real no CI | ADR-83 |

## 6. Escala

- **Por conta:** RLS e cotas por conta (turnos, gasto de modelo, mídia) isolam uma loja barulhenta
  (ADR-06).
- **Por célula:** várias contas dividem um Postgres de célula; crescer é abrir célula nova e
  roteá-la pelo plano de controle, sem mudar o código (ADR-40, ADR-52, ADR-59).
- **Por processo:** `api-web`, worker de turno e dispatcher escalam com réplicas; o
  agendador tem uma instância ativa por tarefa.
- **Dados:** histórico só é particionado com volume medido; busca vetorial exata por conta (ADR-41,
  ADR-49).
- **Primeiros limites esperados:** conexões do Postgres da célula, latência e custo do modelo,
  limites de envio da Meta por número e o Chatwoot. As metas de latência, fila, RPO e RTO estão em
  [`../equipes/criterios-piloto.md`](../equipes/criterios-piloto.md).
- **Modelar para muitos, operar com um:** o esquema nasce multi-conta, multi-marca e multi-loja; a
  implementação segue o que o piloto pede (ADR-36, ADR-61).

## 7. Pontos em aberto

Não construa em cima destes pontos antes de a decisão sair. Ao resolver um, troque o item pela
decisão e pela ADR no mesmo PR.

O dono do canal foi decidido pela ADR-96: Chatwoot é o transporte do piloto, sem espelhamento
paralelo pela Meta e sem `HumanInbox`; a ADR-01 foi recusada e C0.14 não será executada. X0.4 e
C0.9 seguem as condições da ADR-96, incluindo reconciliação após timeout e ensaios antes de
produção. Um bloqueio residual sobre esses cartões aqui é inconsistência documental e precisa ser
corrigido antes de a situação ser considerada liberada.

O catálogo de tools do agente foi decidido pela ADR-121: `buscar_itens` e `listar_informacoes`, em
`contracts/ferramentas.py`.

| Ponto | Situação | Bloqueia |
| --- | --- | --- |
| Licença | ADR-30 proposta | Tornar o repositório público |
| Planilha e pausa pela conversa | A planilha substitui o catálogo inteiro quando muda (ADR-132); falta decidir quem vence quando a pausa da ADR-128 existir | Construir a pausa pela conversa |
| Aceite automático da loja | Toda cobrança espera o aceite de uma pessoa (ADR-136); falta decidir as condições (loja aberta, item disponível, limite de pedidos) e a devolução quando falhar | Ligar cobrança sem aceite de uma pessoa |
| Pagamento na entrega | O contrato do pedido só inicia preparo de pedido pago (ADR-122); saber da primeira loja quantos pedidos são pagos na entrega | Atender loja que recebe na entrega |
| Endereço público da página de pagamento | Decidir entre um domínio da instalação e um por loja, e quem cuida do certificado (ADR-136) | Publicar a página de pagamento |
| Apple Pay e Google Pay | Conferir com um link de teste do Mercado Pago, em iPhone e Android (ADR-137) | Prometer as carteiras a uma loja |
| Hospedagem do Langfuse | Adiada e desligada (ADR-94); decidir com custo, região e retenção antes de enviar conteúdo (ADR-85) | Envio de conteúdo de prompt ao Langfuse |
| Cassete HTTP | ADR-112 aceita: remover; teste de conector usa resposta sintética escrita à mão | X0.8; não corrigir mais casos dele |
| Cadastro lido como cartão | A ADR-114 resolve o cadastro com pontuação. Só com dígitos, na mesma mensagem, ainda sai redigido em 5% a 8% das vezes; decidir se a F1 pede um dado por mensagem | Coleta de cadastro por texto livre (F1) |

## 8. Como manter este guia

- Mudou camada, módulo ou regra de importação: rode `python scripts/check_docs.py --write`; os
  blocos gerados acompanham.
- Mudou fluxo, processo, falha ou ponto em aberto: atualize a seção escrita à mão no mesmo PR.
- `scripts/contexto.py` recorta as seções 1, 4, 5 e 7 deste guia para os pacotes de contexto dos
  agentes, preservando regras obrigatórias e decisões vigentes das dependências (ADR-93). Mantenha
  títulos e tabelas, e rode `python scripts/contexto.py --verificar` depois de mudar. Pacote sem
  regra obrigatória ou decisão requerida não libera execução; orçamento não permite truncá-las.
- `python scripts/contexto.py --situacao <ID>` mostra bloqueios do cartão e inconsistências com os
  pontos em aberto. `--github` acrescenta PRs relacionados como indícios; estados/títulos de PR
  nunca declaram uma tarefa concluída nem liberam execução. O comando valida os tipos dos campos do
  cartão e os cartões das dependências antes de aceitar seus estados canônicos; cartão inválido
  permanece bloqueado com diagnóstico.
- O registro canônico de dependências é `docs/equipes/estado-tarefas.yaml`. A equipe dona registra
  `estado: concluida` ou `estado: dispensada` com evidências; sem entrada ou evidência, o semáforo
  mantém a tarefa bloqueada. PRs e títulos não substituem esse registro. ADRs citadas diretamente
  precisam estar aceitas; na seção 7, o cartão precisa aparecer na coluna Bloqueia e uma ADR
  proposta na coluna Situação mantém o ponto aberto mesmo quando a linha também cita ADRs aceitas.
- `tests/test_arquitetura.py` reprova seção obrigatória faltando, regra sem ADR, diagrama
  malformado, pasta de código ausente e caminho de módulo que não existe. Ele e os testes de módulos rodam sempre desde a R2 (ADR-87 cumprida).
