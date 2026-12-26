# Memória do projeto Fizzit

Resumo persistente para orientar sessões futuras do Codex. Revisado em 2026-12-09; conferir a fase e os contratos antes de iniciar uma nova tarefa.

## Produto e arquitetura

- Fizzit é um núcleo multicanal de atendimento e vendas, WhatsApp primeiro, operado para vários negócios e segmentos.
- O [plano do gerente da loja por conversa](../docs/spikes/plano-gerente.md) registra os cinco pilares e a prioridade indicada pelos empresários ouvidos na pesquisa de mercado. Eles consideram crucial um atendimento de vendas que saia do roteiro fixo e relatam abertura à instalação. Medir o esforço real no piloto. O ensaio que liga voz, revisão de cardápio e reposição com dados fictícios está só em branch, fora da `main`. A proposta preserva o escopo da F0 e os critérios do piloto.
- Arquitetura: monólito modular com banco da aplicação e RLS por conta, plano de controle em banco próprio; empresas, marcas, lojas e locais de estoque ficam dentro da conta. Agência é uma relação com vigência, sem coluna nos dados. Plugins hospedados são de lista fechada; terceiros usam HTTP/webhook ou instalação própria.
- Princípio central: o modelo interpreta e propõe; o kernel decide e executa; o registro de decisão mantém o histórico. O modelo não define preço, disponibilidade, horário ou política e não executa ações com efeito.
- Mensagens entram de forma durável e são processadas por worker. A confirmação de ação aponta para a revisão vigente do rascunho. Fluxos de venda também devem funcionar sem LLM.
- Aprendizado fica fora do caminho crítico: recomenda variantes, mas nunca altera rascunho, preço ou pedido.
- A ADR-01 foi recusada pela ADR-96: Chatwoot é o transporte e a inbox do piloto por `ChannelTransport`, sem espelhamento paralelo pela Meta, `HumanInbox` ou C0.14. As condições de capacidade e operação da ADR-96 continuam valendo.

## Donos e limites de edição

- Equipe Codex: `connectors/`, `packs/`, `learning/`, `evals/packs/`, `migrations/packs/`, `migrations/learning/`, `deploy/chatwoot/`, `docs/spikes/` e `.codex/`.
- Equipe Claude: core, contratos, bootstrap, CLI, infra e demais arquivos da raiz, conforme `equipes.yaml`. Se faltar contrato, abrir pedido para Claude; não contornar a fronteira.
- Conectores importam apenas `contracts/`; packs importam apenas `contracts/`; aprendizado importa apenas `contracts/`. Packs e conectores não se conhecem.
- Usar nomenclatura genérica e dados fictícios/anonimizados. Não gravar identificadores ou dados de clientes, credenciais, caminhos pessoais nem dados pessoais em fixtures, logs ou eventos.

## Fase documentada e entregas Codex

O plano e `docs/equipes/divisao-por-fase.md` colocam o projeto na F0 (Fundação). As tarefas Codex previstas são:

| Tarefa | Escopo | Dependência/aceite |
| --- | --- | --- |
| X0.1 | Spike do Chatwoot em `docs/spikes/chatwoot.md` | Evidências para as perguntas do spike; a decisão de canal foi tomada pela pessoa que orienta e publicada na ADR-96, não pelo spike |
| X0.2 | Ambiente de desenvolvimento Chatwoot em `deploy/chatwoot/` | Sobe do zero com um comando documentado |
| X0.3 | Kit de testes de contrato e replay de fixtures sem rede | Usado pelos conectores e executável no CI sem rede |
| X0.5 | Levantamento de capacidades e regras dos canais | Entregue antes do merge de `ChannelTransport v1` |
| X0.4 | `ChannelTransport` v1 sobre Chatwoot (ADR-96); sem espelho, `HumanInbox` ou C0.14 | PR #40 alinhou a seção 7; o cartão depende de R3 e o semáforo bloqueia até o integrador registrar conclusão com evidência. Depois, respeitar reconciliação e operação da ADR-96 |
| X0.6 | Ensaios das capacidades Chatwoot/Meta exigidas pela ADR-96 | Pacote bloqueado até P0.2 publicar as decisões de sandbox e número piloto; não verificado não equivale a aprovado |

