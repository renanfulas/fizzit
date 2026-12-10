# core/ — dono: equipe Claude (`dev-core`)

O core não conhece segmento nem cliente. A equipe Codex não edita esta pasta. Cada regra abaixo é
obrigatória; o detalhe e o porquê estão na ADR citada. System design e "onde cada coisa entra":
[`docs/arquitetura/README.md`](../docs/arquitetura/README.md).

## Fronteiras e módulos (ADR-78, ADR-80, ADR-88)

- De fora do core, importa só `contracts/`; nunca `connectors/`, `packs/`, `learning/` ou
  `controle/`, que chegam por configuração da conta via fábricas `build_*`. Entre módulos, só a
  `api` de camada inferior; de baixo para cima, só evento de domínio pela outbox, com o assinante
  registrado no `bootstrap/`. O contrato de camadas do `pyproject.toml` e
  `tests/test_core_modulos.py` conferem.

| Camada | Módulo | Responsabilidade |
| --- | --- | --- |
| 1 | `conversas` | Worker do turno, histórico, handoff, aguardando humano |
| 2 | `agente` | Contexto e `Proposta` do modelo; só leitura |
| 3 | `kernel` | Rascunho, revisão, confirmação, aceite da loja, ações, registro de decisão |
| 4 | `pagamentos` | Cobrança, estorno, reconciliação |
| 5 | `catalogo` | Catálogo e dado operacional de venda |
| 5 | `conhecimento` | Base de conhecimento para dúvidas abertas; nunca preço nem disponibilidade |
| 5 | `entrada` | Webhooks de canal e de provedor, limites, deduplicação, roteamento, quarentena |
| 5 | `envio` | Controle bot/humano e sua versão, admissão, status de entrega, templates, canal da equipe |
| 6 | `midia` | Captura, cifra por conta, referência de mídia |
| 6 | `contatos` | Contato com uma identidade por canal, consentimento e opt-in |
| 6 | `recursos` | Estoque, agenda, reserva atômica ligada à revisão |
| 7 | `efeitos` | Outbox, operações externas, eventos de domínio, registro de uso |
| 8 | `configuracao` | Publicação de comportamento e dado operacional versionado |
| 9 | `autorizacao` | Crachás, `pode()`, `escopos_visiveis()` |
| 10 | `organizacao` | Conta, empresa, marca, loja, local de estoque |
| 11 | `observabilidade` | API do OpenTelemetry para traces, métricas e logs sanitizados |
| 12 | `base` | Sessão com `SET LOCAL`, UUIDv7, relógio UTC, cifra por conta |

- Módulos da mesma camada não se importam. Dentro do módulo: `api.py` (única coisa que outro módulo
  importa), `dominio/` (regra pura, sem banco, web, HTTP nem SDK), `servicos/` (orquestração) e
  `infra/` (SQL e clientes). Módulo simples pode ter só `api.py` e `infra/`; DDD tático completo só
  em `kernel`, `recursos`, `pagamentos`, `autorizacao` e `entrada`.
- Toda tabela do schema `core` começa com o nome do módulo dono (`core.kernel_rascunho`); nenhum
  módulo lê ou grava tabela de outro.
- O `agente` não importa módulo do core: consulta por `Protocol`s de leitura de `contracts/`
  injetados pelo `bootstrap/`, cujos adaptadores não alcançam comandos nem serviços com efeito. Ele
  nunca recebe conexão bruta, sessão de escrita ou objeto com capacidade de comando.
- Rotas HTTP, workers e tarefas agendadas ficam no `bootstrap/` e chamam só a `api`. Código herdado
  do projeto base entra já no módulo certo. Módulo novo, troca de camada ou de dono de tabela: ADR
  nova e ajuste do contrato de camadas no mesmo PR.

## Transação e turno (ADR-82, ADR-89)

- Só o ponto de entrada no `bootstrap/` abre e confirma transação, pela sessão de `core/base`;
  commit e rollback só existem em `core/base/`. A `api` que acessa dados recebe a transação da etapa
  e nunca confirma, desfaz nem abre outra; função pura, span e chamada ao modelo não recebem
  transação.
