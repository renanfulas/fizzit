# Divisão do trabalho por fase

Cada fase tem entregas das duas equipes em paralelo e um ponto de sincronia. A equipe Claude
publica os contratos da fase primeiro; a equipe Codex começa pelo que não depende deles.
Durações de referência e gates vêm do roadmap do plano técnico. A hipótese original de cerca de
22 semanas é reestimada ao fechar a F0 e a observação do copiloto; não é uma promessa de calendário.
Os critérios mensuráveis e seus campos pendentes ficam em [`criterios-piloto.md`](criterios-piloto.md).

## Visão geral

| Fase | Equipe Claude (core e integração) | Equipe Codex (conectores, packs, aprendizado) | Sincronia |
| --- | --- | --- | --- |
| F0 · referência de 4 semanas | Camada de dados antes do schema, RLS e autorização mínima, configuração, contratos, ingress sem download, limites antes do tenant, captura em job, outbox e recuperação, controle bot/humano, vínculos fixos, quarentena, cifra, PITR e restore suspenso | Spike e ambiente Chatwoot, transporte pelo `ChannelTransport` v1, levantamento de canais e kit de contrato | Pela ADR-96, Chatwoot é o transporte do piloto; sem espelhamento paralelo pela Meta ou `HumanInbox`, e C0.14 está dispensada |
| F1a · referência de 2 semanas de construção | Agente e `Proposta`, `Catalog`/`Availability`, catálogo, copiloto em nota privada, evals, configuração versionada, transcrição, auditoria operacional, compromissos e versão datada do modelo; tools por Protocols de consulta injetados, com tipos, limites e eval; modelo fora das transações curtas de contexto/consulta/aplicação (ADR-86, ADR-88, ADR-89) | Sync da planilha, restaurante v0, evals e instrumentação do copiloto; API genérica apenas com consumidor do piloto | `Catalog` publicado antes do sync; consulta não alcança comandos, modelo lento não retém conexão/lock e aplicação revalida versões; copiloto utilizável antes de F1b |
| F1b · ao menos 14 dias após F1a pronta | Observação supervisionada, baseline com holdout de conversas sem sugestão (ADR-76), amostra de qualidade, custo e tempo humano | Medição de aproveitamento correto, tempo poupado, intervenção, abandono e conclusão | Janela mais amostra representativa e critérios registrados; amostra insuficiente estende observação |
| F2 · referência de 4 semanas após gates anteriores | Kernel, confirmação atômica, aceite antes do Pix, precondições da outbox, snapshot/revalidação, início do preparo autenticado e idempotente com estado/versão atuais; canal da equipe com referências assinadas por conta e links autenticados (ADR-67 a ADR-69, ADR-90 a ADR-92); modo sem LLM, templates, reconciliação, espera por humano, reservas e compensação; número em espera e alerta fora do WhatsApp (ADR-84) | Mercado Pago, geocoding, `criar_pedido`, `/aceitar` e `/pausar`, comandos de preparo tipados, templates aprovados, consulta/cancelamento conforme provedor, estorno pelo teto e reconciliação externa | Contratos antes dos conectores; ensaiar corrida preparo/cancelamento, duplicidade e aviso atrasado, isolamento de comando compartilhado e link encaminhado/revogado; carga e orçamento antes do Pix real |
| F3 · referência de 2 semanas após operação estável | Estender operações/outbox/precondições ao despacho; identidade e continuidade entre canais apenas com demanda | Um provedor escolhido entre Uber Direct e iFood, gatilho, taxa por zona, plano B e reentrega; site apenas com demanda | `DeliveryProvider` antes da integração; provedor único e plano B ensaiados; concorrência entre canais antes de habilitar continuidade |
| F4 · referência de 3 semanas, conforme demanda/capacidade | Jornadas, política por canal, consentimentos e templates de marketing | Eventos com deduplicação/retenção, experimentos e holdout, relatório; partições só com métricas | Esquema versionado e atribuição confiável; os fatos comerciais mínimos já são registrados no primeiro fluxo pertinente |
| F5 · depois do Gate de Dados de cada método | Leitura da decisão com timeout e controle, revisão dos modelos | Tabela de decisão por job, bandit, recompra e jornada correspondente; Instagram só com demanda e aprovação externa | Upsell com exposições/conversões e controle; recompra com ciclos e backtest; sem início automático na semana 16 |
| F6 · referência de 6 semanas, condicionada | Dado sensível e mudanças exigidas por clínica validada | Pack clínica, Google Calendar e evals clínicos | Demanda real, restaurante estável e capacidade de suporte; revisão jurídica e nenhum `if pack` no core |

API genérica, descoberta de plugins e novos canais preservam os contratos genéricos, mas deixam de
ser entregas obrigatórias da F1 sem um consumidor do piloto. A referência de esforço de cada fase
é reavaliada quando uma dependência ou gate muda; as frentes não se tornam paralelas só por terem agentes.
F1a e F1b são subetapas da F1; mantêm o rótulo `fase:F1` e os prefixos de branch da fase, sem criar
novas fases para o protocolo ou para o CI.

## Gates e trilhas (ADR-36)

O modelo de dados e os contratos nascem para muitas contas, marcas e lojas. A implementação segue só
o que o piloto precisa. Plataforma, canais e clínica só recebem capacidade após demanda validada,
operação estável e estimativa de trabalho disponível; nenhuma trilha começa automaticamente na F3.

