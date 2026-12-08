# core/ — dono: equipe Claude (`dev-core`)

O core não conhece segmento nem cliente. A equipe Codex não edita esta pasta.

- De fora do core, importa só `contracts/`; entre módulos, só a `api` de camada inferior (ADR-78).
  Nunca `connectors/`, `packs/`, `learning/` ou `controle/`: o core recebe essas
  implementações por configuração do tenant, via fábricas `build_*`.

## Módulos e camadas (ADR-78)

Cada módulo é uma pasta de `core/` dona das próprias tabelas. Um módulo só importa a `api` de
módulos de camada inferior; para avisar um módulo de cima, publica evento de domínio pela outbox, e
o assinante é registrado no `bootstrap/`. A ordem vale no `pyproject.toml` (contrato de camadas) e
`tests/test_core_modulos.py` confere o resto. O system design e o guia "onde cada coisa entra"
estão em [`docs/arquitetura/README.md`](../docs/arquitetura/README.md).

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
| 6 | `recursos` | Estoque, agenda, reserva atômica ligada à revisão (camada 6 pela ADR-80) |
| 7 | `efeitos` | Outbox, operações externas, eventos de domínio, registro de uso |
| 8 | `configuracao` | Publicação de comportamento e dado operacional versionado |
| 9 | `autorizacao` | Crachás, `pode()`, `escopos_visiveis()` |
| 10 | `organizacao` | Conta, empresa, marca, loja, local de estoque |
| 11 | `observabilidade` | API do OpenTelemetry para traces, métricas e logs sanitizados (ADR-85) |
| 12 | `base` | Sessão com `SET LOCAL`, UUIDv7, relógio UTC, cifra por conta |

Módulos da mesma camada são independentes entre si.

- Dentro do módulo: `api.py` (interface pública, a única que outro módulo importa), `dominio/`
  (regra pura, sem banco, web, HTTP nem SDK de provedor), `servicos/` (orquestração e transação) e
  `infra/` (SQL e clientes). Módulo simples pode ter só `api.py` e `infra/`; DDD tático completo
  só em `kernel`, `recursos`, `pagamentos`, `autorizacao` e `entrada`.
- Toda tabela do schema `core` começa com o nome do módulo dono (`core.kernel_rascunho`); nenhum
  módulo lê ou grava tabela de outro. Consistência na mesma transação passa pela `api`.
- Transação (ADR-82): só o ponto de entrada no `bootstrap/` abre e confirma, pela sessão de
  `core/base`. A `api` recebe a transação como parâmetro e nunca confirma, desfaz nem abre outra;
  commit e rollback fora de `core/base/` reprovam no CI.
- Ordem de envio (ADR-79): a outbox numera as mensagens por destinatário na mesma transação; o
  dispatcher tem no máximo uma tentativa em voo por destinatário.
- Observabilidade (ADR-85): o código usa só a API do OpenTelemetry, pelo módulo `observabilidade`,
  exceto `core/base`, que fica abaixo dele e não instrumenta (quem chama a sessão instrumenta);
  o contexto do trace é gravado no envelope, na fila e na outbox. Atributo de span nunca leva dado
  pessoal cru; conteúdo de prompt e resposta só vai ao Langfuse mascarado pela classe de dado.
- Tools do agente (ADR-86): ficam em `core/agente/`, só leem e chamam a `api` do módulo dono. Conta,
  loja, contato e crachá vêm do contexto do turno, nunca de argumento do modelo; ID devolvido pelo
  modelo é conferido contra o escopo. Tipos Pydantic, resultado curto e paginado, tempo-limite e
  teto de chamadas por turno. O contrato de importação barra `agente` usando `efeitos`,
  `pagamentos` e `envio`.
- Rotas HTTP e workers ficam no `bootstrap/` e chamam só a `api` dos módulos.
- Código herdado do projeto base (C0.1) entra já dentro do módulo correspondente.
- Módulo novo, troca de camada ou de dono de tabela: linha nova em `docs/decisoes.md` e ajuste do
  contrato de camadas no mesmo PR.