- Turno em três etapas: transação curta de reivindicação e contexto; modelo fora de qualquer
  transação, conexão ou lock; transação curta de escrita que revalida geração, versões, estado e
  autorização antes de gravar alteração e outbox. Cada tool usa transação curta só de leitura,
  fechada antes de esperar modelo ou rede.
- Turnos da mesma conversa são serializados por reivindicação lógica com prazo e geração; perdê-la
  impede aplicar a proposta. Mensagens rápidas são agrupadas. Isso não substitui as precondições do
  rascunho nem a serialização do controle de envio.

## Dados e conta

- Acesso ao banco só pela sessão que faz `SET LOCAL app.tenant_id`; sem conta, erro (ADR-18).
- Estado operacional, filas e deduplicação: chave `(tenant_id, id)` com UUIDv7, sem partição
  temporal; índices e FKs começam por `tenant_id`. Histórico só é particionado com volume medido e
  coluna temporal nas chaves; retenção por conta e classe, em lotes; partição só sai quando nenhum
  dado nela precisa ser retido (ADR-49).
- Identificador pessoal buscado por igualdade (telefone, e-mail, documento) tem coluna cifrada e
  coluna de índice cego (`contracts.privacidade.indice_cego`), com chave de índice derivada da chave
  da conta. Campo de texto livre (corpo de mensagem, nota, legenda) de entrada, log, trace,
  cassette e provedor passa por `redigir_cartoes` antes de gravar; número de cartão nunca persiste.
  Cartão é Luhn válido com comprimento da bandeira do prefixo (tabela IIN); `wa_id` brasileiro não
  é mais redigido. A redação **nunca** se aplica a id, telefone, `wa_id` ou campo estruturado de
  payload: telefone estrangeiro de 13 dígitos começando por 4, `50`, `56`-`59` ou 6 (Visa ou
  Maestro) e id numérico de 16 com prefixo de bandeira ainda passam cerca de 1 em 10 vezes, e redigir o payload inteiro perderia o `from` desse cliente sem alerta (critério 6 do
  `AGENTS.md`). Redija só o campo de texto livre (ADR-95).
- Toda coluna com classe de dado; dado pessoal cifrado com a chave da conta; nenhuma view sem
  `security_invoker`, view materializada sobre dado de conta ou `SECURITY DEFINER`; retenção legal
  com chave própria; busca vetorial exata por conta; cadastro variável em `JSONB` validado
  (ADR-11, ADR-37 a ADR-44).
- Cifra só por `core.base.api` (`cifrar`/`decifrar` com `associado` de tabela, linha e campo;
  `chave_do_indice` para o índice cego), calculada na aplicação: nenhum valor pessoal ou segredo em
  claro vai ao SQL, nem como parâmetro. A `api` que recebe `ChaveDaConta` chama
  `exigir_chave_da_transacao` antes de tocar nas próprias tabelas. Coluna pessoal guarda só `bytea`
  cifrado ou índice cego com classe `pessoal`; `colunas_sem_classe` é a varredura da ADR-37.
  Chave crua nunca em variável local de quadro que levanta exceção, e o `bootstrap/` não liga
  captura de variáveis locais em traceback. O cofre grava a chave da conta só por
  `gravar_se_ausente` (compare-and-set). Credencial de pagamento só na loja ou na empresa da loja,
  nunca na marca (ADR-45).
- Política de RLS usa `core.base_conta_atual()` em `USING` e `WITH CHECK` (a consulta sem conta
  falha). Migration sem `BEGIN`/`COMMIT` e imutável depois de aplicada (`core/base/README.md`).
- Engine só por `core.base.api.criar_engine` (limpa a sessão ao devolver a conexão ao pool).
  Migration sem controle de transação em nenhuma posição e sem `BEGIN ATOMIC` (use corpo `$tag$`).
- Configuração vive versionada no banco. O tipo declarado no schema do pack decide o caminho:
  comportamento só vale publicado; dado operacional vale na hora, com auditoria e volta; preço novo
  vale para rascunho novo (ADR-12, ADR-22, ADR-64).