**Preparação antecipada:** acessos Meta/Chatwoot, sandbox de pagamento e entrega, credenciais por
escopo, levantamento de canais e requisitos de templates começam na F0. Submeter templates assim
que conteúdo e política estiverem validados, ainda durante a F1 quando possível; aprovação externa
é dependência do piloto, não prazo controlado pela equipe. Não habilitar efeito real por antecipação.

**Gate Copiloto (fim de F1b):** versão utilizável concluída em F1a, pelo menos 14 dias observados
depois disso, amostra representativa e baseline comparável, conforme os critérios do piloto.

**Gate Piloto (fim da F2):** pedido confirmado pelo cliente, aceito pela loja e pago ponta a ponta
na empresa piloto (empresa XXXX, segmento alimentício), com revisão jurídica (ADR-24, ADR-25).
Antes de habilitar o primeiro Pix real, preencher e atender metas, carga, orçamento e ensaios de
[`criterios-piloto.md`](criterios-piloto.md). Um pedido pago sozinho não demonstra valor nem custo.

Antes do pagamento real, o integrador registra evidência em sandbox de:

- Novo pedido para gerente fora da janela de atendimento: sai por template, escalona sem aceite no
  prazo e avisa o cliente (ADR-62); rejeição ou silêncio encerram sem cobrar (ADR-67). Pedido de humano sem ninguém disponível fica em espera com alerta
  (ADR-66); estorno acima do teto vira exceção sem execução automática (ADR-63).
- Queda entre gravar a operação, chamar o provedor e persistir o recibo; resultado desconhecido é
  reconciliado, sem cobrança nova às cegas nem continuação duplicada.
- Pagamento perto do vencimento e aviso atrasado: o fechamento da cobrança controla a liberação da
  reserva; indisponibilidade do provedor termina em prazo, alerta e política de exceção explícitos.
- Edição e confirmação concorrentes do mesmo rascunho, inclusive por duas conversas simuladas:
  somente a revisão vigente pode ser congelada; uma confirmação repetida retorna o mesmo resultado.
- Cancelamento enquanto cobrança aguarda admissão na outbox impede efeito novo; estorno e
  cancelamento autorizados seguem suas próprias precondições. Efeito já submetido é reconciliado.
- Resumo preserva preço até a validade, mas confirmação e execução revalidam estoque/reserva,
  pausa, horário e autorização atuais; nova revisão usa catálogo atual completo e novo aceite.
- Aviso de pagamento atrasado não libera preparo: iniciar é comando autenticado e idempotente que
  confere estado, revisão e versão atuais. A corrida com cancelamento permite só uma transição;
  repetição retorna recibo mais estado atual, nunca reautoriza um pedido encerrado (ADR-90).
- Comando no número compartilhado verifica referência assinada e identidade para resolver a conta;
  a sessão dessa conta revalida crachá/escopo antes da ação. Link só exibe dado após autenticação e
  autorização atuais; encaminhamento, revogação, outra loja e prévia automática são ensaiados
  (ADR-91, ADR-92).
- Restauração de snapshot anterior a um pagamento ou envio já ocorrido: o sistema inicia suspenso,
  reconcilia os efeitos e reaplica exclusões posteriores antes de voltar a executar trabalho.

Esses ensaios são aceites de implementação futura. A existência desta lista não os marca como feitos.
Os cenários equivalentes de despacho são obrigatórios na F3 antes de habilitar a entrega, sem criar
dependência da F2 em uma integração ainda não publicada.

**Gate Operação Estável:** um ciclo operacional representativo, definido antes do piloto e incluindo
pico real, com metas de desempenho/recuperação, custo técnico, tempo FDE/suporte e valor medidos.
Falha de critério mantém a expansão bloqueada até correção e novo ensaio ou nova meta registrada.

**Gate de Dados (antes da F5):** schema, exposição e atribuição completos para os fluxos existentes;
limiar de amostra, janela e validação declarados antes do experimento por hipótese. Upsell depende de
exposições/conversões suficientes; recompra exige também ciclos observáveis e backtest. Um método
não é liberado pelo calendário nem bloqueado só por faltar evidência exclusiva de outro. Sem volume
ou qualidade suficientes para a hipótese, manter ofertas fixas e experiências simples com controle.

**Trilha Plataforma, até o Gate Plataforma (antes da primeira agência externa):**