## Regras do core
- Acesso ao banco só pela camada de sessão que faz `SET LOCAL app.tenant_id`; ela levanta erro se o
  tenant não estiver definido.
- Kernel (ADR-50, ADR-54): confirma e congela a revisão vigente por atualização condicional atômica de
  `(tenant_id, rascunho_id, revisão, estado)`, na mesma transação da operação e da outbox. Edição e
  confirmação usam a mesma proteção, independente do canal. A operação conserva a chave
  `(tenant, rascunho, revisão, ação)` e o resultado; idempotência não substitui a checagem de revisão.
- Turnos da mesma conversa são serializados por lock; mensagens rápidas são agrupadas. Locks de
  conversa não substituem as precondições do rascunho nem a serialização de controle de envio.
- Entrada: o ingress só valida, deduplica, grava em `inbound` e responde 200; o worker processa
  uma conversa por vez, respeitando a cota de turnos do tenant (ADR-02, ADR-06).
- Admissão de entrada (ADR-71): tamanho e taxa são limitados antes do trabalho caro. Origem é
  autenticada antes de persistir conteúdo; entrada inválida não vai à quarentena. Sem conta, cotas
  de taxa/bytes/backlog por origem autenticada e célula continuam valendo; deduplicação usa namespace
  autenticado e id do evento. Excesso antes do commit retorna erro do contrato, sem sucesso fictício.
- Modo sem LLM: circuit breaker no provedor do modelo e teto de gasto por tenant levam o turno ao
  fluxo de botões e listas (ADR-04).
- Ponto de decisão: leitura da tabela de decisão com tempo-limite; sem resposta, variante de controle
  (ADR-05).
- Chamada de pack e de conector sempre com tempo-limite; exceção de pack vira handoff (ADR-06).
- Canais (ADR-07): o core decide pelas capacidades que o canal declara, nunca pelo nome dele. Contato
  com uma identidade por canal; identidades só se unem com verificação.
- Tenancy (ADR-18, ADR-49): estado operacional, filas e deduplicação têm chave `(tenant_id, id)` com
  UUIDv7, sem partição temporal; índices e chaves estrangeiras começam por `tenant_id`. Histórico só é
  particionado após medir necessidade, com a coluna temporal nas chaves primária/únicas; identidade e
  deduplicação globais ficam fora das partições. Retenção por conta/classe é aplicada em lotes; remover
  partição exige que nenhum dado nela ainda precise ser retido.
- Roteamento (ADR-52, ADR-59): a conta é resolvida só pela fachada única, pela cópia local dos
  vínculos da célula, cuja validade é renovada em lote em segundo plano; nunca uma consulta ao plano
  de controle por mensagem. Sem vínculo válido, nunca escolhe uma conta padrão. Jobs usam varredura
  de contas. Troca de vínculo bloqueia o destino antigo antes de habilitar o novo; a F0 mantém
  vínculos fixos e não verifica validade até o protocolo de troca ser ensaiado.
- Quarentena (ADR-57, ADR-71): schema próprio da célula, sem `tenant_id`, chave de quarentena dedicada,
  retenção curta e leitura só do operador com auditoria. Reprocessar recifra com a chave da conta e
  passa pelo mesmo ingress e deduplicação; o turno recebe a idade da mensagem. Limites são finitos
  antes de habilitar a entrada. Alertas são agregados; logs nunca guardam payload ou credenciais.
- Organização (ADR-19): empresa, marca, loja e local de estoque com relações; horário e fuso vêm da
  loja; catálogo e consentimento vêm da marca.
- Autorização (ADR-21): toda consulta e todo contexto do modelo passam por `pode()` e
  `escopos_visiveis()`; a matriz de autorização é teste do CI.