O gate de saída da F0 é isolamento e restauração testados, mais uma conversa ponta a ponta. Pré-requisitos do plano (ambiente de teste Chatwoot/Meta e piloto) aparecem pendentes na documentação; verificar o estado atual antes de depender deles. F1+ ainda serão detalhadas pelo integrador.

## Multiagente e fluxo de trabalho

- O guia `.codex/LIDER.md` define a sessão principal como líder Codex e lista agentes em `.codex/agents/`.
- `dev_conectores`: spikes e conectores; normalmente uma instância por conector.
- `testador_contratos`: fixtures anonimizadas, replay sem rede, testes reutilizáveis e casos de borda.
- `dev_packs`: schemas, ações, políticas, catálogo-modelo, jornadas, prompts e evals dos packs.
- `dev_aprendizado`: eventos, atribuição de experimentos, bandit, recompra, relatório e medição do copiloto.
- `revisor_cruzado`: revisão somente leitura dos PRs Claude que mudam contratos/core do ponto de vista dos consumidores Codex.
- Delegar em paralelo quando as pastas não se sobrepõem e os contratos necessários já estiverem publicados. Nesta F0, a divisão indicada é `dev_conectores` para X0.1, X0.2, X0.4, X0.5 e X0.6; `testador_contratos` para X0.3. PR #40 alinhou a seção 7 em `main`; X0.4/X0.6 só começam depois de R3 ser registrada concluída com evidência no estado canônico e no issue #16.
- Antes de qualquer mudança: ler `AGENTS.md`, instruções da pasta, `equipes.yaml`, fase/protocolo e contrato da tarefa. Conferir issue de sincronia e não assumir que tarefas planejadas já foram abertas ou concluídas.
- Branches `codex/<fase>-<tarefa>`. Agentes não fazem merge nem push para `main`; revisão cruzada e aprovação humana são gates. Cada tarefa deve terminar com o bloco de passagem de trabalho do `AGENTS.md`.

## Regras técnicas de entrega

- Python 3.12, Pydantic nas fronteiras, `ruff`, `mypy --strict` nas pastas novas e lint de importação.
- Dinheiro é inteiro em centavos com moeda; timestamps de banco em UTC; exposição no fuso do tenant.
- Chamadas externas com efeito exigem idempotência; timeout e circuit breaker; retries só via outbox. Webhook é aviso, consultar o recurso do provedor antes de mudar estado.
- Conectores exigem sandbox e testes com fixtures sem rede; credenciais vêm do cofre por tenant.
- Packs usam regras puras; renderização usa dados de catálogo/rascunho, nunca texto do modelo para preço ou política. Uma versão de pack por deploy.
- Eventos de aprendizado são deduplicáveis e sem PII; atribuição determinística, holdout em jornadas e jobs fora do turno. Eventos de uso para cobrança pertencem ao core.
- Migrations Codex só em `migrations/packs/` e `migrations/learning/`; tabelas têm `tenant_id`, RLS forçada e política adequada.
- Toda regra nova precisa de teste e todo comportamento do agente precisa de caso de eval. Antes da entrega Codex, executar também `pytest tests/test_sem_dados_sensiveis.py` conforme `.codex/LIDER.md`.

## Correção da revisão de arquitetura

O usuário autorizou corrigir todos os achados, inclusive os dos subagentes. O escopo e a passagem
estão em `docs/equipes/arquivo/correcao-arquitetura-codex.md`; autorização excepcional limitada a essa
correção, sem mudar os donos de pasta nem dispensar revisão antes do merge.