| Item | Equipe | ADR |
| --- | --- | --- |
| Agência como relação com vigência e API de console com papéis de agência | Claude | ADR-18, ADR-21 |
| Publicação de configuração com evals e conversa de simulação, e volta em um clique | Claude | ADR-22 |
| Importação de cardápio por foto, PDF ou link, com revisão humana | Codex | ADR-22 |
| Verificação da agência, teto de marketing, nota de qualidade por número, suspensão | Claude e Codex | ADR-28 |
| Tech Provider da Meta aprovado, com Embedded Signup | integrador | ADR-28 |
| Licença decidida e repositório público | integrador | ADR-30 |
| Economia unitária técnica e humana já medida na operação estável; preço definido antes de ampliar atendimento | integrador | ADR-35, ADR-70 |
| Lista fechada e assinatura de plugins na versão hospedada | Claude | ADR-23 |
| Restauração de uma conta ensaiada: importação suspensa, reconciliação, reaplicação de exclusões e bloqueio do destino antigo antes de mudar de célula | Claude | ADR-18, ADR-38 |
| Espelho no inbox com revogação remota durável, confirmação no destino, reconciliação e alerta; janela de propagação medida e publicada, ou barreira própria de autorização para garantia imediata | Codex e Claude | ADR-31, ADR-47 |
| Pacote de conta com recorte por empresa ou marca; modos de restauração, migração, portabilidade e teste validados separadamente, com efeitos e credenciais desabilitados fora da produção | Claude | ADR-38 |
| Teste de carga do pico simultâneo de todas as lojas; carga de uma loja já ensaiada antes do primeiro Pix | integrador | ADR-48, ADR-70 |
| Segunda pessoa de plantão, runbooks e página de status | integrador | ADR-48 |
| Troca de titular com verificação de identidade | Claude | ADR-21 |
| Pedido agendado com capacidade da cozinha por janela | Claude e Codex | ADR-20 |
| Janela de expiração dos backups documentada no contrato | integrador | ADR-39 |
| Relação agência–conta com vigência, recursos administrativos e recortes de exportação completos; F0 mantém somente o mínimo do piloto | Claude | ADR-18, ADR-36 |
| Particionamento de históricos justificado por métricas; chave inclui a coluna temporal; expiração por conta não depende de apagar dados de outras contas | Claude e Codex | ADR-41 |
| Troca de vínculo de canal ou célula: bloquear geração antiga, drenar efeitos e aguardar revogação ou vencimento dos leases antes da ativação; ensaiar perda de invalidação | Claude | ADR-52 |
| Validade de rota por célula renovada em lote, com alertas antes do vencimento; queda do plano de controle menor que a validade não afeta a entrada, maior leva à quarentena sem perda | Claude | ADR-59 |

**Gate Plataforma:** todos os itens acima feitos e ensaiados com uma agência de teste.
Abrir essa trilha exige agência com demanda validada, orçamento e equipe disponíveis, além do
Gate Operação Estável; aprovação técnica não substitui esses critérios comerciais e operacionais.

## F0 em detalhe

### Pré-requisitos (antes do dia 1)

- [x] Nome do produto: Fizzit (repositório criado com este kit aplicado)
- [x] Autorização para reaproveitar o código do projeto base e publicar o Fizzit como open source
- [ ] Instância de teste do Chatwoot e número de teste na Meta Cloud API
- [ ] Licença decidida antes de tornar o repositório público (ADR-30)
- [ ] Empresa piloto (empresa XXXX, segmento alimentício) de acordo com o copiloto
- [ ] Portfólio empresarial do Fizzit verificado na Meta, número do Fizzit para o canal da equipe e
      pedido de Tech Provider iniciado (ADR-72)
- [ ] Acesso ao número da marca piloto pelo portfólio da empresa dona, com token de usuário do
      sistema guardado no escopo dela (ADR-72)

### Equipe Claude