- Recursos (ADR-20, ADR-51): reserva por atualização condicional atômica, ligada à revisão. Vencimento
  inicia fechamento da cobrança e reconciliação, com prazo e política publicada de exceção. Pagamento
  tardio depois da liberação só avança com nova reserva e pedido ainda autorizado; pedido cancelado
  não reabre nem libera preparo. Sem condições de cumprimento, exceção e devolução acompanhada.
- Fluxo do piloto (ADR-67): confirmação do cliente cria solicitação com reserva limitada; aceite
  autenticado da loja da mesma revisão vigente precede emissão do Pix. Preparo exige aceite e
  pagamento consultado e conferido. Sem aceite no prazo ou com recusa, encerrar solicitação/reserva
  e avisar sem cobrar. Aceite tardio não reabre pedido; cobrar antes do aceite fica desabilitado até
  existir variante publicada e ensaiada com prazo e compensação.
- Kernel (ADR-09, ADR-10): rascunho com preço decomposto (linhas, ajustes, taxas, total, origem) e
  política de pagamento da ação; vários pagamentos por transação.
- Dado pessoal cifrado com a chave do tenant (ADR-11). Configuração lida do banco, versionada (ADR-12).
- Comportamento e dado operacional (ADR-22, ADR-64): o core decide o caminho pelo tipo que o schema do
  pack declara. Comportamento só vale publicado; dado operacional vale na hora, com auditoria e volta.
  Preço novo vale para rascunho novo; a revisão exibida mantém o preço dela.
- Oferta e operação (ADR-69): revisão guarda preço decomposto/origens, versões comerciais e validade.
  Disponibilidade, reserva, pausa, horário, autorização e limites atuais são revalidados na
  confirmação, no aceite e na admissão dos efeitos. Bloqueio não muda silenciosamente o preço.
  Edição cria nova revisão integralmente recalculada pelo catálogo vigente, exibe diferenças e
  exige nova confirmação/aceite; cobrança antiga é fechada ou reconciliada antes da substituta.
- Templates de serviço (ADR-62, ADR-73): fora da janela que o canal declara, mensagem crítica e aviso
  à equipe da loja saem por template; aceite sem resposta no prazo escalona e avisa o cliente. Preparo
  só é liberado pelo aviso de pagamento confirmado; expiração e cancelamento avisam "não prepare".
- Canal da equipe (ADR-72, ADR-74): sai pelo vínculo do número do Fizzit, nunca pelo número do
  consumidor; botão só vale com crachá na loja do pedido. O conteúdo segue a classe de dados: sem
  telefone, endereço, documento nem texto livre do cliente; detalhe pessoal por link assinado de uso
  único, curta validade e acesso auditado.
- Estorno (ADR-63, ADR-67): automático só para pagamento tardio sem recurso ou cobrança duplicada
  comprovada, até o teto da empresa. Recusa/cancelamento pago fora desses motivos exige responsável
  autenticado, prazo de solução, aviso e escalonamento; a exceção só fecha após devolução confirmada
  ou outra solução autorizada e registrada. O bot e o canal da equipe não executam estorno. Estorno
  feito fora do Fizzit é reconciliado consultando o provedor.
- Aguardando humano (ADR-66): estado próprio da conversa; o bot só envia a confirmação, horário e
  prazo lidos do banco e respostas diretas, sem oferta nem jornada; prazo vencido gera alerta.
- Mídia (ADR-14, ADR-55): o ingress grava envelope e tarefa de captura na mesma transação curta,
  sem download. Downloader prioritário com prazo, cotas e idempotência captura e cifra por conta.
  Turno espera referência pronta até o limite; falha tem alternativa explícita. Transcrição e leitura
  rodam no worker. Comprovante enviado pelo cliente nunca muda estado de pagamento.