- Estado operacional e deduplicação sem partição temporal. Histórico particionado inclui tempo
  nas chaves únicas; partição compartilhada só é removida quando todas as linhas puderem expirar.
- Outbox e registro de operações duráveis vêm antes de qualquer efeito; resultado desconhecido
  requer consulta/reconciliação, sem repetição cega. Fluxo Pix fecha cobrança antes da liberação
  normal da reserva; pagamento tardio segue exceção com alerta e compensação.
- Confirmação usa comparação atômica de revisão e estado do rascunho, independente do canal.
  Handoff e despacho compartilham serialização e versão; mensagens em trânsito têm política própria.
- Cache de rota tem geração; F0 usa vínculos fixos sem verificar validade. Na Trilha Plataforma,
  validade por célula e troca ensaiada bloqueiam o dono antigo; validade vencida leva à quarentena.
  Cache não prova a própria atualidade (ADR-59, ADR-61).
- Restore começa suspenso, reconcilia efeitos externos e reaplica exclusões/callbacks posteriores.
  Exportação, migração e teste usam políticas próprias, apesar do formato compartilhado.
- Ingress grava envelope e tarefa de captura, confirma após commit e não baixa mídia. Captura
  prioritária assíncrona tem prazo, tamanho máximo e alternativa.
- Revogação no core não comprova remoção no Chatwoot; sincronização remota é durável e monitorada.
- Coleta de testes cobre áreas Codex; fronteiras entre plugins e proibição de `.env` real versionado
  têm regressões próprias. Essas verificações não demonstram comportamento de um core ainda vazio.
- C0.4 é dividido em fatias com dependências; conferir o quadro atualizado antes de delegar.

## Correções do plano técnico de 2026-12-08

O usuário pediu aplicar todas as correções da discussão. O registro está em
`docs/equipes/arquivo/correcao-arquitetura-codex.md`; critérios canônicos em
`docs/equipes/criterios-piloto.md`. As ADR-67 a ADR-71 descrevem o desenho, ainda sem implementação do core.

- Padrão do piloto: cliente confirma revisão, reserva limitada, loja aceita a mesma revisão e só
  depois emite Pix; preparo exige pagamento verificado. Aceite tardio não reabre solicitação vencida.
  Pago cancelado/recusado tem responsável autenticado, prazo e devolução acompanhada; o automático
  continua limitado aos motivos e tetos da ADR-63.
- Operação transacional sobrevive ao handoff, mas suas precondições de domínio são verificadas
  atomicamente na admissão. Cancelamento bloqueia cobrança/despacho incompatíveis; cancelamento e
  estorno válidos continuam. Efeito já enviado é reconciliado ou compensado.
- Snapshot guarda preço, origem, versões e validade; estoque, pausa, horário e autorização atuais
  são revalidados. Edição cria revisão integral pelo catálogo atual, mostra diferenças e exige nova
  confirmação/aceite, sem aproveitar silenciosamente pagamento ou aceite da revisão anterior.
- Quarentena tem autenticação e limites por origem/célula antes do tenant; nunca aceita excesso
  com 200 antes de persistir. Logs e alertas são sanitizados e agregados.
- Cronograma é hipótese reestimada após F0. F1 separa construção e ao menos 14 dias de observação
  representativa após a versão utilizável. API genérica e descoberta de plugins esperam consumidor
  concreto se não forem necessárias ao piloto.
- Metas iniciais de latência, fila, RPO/RTO e carga são propostas para ensaio, não SLA nem resultado
  medido. Perfil de pico, orçamento e limites econômicos precisam ser preenchidos antes do gate.
  Custo inclui trabalho FDE, suporte e intervenção, além dos provedores.
- Três bancos lógicos não implicam três clusters; comparar topologias, custo, conexões e recuperação
  na C0.13. Escolher um provedor de entrega primeiro; expansão depende de demanda/capacidade e ML
  depende de instrumentação e suficiência por hipótese: exposições/conversões para upsell, ciclos e
  backtest para recompra, com controle. Ensaios de despacho entram na F3, não bloqueiam o Pix da F2.