| # | Tarefa | Subagente | Aceite |
| --- | --- | --- | --- |
| C0.1 | Trazer o código do projeto base como snapshot limpo, **sem histórico git**, já distribuído nos módulos do core da ADR-78: sem marca, logos, domínios, artigos, evals ou dados de cliente; textos de instalação viram exemplo neutro (empresa XXXX). O conteúdo de cliente vai para um repo de tenant privado | integrador | `main` roda; testes herdados verdes; `tests/test_sem_dados_sensiveis.py` verde, inclusive com a lista local de termos |
| C0.2 | Contrato `ChannelTransport` v1 genérico (ADR-07), capacidades, identidades, política, mensagens, conversa, handoff e contexto; exemplos e fakes para canais planejados; referências de loja/mídia e recibo/status de entrega. Depende de X0.5 para capacidades e limites verificados | `arquiteto-contratos` | Dia 3 é meta provisória, não autorização para publicar contrato não validado; X0.5 antes do merge, consumidores avisados na sincronia |
| C0.3 | Trocar configuração global por variáveis de ambiente por configuração e flags por tenant e por unidade, guardadas versionadas no banco, com importação de YAML (ADR-03, ADR-08, ADR-12) | `dev-core` | Dois tenants, um deles com duas unidades, com configurações diferentes no mesmo processo; mudar uma regra não exige deploy
| C0.4 | Épico do modelo de dados, dividido nas fatias C0.4a a C0.4d abaixo; começa somente depois de C0.13. Implementar apenas entidades e campos usados pelo piloto, cada tabela com o prefixo do módulo dono (ADR-78), preservando as referências de empresa, marca, loja e local de estoque dos contratos | `dev-core` | Cada fatia tem PR, testes e revisão próprios; o épico fecha após os quatro aceites |
| C0.5 | Migrar os canais Meta e Web para `ChannelTransport` | `dev-core` | Testes de canal herdados verdes pelo contrato |
| C0.6 | Ingress durável depois de C0.4a, C0.4c e C0.4d: autenticar e limitar tamanho/taxa antes de tenant/quarentena (ADR-71), persistir envelope e captura, confirmar transação e responder 200 sem download; captura prioritária, worker por conversa, controle bot/humano e admissão de efeito com precondições próprias | `dev-core` | Queda não perde entrada; repetição não duplica turno; download lento não segura ACK; evento não autenticado não é guardado; excesso pré-tenant é contido sem 200 de dado não persistido; handoff invalida só mensagem conversacional antiga |
| C0.7 | Tempo-limite em chamadas de pack e conector; id de correlação da entrada ao recibo como contexto de trace do OpenTelemetry, gravado no envelope, na fila e na outbox; SDK e exportador OTLP no `bootstrap/`, spans do modelo para o Langfuse com conteúdo desligado por padrão (ADR-06, ADR-85) | `dev-core` | Um trace liga entrada, fila, turno, outbox e envio; nenhum atributo contém telefone, nome ou texto do cliente; sem endpoint configurado, o SDK fica desligado e nada quebra |
| C0.8 | PITR e backup base diário (ADR-60), diário de exclusões externo pseudonimizado e restore suspenso; outbox recuperada fica desconhecida até reconciliação, sem reenvio cego. Pagamentos entram no ensaio da F2; recorte de conta só na Plataforma | integrador | RPO e RTO medidos e comparados às metas de `criterios-piloto.md`; restaurar antes de envio não repete efeito; exclusão é reaplicada; runbook inclui chaves, mídia e dependências; o Chatwoot restaurado num ponto anterior ao core é reconciliado por leitura, sem duplicar, perder ou reenviar mensagem (ADR-75, ADR-96) |
| C0.9 | Integrar o transporte Chatwoot da ADR-96 ao ingress durável e à outbox, com resposta fixa montada pelo servidor. Depende de C0.2, X0.4 (após R3), C0.6 e C0.4d; ensaios que exigem sandbox aguardam P0.2 aprovado. A ADR-01 foi recusada: sem espelho pela Meta ou `HumanInbox` | integrador | Mensagem de teste entra pelo Chatwoot de desenvolvimento e recebe a resposta fixa uma vez; webhook repetido não duplica turno ou resposta; timeout é resultado desconhecido e reconcilia por leitura antes de reenviar; duas contas fictícias, em instalações separadas, não se veem; com humano no controle, não há resposta do bot |
| C0.10 | Contratos de domínio base: `Money`, referências da conta, `PriceBreakdown`, `PaymentPolicy`, recurso/reserva com validade, mídia, entrega, uso e eventos. Referências comerciais têm versão/origem/validade; operação declara agregado e precondições necessárias às ações da fase. Exemplos e fakes acompanham o contrato | `arquiteto-contratos` | Versão mínima publicada antes do consumidor; contratos de F2 detalham aceite, snapshot e recuperação antes dos conectores, sem antecipar kernel de clínica |
| C0.11 | Ponto único de autorização (ADR-21): `pode()` e `escopos_visiveis()`, crachás com escopo, classes de dados e três níveis de detalhe; matriz mínima (titular, gerente, atendente, bot) como teste do CI; auditoria de acesso a dado pessoal, financeiro e exportação; crachás da agência e canal da equipe derivados, nunca gravados (ADR-47); classes de dados que podem sair no canal da equipe (ADR-74) | `dev-core` | Teste da matriz verde; o contexto do bot de uma loja não contém dado que ela não pode ver; template da equipe com campo pessoal reprova |
| C0.12 | Gerador de dados fictícios: contas, empresas, marcas, lojas, catálogos e conversas, para testes e demonstrações (nenhum dado real no repositório) | `dev-core` | `fizzit` gera uma conta de demonstração completa com um comando; os testes usam só esses dados |
| C0.13 | Antes de C0.4a: decidir acesso a dados, chaves, cifra e provas de RLS; comparar topologias, custo, conexões, PITR e réplica; registrar orçamento, metas e perfil (ADR-65, ADR-70), hospedagem do Langfuse (ADR-85), Postgres no CI, papéis, migrations e classificação (ADR-83). Definir sessões curtas de leitura/escrita sem banco aberto durante modelo/rede (ADR-89) | integrador | Decisão e prova mínima de RLS antes do schema; preencher o manifesto de decisões produzidas no cartão, remover o ponto aberto e verificar os pacotes consumidores (ADR-93). Metas/resultados não medidos ficam pendentes; sem partições ou três clusters injustificados |
| C0.14 | Dispensada pela ADR-96: a ADR-01 foi recusada; não publicar `HumanInbox` nem implementar espelhamento pela Meta. O canal do piloto usa `ChannelTransport` v1 sobre Chatwoot | `arquiteto-contratos` | Sem entrega de código; manter o caminho pelo `ChannelTransport` da X0.4 |
| C0.15 | Entrada dos números (ADR-72): vínculo do número do Fizzit como canal da equipe e do número da marca piloto como canal do consumidor; credencial da marca no escopo da empresa dona; decisão com a loja sobre manter o número atual no app junto com a API, migrar ou adotar número novo, conforme o X0.5 | integrador | Mensagem de teste entra e sai pelo número da marca; aviso de teste à equipe sai pelo número do Fizzit; nenhum aviso de equipe aparece na conversa do consumidor; plano de aviso aos clientes registrado se o número mudar |
| C0.16 | Contrato de privacidade v1 (ADR-95): índice cego por conta e redação de número de cartão (Luhn) com separadores variados e candidato sobreposto; traz e corrige o commit local da equipe Codex (issue #22) | `arquiteto-contratos` | Todo o PAN some do texto, UUID, EAN, dinheiro e ids longos ficam intactos, 200 mil caracteres sem ReDoS, scanner do repositório barra os formatos |
| C0.17 | Redação de cartão com tabela de comprimento por bandeira (IIN), decisão da ADR-95: só é cartão o número com Luhn válido e comprimento que a bandeira do prefixo emite; inclui `Template.nome` como `NomeDeTemplate` (issue #24) | `arquiteto-contratos` | `wa_id` brasileiro redigido em 0 de 10 mil casos; 7 PANs públicos redigidos; lista independente de bandeiras ativas é cartão; fuzz contra a versão anterior sem PAN de bandeira perdido; separadores, vizinho sobreposto e 200 mil caracteres sem ReDoS continuam |
| C0.18 | Contrato de rotas v1 (`contracts/rotas.py`, ADR-52, ADR-59, ADR-81), pré-requisito da C0.4c: `DiretorioDeRotas.resolver` (consulta lida pelo core) e `CadastroDeVinculos.vincular` (comando), origem autenticada sem dado pessoal, rota com conta, canal, célula, vínculo e geração, conta desconhecida como resultado e erros tipados; uma célula e vínculos fixos | `arquiteto-contratos` | Fake `DiretorioFalso` passa nos casos de contrato, que reprovam reatribuição, conta padrão e origem crua; todo campo público ou interno; exemplo e nota no `contracts/CHANGELOG.md` |
| C0.7b | Segunda fatia da C0.7 (onda 3): id de correlação da entrada ao recibo gravado no envelope, na fila e na outbox; tempo-limite em chamada de conector. A C0.7a entregou a observabilidade mínima | `dev-core` | Um trace liga entrada, fila, turno, outbox e envio, sem telefone, nome ou texto do cliente |
| D3 | Decisões pendentes da onda 3, tomadas pela pessoa que orienta o projeto e registradas pelo integrador: provedor e orçamento do Postgres, bandeiras 7 a 9 e CVV (ADR-95), dono da amostragem na cauda e formato do id de conta, camada do saneamento | integrador | Cada decisão vira ADR ou issue fechado; o cartão publica as ADRs em `decisoes_produzidas` e libera a C0.8 |
| E3 | Evals e testes de integridade da conversa de teste: duplicidade, concorrência, queda, atraso, cancelamento e resultado desconhecido, depois da C0.9 | `engenheiro-evals` | Zero violações dos seis critérios bloqueadores; falha gera resposta ou alerta recuperável |

### Fatias do modelo de dados da F0

| Fatia | Depende de | Entrega mínima | Aceite |
| --- | --- | --- | --- |
| C0.4a | C0.13, C0.10 | Schema operacional com chave `(tenant_id, id)`, UUIDv7, FKs/índices por conta, RLS forçada e `SET LOCAL`; referências de empresa, marca, loja e local de estoque com um de cada no piloto | Duas contas isoladas, uma com duas lojas; erro sem conta; consulta e FK não atravessam conta; papel sem posse nem bypass de RLS |
| C0.4b | C0.4a | Classe de dado em cada campo usado, cifra por conta, chave de índice cego quando houver busca pessoal, credenciais no escopo dono e retenção legal quando existir dado retido; payload de pack versionado | Campo sem classe reprova; dado pessoal não aparece cru em log; teste de chave e credencial distingue duas contas e dois recebedores fictícios |
| C0.4c | C0.4a, C0.18 | Diretório com uma célula e vínculos fixos; geração sem validade aplicada na F0. Quarentena cifrada própria, com retenção, limite de bytes/backlog, taxa por célula/origem autenticada e deduplicação antes do tenant (ADR-57, ADR-71); reprocessa pelo ingress normal; código do plano de controle em `controle/`, implementando o contrato de rotas publicado em `contracts/rotas.py` pela C0.18 (ADR-81) | Conta desconhecida autenticada entra nos limites; evento sem autenticação não é guardado; saturação é contida e alerta agregado, sem ACK de entrada não persistida; reprocessar não duplica; reatribuição desabilitada |
| C0.4d | C0.4a, C0.4b | Entrada, operações e outbox por classe, deduplicação durável, recibos, alertas, uso idempotente e trava por conta. Classe transacional respeita precondições de domínio; políticas de cobrança/preparo/despacho são completadas na F2/F3 (ADR-68, ADR-90). Sequência e uma tentativa em voo por destinatário; transação por etapa no ponto de entrada (ADR-79, ADR-82, ADR-89) | Queda não perde trabalho nem repete efeito cegamente; repetir origem não duplica uso; operação inválida na admissão não inicia; resultado desconhecido é recuperável e observável; dois dispatchers preservam ordem de submissão, sem prometer ordem de entrega |

Entregas de autorização mínima (C0.11), classificação e roteamento continuam obrigatórias para o
piloto. API de agência, heranças administrativas completas, várias células, recortes de exportação
e particionamento por volume ficam na Trilha Plataforma; não são pré-requisitos destas fatias.

### Equipe Codex

| # | Tarefa | Subagente | Aceite |
| --- | --- | --- | --- |
| X0.1 | Spike do Chatwoot: responder às sete perguntas do plano com evidência (requests, respostas, latência p95), incluindo a inbox do tipo API que decide a ADR-01 | `dev-conectores` | `docs/spikes/chatwoot.md` com sim ou não por pergunta e o impacto de cada "não" |
| X0.2 | Ambiente Chatwoot de desenvolvimento (compose, conta de teste, inbox WhatsApp de teste, agent bot) | `dev-conectores` | `deploy/chatwoot/` sobe do zero com um comando documentado |
| X0.3 | Kit de testes de contrato: gravação de fixtures de provedor, replay sem rede, verificação contra os fakes de `contracts/` | `testador-contratos` | Suíte roda no CI sem rede contra `TransporteFalso`; implementação que viola o contrato é reprovada |
| X0.3a (#23) | Hardening de privacidade do kit: redigir PAN válido em cassettes; coordenar `sig` com #15 e PR #19 | `testador-contratos` | Ciclo registrar/salvar/abrir/reproduzir não mantém PAN na estrutura nem no arquivo; PR #19 contém a correção de `sig` |
| X0.3b (#25) | Fechar achados de segurança do cassete HTTP em prioridades P0–P2; testes de aceite primeiro por risco alto | `testador-contratos` | Cartão completo com testes funcionais, PII, armazenamento/replay, codificações, desempenho, erros e falsos positivos; execução só após geração do contexto |
| X0.5 | Levantamento de canais: capacidades, tipos de mídia aceitos, janela de resposta, regras de envio proativo, identidade e exigências de aprovação de WhatsApp, site e Instagram, para validar o C0.2; confirmar se a API do WhatsApp envia para grupos e como templates de serviço são aprovados (ADR-62); verificar se um número em uso no app WhatsApp Business pode seguir no app junto com a API, e o caminho para conectar o número de outra empresa antes e depois de virar Tech Provider (ADR-72) | `dev_conectores` | `docs/spikes/canais.md` entregue antes do merge do C0.2; o que não foi verificado fica marcado; resposta sobre o número da loja piloto antes da C0.15 |
| X0.4 | Pela ADR-96, implementar `ChannelTransport` v1 sobre Chatwoot, sem espelhamento Meta, `HumanInbox` ou C0.14. Não confundir status do inbox com entrega ao cliente | `dev-conectores` | Testes de contrato sem rede; idempotência por chave; reconciliação comprovada antes de reenvio após resultado desconhecido; status mapeado só com evidência; revisão cruzada Claude aprova |

#### Estado da onda 1 Codex · 2026-12-08

- **X0.3 entregue no PR #7, integrado à `main`:** o kit executa `casos_de_contrato()` contra
  `TransporteFalso` e demonstra que uma implementação que ignora a janela é reprovada. O PR também
  atualiza o README e filtra credenciais em texto livre nos cassetes.
- **X0.5 concluído como levantamento documental:** `docs/spikes/canais.md` está na `main` e registra
  capacidades, regras e itens não verificados. A elegibilidade e o comportamento da conta piloto
  continuam sem validação em sandbox.
- **X0.1 concluída:** ensaios e limites estão em [`../spikes/chatwoot.md`](../spikes/chatwoot.md). A repetição com `source_id` duplicou mensagens (7d = não); a ADR-96 publicada em `main` escolhe Chatwoot como transporte, sem espelhamento pela Meta. O ensaio 6a segue parcial.
- **X0.2 entregue sem inbox externa:** `deploy/chatwoot/start.ps1` subiu instalação limpa com um comando. A inbox de WhatsApp/Meta depende de conta e número de teste ainda não disponíveis.
- **X0.3a/X0.3b integradas no PR #19:** o cassete redige PAN, credenciais, PII e telefones internacionais
  conforme a política vigente da ADR-95; preserva apenas escalares `str`, `int` sem `bool` ou `None`
  nos campos de replay; rejeita fixtures contaminadas; e falha fechado nos limites de tamanho e
  profundidade. A issue #25 permanece aberta para acompanhar o risco de WAMID em campos de replay (ADR-98; migração de `id_evento` no #54, gate do #46) e
  os limites documentados.
- **X0.4 decidida, execução bloqueada:** a ADR-96 escolhe `ChannelTransport` sobre Chatwoot, sem espelho e sem C0.14; o PR #40 já alinhou a seção 7 em `main`. Antes do código, Codex precisa concluir R3 no issue #16; contexto não verifica R3. Depois, o conector ainda tem de provar reconciliação segura após timeout; a API não deduplica `source_id` e ausência imediata em GET não autoriza reenvio.

#### Passagem Codex para fechar a F0 · 2026-12-11

- **X0.3 original:** conclusão canônica registrada com o PR #7 e o teste do contrato de canal.
  O incremento atual integra ao executor Codex a suíte de `InterpretadorDeEvento` publicada pelo
  PR #76, com amostras sintéticas de outro formato e implementações negativas. Isso valida o kit,
  sem implementar Chatwoot nem aprovar os gates da entrada.
- **X0.3b/R3:** permanecem pendentes do scanner #74, da revalidação Codex e do registro do marco
  pelo integrador. X0.3 original não substitui esse aceite. Embora a divisão registre R3 como gate,
  `depende_de` dos cartões X0.4/X0.6 ainda não inclui R3; o integrador precisa alinhar esses cartões
  e as dependências aplicáveis de P0.2 antes da execução.
- **X0.4:** espera R3; nenhum código do conector foi iniciado nesta passagem. O contrato do
  interpretador já foi publicado no PR #76, mas o core ainda precisa migrar seu consumo.
- **X0.6:** espera a aprovação P0.2 e R3; acesso/resultado não são presumidos.
- O issue de sincronia #16 e os issues de tarefa mantêm o status e os aceites vigentes; antes de
  executar, conferir os corpos atuais, o estado canônico e os gates operacionais.

#### Estado das tarefas Claude · 2026-12-10

- **C0.16 concluída:** o PR #27 publicou o contrato de privacidade e fechou o issue #22; o PR #31 adotou a tabela IIN na ADR-95 e separou a implementação em C0.17. O risco documentado de cartão colado ao CVV/validade permanece fora do aceite entregue.
- **C0.4d implementada na branch `claude/f0-c04d-outbox`, aguardando revisão de segurança e merge:**
  `core/efeitos` com operações e outbox por classe, deduplicação por origem, sequência e uma
  tentativa em voo por destinatário, reconciliação por leitura antes de reenviar, escalada no prazo,
  alertas e trava por conta (detalhe em `core/efeitos/README.md`). Nenhum worker no `bootstrap/`
  liga o despachante ainda (C0.6 e C0.9); políticas de cobrança, preparo e despacho seguem na F2/F3.
- **C0.6 implementada na branch `claude/f0-c06-ingress`, aguardando revisão de segurança e merge:**
  os 12 aceites passam contra Postgres real. Envelope da conta e captura de mídia na transação da
  admissão, com texto redigido e remetente, WAMID e texto só cifrados (`core/entrada`); worker do
  turno com reivindicação por prazo e geração (`core/conversas`); controle bot/humano com versão
  na resposta do bot e na admissão da outbox (`core/envio`). Nada ligado no `bootstrap/`: os
  issues #46, #54 e #63 seguem abertos. Pendências: publicar `InterpretadorDeEvento` em
  `contracts/` (hoje provisório em `core.entrada.api`), downloader de mídia, aguardando humano
  (ADR-66) e índice cego do id da mensagem (finalidade nova no contrato de privacidade).
- **Gate da entrada (#54 e A1–A4 do #69) na branch `claude/f0-gate-entrada`, aguardando revisão
  de segurança e merge:** id do evento cifrado e por índice cego nas quatro tabelas da entrada,
  com deduplicação em todas as versões vivas do índice; mensagem venenosa recusada com 422 e alerta
  agregado, contida pela cota da origem; exceção do interpretador sem corpo na cadeia e alerta de
  entrega lenta; envelope ilegível sai da fila com alerta, teto de tentativas do turno, alerta de
  conversa sem resposta e varredura que exclui conversas ocupadas; operação conversacional só com
  agregado `conversa`. Nada ligado no `bootstrap/`. Pendências: ADR do destino da mensagem
  venenosa (escolha e alternativa em `core/entrada/README.md`), finalidade `ID_EVENTO` em
  `contracts.privacidade`, #46, #63 e o gate do conector (X0.4).
- **Core usa o contrato do interpretador (C0.6, pendência do PR #76) na branch
  `claude/f0-core-usa-contrato-interpretador`, aguardando revisão de segurança e merge:** a cópia
  provisória de `MensagemRecebida`, `MensagemInvalida` e `InterpretadorDeEvento` saiu de
  `core/entrada`; a `api` reexporta `contracts.interpretacao` v1. O core aplica `blindar` ao
  interpretador recebido (exceção crua vira `MensagemInvalida` sem cadeia; `MemoryError` passa sem
  o corpo) e mede a chamada contra `TEMPO_LIMITE_DO_INTERPRETADOR`, com o alerta
  `interpretacao_lenta`. Nada ligado no `bootstrap/`; ao ligar, `tamanho_maximo` da rota em até
  `TAMANHO_DE_REFERENCIA`. Seguem pendentes a finalidade `ID_EVENTO` e o issue #78.
- **Gate de ligação da entrada e da outbox (#67, #78 e #81) na branch `claude/f0-gate-67-78-81`,
  revisão de segurança aprovada com ressalvas, corrigidas na branch:** (#67) `id_externo` da
  outbox recusa WAMID real no envio, na reconciliação, no `Desfecho`, no `Reconciliado` e na
  leitura de `situacao`, sem citar o valor; envio ou leitura com WAMID fica `aceita` sem o id, com
  o alerta `id_externo_fora_do_contrato`, sem reenvio (M1). O #67 só fecha depois da ADR do
  integrador sobre a classe da coluna `efeitos_operacao.id_externo` (`pessoal` em claro;
  recomendação: reclassificar como `interna`, `core/efeitos/README.md`). (#78) o recibo do
  reprocesso leva o id do item da quarentena e `apagar_da_quarentena` só apaga o item dele; na
  colisão o recibo sai sem o id e a cópia fica (B2). (#81) a duração da interpretação que
  falha chega à `Entrada` por `evento.medida` e gera `interpretacao_lenta`. Nada ligado no
  `bootstrap/`; ao ligar, trava do `tamanho_maximo` e nenhum log de `BaseException` da entrega
  (`core/entrada/README.md`).
- **Issue #63 integrada na `main` (PR #72):** alertas do despachante gravados em `core.efeitos_alerta` na transação da transição e
  entregues depois do commit (reserva curta, coletor sem transação, confirmação curta, reentrega
  com o mesmo id). A `api` de `core/efeitos` serve a outros módulos; ligar o `alertar` do
  `Turnos` e os alertas da entrada a ela fica com a tarefa de ligação no `bootstrap/`.
- **ADR-100 implementada na branch `claude/f0-adr100-impl`, escolhas (1)(a) e (2)(a), aguardando
  revisão de segurança e merge:** (1) a mensagem que a interpretação recusa vira item da
  quarentena na própria conta (`motivo` `interpretacao`, chave e índice cego da conta, backlog,
  taxa e retenção da conta fora do orçamento da célula, alerta durável `interpretacao` e
  `descarte` por `registrar_alerta`), com 200 só depois do commit da cópia e 429 ou 503 quando ela
  não persiste; migration `202612111010_claude_entrada_quarentena_da_conta.sql` (coluna `motivo` e
  `CHECK` que amarra a conta ao motivo). (2) `core.efeitos_operacao.id_externo` passa a `interna`
  (`202612111000_claude_efeitos_id_externo_interna.sql`) e o id com forma de telefone segue o
  caminho do id fora do contrato, sem reenvio. Fecha o #67 e o A1 do #69. Nada ligado no
  `bootstrap/`; ao ligar: `limites_da_conta` da configuração de cada conta, job de
  `descartar_vencidas_da_conta`, entrega dos alertas do módulo `entrada`, leitura auditada (#46) e
  o pedido à equipe Codex de exigir no kit do conector (X0.4) id externo opaco curto, sem WAMID e
  sem forma de telefone.
- **Gate de ligação da entrada (#88 B1 a B4, #46 item 10 e B6) na branch
  `claude/f0-gate-88-46`, aguardando revisão de segurança e merge:** (B1) o reprocesso de item
  `sem_rota` que a interpretação recusa grava a cópia na quarentena da conta, com chave, limites e
  alerta durável da conta, e só então libera apagar o item da célula; se a cópia não persiste, a
  recusa volta e o item fica. (B4) colisão na quarentena da conta segue 200 sem gravar o corpo
  novo, com alerta durável `colisao`. (B2) o teste da devolução da taxa usa taxa 1. (B3)
  deduplicação antes dos limites da conta. (#46, item 10) `resumo` do corpo passa de SHA-256 sem
  chave a HMAC com a chave da conta do escopo; migration
  `202612121000_claude_entrada_resumo_com_chave.sql` falha fechada com linha antiga. (#46, B6)
  trava da quarentena por célula. Nada ligado no `bootstrap/`. Seguem pendentes: contador do
  backlog em tabela (B6), GRANTs mínimos (B5 do #46), job de descarte, leitura auditada do
  operador, teto HTTP, cota compartilhada entre processos, #88 B5 e I1 a I3 e #70 A5 a A8.

### Prompts de partida

Os prompts operacionais das duas equipes, a ordem das ondas e os checks de falha dos primeiros
passos estão em [`plano-f0-corda.md`](plano-f0-corda.md); a onda 3 está em
[`plano-f0-onda3.md`](plano-f0-onda3.md). Use aqueles prompts; este quadro guarda só tarefas, donos e
aceites.

## F1 a F6

### Preparação Codex da F1 · 2026-12-11

O [plano F1](plano-f1-corda.md) detalha os recortes de futuros cartões, dependências, prompts e
aceites. A [revisão do ritmo](revisao-ritmo-f1.md) registra o histórico consultado e as melhorias
aplicadas ao guia do líder. O planejamento não aprova a F0 nem ativa cartões F1 no gerador.

| Referência de preparação | Dono Codex | Dependência específica | Situação desta entrega |
| --- | --- | --- | --- |
| X1.1 · sync de planilha | `dev_conectores` | Contrato de catálogo/carga; core publicado para o ensaio integrado | Recorte e prompt preparados; implementação bloqueada pelos gates da fase |
| X1.2 · restaurante v0 | `dev_packs` | Catálogo, proposta e interface de pack | Recorte e prompt preparados; contratos ainda não publicados |
| X1.3 · notas privadas | `dev_conectores` | Porta privada e controle humano resolvidos; X0.4 | Recorte e prompt preparados; sem presumir suporte no `ChannelTransport` |
| X1.4 · medição do copiloto | `dev_aprendizado` | Fatos versionados e unidade de comparação definida | Recorte e prompt preparados; holdout F1 por conversa, distinto do marketing |
| X1.5 · kit de contrato | `testador_contratos` | Cada contrato específico publicado | Recorte e prompt preparados; dono dos testes combinado antes de delegar |

As referências acima ainda não são cartões em `tarefas/`; o integrador registra o plano F1 no
gerador e publica os cartões depois do gate F0. A situação vigente continua no issue de sincronia
e no estado canônico, com evidências por equipe. A implementação Claude mantém seus próprios
cartões e revisões; o plano mostra os pontos de consumo necessários à equipe Codex.

### Fases seguintes

O integrador detalha cada fase no mesmo formato (tarefas numeradas, subagente, aceite e prompts
de partida) antes de iniciar a fase, a partir dos gates e da capacidade disponível. Não se usa
uma semana de calendário como autorização automática. Instrumentação mínima de fatos existentes
entra no primeiro fluxo pertinente, pelo contrato e pela outbox; os jobs de aprendizado continuam
fora do turno e só avançam após o Gate de Dados.