- Operações externas (ADR-50): estado, intenção e outbox são gravados na mesma transação, antes da
  chamada com efeito. Dispatcher tem reivindicação com prazo, recuperação de tentativas e alertas;
  nenhuma transação de banco fica aberta durante a chamada de rede. Timeout pode ser resultado
  desconhecido: reconciliar com o provedor usando a mesma chave, sem recriar a operação. Sem consulta
  ou idempotência confiável, escalar a exceção antes de tentar novamente.
- Precondições de domínio (ADR-68): cada operação registra agregado, revisão, versão e condições da
  ação, rechecadas atomicamente ao admitir cada tentativa. Classe transacional não autoriza cobrar
  ou despachar pedido cancelado; cancelamento e estorno têm condições próprias. Cancelamento e
  admissão disputam a mesma versão. Tentativa já admitida ou submetida continua rastreável para
  fechamento/reconciliação/compensação; a chamada de rede fica fora da transação do banco.
- Registro de uso (ADR-15) fica durável na transação do turno, com deduplicação; eventos de saída
  assinados (ADR-16) têm intenção na mesma transação e entrega pela outbox. A outbox básica existe
  antes do primeiro envio automático; reconciliação financeira é obrigatória antes do primeiro Pix.
- Mensagens de saída com status de entrega e alternativa para as críticas (ADR-32). Payload de pack
  versionado (ADR-33). Registro de decisão e transcrição são dado pessoal, sob a chave da conta (ADR-34).
- Dados (ADR-37 a ADR-44, ADR-49): toda coluna com classe de dado; histórico temporal segue a
  estratégia e as chaves da ADR-49; nenhuma view sem `security_invoker`, view materializada sobre dado
  de conta ou `SECURITY DEFINER`; plano de controle em banco próprio com roteamento versionado; retenção legal
  com chave própria; busca vetorial exata por conta.
- Recuperação (ADR-53, ADR-60, ADR-75): PITR desde a F0. O espelho do inbox é reconstruído a partir
  do core, por conversa e janela, de forma idempotente e sem envio ao cliente, antes de liberar o inbox. Restaurar mantém efeitos e jornadas suspensos,
  reconcilia operações externas consultando o provedor e reaplica o diário externo de exclusões antes
  de liberar. Item da outbox anterior ao ponto de restauração nunca é reenviado automaticamente. Migração tem corte de
  roteamento; teste e portabilidade não importam efeitos executáveis nem credenciais de produção.
- Envio e handoff (ADR-54, ADR-58): admissão de tentativa e tomada de controle usam a mesma
  serialização e versão. Cada item da outbox declara a classe: só o `conversacional` carrega a versão
  de controle e é descartado na transferência; o `transacional` (efeito, evento, aviso à loja, aviso
  de operação confirmada) segue a ADR-50 e as precondições da ADR-68 e aparece para o atendente. Tentativas já
  admitidas ou em trânsito ficam rastreáveis; rede e banco não são atômicos, e a mensagem pode chegar
  depois da transferência. Timeout conversacional antigo vira reconciliação/alerta, nunca retry
  automático após transferir; tentativas transacionais continuam pela ADR-50, com as precondições
  da ADR-68. Credenciais são lidas do escopo dono (ADR-45).
- Revogação (ADR-56): autorização local é retirada na transação; remoção no inbox e canal da equipe
  exige trabalho durável, confirmação remota, reconciliação e alerta por prazo. Revogação remota
  imediata só pode ser prometida quando todo acesso passa por barreira controlada pelo core.
- Gates do piloto (ADR-70): observar copiloto depois de a versão utilizável existir; calendário é
  reestimado a cada gate. Medir pico de uma loja, latência, idade de fila, RPO/RTO e custo técnico
  mais implantação/suporte/intervenção. Meta declarada não é resultado medido nem SLA por si só.
- Toda regra nova com teste no mesmo commit; todo comportamento do agente com caso em `evals/core/`.
- Teste de fronteira: `tests/test_core_neutrality.py` falha se aparecer nome de pack ou de cliente.
