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
| C0.19 | Contrato de leitura de conversas e conferência antes do envio (ADR-110): id do contato para responder, última mensagem vista, recusa "conversa mudou", capacidade declarada e porta de leitura | `arquiteto-contratos` | Compatível com o v1; os casos reprovam leitor que pula mensagem ou esconde falha |
| C0.20 | Entrada por leitura (ADR-110): mensagem lida do canal vira envelope, com varredura, marca durável e alerta de varredura parada e de cliente sem resposta | `dev-core` | Aviso perdido, repetido ou fora de ordem dá um envelope por mensagem |
| C0.21 | Conferência antes do envio e nova resposta quando a conversa mudou (ADR-110) | `dev-core` | Resposta velha é encerrada sem envio; resultado desconhecido nunca vira resposta nova |
| C0.22 | Trava de log com texto livre e remoção do saneador (ADR-112) | `dev-core` | A trava reprova log com texto livre; suíte verde sem o saneador |
| C0.23 | Cartão pela forma visual (ADR-111, #116) | `arquiteto-contratos` | CVV e validade colados não vazam; limites aceitos documentados em teste |
| C0.24 | O atendente assume a conversa ao escrever e a devolve ao encerrar (ADR-115); inclui o encerramento no contrato de leitura | `dev-core` | O bot não fala no meio do atendimento humano; a troca vale na transação que grava as mensagens |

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
| X0.3 | Kit de contrato sem rede com respostas sintéticas escritas à mão (ADR-112) | `testador_contratos` | O mesmo executor verifica os casos de canal e de interpretação. Os fakes passam e as implementações que violam o contrato reprovam. |
| X0.3a (#23) | Histórico da redação de PAN e de `sig` no cassete HTTP (#15, PR #19) | `testador_contratos` | Concluída antes da remoção do cassete e dos testes no PR #205 (ADR-112). |
| X0.3b (#25) | Histórico da revisão de segurança do cassete HTTP | `testador_contratos` | A Codex revalidou a correção da #74 (PRs #105 e #100). O PR #111 registrou R3. O PR #205 removeu o cassete. |
| X0.3c (#127) | Exercitar a falha de leitura do `ReconciliadorDeEnvio` v1 (PR #128) | `testador_contratos` | A leitura falha resulta em `indeterminado` e não autoriza reenvio. A X0.3d cobre o reenvio seguro. |
| X0.3d (#157) | Exercitar no kit o reenvio seguro após timeout e leitura confiável `nao_efetivado` (PR #153 integrado) | `testador_contratos` | O kit usa os dois ganchos no fake e reprova quem bloqueia o reenvio seguro. O contrato exige o de falha de leitura de todos e o de timeout de quem responde `nao_efetivado` (#121). |
| X0.3g (#179) | Histórico da redação de credenciais Digest no cassete HTTP | `testador_contratos` | Dispensada pela ADR-112. O PR #180 tratou a #179. O PR #205 removeu o cassete e a #185 foi encerrada. O reenvio seguro pertence à X0.3d. |
| X0.5 | Levantamento de canais: capacidades, tipos de mídia aceitos, janela de resposta, regras de envio proativo, identidade e exigências de aprovação de WhatsApp, site e Instagram, para validar o C0.2; confirmar se a API do WhatsApp envia para grupos e como templates de serviço são aprovados (ADR-62); verificar se um número em uso no app WhatsApp Business pode seguir no app junto com a API, e o caminho para conectar o número de outra empresa antes e depois de virar Tech Provider (ADR-72) | `dev_conectores` | `docs/spikes/canais.md` entregue antes do merge do C0.2; o que não foi verificado fica marcado; resposta sobre o número da loja piloto antes da C0.15 |
| X0.4 | Pela ADR-96, implementar `ChannelTransport` v1 sobre Chatwoot, sem espelhamento Meta, `HumanInbox` ou C0.14. Não confundir status do inbox com entrega ao cliente | `dev-conectores` | Testes de contrato sem rede; idempotência por chave; reconciliação comprovada antes de reenvio após resultado desconhecido; status mapeado só com evidência; revisão cruzada Claude aprova |
| X0.4a (#194) | Tirar o marcador do `source_id`, que impede a entrega ao WhatsApp, e pôr em `content_attributes` | `dev-conectores` | Timeout depois da entrega é achado pelo marcador, com uma entrega só |
| X0.7 | Chatwoot por aviso e leitura (ADR-110): autenticar o aviso, ler conversas e conferir antes do POST. Feita pela equipe Claude, a pedido da pessoa que orienta o projeto | `dev-conectores` | Passa nos casos do contrato da C0.19, sem rede. A primeira [recusa observada após o recibo](../../connectors/chatwoot/README.md#status-de-entrega-adr-116) gera alerta sem reenvio (#204, ADR-116). A P0.2 revê o prazo e o caso de `enviada` sem mudança. |
| X0.8 | Remover o cassete HTTP (ADR-112) | `testador-contratos` | Suíte de conectores verde só com resposta sintética |
| X0.9 | O conector do Chatwoot informa quando uma pessoa resolveu a conversa (ADR-115), sem confundir com a resolução por tempo ou por automação | `dev-conectores` | Encerramento só com o nome de uma pessoa da conta; na dúvida, nenhum |

**X0.5 · complemento para a F2 em 2026-12-30.** O [levantamento de canais](../spikes/canais.md)
separa os limites de respostas rápidas do WhatsApp por formato. A mensagem interativa livre
aceita até três e o template de serviço aceita até dez. O conector do Chatwoot no Fizzit ainda
não declara suporte a esses botões.
Os dois formatos aguardam a sandbox da P0.2. O [roteiro de botões do WhatsApp](../spikes/canais.md#botões-do-whatsapp-em-mensagens-individuais)
detalha como verificar a ida e a volta do identificador e quais partes das perguntas 2 e 3
do [levantamento do Chatwoot](../spikes/chatwoot.md#resultado-por-pergunta) ficam de fora.
O teste de `opcao_id` virá quando o conector preencher esse campo.

**X0.8 (2026-12-22):** o cassete HTTP e os testes dele saíram do kit; ficam `verificar_contrato` e
os casos de contrato. As tarefas X0.3a, X0.3b e X0.3g descrevem o kit como era antes. O PR #205
integrou a remoção. A seção 7 do guia ainda aponta a X0.8 como bloqueada apesar da ADR-112.
O registro fica pendente até a equipe Claude conciliar o guia.

**X0.7 · leitura de opções na F2 (#298, #305).** Os testes do leitor do Chatwoot verificam que
digitar o rótulo ou o ID de um botão preserva o texto. Mensagens sintéticas com `opcao_id`,
`submitted_values` ou `button.payload` também não geram uma escolha, mesmo quando trazem o
rótulo junto (#334). Antes de preencher `MensagemRecebida.opcao_id`, falta verificar o retorno
na sandbox, definir no contrato o tratamento de opções externas ao Fizzit (#333) e garantir
que o consumidor trate o toque ou gere alerta.

**X0.9** entrou no PR #236. A resolução por uma pessoa da conta é reconhecida nos idiomas
previstos no cartão. Desde o #271, perder o nome de quem resolveu na releitura não devolve
a conversa ao atendente se a mensagem já vista conserva o ID e a hora (#244).
Os [testes do leitor](../../connectors/chatwoot/tests/test_leitura.py) simulam a exclusão de
uma resposta do celular com e sem a hora externa. Falta conferir na P0.2 se a caixa do
WhatsApp preserva essa hora (#256). O ensaio da X0.6 também depende da P0.2 (#118).

#### Estado da onda 1 Codex · 2026-12-08

- **X0.3 entregue no PR #7, integrado à `main`:** o kit executa `casos_de_contrato()` contra
  `TransporteFalso` e demonstra que uma implementação que ignora a janela é reprovada. O PR também
  atualizou o README e filtrou credenciais nos cassetes que existiam à época.
- **X0.5 concluído como levantamento documental:** `docs/spikes/canais.md` está na `main` e registra
  capacidades, regras e itens não verificados. A elegibilidade e o comportamento da conta piloto
  continuam sem validação em sandbox.
- **X0.1 concluída:** ensaios e limites estão em [`../spikes/chatwoot.md`](../spikes/chatwoot.md). A repetição com `source_id` duplicou mensagens (7d = não); a ADR-96 publicada em `main` escolhe Chatwoot como transporte, sem espelhamento pela Meta. O ensaio 6a segue parcial.
- **X0.2 entregue sem inbox externa:** `deploy/chatwoot/start.ps1` subiu instalação limpa com um comando. A inbox de WhatsApp/Meta depende de conta e número de teste ainda não disponíveis.
- **X0.3a e X0.3b concluídas:** o cassete redigia PAN, credenciais, PII e telefones internacionais
  conforme a ADR-95 da época. Preservava apenas escalares `str`, `int` sem `bool` ou `None`
  nos campos de replay, rejeitava fixtures contaminadas e falhava fechado nos limites de tamanho e
  profundidade. O PR #105 corrigiu os dois P1 do scanner M7 (#74), e a Codex revalidou X0.3b na `main`; a issue #25 foi fechada. O PR #111 registrou R3 em `estado-tarefas.yaml`. #46, #88 e #94 são gates/follow-ups operacionais da entrada C0.6, separados do aceite do cassete; a migração de `id_evento` da #54 foi concluída.
- **X0.3d (#157) integrada:** o PR #153 integrou o caso compartilhado de reenvio seguro e o
  PR #168 integrou a implementação, depois que o PR #155 registrou a X0.3c como concluída.
  A #121 definiu quando o contrato exige simular o timeout para testar o reenvio.
- **X0.4 entregue no PR #146:** a ADR-96 escolhe `ChannelTransport` sobre Chatwoot, sem espelho e sem C0.14; R3 foi concluída pelo PR #111. A ADR-108 do PR #139 fornece `Envio.conversa` e a referência para reconciliação; o PR #145 alinhou o fake comum e a suíte completa do canal passou sem filtros. Permanecem os gates de sandbox P0.2 e o limite do atraso assíncrono do provedor. A documentação pública do Chatwoot não publica um prazo máximo; no código v4.17.1, o POST agenda `SendReplyJob`, e a espera de 2 s para anexos não é um teto. Até medição autorizada na versão implantada, ausência do marcador segue `indeterminado` e não permite reenvio.

#### Passagem Codex para fechar a F0 · 2026-12-11

> Registro histórico anterior à ADR-108 e à implementação parcial da #141. O status vigente da X0.4 está na seção de gates atuais acima.

- **X0.3 original:** conclusão canônica registrada com o PR #7 e o teste do contrato de canal.
  O incremento atual integra ao executor Codex a suíte de `InterpretadorDeEvento` publicada pelo
  PR #76, com amostras sintéticas de outro formato e implementações negativas. Isso valida o kit,
  sem implementar Chatwoot nem aprovar os gates da entrada.
- **X0.3b e R3:** concluídas. A Codex revalidou X0.3b após a correção da #74 no PR #105; a issue
  #25 foi fechada. O integrador registrou R3 pelo PR #111 em `main@6342f05`.
- **X0.4:** o gate R3 foi satisfeito e o semáforo a libera, mas a execução está bloqueada pelo
  pedido de contrato #112. O cartão exige rejeitar reutilização da chave com outro envio mesmo
  após reinício; a porta atual não fornece store durável, e Chatwoot não deduplica `source_id`.
  Nenhum código do conector foi iniciado. O contrato do interpretador já foi publicado no PR #76,
  mas o core ainda precisa migrar seu consumo.
- **X0.6:** aguarda P0.2; R3 já foi concluída. Acesso e resultado não são presumidos.
- O issue de sincronia #16 e os issues de tarefa mantêm o status e os aceites vigentes; antes de
  executar, conferir os corpos atuais, o estado canônico e os gates operacionais.

#### Estado das tarefas Claude · 2026-12-15

Tudo abaixo está integrado na `main` e registrado em [`estado-tarefas.yaml`](estado-tarefas.yaml).
**Nada estava ligado no `bootstrap/`** na data deste retrato. A primeira conversa ponta a ponta
(C0.9) veio depois, com resposta fixa e só em ambiente de desenvolvimento
([`bootstrap/README.md`](../../bootstrap/README.md)); ensaio com a Meta segue esperando a P0.2.

- **Concluídas:** C0.1a (inventário, `8fe58d7`), C0.1b (PR #18), R1 (`3370775`), R2 (`2d8e208`,
  ADR-87 cumprida), C0.2, C0.10, C0.13, C0.16, C0.17 (PRs #27 e #31), C0.18, C0.4a a C0.4d
  (C0.4d: PRs #62, #66 e #72) e C0.6 (PRs #71, #76, #77, #80, #84, #87 e #93; ADR-100 aceita nos
  PRs #85 e #86). C0.14 dispensada pela ADR-96.
- **Ressalvas que seguem abertas** sem reabrir as tarefas: a rotação das chaves da cifra por conta
  (sem data; `core/base/README.md`) e o risco de cartão colado a CVV/validade, fora do aceite da
  C0.16. As issues #13 (observabilidade) e #38 (cifra por conta) foram fechadas. A #20 era do
  saneador, removido na C0.22 (ADR-112).
- **R3 (fecha as ondas 1 e 2) concluída em 2026-12-15:** os dois P1 do scanner foram corrigidos
  no PR #105 (#74), a Codex revalidou a X0.3b em `main@422c648` (PR #100, #25 fechada) e o
  integrador registrou o marco em `estado-tarefas.yaml`. A X0.4 fica liberada; a X0.6 ainda espera
  a P0.2.
- **X0.3c concluída em 2026-12-18:** PR #128 integrado em `67c907d`; a issue #127 fechou com
  o merge. O caso de falha de leitura resulta em `indeterminado`; reenvio após `nao_efetivado`
  ficou fora do recorte e entrou depois, pela X0.3d e pela issue #121.
- **Gates antes de ligar a entrada da C0.6:** #46 (itens 1 a 9 e B5), #64, #69 (A2/A3), #70 (A5/A8 e
  versão de controle), #88 (B5/I1/I3) e #94. Ao ligar, o `bootstrap/` precisa de
  `limites_da_conta` por conta, job de `descartar_vencidas_da_conta`, entrega dos alertas duráveis
  do módulo `entrada` e do `Turnos`, `tamanho_maximo` em até `TAMANHO_DE_REFERENCIA` (256 KiB),
  nenhum log de `args` nem de traceback de `BaseException` da entrega e o kit do conector (X0.4)
  exigindo id externo opaco curto, sem WAMID e sem forma de telefone (`core/entrada/README.md`).
- **D3 concluída em 2026-12-15 (ADR-101 a ADR-106):** Postgres em Docker local até o primeiro dado
  real e Cloud SQL em São Paulo com PITR antes dele; bandeiras 7 a 9 fora; cartão colado ao CVV
  detectado, com mensagem fixa de segurança; amostragem de 100% no piloto; id de conta `conta-` +
  16 aleatórios + verificador; saneador em `core/base`. Cada uma tem issue de implementação.
- **P0.2:** a escolha do número está na ADR-107 (coexistência, que depende da aprovação de Tech
  Provider e do ensaio do eco na X0.6); falta o número de teste e a sandbox da Meta aprovados.
- **Liberadas no semáforo:** X0.4 (conector do Chatwoot, equipe Codex), C0.7b (correlação de ponta a
  ponta), C0.11 (autorização por crachás) e C0.12 (gerador de dados fictícios). C0.8 está **parcial** (código, testes e runbook do restore
  entregues; RPO, RTO e ensaio de PITR esperam a instância gerenciada da ADR-101); C0.15 espera P0.2 e a aprovação de Tech Provider. A E3 e a C0.24 estão concluídas: os casos de `evals/core/test_integridade_da_conversa.py` passam sem falha conhecida, inclusive a réplica do cliente depois do atendente (#215).
- **Contrato do #125 (X0.4) decidido na ADR-108:** a reconciliação do Chatwoot lê pela conversa do
  envio (`conversa` opcional em `Envio` e `ConsultaDeReconciliacao`, `ConversaNoCanal`), sem busca
  global; sem a conversa a leitura é `indeterminado`. O PR #139 integrou o contrato em `e345088`;
  a X0.4 segue liberada e a implementação parcial está na branch local da issue #141. O fake comum
  ainda não propaga `Envio.conversa`; a equipe Claude acompanha isso na #144. A outbox tem teste
  PostgreSQL de serialização por destinatário (ADR-79). A prova em sandbox do marcador depende da
  P0.2. A R5 e a N4 (issue #143) estão resolvidas na ADR-117.
  O `bootstrap/` (C0.9) fornecerá a conversa do turno ao envio e à consulta.
- **Pendências de contrato e produto:** finalidade `ID_EVENTO` em `contracts.privacidade`, downloader de
  mídia, aguardando humano (ADR-66) e o aval de quem orienta para 100 ms e 256 KiB do contrato do
  interpretador.
- **Processo:** desde o PR #103, o título do PR cita o ID da tarefa ou `(sem-tarefa)`, conferido pelo
  workflow `pr-titulo`.

### Prompts de partida

Os prompts operacionais das duas equipes, a ordem das ondas e os checks de falha dos primeiros
passos estão em [`plano-f0-corda.md`](plano-f0-corda.md); a onda 3 está em
[`plano-f0-onda3.md`](plano-f0-onda3.md). Use aqueles prompts; este quadro guarda só tarefas, donos e
aceites.

## F1 a F6

### Entregas Codex da F1 · 2026-12-30

Os cartões do [plano F1](plano-f1-corda.md) entraram pelo PR #235. O
[registro de tarefas](estado-tarefas.yaml) reúne as evidências da construção. A observação da
F1b exige versão utilizável, amostra representativa e ao menos 14 dias (ADR-70 e ADR-76).

| Cartão | Dono Codex | Dependência específica | Entrega e próximo passo |
| --- | --- | --- | --- |
| X1.1 · sync de planilha | `dev_conectores` | C1.1 e C1.5 para publicar | O PR #242 integrou o conector e o #281 ligou a publicação em desenvolvimento (ADR-132). No [ensaio com itens fictícios](../../connectors/google_sheets/README.md#ensaio-com-uma-planilha-de-teste), a versão anterior continuou vigente após a recusa da carga. Falta ensaiar a releitura pelo `servir`, os alertas e a planilha de uma loja. |
| X1.2 · restaurante v0 | `dev_packs` | Catálogo, proposta e interface de pack | PR #243 integrado: pack e evals cobrem a ambiguidade, item fora da loja e resposta sem inventar preço/prazo/política; o `servir` monta o pack (C1.9); gate com modelo real segue como pendência do ensaio/piloto |
| X1.3 · notas privadas | `dev_conectores` | C1.3 e X0.4 | O PR #251 integrou a nota no Chatwoot e o #283 ligou o atendimento. Falta conferir a privacidade no WhatsApp de teste (P0.2). |
| X1.4 · medição do copiloto | `dev_aprendizado` | C1.4 | O PR #253 integrou os fatos e as métricas por grupo de conversas. Falta o dado de revisão de catálogo e política para medir `aproveitamento_correto` (#308). |
| X1.5 · kit de contrato | `testador_contratos` | C1.1 e C1.3 | O PR #253 integrou os casos de catálogo e nota em `connectors/_testing/`. Os casos passam nos fakes e reprovam implementações defeituosas. |

Do lado do core, a **C1.10** (`dev-core`, cartão em `tarefas/C1.10.yaml`) entrega as duas peças que a
ligação da C1.9 consome: o grupo sem sugestão, sorteado e gravado por conversa em `core/conversas`
(ADR-76), e a nota privada como efeito próprio da outbox em `core/envio` (ADR-58, ADR-125). Nada é
ligado por ela.

A **C1.9** liga o copiloto ao atendimento (`bootstrap/`), provada com modelo falso e Chatwoot
simulado. O `servir` o liga pelo arquivo de contas, e `publicar-copiloto` verifica e publica a
configuração: evals com o modelo da candidata e simulação aprovada por uma pessoa (ADR-139).

Em 2026-12-31 entraram no registro a C1.0, a C1.1, a C1.2 e a C1.5; em 2027-01-01, a C1.3, a C1.4,
de C1.6 a C1.10, a E1.1, de C2.2 a C2.5 e a C3.1, com o aceite de cada cartão conferido. Ficam sem
registro a C2.6 (falta o link autenticado; só a referência assinada entrou, #297) e a C2.7 (só o
recebimento da escolha entrou, #298). Para iniciar trabalho novo, confira
`python scripts/contexto.py --situacao <ID>`, gere o pacote completo e confirme as decisões que o
cartão exige.

### Planos executáveis da F1 à F3 · 2026-12-24

Pela ADR-119, F1, F2 e F3 podem ser construídas antes dos gates, sem ligar efeito real. As tarefas,
dependências, aceites e prompts estão em [`plano-f1-corda.md`](plano-f1-corda.md),
[`plano-f2-corda.md`](plano-f2-corda.md) e [`plano-f3-corda.md`](plano-f3-corda.md), com um cartão
por tarefa em `tarefas/`. Enquanto a equipe Codex está de férias, a equipe Claude faz as tarefas
dela, na pasta e no prefixo de branch da dona.

Contratos publicados para a F2 e a F3, sem consumidor ligado:

- C2.1 · pedido: `contracts/pedido.py`, com `casos_de_contrato()` em `contracts/fakes/pedido.py`
  (libera C2.3, C2.4, C2.6, C2.7, X2.3 e X2.4 para construção).
- C2.2 · pagamento: `contracts/pagamento.py` e `contracts/provedor.py`, com `casos_de_contrato()` em
  `contracts/fakes/pagamento.py` (libera C2.5 e X2.1 para construção).
- C2.9 · link de pagamento: e-mail do pagador, origem no recibo, correção de e-mail e negativas novas
  em `contracts/pedido.py`; recusa neutra e lista por período em `contracts/pagamento.py`. Os casos
  são `casos_do_link()`, nos dois fakes (libera C2.4 e X2.5 para construção).
- C3.1 · entrega: `contracts/entrega.py`, com `casos_de_contrato()` em `contracts/fakes/entrega.py`
  (libera C3.2 para construção; a X3.2 espera a escolha do provedor).
- X2.1 · Mercado Pago (PRs #255 e #273) em `connectors/mercadopago/`, só contra provedor simulado e sem
  ligação no `bootstrap/`. O que falta conferir em sandbox está em
  [`../spikes/mercadopago.md`](../spikes/mercadopago.md).
- X2.2 e X3.1 · levantamentos de [geocoding](../spikes/geocoding.md) e
  [entrega](../spikes/entrega.md) no PR #237. A zona de entrega ainda precisa de definição.
  A X3.2 exige a escolha do provedor em ADR e o registro da C3.1.
- X2.3 · seleção e resumo do pedido do restaurante (PR #296) em `packs/restaurante/pedido.py`, sem
  consumidor ligado. A pausa prevalece sobre a planilha e depende da C2.14 (ADR-143).
  O [ensaio do pack](../../evals/packs/restaurante/test_pedido.py) troca o destino sem mudar a
  taxa e simula o resultado do envio. O kernel nega a confirmação sem envio efetivado para a
  revisão vigente (ADR-136 e ADR-140). A suíte cobre o resumo no limite do transporte
  Chatwoot e a recusa uma unidade UTF-16 acima, com cliente simulado.
  A C2.8 ainda precisa testar se a mensagem na conversa do cliente contém o endereço da nova
  revisão, mesmo com a mesma taxa, e gerar alerta se o resumo necessário faltar ou exceder o
  limite do canal (#305).

Core da F2 construído, sem ligar:

- C2.3 · reserva: `core/recursos`, com saldo por local, reserva ligada à revisão e trava por cobrança
  aberta. O kernel (C2.4) chama `reservar`, `liberar` e `consumir`; a cobrança (C2.5) chama
  `abrir_cobranca` e `encerrar_cobranca`. Agenda e estoque de sistema externo ficaram de fora.
- C2.4 · pedido: `core/kernel`, com revisão, confirmação com limites, aceite, preparo, cancelamento e
  vencimento, e e-mail do pagador cifrado. A cobrança entra por porta: a C2.5 liga
  `ler_cobrancas` e `gravar_efeitos` ([`core/kernel/README.md`](../../core/kernel/README.md)).
  Falta publicar por loja os prazos e limites que a porta `ler_venda` exige.
- C2.5 · cobrança: `core/pagamentos`, com emissão, varredura, conferência diária, estorno, exceções
  para uma pessoa e conferência depois de um restore
  ([`core/pagamentos/README.md`](../../core/pagamentos/README.md)). Falta a ligação (C2.8) e publicar
  por empresa os prazos, limites e o teto de `PoliticaDePagamento`.
- C2.10 · link de pagamento: `core/kernel`, com o link, a tabela da página, o pedido de confirmação e a
  execução dele, e o nome cadastral em `core/organizacao`. Faltam a ligação (C2.8) e publicar por loja
  os prazos de `PoliticaDoLink`.
- C2.11 · página pública: `bootstrap/pagina`, em processo próprio, com um teste de ataque por item de
  "Segurança da página pública". A C2.8 manda o link com `endereco_do_link`, atende os toques e alerta
  se eles param. Para publicar faltam o endereço (ponto em aberto do guia), o proxy com HTTPS, o
  pagamento de teste que confere quem recebe e o ensaio de ataque por quem não a construiu.

Registrado para construir (ADR-128 e ADR-143, pausa pelo gerente):

- C2.13 · contrato do comando de disponibilidade, publicado em `contracts/disponibilidade.py`
  (ADR-145).
- C2.14 · pausa e volta de item no core, em `core/catalogo`, acima da disponibilidade da planilha.
  Falta quem a chame e publicar, por loja, a validade da lista e os apps (C2.15).
- X2.6 · comandos do gerente no pack restaurante (equipe Codex).
- C2.15 · áudio do gerente numa caixa de equipe de teste, com a lista do que pausar à mão.

Registrado para construir (ADR-141, venda por fora do Fizzit):

- C2.12 · pausa por limite de estoque, com aviso e os botões "Acabou" e "Ainda tem". Precisa antes,
  por contrato, da referência assinada de comando sobre estoque, e do pack, o template do aviso
  (equipe Codex).
- Ainda sem cartão: marcar item acabado ao recusar pedido e pedir a contagem na abertura da loja.

Entregas e pré-requisitos da equipe Codex na F2, sem ativação real:

- X2.4 · templates de serviço: PR #300 integrado em `6fd9a1b`; o pack declara mensagens semânticas
  para equipe, cliente e titular da conta, sem nomes de provedor. O `Template` do contrato leva os botões, e
  `tests/test_templates_da_equipe.py` passa os templates de equipe pelo validador do core (ADR-74).
  O envio entra na C2.8.
- X2.5 · Mercado Pago: a publicação da C2.9 no PR #351 liberou os ajustes do conector. A branch
  `codex/f2-x25-mercadopago` implementa a recusa neutra para e-mail inválido e a lista paginada de
  cobranças, com 113 casos do conector passando sem rede. A lista não se liga ao `bootstrap/`; não
  houve ensaio em sandbox, e a tarefa aguarda revisão e integração do PR.

**Conteúdo da X2.4 (#305, revisões dos PRs #307, #315, #321, #324, #330 e #337)** — O aviso de cancelamento
antes do pagamento omite quem cancelou. O aviso de Pix explica como usar o código. Na solicitação
e na confirmação do estorno automático, cliente e titular veem o motivo. Na cobrança duplicada,
os avisos de solicitação dizem que o pedido continua pago e os de confirmação tratam apenas
do estorno. O aviso de pagamento tardio sem recurso informa que o pedido continua encerrado.
O titular vê também a loja. Quando a conciliação confirma a devolução integral de uma cobrança
do pedido, o aviso ao cliente se limita a essa cobrança e orienta a consultar a loja.

**Antes de ligar o envio na C2.8**, aplicar os [critérios de devolução do pack](../../packs/restaurante/README.md#devolução-solicitada-e-estorno-confirmado).
Conferir operação, motivo, estado atual e, na confirmação automática, `Estorno.valor` (ADR-63).
Bloquear confirmações divergentes ou sem prova, inclusive `JA_DEVOLVIDA` sem leitura individual,
e gerar alerta sem consumir a chave de envio. Definir o canal do titular e como atualizar cliente
e titular quando uma solicitação passa a uma pessoa.
No aviso de pedido novo e no lembrete, montar itens estruturados, total e referência assinada
do botão a partir da mesma revisão. Se a mensagem não couber no canal, gerar alerta.

### Fases seguintes

O integrador detalha cada fase no mesmo formato (tarefas numeradas, subagente, aceite e prompts
de partida) antes de iniciar a fase, a partir dos gates e da capacidade disponível. Não se usa
uma semana de calendário como autorização automática. Instrumentação mínima de fatos existentes
entra no primeiro fluxo pertinente, pelo contrato e pela outbox; os jobs de aprendizado continuam
fora do turno e só avançam após o Gate de Dados.