- Empresa, marca, loja e local de estoque ligados por relações; horário e fuso vêm da loja,
  catálogo e consentimento da marca (ADR-19). Toda consulta e todo contexto do modelo passam por
  `pode()` e `escopos_visiveis()`, com a matriz testada no CI (ADR-21). Credenciais vêm do escopo
  dono (ADR-45). Revogação local é imediata; a remota exige trabalho durável, confirmação,
  reconciliação e alerta (ADR-56).

## Entrada, roteamento e mídia

- O ingress limita tamanho e taxa antes do trabalho caro, autentica a origem antes de persistir,
  deduplica por namespace autenticado, grava e responde 200 só depois do commit; excesso recebe erro
  do contrato, nunca sucesso fictício. O worker respeita a cota de turnos da conta (ADR-02, ADR-06,
  ADR-71).
- A conta sai só da cópia local dos vínculos da célula, renovada em lote, nunca de consulta por
  mensagem nem de conta padrão; jobs varrem contas; troca de vínculo bloqueia o destino antigo antes
  do novo; na F0 os vínculos são fixos (ADR-52, ADR-59).
- Sem conta conhecida: quarentena no schema `core` sob a pseudo-conta reservada da célula
  (`quarentena-<celula>`), chave própria, limites finitos, retenção curta e leitura só do operador
  com auditoria. Reprocessar recifra com a chave da conta e volta pelo ingress; alertas agregados,
  logs sem payload nem credencial (ADR-57, ADR-71, ADR-97).
- Em `core/entrada` (C0.4c, detalhe no `README.md` do módulo): `preparar`, sem transação, confere
  o tamanho **antes** de autenticar, autentica antes de consultar a rota ou guardar qualquer coisa e
  aplica cota por origem autenticada e por célula (recusa não consome cota); `gravar` recebe a
  transação da conta do `Preparado`. Deduplicação por namespace autenticado e id do evento
  **autenticado** (o `Autenticador` devolve `EventoAutenticado`: o id coberto pela credencial,
  nunca o alegado), nunca pelo id da Meta lido do corpo (ADR-96); o mesmo par com conteúdo
  diferente dá alerta `colisao`. Item vencido da quarentena não lista nem reprocessa. `Recusada` tem `ack=False` e nada persiste:
  nunca 200 para entrada não persistida. A quarentena mora no schema `core` sob a pseudo-conta
  reservada `quarentena-<celula>` (nenhuma rota leva a ela), com RLS e classe de dado de sempre, só
  com o corpo cifrado pela `CifraDaQuarentena` (chave da pseudo-conta), backlog por origem e por
  célula, `expira_em` e descarte com registro sem conteúdo; a cópia só sai depois que a admissão do
  reprocesso confirmou. A `Entrada` recebe só a porta de consulta das rotas: objeto que também
  cadastra vínculos levanta `TypeError`. Nada loga: alertas por `drenar_alertas()`, agregados por
  `(motivo, origem)`, sem corpo, credencial nem id de evento.
- Mídia: envelope e tarefa de captura na mesma transação curta, sem download; captura prioritária
  com prazo, cotas e idempotência, cifra por conta; o turno espera até o limite e tem alternativa.
  Comprovante do cliente nunca muda estado de pagamento (ADR-14, ADR-55).
- O core decide pelas capacidades do canal, nunca pelo nome; uma identidade por canal, unidas só
  com verificação (ADR-07).

## Venda e pedido

- O kernel confirma e congela a revisão vigente por atualização condicional atômica de
  `(tenant_id, rascunho_id, revisão, estado)`, na mesma transação da operação e da outbox; edição usa
  a mesma proteção em qualquer canal; idempotência não substitui essa checagem (ADR-50, ADR-54).
  Rascunho tem preço decomposto com origem e política de pagamento por ação (ADR-09, ADR-10).
- A revisão guarda preço, origens, versões e validade. Disponibilidade, reserva, pausa, horário,
  autorização e limites são revalidados na confirmação, no aceite e na admissão de efeitos; bloqueio
  não muda preço em silêncio. Edição gera revisão nova recalculada, mostra diferenças e exige nova
  confirmação e aceite; a cobrança antiga é fechada antes da nova (ADR-69).
- Reserva por atualização condicional atômica ligada à revisão. Vencimento fecha e consulta a
  cobrança antes de liberar; pagamento tardio só avança com nova reserva e pedido ainda autorizado;
  pedido cancelado não reabre (ADR-20, ADR-51).