## Higiene e qualidade publicável

A solicitação adicional de testes de higiene está registrada em
`docs/equipes/arquivo/higiene-repositorio-codex.md`. O inventário candidato não continha lixo inequívoco,
mas havia brechas nos controles: `.gitignore` sem algumas classes de artefato, testes futuros dentro
do wheel, prefixos de pacotes amplos e nomes de segmento com acento escapando da neutralidade.

- `tests/test_repository_hygiene.py` barra artefatos locais e conflitos, inclusive `git add -f`.
- `tests/test_distribution.py` constrói wheel real em cópia temporária, sem rede, preservando
  runtime e SDK de contratos e excluindo suites, cache, env e documentação operacional.
- Backend e extra dev usam setuptools com suporte ao build de wheel; não há dependência nova de runtime.
- Scanner examina texto UTF-8 mesmo sem extensão conhecida, inclusive seu próprio arquivo, e
  reconhece cabeçalhos de chave privada. Binários legítimos continuam exigindo revisão específica.
- Neutralidade normaliza Unicode, acentos e identificadores. Guias não autorizam merge por agentes;
  templates públicos não usam rótulos incompletos. Configuração do Codex aponta para fontes oficiais.

## Seis correções selecionadas · ADR-88 a ADR-93

O usuário autorizou estas seis correções no plano e nas regras, inclusive os controles de contexto.
O índice Git já estava preparado para bootstrap na `main`; esta entrega altera só a árvore de
trabalho e preserva o preparo anterior. Há 17 módulos de core em esqueleto e `controle/`; não há
runtime de início de preparo implementado nesta correção.

- Agente recebe Protocols de consulta em `contracts/`, injetados no bootstrap; não importa fachadas
  concretas de negócio com leitura e escrita misturadas. As APIs dos demais módulos continuam
  públicas para os consumidores permitidos; consultas das tools têm transações curtas de leitura.
- Claim/contexto em transação curta; modelo sem transação, conexão ou lock; cada tool em consulta
  curta; aplicação da proposta em nova transação, revalidando versões, autorização e estado/outbox.
- Pagamento verificado gera notificação e ação `Iniciar preparo`. O comando é autenticado e
  idempotente, compara revisão/versão/estado atual, aceite e pagamento e disputa atomicamente com
  cancelar. Recibo repetido é histórico com estado atual, não permissão nova. Mensagem em trânsito
  pode aparecer fora de ordem; preparo físico exige seguir a ação validada pelo servidor.
- Canal do operador não determina tenant pelo telefone. Evento autenticado e referência assinada
  de ação resolvem conta; na sessão com `SET LOCAL`, verificar crachá/escopo atuais antes da ação.
  Contexto ambíguo pede seleção autenticada, sem buscar pedido em outra conta por tentativa.
- Link só mostra dados após autenticar identidade e revalidar crachá/escopo. Preview/GET não consome;
  consumo autorizado precede exibição. Encaminhamento, revogação e outra loja são aceites. URL/token
  são redigidos em logs e cache é restrito; não se promete impedir cópia ou captura de tela.
- Contexto mantém regras universais e da pasta completas. Produtor marca `produz_decisoes` e
  `decisoes_produzidas`; consumidor usa `requer_decisoes_de`. Sem decisão obrigatória, pacote
  executável falha fechado. Orçamento não remove norma e validação estrutural não libera tarefa.
- A ADR-87 foi cumprida na R2: a lista de testes adiados está vazia e `pytest` sem variável roda a suíte completa.

## Fontes de verdade

Se esta memória divergir, prevalecem: `AGENTS.md`, `.codex/LIDER.md`, `equipes.yaml`, `docs/equipes/divisao-por-fase.md`, `docs/equipes/protocolo.md`, `docs/decisoes.md`, plano e instruções da pasta/tarefa. Atualizar esta memória após mudança de fase ou de decisões.
