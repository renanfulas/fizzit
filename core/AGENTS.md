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

Camadas, da que depende de mais para a que depende de menos (responsabilidade de cada uma: guia
de arquitetura, seção 4): 1 `conversas`; 2 `agente`; 3 `kernel`; 4 `pagamentos`; 5 `catalogo`,
`conhecimento`, `entrada`, `envio`; 6 `midia`, `contatos`, `recursos`; 7 `efeitos`; 8
`configuracao`; 9 `autorizacao`; 10 `organizacao`; 11 `observabilidade`; 12 `base`. O `conhecimento`
nunca responde preço nem disponibilidade; o `agente` só lê.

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
  impede aplicar a proposta. Mensagens rápidas são agrupadas; isso não substitui as precondições
  do rascunho nem a serialização do controle de envio.
- Alerta que não pode se perder (critério 6) nasce na transação da transição, por
  `core.efeitos.api.registrar_alerta`, e é entregue depois do commit: reserva curta, coletor sem
  transação, conexão nem trava, confirmação curta, reentrega com o mesmo id. Coletor injetado nunca
  é chamado com transação aberta; exceção dele não desfaz a transição (issue #63, ADR-89). O
  `alertar` de `core.conversas.Turnos` ainda roda dentro da transação: a tarefa que o liga no
  `bootstrap/` passa a usar este padrão antes de ligar o worker.

## Dados e conta

- Estado operacional, filas e deduplicação: chave `(tenant_id, id)` com UUIDv7, sem partição
  temporal; índices e FKs começam por `tenant_id`. Histórico só é particionado com volume medido e
  coluna temporal nas chaves; retenção por conta e classe, em lotes; partição só sai quando nenhum
  dado nela precisa ser retido (ADR-49).
- Identificador pessoal buscado por igualdade (telefone, e-mail, documento) tem coluna cifrada e
  coluna de índice cego (`contracts.privacidade.indice_cego`), com chave de índice derivada da chave
  da conta. Texto livre (corpo de mensagem, nota, legenda) não vai a log, trace nem erro (ADR-112);
  o de entrada, cassette e provedor passa por `redigir_cartoes` antes de gravar; cartão nunca persiste.
  A redação **nunca** se aplica a id, telefone, `wa_id` ou campo estruturado de payload (redigir o
  payload inteiro perderia o `from` do cliente sem alerta, critério 6 do `AGENTS.md`). Detalhe
  (comprimento por bandeira, taxa de falso positivo): `contracts/AGENTS.md`, "Privacidade" (ADR-95).
  WAMID embute telefone e é dado pessoal: cifre o campo com a chave da conta, deduplique pelo índice cego e nunca registre o valor cru ou prefixo em log, trace, métrica ou aprendizado; use id do envelope quando possível (ADR-98).
- Toda coluna com classe de dado; dado pessoal cifrado com a chave da conta; nenhuma view sem
  `security_invoker`, view materializada sobre dado de conta ou `SECURITY DEFINER`; retenção legal
  com chave própria; busca vetorial exata por conta; cadastro variável em `JSONB` validado
  (ADR-11, ADR-37 a ADR-44).
- Cifra só por `core.base.api` (`cifrar`/`decifrar` com `associado` de tabela, linha e campo;
  `chave_do_indice` para o índice cego), calculada na aplicação: nenhum valor pessoal ou segredo em
  claro vai ao SQL, nem como parâmetro. A `api` que recebe `ChaveDaConta` chama
  `exigir_chave_da_transacao` antes de tocar nas próprias tabelas. Coluna pessoal guarda só `bytea`
  cifrado ou índice cego com classe `pessoal` (`colunas_sem_classe`, ADR-37). Chave crua nunca em
  variável local de quadro que levanta exceção, e o `bootstrap/` não liga captura de locais em
  traceback; o cofre grava a chave da conta só por
  `gravar_se_ausente`. Credencial de pagamento só na loja ou na empresa da loja, nunca na marca
  (ADR-45). Detalhe: `core/base/README.md`.
- Acesso ao banco só pela sessão que faz `SET LOCAL app.tenant_id`; sem conta, erro (ADR-18). Política
  de RLS usa `core.base_conta_atual()` em `USING` e `WITH CHECK`. Engine só por
  `core.base.api.criar_engine` (limpa a sessão ao devolver a conexão ao pool). Migration imutável
  depois de aplicada, sem controle de transação em nenhuma posição (`BEGIN`/`COMMIT`) e sem
  `BEGIN ATOMIC`: use corpo `$tag$` (`core/base/README.md`).
- Configuração vive versionada no banco. O tipo declarado no schema do pack decide o caminho:
  comportamento só vale publicado; dado operacional vale na hora, com auditoria e volta; preço novo
  vale para rascunho novo (ADR-12, ADR-22, ADR-64).
- Empresa, marca, loja e local de estoque ligados por relações; horário e fuso vêm da loja,
  catálogo e consentimento da marca (ADR-19). Toda consulta e todo contexto do modelo passam por
  `pode()` e `escopos_visiveis()`, com a matriz testada no CI (ADR-21). Revogação local é imediata; a remota exige trabalho durável, confirmação,
  reconciliação e alerta (ADR-56).

## Entrada, roteamento e mídia

- O ingress limita tamanho e taxa antes do trabalho caro, autentica a origem antes de persistir,
  deduplica por namespace autenticado, grava e responde 200 só depois do commit; excesso recebe erro
  do contrato, nunca sucesso fictício. O worker respeita a cota de turnos da conta (ADR-02, ADR-06,
  ADR-71).
- A conta sai só da cópia local dos vínculos da célula, renovada em lote, nunca de consulta por
  mensagem nem de conta padrão; jobs varrem contas; troca de vínculo bloqueia o destino antigo antes do novo; na F0 os
  vínculos são fixos (ADR-52, ADR-59).
- Sem conta conhecida: quarentena no schema `core` sob a pseudo-conta reservada da célula
  (`quarentena-<celula>`, nenhuma rota leva a ela; RLS e classe de dado de sempre), chave própria, limites finitos, retenção curta e leitura só do operador
  com auditoria. Reprocessar recifra com a chave da conta e volta pelo ingress; alertas agregados,
  logs sem payload nem credencial (ADR-57, ADR-71, ADR-97).
- Em `core/entrada` (C0.4c; fluxo, tabelas e alertas no `core/entrada/README.md`): `preparar`, sem
  transação, confere o tamanho **antes** de autenticar, autentica antes de consultar a rota ou
  guardar qualquer coisa e aplica cota por origem autenticada e por célula (recusa não consome);
  `gravar` recebe a transação da conta do `Preparado`. Deduplicação por namespace e id do evento
  **autenticado** (`EventoAutenticado`: o coberto pela credencial, nunca o alegado nem o id da Meta
  lido do corpo, ADR-96); mesmo par com conteúdo diferente dá alerta `colisao`. O id do evento fica
  só cifrado e pelo índice cego, e a deduplicação consulta todas as versões vivas do índice
  (ADR-98, issue #54). `Recusada` tem `ack=False` e nada persiste: nunca 200 para entrada não
  persistida; o interpretador do conector é a porta `contracts.interpretacao` (v1), chamada sempre
  por `blindar` (o core não confia no conector) e medida contra `TEMPO_LIMITE_DO_INTERPRETADOR`;
  falha dele dá alerta, sem cadeia de exceção com o corpo, e do erro só `resumo_para_log` pode ir
  a log (A1 e A4 do #69). Na borda, a mensagem que ele recusa vira item da quarentena **na própria
  conta** (`motivo` `interpretacao`, chave e índice cego da conta, backlog, taxa e retenção da conta
  fora do orçamento da célula, alerta durável por `registrar_alerta`) com 200 só depois do commit;
  se a cópia não persiste, 429 ou 503, nunca 200 (ADR-100); no reprocesso de item `sem_rota`, o
  mesmo, e a cópia da célula só sai depois da cópia na conta (#88); no de item `interpretacao`,
  `Recusada("interpretacao")` e a cópia fica. Quarentena sem conta: corpo só pela
  `CifraDaQuarentena`, backlog por origem e por célula, `expira_em`, descarte sem conteúdo; item
  vencido não lista nem reprocessa; a cópia só sai depois que a admissão do reprocesso confirmou. A
  `Entrada` recebe só a porta de consulta das rotas (objeto que também cadastra vínculos levanta
  `TypeError`). Nada loga: alertas só por `drenar_alertas()`, agregados, sem corpo, credencial nem id
  de evento, e os duráveis da quarentena da conta por `core.efeitos.api.registrar_alerta`.
- Mídia: a entrada não baixa nada. O áudio vira texto redigido na etapa 2 do turno, com prazo, só se o
  copiloto ia sugerir, sem guardar o arquivo; sem texto, chama o atendente, com alerta. Comprovante do
  cliente nunca muda estado de pagamento (ADR-14, ADR-55, ADR-136).
- O core decide pelas capacidades do canal, nunca pelo nome; uma identidade por canal, unidas só
  com verificação (ADR-07).

## Venda e pedido

- O kernel confirma e congela a revisão vigente por atualização condicional atômica de
  `(tenant_id, rascunho_id, revisão, estado)`, na mesma transação da operação e da outbox; edição usa
  a mesma proteção em qualquer canal; idempotência não substitui essa checagem (ADR-50, ADR-54).
  Rascunho tem preço decomposto com origem e política de pagamento por ação (ADR-09, ADR-10).
- A revisão guarda preço, origens, versões e validade. Disponibilidade, reserva, pausa, horário,
  autorização e limites são revalidados na confirmação, no aceite e na admissão de efeitos; bloqueio
  não muda preço em silêncio. Edição gera revisão nova, mostra diferenças e exige nova confirmação
  e aceite; a cobrança antiga é fechada antes da nova (ADR-69).
- Reserva por atualização condicional atômica ligada à revisão. Vencimento fecha e consulta a
  cobrança antes de liberar; pagamento tardio só avança com nova reserva e pedido ainda autorizado;
  pedido cancelado não reabre (ADR-20, ADR-51).
- Piloto: confirmação cria solicitação com reserva limitada; só o aceite autenticado da loja na
  revisão vigente libera o Pix; sem aceite no prazo ou com recusa, encerra e avisa sem cobrar; aceite
  tardio não reabre; cobrar antes do aceite segue desligado (ADR-67).
- Preparo só por `iniciar_preparo` (regra universal no `AGENTS.md` raiz, ADR-90), com chave
  `(tenant_id, pedido_id, revisão, iniciar_preparo)`, versão esperada e pagamento conferido;
  payload diferente na mesma chave é conflito.
- Estorno automático só para pagamento tardio sem recurso ou cobrança duplicada comprovada, até o
  teto da empresa; o resto tem responsável autenticado, prazo, aviso e escalonamento e só fecha com
  devolução confirmada. Bot e canal da equipe nunca estornam; estorno feito fora é reconciliado no
  provedor (ADR-63).

## Efeitos e envio

- Estado, intenção e outbox na mesma transação, antes da chamada com efeito; rede sempre fora da
  transação. Cada operação registra agregado, revisão, versão e condições, rechecados atomicamente a
  cada tentativa; cancelamento e admissão disputam a mesma versão. Timeout é resultado desconhecido
  (`LimitesDoDespacho.tempo_limite` vale em toda chamada ao provedor): reconciliar com a mesma chave, nunca recriar; sem consulta confiável, escalar antes de repetir
  (ADR-50, ADR-68).
- A outbox numera mensagens por destinatário; no máximo uma tentativa em voo por destinatário. Isso
  ordena admissão e envio, não a exibição; aviso antigo nunca autoriza preparo (ADR-79, ADR-90).
- Tomada de controle e admissão de envio usam a mesma versão. Só item `conversacional` carrega a
  versão de controle e cai na transferência, e só com agregado `conversa` (o registro recusa outro;
  o conferente composto roteia pela classe, A3 do #69); o `transacional` segue as ADR-50 e ADR-68 e aparece
  para o atendente. Timeout conversacional antigo vira alerta, nunca retry (ADR-54, ADR-58).
  Aguardando humano: só confirmação, horário e prazo do banco e respostas diretas, sem oferta; prazo
  vencido alerta (ADR-66).
- Toda mensagem de saída tem status e alternativa se crítica; fora da janela do canal, mensagem
  crítica e aviso à equipe saem por template (ADR-32, ADR-62, ADR-73).
- Canal da equipe usa o número do operador, nunca o do consumidor. Comando traz referência opaca
  assinada (conta, loja, pedido, revisão, ação, versão, destinatário, validade); autenticar callback
  e identidade, verificar a referência, abrir sessão da conta e conferir crachá antes de agir; telefone
  nunca escolhe conta (ADR-72, ADR-91).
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

- Só a API do OpenTelemetry, pelo módulo `observabilidade`; `core/base` não instrumenta. Instrumente
  só por `core.observabilidade.api.iniciar_span(nome, atributos)` (`SpanSeguro`; nunca o `Span`
  cru, `record_exception`, `add_event` nem `update_name`). Atributo só por lista de permissão
  (`api.CHAVES_PERMITIDAS`, `api.VALORES_PERMITIDOS`: chave ou valor novo entra lá, com teste); sem
  dado pessoal, data nem texto livre, e o id de conta nunca é nome de pessoa. Contexto do trace
  (`contexto_atual`, `traceparent` W3C) gravado no envelope, na fila e na outbox e retomado no
  worker e no despachante por `retomar_contexto`, nunca de campo do cliente; `usar_provedor`
  injeta o provedor nos testes; prompt ao Langfuse só mascarado (ADR-85, ADR-94). Fora
  de `core/observabilidade/` o core não importa `opentelemetry`; nem lá se importa `.sdk` ou
  `.exporter` (`core/observabilidade/tests/test_fronteira_sdk.py`).
- SDK e exportador OTLP só em `bootstrap/observabilidade.py`, ligados apenas com
  `OTEL_EXPORTER_OTLP_ENDPOINT` em `https` e sem credencial na URL (segredo só por cabeçalho do
  cofre, ADR-45); o `ProcessadorSaneador` reaplica o filtro antes de exportar. Formatos de
  atributo, exceções do mascaramento, saneador, resource e amostragem (tail sampling para guardar
  erros): guia de arquitetura, seção 2.2, "Observabilidade".
- PITR desde a F0. Restore começa com efeitos e jornadas suspensos, reconcilia no provedor, reaplica
  o diário de exclusões e reespelha o inbox a partir do core antes de liberar; item antigo da outbox
  nunca é reenviado sozinho. Teste e portabilidade não levam efeitos nem credenciais de produção
  (ADR-53, ADR-60, ADR-75).
- Meta declarada não é resultado medido (ADR-70). Pacote de contexto bloqueado não libera a tarefa (ADR-93).
- Toda regra nova com teste no mesmo commit; todo comportamento do agente com caso em `evals/core/`.
  `tests/test_core_neutrality.py` reprova nome de pack ou de cliente no core.