- Piloto: confirmação cria solicitação com reserva limitada; só o aceite autenticado da loja na
  revisão vigente libera o Pix; sem aceite no prazo ou com recusa, encerra e avisa sem cobrar;
  aceite tardio não reabre; cobrar antes do aceite segue desligado (ADR-67).
- Preparo só por `iniciar_preparo` autenticado, com chave `(tenant_id, pedido_id, revisão,
  iniciar_preparo)` e versão esperada; o kernel revalida conta, loja, crachá, aceite, pagamento
  conferido e estado, e disputa a transição com o cancelamento na mesma versão. Aviso de pagamento
  não autoriza nada; recibo repetido devolve o estado atual; payload diferente na mesma chave é
  conflito (ADR-90).
- Estorno automático só para pagamento tardio sem recurso ou cobrança duplicada comprovada, até o
  teto da empresa; o resto tem responsável autenticado, prazo, aviso e escalonamento e só fecha com
  devolução confirmada. Bot e canal da equipe nunca estornam; estorno feito fora é reconciliado no
  provedor (ADR-63).

## Efeitos e envio

- Estado, intenção e outbox na mesma transação, antes da chamada com efeito; rede sempre fora da
  transação. Cada operação registra agregado, revisão, versão e condições, rechecados atomicamente a
  cada tentativa; cancelamento e admissão disputam a mesma versão. Timeout é resultado desconhecido:
  reconciliar com a mesma chave, nunca recriar; sem consulta confiável, escalar antes de repetir
  (ADR-50, ADR-68).
- A outbox numera mensagens por destinatário; no máximo uma tentativa em voo por destinatário. Isso
  ordena admissão e envio, não a exibição; aviso antigo nunca autoriza preparo (ADR-79, ADR-90).
- Tomada de controle e admissão de envio usam a mesma versão. Só item `conversacional` carrega a
  versão de controle e cai na transferência; o `transacional` segue as ADR-50 e ADR-68 e aparece
  para o atendente. Timeout conversacional antigo vira alerta, nunca retry (ADR-54, ADR-58).
  Aguardando humano: só confirmação, horário e prazo do banco e respostas diretas, sem oferta; prazo
  vencido alerta (ADR-66).
- Toda mensagem de saída tem status e alternativa se crítica; fora da janela do canal, mensagem
  crítica e aviso à equipe saem por template (ADR-32, ADR-62, ADR-73).
- Canal da equipe usa o número do operador, nunca o do consumidor. Comando traz referência opaca
  assinada (conta, loja, pedido, revisão, ação, versão, destinatário, validade); autenticar callback
  e identidade, verificar a referência, abrir sessão da conta e conferir crachá antes de agir.
  Telefone nunca escolhe conta (ADR-72, ADR-91).
- Mensagem à equipe sem telefone, endereço, documento nem texto livre. O link de detalhe exige
  sessão autenticada, identidade do destinatário e crachá atuais; GET de prévia não consome, POST
  autenticado consome atomicamente, recusa não queima token, resposta sem cache e token fora dos
  logs (ADR-74, ADR-92).
- Registro de uso durável e deduplicado na transação do turno; eventos de saída assinados pela
  outbox; reconciliação financeira antes do primeiro Pix (ADR-15, ADR-16).

## Modelo e agente

- Tools só leem, pelas portas de consulta; conta, loja, contato e crachá vêm do turno, nunca do
  modelo; ID devolvido é conferido contra o escopo. Tipos Pydantic, resultado curto e paginado,
  tempo-limite e teto de chamadas por turno (ADR-86, ADR-88).
- Falha, lentidão ou teto de gasto do modelo levam ao fluxo de botões e listas (ADR-04). Tabela de
  decisão lida com tempo-limite; sem resposta, variante de controle (ADR-05). Pack e conector sempre
  com tempo-limite; exceção de pack vira handoff (ADR-06). Payload de pack versionado (ADR-33).
  Registro de decisão e transcrição são dado pessoal sob a chave da conta (ADR-34).

## Operação e processo

- Só a API do OpenTelemetry, pelo módulo `observabilidade`; `core/base` não instrumenta. Contexto do
  trace gravado no envelope, na fila e na outbox; atributo sem dado pessoal; prompt ao Langfuse só
  mascarado (ADR-85).
- Instrumente só por `core.observabilidade.api.iniciar_span(nome, atributos)`, que entrega um
  `SpanSeguro` (só `definir_atributo`, `definir_atributos` e `esta_gravando`); nunca use o `Span`
  cru do OpenTelemetry, `record_exception`, `add_event` nem `update_name`. Nome do span em
  `[a-z0-9_.]`, sem dado do cliente (fora disso, `ValueError`). Atributo por lista de permissão:
  só chaves de `api.CHAVES_PERMITIDAS` (prefixo `fizzit.` e as convenções do OTel listadas), cada
  uma com formato restrito; o resto é descartado. Texto de domínio (canal, etapa, resultado,
  motivo, módulo, operação, provedor, modo, estado, `gen_ai.operation.name`) só passa se estiver
  na lista fechada da chave em `api.VALORES_PERMITIDOS`: valor novo entra lá, com teste. Id
  (`fizzit.*_id`) só como UUID canônico em minúsculas, versão 4 ou 7 e variante RFC 4122; id de
  outro formato é descartado. `fizzit.tenant` só no formato de id de conta (`[a-z0-9]` em grupos
  separados por `-`, até 64); limite: não distingue `empresa-xxxx` de nome de pessoa escrito como
  id, por isso o id de conta nunca pode ser nome de pessoa. `fizzit.pack` e `fizzit.capacidade`
  estão fora até terem lista fechada. Números: inteiro ou float com parte inteira de até 7
  dígitos, status HTTP de 100 a 599, booleano. Chave nova entra na lista com formato e teste. Como
  defesa em profundidade, texto com `@` ou oito dígitos seguidos é mascarado, data inclusive (pode
  ser nascimento: não ponha data em id, rota nem rótulo). Só há duas exceções: UUID v4/v7 em chave
  de id e, em `gen_ai.request.model`, o sufixo de data compacta do id de modelo
  (`claude-sonnet-4-5-20250929`, ano 2020 ou depois).
  Exceção grava só o tipo; `GeneratorExit` e `CancelledError` não marcam erro. Fora de
  `core/observabilidade/`, o core não importa `opentelemetry`; e nem lá o código de produção importa
  `opentelemetry.sdk` ou `opentelemetry.exporter` (teste em
  `core/observabilidade/tests/test_fronteira_sdk.py`).
- SDK e exportador OTLP só em `bootstrap/observabilidade.py` (`configurar_observabilidade`),
  ligados apenas com `OTEL_EXPORTER_OTLP_ENDPOINT` em `https` (http só em host local), sem
  credencial na URL (segredo só por cabeçalho vindo do cofre, ADR-45) e sem espaço nem caractere de
  controle (conferidos antes do `urlsplit`). O `ProcessadorSaneador` reaplica o filtro antes do
  exportador e reconstrói o escopo de instrumentação só com nome e versão validados (sem
  `schema_url` nem atributos) e o resource só com `service.name` validado. O resource é montado
  explícito, nunca por `Resource.create`, que leria `OTEL_RESOURCE_ATTRIBUTES` e detectores do
  ambiente. A amostragem na origem é só por
  razão; guardar sempre erros e turnos com efeito (ADR-85) exige tail sampling no coletor.
  Langfuse segue desligado (ADR-94).
- PITR desde a F0. Restore começa com efeitos e jornadas suspensos, reconcilia no provedor, reaplica
  o diário de exclusões e reespelha o inbox a partir do core antes de liberar; item antigo da outbox
  nunca é reenviado sozinho. Teste e portabilidade não levam efeitos nem credenciais de produção
  (ADR-53, ADR-60, ADR-75).
- Meta declarada não é resultado medido; calendário é reestimado a cada gate (ADR-70). Pacote de
  contexto bloqueado ou cartão só estruturalmente válido não libera a tarefa (ADR-93).
- Toda regra nova com teste no mesmo commit; todo comportamento do agente com caso em `evals/core/`.
  `tests/test_core_neutrality.py` reprova nome de pack ou de cliente no core.
