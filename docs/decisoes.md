# Registro de decisões

Decisões de arquitetura já tomadas. Não reabra sem motivo novo; para mudar, acrescente uma linha
nova que substitui a anterior. O detalhe de cada ADR (contexto, alternativas, consequências,
migração e sinais de que está errada) está na revisão de arquitetura do plano técnico interno.

| ADR | Data | Status | Decisão | Por quê |
| --- | --- | --- | --- | --- |
| ADR-01 | 2026-12-07 | Recusada (substituída pela ADR-96) | O core recebe as mensagens direto da Meta e responde pela Meta; o Chatwoot vira uma inbox do tipo API que espelha a conversa. O estado bot/humano mora no core. | Tira o Chatwoot do caminho do bot e deixa uma fonte única de verdade. Decide o spike da F0 (pergunta 7). |
| ADR-02 | 2026-12-07 | Aceita (ampliada pelas ADR-50 e ADR-55) | O ingress valida, deduplica pelo id da Meta, grava em `inbound` e responde 200 na hora; um worker processa uma conversa por vez (`SKIP LOCKED` + lock por conversa). | Nenhuma mensagem se perde se o processo cair; lock e agrupamento ficam simples. |
| ADR-03 | 2026-12-07 | Aceita | Uma versão de pack por deploy. Comportamento novo entra atrás de flag por tenant; mudança incompatível vira módulo novo (`restaurante_v2`). Flag ligada em todos os tenants sai do código em até duas fases. | Python não carrega duas versões do mesmo pacote num processo. |
| ADR-04 | 2026-12-07 | Aceita | Modo sem LLM: pedido por botões e listas a partir do catálogo e do kernel, acionado por circuit breaker no provedor do modelo, por teto de gasto do tenant ou por flag. | A loja continua vendendo com o modelo fora do ar. |
| ADR-05 | 2026-12-07 | Aceita | Aprendizado fora do caminho crítico: eventos gravados no turno; bandit e modelos em jobs que atualizam uma tabela de decisão; o kernel lê com tempo-limite e usa a variante de controle sem resposta. ML nunca altera rascunho, preço ou pedido. | Falha de ML não derruba venda (princípio: ML recomenda, não escreve verdade primária). |
| ADR-06 | 2026-12-07 | Aceita (ampliada pela ADR-85) | Cota de turnos por tenant, teto diário de gasto de LLM por tenant, envio de jornadas com taxa por número, tempo-limite em toda chamada de pack e de conector, circuit breaker por provedor e por tenant, id de correlação de ponta a ponta. | Uma loja ou um provedor não derruba os outros; toda falha é rastreável. |
| ADR-07 | 2026-12-07 | Aceita | Canais por contrato. O `ChannelTransport` é genérico: cada canal declara o que suporta (botões, listas, mídia, templates, envio proativo, janela de resposta) e o core nunca decide pelo nome do canal. O contato tem uma identidade por canal (WhatsApp, site, Instagram, API), unidas só com verificação. Packs descrevem o conteúdo (resumo, opções, ações) e o conector do canal desenha. Jornadas seguem a política de envio de cada canal. Um canal genérico por API (HTTP + webhook) recebe canais futuros sem código no core. Ordem: WhatsApp (F0–F2), API genérico (F1), site (F3), Instagram (depois da F4, após revisão de app na Meta). | O Fizzit é multicanal; corrigir o contrato antes de publicá-lo evita refazer conectores, packs e a base de contatos depois. Sem identidade por canal, a mesma pessoa vira vários clientes e recompra, histórico e exclusão de dados (LGPD) quebram sem aviso. |
| ADR-08 | 2026-12-07 | Substituída pela ADR-19 | Unidades dentro do tenant. Catálogo, disponibilidade, horário, fuso, área de entrega, número de canal, atendentes, pedidos e agenda pertencem a uma unidade. Todo tenant nasce com uma unidade padrão. | Redes e clínicas com vários endereços entram sem migrar todas as tabelas e o kernel. |
| ADR-09 | 2026-12-07 | Aceita | Preço decomposto. O rascunho guarda linhas, ajustes (promoção, cupom, convênio, preço por canal), taxas e total, cada valor com a origem. Dinheiro é `int` em centavos acompanhado da moeda. | Promoções e listas de preço entram sem mudar o snapshot, o resumo e as evals. |
| ADR-10 | 2026-12-07 | Aceita (ampliada pela ADR-51) | Pagamento como política por ação: antecipado, sinal, na entrega, por terceiro (convênio) ou nenhum. Uma transação pode ter vários pagamentos. | Pagamento na entrega, sinal de reserva e convênio cabem sem refazer a máquina de estados do kernel. |
| ADR-11 | 2026-12-07 | Aceita (ampliada pelas ADR-39, ADR-41, ADR-57 e ADR-95) | Uma chave de cifra por tenant para dados pessoais, guardada cifrada por uma chave mestra no cofre. Apagar a chave do tenant torna ilegível o que restou dele, inclusive em backups. | Saída de cliente com exclusão real (LGPD) e vazamento de uma chave não expõe todos os tenants. |
| ADR-12 | 2026-12-07 | Aceita (ampliada pela ADR-22) | Configuração do tenant como dado versionado no banco, com histórico, auditoria e API. Arquivos YAML em git viram formato de importação e exportação. | Mudança de regra não exige deploy; operadores do código aberto não dependem do nosso fluxo de git. |
| ADR-13 | 2026-12-07 | Aceita (corrigida pela ADR-18) | O Fizzit é hospedado por nós para várias agências. Hierarquia: operador (agência) → tenant (negócio) → unidade. Toda tabela tem `operator_id` e `tenant_id`; RLS isola por operador e por tenant; papéis e permissões existem em cada nível. A instalação própria continua possível com um operador só. | Adicionar o nível de operador depois mudaria as políticas de isolamento de todas as tabelas. |
| ADR-14 | 2026-12-07 | Aceita (precisada pela ADR-55) | Mídia na entrada: áudio, imagem e documento são guardados por tenant (com retenção), referenciados na mensagem e processados em segundo plano (transcrição de áudio). Comprovante enviado pelo cliente nunca confirma pagamento. | No WhatsApp muita conversa é por áudio e o cliente manda print de comprovante. |
| ADR-15 | 2026-12-07 | Aceita | Registro de uso no core, só de inserção e auditável: mensagens, tokens, templates, pedidos e valor vendido por tenant e unidade. Separado dos eventos de aprendizado. | Cobrança das lojas precisa de número exato, que os eventos de ML (assíncronos e da outra equipe) não garantem. |
| ADR-16 | 2026-12-07 | Aceita (ampliada pela ADR-50) | API de saída: o core publica eventos de domínio (pedido criado, pedido pago, agendamento confirmado) por webhook assinado, com retry e reenvio. | Sistemas das lojas (PDV, ERP) se integram por eventos, sem integração sob medida por cliente. |
| ADR-17 | 2026-12-07 | Aceita (restrita pela ADR-23) | Plugins por entry points do Python: o `bootstrap/` descobre packs e conectores nos grupos `fizzit.packs` e `fizzit.connectors`, inclusive de pacotes externos, contra os mesmos contratos. | A comunidade publica packs e conectores sem PR neste repositório. |
| ADR-18 | 2026-12-07 | Aceita (corrigida pelas ADR-49, ADR-52 e ADR-53) | Tenancy centrada na conta. A conta (tenant) é a fronteira de isolamento, cobrança e ciclo de vida, porque é a controladora dos dados. A agência não é coluna nas tabelas de dados: é uma relação com vigência no plano de controle. Banco compartilhado com chave primária `(tenant_id, id)`, índices e chaves estrangeiras começando por `tenant_id`, ids UUIDv7. Escrita sempre numa conta (`app.tenant_id`); leitura agregada com a lista de contas permitidas (`app.tenant_ids`). Diretório de células no plano de controle (começa com uma). Restaurar uma conta = restaurar a célula num banco temporário e importar a conta com trava de escrita. Padrões incorporados de um projeto anterior: fachada única de resolução, trava de escrita por conta, varredura de contas para jobs, roteamento de webhook por família, provisionamento idempotente e referência de conta com HMAC nos logs. Schema por agência descartado. | Loja que troca de agência vira uma linha alterada, não uma migração. Compatível com Postgres distribuído (Citus) por `tenant_id` se um dia precisar. |
| ADR-19 | 2026-12-07 | Aceita | Organização da conta: empresa (CNPJ, recebedor do Pix, nota, controladora), marca (o que o consumidor vê: nome, persona, catálogo, canais, consentimento de marketing), loja (operação física: endereço, horário, área, equipe) e local de estoque, ligados por relações e não por uma árvore rígida. Contas com uma loja nascem com um de cada, invisíveis. Empresas que não podem ver os clientes umas das outras são contas diferentes, ligadas por uma relação de rede no plano de controle (franquia, depois). | Grupos com vários CNPJs, cozinhas com várias marcas e redes com operações diferentes entram sem remodelar consentimento, catálogo e pagamento. |
| ADR-20 | 2026-12-07 | Aceita (ampliada pelas ADR-51, ADR-54, ADR-67 e ADR-69) | Recursos e reserva. O core tem recursos com dono configurável (produto em local de estoque, agenda de profissional, quarto) e reserva com validade ligada à revisão do rascunho, feita por uma atualização condicional atômica. Cada loja aponta para locais de estoque próprios, compartilhados ou mistos. Modos de controle por item: quantidade, disponível/esgotado, sem controle; receita por insumo depois. A fonte da verdade do estoque é escolhida por local (Fizzit ou sistema externo), com estoque de segurança para quem não integra. | Nunca vender a última unidade duas vezes, nem marcar o mesmo horário ou quarto duas vezes, em qualquer segmento. |
| ADR-21 | 2026-12-07 | Aceita (ampliada pelas ADR-37, ADR-47 e ADR-86) | Autorização por crachás dentro da conta. Todo dado tem escopo dono (conta, empresa, marca, loja); toda pessoa tem crachás (papel + escopo, herdados para baixo); papéis liberam classes de dados (conversas e clientes, pedidos, estoque, catálogo e preço, financeiro, configuração, relatórios) em três níveis (completo, sem dados pessoais, agregado). Compartilhamento entre lojas só por regra explícita do titular. O bot tem crachá: o contexto do modelo é montado pelo mesmo ponto de decisão. Ações não delegáveis do titular. Ponto único `pode()` / `escopos_visiveis()`, matriz testada no CI e auditoria de acesso sensível. | Uma loja vê da outra só o que o dono liberou, e o modelo nunca recebe o que aquela loja não pode ver. |
| ADR-22 | 2026-12-07 | Aceita (delimitada pela ADR-64) | Configuração em herança (plataforma → pack → conta → empresa e marca → loja) e publicação versionada: toda mudança passa por validação automática, suítes de eval do pack contra a configuração nova e uma conversa de simulação antes de valer, com volta à versão anterior em um clique. | Configuração publicada por agência é um deploy sem CI; sem isso vira a maior fonte de incidente. |
| ADR-23 | 2026-12-07 | Aceita | Na versão hospedada, só rodam no processo packs e conectores de uma lista fechada, revisados e assinados por nós. Plugins de terceiros rodam em instalação própria ou fora do processo, falando com o Fizzit por HTTP e webhook. | Código de terceiros no mesmo processo enxergaria conexão, segredos e contexto de outras contas; crachás e RLS não protegem contra código de dentro. |
| ADR-24 | 2026-12-07 | Aceita | Compromissos com o consumidor (prazo, desconto, troca, reembolso, garantia, brinde) só saem de dado estruturado ou de texto aprovado pela loja, nunca redigidos pelo modelo. Suíte de eval de promessa não autorizada. Revisão jurídica antes do piloto. | No Brasil a oferta vincula o fornecedor (CDC); o kernel protege o preço, mas respostas abertas ainda podem prometer. |
| ADR-25 | 2026-12-07 | Aceita | O dinheiro do consumidor vai sempre direto para a empresa da loja, pelo provedor dela. O Fizzit não faz split nem custódia: cobra agência ou conta por fatura a partir do registro de uso. O Fizzit não emite nota fiscal; os eventos de saída alimentam o emissor da loja. | Mantém o Fizzit fora da regulação de arranjos de pagamento; confirmar os limites com advogado. |
| ADR-26 | 2026-12-07 | Aceita (ampliada pelas ADR-62, ADR-63, ADR-72 e ADR-74) | A equipe da loja é um canal: pedido para aceitar, atraso e alertas chegam no WhatsApp do gerente ou do grupo da loja, com botões, pelo mesmo motor de canais e crachás. Comandos com efeito financeiro (estorno) só no console, com login. | Quem prepara o pedido está na cozinha, não olhando o inbox; aceite que depende de inbox gera pedido pago sem preparo. |
| ADR-27 | 2026-12-07 | Aceita (ampliada pela ADR-86) | Mídia é entrada não confiável: transcrição e leitura de imagem entram marcadas como fala do cliente e passam pelas suítes de injeção. O modelo é fixado pela versão datada, com evals reais semanais e troca de versão por canário de agência. | Print e áudio também carregam instrução; o provedor pode mudar ou descontinuar o modelo por baixo do mesmo nome. |
| ADR-28 | 2026-12-07 | Aceita | Reputação compartilhada na Meta: verificação da agência na entrada, teto de marketing por conta, monitoramento da nota de qualidade de cada número, suspensão de conta com um botão e termos de uso que proíbem abuso. | Como Tech Provider de todos os números, o abuso de uma agência pode atingir todas. |
| ADR-29 | 2026-12-07 | Aceita (ampliada pelas ADR-77, ADR-83 e ADR-87) | Revisão proporcional ao risco: PRs com limite de tamanho; revisão humana completa no que tem rótulo de segurança, dinheiro, tenant ou contrato; resumo dos revisores-agentes no resto. Testes de arquitetura no CI: toda tabela com política RLS, matriz de autorização completa, nenhuma consulta sem escopo, nenhum contrato quebrando consumidor. Higiene do repositório aberto: varredura de segredos, Dependabot, análise de código e proteção da branch principal. Agentes de desenvolvimento nunca recebem credencial de produção. | Com duas equipes de agentes, a revisão humana é o gargalo; quanto mais o CI barra sozinho, menos ela precisa pegar. |
| ADR-30 | 2026-12-07 | Proposta | Licença e governança antes de publicar: definir entre manter MIT (adoção máxima, qualquer um pode hospedar o Fizzit como concorrente) ou AGPL-3.0 com termo de contribuição (CLA) que preserve o direito de licença comercial. Sem essa decisão, o repositório não vai a público. | Trocar a licença depois exige a concordância de cada contribuidor; a escolha afeta o negócio hospedado. |
| ADR-31 | 2026-12-07 | Aceita (ampliada pelas ADR-56 e ADR-75) | O espelho no inbox respeita os crachás: uma inbox por loja ou marca, membros sincronizados a partir dos crachás, e quem não pode ver dado pessoal não recebe acesso ao inbox (ele não mascara campos). | Sem isso, o espelho no Chatwoot fura a autorização por crachás. |
| ADR-32 | 2026-12-07 | Aceita (ampliada pelas ADR-62 e ADR-79) | Status de entrega de toda mensagem de saída (enviada, entregue, lida, falhou). Falha em mensagem crítica (resumo, confirmação, Pix, aceite) aciona alternativa: template, outro canal, handoff ou alerta. | Mensagem que não chegou é falha silenciosa: o cliente nunca viu o resumo ou o Pix. |
| ADR-33 | 2026-12-07 | Aceita | Dados versionados: payload de pack em JSONB com `payload_version` e conversores de versões antigas; embeddings guardam o modelo que os gerou. | Com uma versão de pack por deploy, dados antigos precisam continuar legíveis quando o pack muda. |
| ADR-34 | 2026-12-07 | Aceita (ampliada pela ADR-85) | Provedor e configuração do LLM escolhidos por pack e por conta (provedor, região, retenção). Dado de saúde só vai ao modelo com base legal e configuração aprovada. Registro de decisão e transcrições são dado pessoal: ficam sob a chave da conta e com retenção. | Clínicas e transferência internacional exigem escolher o provedor sem mexer no código. |
| ADR-35 | 2026-12-07 | Aceita (ampliada pela ADR-70) | Orçamento de latência por etapa (ingress, fila, agrupamento, modelo, kernel, envio) e economia unitária medida desde o piloto: custo por conversa e por pedido (LLM, Meta, inbox, infraestrutura) antes de definir preço. | Bot lento no WhatsApp perde venda, e preço sem custo medido pode ter margem negativa no pico. |
| ADR-36 | 2026-12-07 | Aceita (ampliada pelas ADR-70 e ADR-78) | Modelar para muitos, operar com um. Schema e contratos nascem multi-conta, multi-marca e multi-loja; a implementação segue só o que o piloto precisa. Dois gates: Gate Piloto (pedido real pago ponta a ponta na empresa piloto) e Gate Plataforma (antes da primeira agência externa: agência como relação e API de console, publicação de configuração com simulação, importação de cardápio, verificação de agência e tetos, Tech Provider aprovado, licença decidida, economia unitária validada, plugins em lista fechada, restauração por conta ensaiada). | Evita construir plataforma para milhares de lojas antes de provar o produto com uma. |
| ADR-37 | 2026-12-07 | Aceita | Classificação de dados no schema: cada coluna, cada campo de payload de pack, cada campo personalizado e cada tipo de mídia tem uma classe (pública, interna, pessoal, sensível, financeira/fiscal). Uma fonte só comanda cifra, nível "sem dados pessoais" dos crachás (gerado por máscara), retenção, modo de exclusão, exportação LGPD, redação de logs e traces, gerador de dados fictícios e o teste de dados sensíveis. Coluna nova sem classe reprova no CI. | Sete regras que hoje vivem em lugares diferentes deixam de divergir. |
| ADR-38 | 2026-12-07 | Substituída pela ADR-53 | Pacote de conta: um formato único, assinado e com manifesto sem dados pessoais, que exporta e importa tudo de uma conta (tabelas com `tenant_id`, mídia, configuração versionada, referências do plano de controle), com recorte opcional por empresa ou marca. Serve para restaurar uma conta, mover de célula, portabilidade LGPD, separar parte de uma conta vendida e montar ambiente de teste anonimizado pela classificação. | Um código para cinco usos; ensaiar um prova os outros. |
| ADR-39 | 2026-12-07 | Aceita | Exclusão em três modos, comandada pela classificação: apagar (conversas), anonimizar (pedidos: valor e data ficam, cliente vira anônimo) e reter por obrigação legal (registros fiscais e de pagamento, pelo prazo da lei). O que fica retido é anonimizado e cifrado com uma chave de retenção separada da chave da conta. A exclusão de um cliente espera o pedido aberto fechar. A janela de expiração dos backups fica documentada no contrato. Prazos legais a confirmar com contador ou advogado. | Apagar a chave da conta não pode destruir o que a lei manda guardar. |
| ADR-40 | 2026-12-07 | Substituída pela ADR-52 | Plano de controle em banco próprio, pequeno e mantido em cache nos processos. Ele guarda o roteamento global "identificador do canal → conta → célula" com versão: mudança invalida o cache na hora, e mensagem com versão divergente ou identificador desconhecido vai para quarentena com alerta. Se o plano de controle cair, o ingress segue pelo cache. | Com células, o plano de controle não pode morar numa delas; e cache desatualizado é a única falha capaz de misturar contas. |
| ADR-41 | 2026-12-07 | Aceita (corrigida pelas ADR-49 e ADR-55; índice cego detalhado na ADR-95) | Armazenamento: tabelas que só crescem (entrada, outbox, eventos, uso, registros de decisão) particionadas por tempo, com retenção por remoção de partição; filas em tabelas próprias com limpeza automática agressiva. Busca vetorial exata por conta (índice comum por `tenant_id`, sem HNSW), com índice aproximado parcial só para conta grande; cardápio buscado por semelhança de texto sem acento. Mídia baixada na hora (a URL da Meta expira em minutos), cifrada com a chave da conta, em prefixo por conta com ciclo de vida por classe, aberta por link assinado curto e com varredura de malware em documentos. Índice cego com chave por conta. Número de pedido por loja com contador atômico. | Evita inchaço no pico, busca que some resultados, mídia perdida ou fora da exclusão e pessoas cruzáveis entre lojas. |
| ADR-42 | 2026-12-07 | Aceita | Armadilhas de RLS proibidas e testadas: view sem `security_invoker`, view materializada sobre dado de conta (agregados vão para tabelas comuns com RLS), função `SECURITY DEFINER` sobre dado de conta e papel que pula a RLS em processo da aplicação ou job. | São as portas que o teste de isolamento por consulta não pega. |
| ADR-43 | 2026-12-07 | Aceita (ampliada pela ADR-78) | Camada de acesso a dados com suporte a chave composta, configuração por transação e cifra por coluna, decidida na F0 (por exemplo SQLAlchemy 2 ou psycopg com construtor de consultas). ORM que force chave simples fica de fora. Conferir o que o projeto base usa. | Trocar a camada de dados depois do primeiro módulo custa reescrever todos. |
| ADR-44 | 2026-12-07 | Aceita | Cadastros variáveis no mesmo Postgres: núcleo em colunas (o que o kernel filtra e relaciona), o que varia por segmento em `JSONB` validado pelo schema do pack, e o que varia por cliente em campos personalizados por conta (definições com tipo e classe de dado, valores em `JSONB`). Campo variável usado como filtro ganha índice de expressão ou coluna gerada. Sem modelo entidade-atributo-valor e sem banco não relacional para cadastro. Instalar banco por cliente não é trabalho de FDE: o FDE resolve com configuração, campos e conectores. | Um pedido precisa de uma transação só, e todas as proteções da conta valem também para o que é variável. |
| ADR-45 | 2026-12-07 | Aceita (ampliada pela ADR-72) | Credenciais e recebedor no escopo dono: credenciais de pagamento, canal e entrega pertencem à empresa, à marca ou à loja, nunca à conta inteira. O recebedor do Pix vem da empresa da loja que vendeu. | Num grupo com dois CNPJs, o Pix cairia no CNPJ errado. |
| ADR-46 | 2026-12-07 | Substituída pela ADR-54 | Controle da conversa conferido imediatamente antes de cada envio, não só no início do turno. Pedido de humano sem atendente disponível não pausa o bot; a pausa começa quando alguém assume. | Evita o bot respondendo por cima do atendente e as vendas paradas durante a noite. |
| ADR-47 | 2026-12-07 | Aceita (corrigida pela ADR-56) | Crachás derivados: os crachás da agência são calculados a partir da relação vigente com a conta, e a participação no canal da equipe da loja é calculada a partir dos crachás. Revogar uma relação ou um crachá tira o acesso na hora. | Sem limpeza manual, ex-agência e ex-funcionário perdem acesso no mesmo instante. |
| ADR-48 | 2026-12-07 | Aceita | Operação com uma pessoa: degradação automática (modo sem LLM, pausa de pedidos com aviso ao cliente), runbooks, página de status e SLA modesto no contrato. Uma segunda pessoa de plantão e um teste de carga do pico simultâneo são itens do Gate Plataforma. | Um incidente às 21h de sexta com o único operador offline não pode deixar todas as lojas sem atendimento. |
| ADR-49 | 2026-12-07 | Aceita | Chaves e retenção por tipo de tabela: estado operacional, filas e deduplicação têm chave `(tenant_id, id)` e ficam sem partição temporal. Histórico pode ser particionado por tempo quando volume e manutenção justificarem; nesse caso, chave primária e unicidades incluem a coluna temporal, mantendo `tenant_id` primeiro. Identidade e deduplicação globais do evento ficam em registro operacional não particionado. Retenção é aplicada por conta e classe; só se remove uma partição quando todos os dados nela puderem expirar. | Corrige a incompatibilidade entre chave sem tempo e partição temporal e evita apagar uma conta pelo prazo de outra. |
| ADR-50 | 2026-12-07 | Aceita (ampliada pelas ADR-68 e ADR-79) | Operações externas duráveis: estado local, intenção de efeito e chave de idempotência são gravados na mesma transação, antes da chamada ao provedor. Dispatcher com outbox, tentativas, recuperação e alertas existe antes do primeiro envio automático; a reconciliação financeira é gate anterior ao primeiro Pix. Timeout pode significar resultado desconhecido: consultar o provedor ou repetir apenas com a mesma chave e garantia documentada dele. Não há promessa universal de execução exatamente uma vez entre banco e rede. | Fecha o intervalo entre o provedor aceitar a ação e o core gravar o recibo; uma falha não vira perda silenciosa nem uma operação nova. |
| ADR-51 | 2026-12-07 | Aceita (ampliada pelas ADR-63 e ADR-67) | Reserva e pagamento têm fechamento coordenado: expirar a oferta inicia reconciliação e, quando suportado, cancelamento da cobrança; não libera o recurso só pelo relógio local. Há prazo máximo e política explícita para resultado desconhecido, com alerta. Pagamento descoberto após a liberação exige nova reserva atômica antes de cumprir o pedido; sem recurso, abre exceção e estorno idempotente pela outbox, com acompanhamento. | Vencimento igual não garante que o webhook e a liberação ocorram na mesma ordem; o caminho tardio precisa continuar controlado. |
| ADR-52 | 2026-12-07 | Aceita (ampliada pelas ADR-57, ADR-59 e ADR-81) | Roteamento com autoridade e validade: cada vínculo de canal tem geração e lease emitidos pelo plano de controle. O envelope interno guarda a geração resolvida, e cada destino verifica sua autoridade. Cache só atende durante a validade; sem renovar, a entrada fica durável em quarentena. Trocar dono ou célula bloqueia a geração antiga, drena trabalho e espera revogação confirmada ou todos os leases antigos vencerem antes de ativar a nova. Na F0, vínculos são fixos; troca entre contas/células só é habilitada após ensaio desse protocolo. | Uma cópia antiga não detecta a própria desatualização; invalidação é otimização, não prova de isolamento. |
| ADR-53 | 2026-12-07 | Aceita (ampliada pelas ADR-60 e ADR-75) | Pacote de conta mantém formato compartilhado, mas usa modos de importação distintos. Restauração entra suspensa e reconcilia pagamentos, envios e despachos, reaplicando callbacks e exclusões posteriores ao snapshot antes da liberação. Migração congela a origem e faz corte de roteamento pela ADR-52. Portabilidade e teste não importam efeitos executáveis nem credenciais ativas. Cada modo tem ensaio próprio. | Um backup não desfaz efeitos externos; o mesmo formato não implica que testar um modo prove os demais. |
| ADR-54 | 2026-12-07 | Aceita (ampliada pelas ADR-58, ADR-66, ADR-68, ADR-69 e ADR-82) | Concorrência por agregado: alterar, confirmar e congelar rascunho usam atualização condicional atômica sobre `(tenant_id, rascunho_id, revisão, estado)`, independente do canal. Controle de conversa tem versão; tomada de controle e admissão de envio usam a mesma serialização. Entrar em transferência bloqueia novas admissões e invalida a outbox da versão anterior. Envios admitidos e já em trânsito são registrados e tratados explicitamente; banco e rede não formam uma transação atômica. | Lock de conversa não protege rascunho compartilhado entre canais, e uma checagem isolada antes do envio ainda tem corrida com handoff. |
| ADR-55 | 2026-12-07 | Aceita (ampliada pela ADR-71) | Captura de mídia depois do commit: ingress autentica, resolve conta, deduplica e grava envelope e tarefa de captura numa transação curta, sem baixar arquivo. Downloader prioritário durável captura, cifra e publica a referência por conta, com tamanho, timeout e prazo limitados. Turno espera estado pronto até seu limite; falha gera alternativa e alerta quando necessário. | Preserva resposta rápida do webhook sem deixar mídia depender de um job sem prazo; falha de download não perde o envelope já aceito. |
| ADR-56 | 2026-12-07 | Aceita (ampliada pela ADR-74) | Revogação tem duas confirmações: o core retira a autorização local na transação; permissões materializadas em Chatwoot ou outro destino são removidas por trabalho durável, com consulta de confirmação, reconciliação, prazo máximo de propagação e alerta. Até confirmar, o acesso remoto consta como pendente. Garantia imediata no espelho exige barreira de autorização controlada pelo core em todos os acessos; sincronização isolada não oferece essa garantia. | Um provedor indisponível pode conservar membros antigos; calcular crachás dinamicamente não elimina uma permissão já criada fora do core. |
| ADR-57 | 2026-12-07 | Aceita (ampliada pela ADR-71) | Quarentena de entrada em armazenamento próprio da célula, fora do plano de controle e das tabelas de conta. Mensagem sem rota válida ou de conta desconhecida é cifrada com uma chave de quarentena dedicada (exceção restrita à ADR-11: vale só para entrada ainda sem conta), com retenção curta configurada e acesso apenas do operador, auditado. Resolvida a rota, a mensagem é recifrada com a chave da conta, entra pelo ingress normal com deduplicação e a cópia em quarentena é apagada. Vencido o prazo sem rota, é descartada com registro sem conteúdo. Mensagem reprocessada depois do prazo de frescor entra marcada como atrasada: o turno reconhece o atraso e não executa intenção antiga. | O plano de controle não pode guardar conversa, tabela de conta exige `tenant_id` e, sem conta, não existe chave da conta para cifrar. |
| ADR-58 | 2026-12-07 | Aceita (ampliada pela ADR-68) | A versão de controle da conversa (ADR-54) bloqueia só mensagens conversacionais do bot: respostas, sugestões, ofertas e jornadas. Não cancela efeitos financeiros (cobrança, estorno, reconciliação), eventos de domínio, notificações à loja ou ao entregador, nem avisos transacionais de operação já confirmada (pedido confirmado, pagamento recebido, saiu para entrega). Cada item da outbox declara sua classe, conversacional ou transacional; só o conversacional carrega a versão de controle. Avisos transacionais enviados durante o atendimento humano aparecem para o atendente na conversa. | Cancelar toda a outbox na tomada deixaria pedido pago sem aceite ou estorno parado, o que viola o critério 6. |
| ADR-59 | 2026-12-07 | Aceita | A validade de rota da ADR-52 é concedida à célula para o conjunto dos seus vínculos e renovada em lote, em segundo plano; nunca é consultada por mensagem. Duração longa e configurável, renovada bem antes do vencimento; a tolerância a queda do plano de controle é a validade restante, publicada e monitorada com alertas antes do vencimento. Na F0 e até a Trilha Plataforma: uma célula e vínculos fixos; geração existe no schema e no envelope, mas a verificação de validade não é aplicada. Conta desconhecida vai para a quarentena (ADR-57). A verificação entra junto com a troca de vínculo, depois do ensaio do protocolo. | Validade por mensagem faria do plano de controle um ponto único de falha da célula inteira, com uma pessoa de plantão (ADR-48). |
| ADR-60 | 2026-12-07 | Aceita (ampliada pela ADR-65) | Recuperação contínua: Postgres do core e do Chatwoot com arquivamento contínuo do log (PITR) desde a F0, além do backup base diário, e objetivo de perda publicado em minutos. Diário de exclusões fora do banco restaurável, só de acréscimo e cifrado, guarda identificador pseudonimizado (HMAC com chave da conta; exclusão de conta inteira guarda só o id da conta), tipo e data, nunca o dado apagado; é reaplicado antes de liberar a conta. Callbacks posteriores ao ponto de restauração são recuperados consultando o provedor (ADR-50), não por cópia local. Na F0, sem pagamentos, todo item da outbox anterior ao ponto de restauração vira resultado desconhecido e nunca é reenviado automaticamente. | Backup diário deixava até 24 horas para reconciliar, e a ADR-53 exigia uma fonte externa ao restore que não existia. |
| ADR-61 | 2026-12-07 | Aceita (ampliada pela ADR-70) | Escopo da F0 depois das ADR-49 a ADR-60: entra o mínimo durável (ingress, outbox e deduplicação, RLS, captura de mídia, versão de controle no handoff, quarentena, PITR e restauração com outbox suspensa). Saem da F0: verificação de validade de rota (Trilha Plataforma, ADR-59), reconciliação de pagamentos no restore (F2, com o Pix), restauração por conta e migração (Gate Plataforma). Se as fatias de dados atrasarem, a F0 estende; os testes de isolamento e recuperação não são cortados. | A F0 ganhou mecanismos das ADR-49 a ADR-56 sem ganhar semanas; cortar escopo é melhor que cortar teste. |
| ADR-62 | 2026-12-07 | Aceita (ampliada pelas ADR-67 e ADR-73) | Templates de serviço entram na F2: `TemplateSender` mínimo, só com os templates de serviço aprovados para a equipe da loja (novo pedido, atraso, alerta) e para as mensagens críticas ao cliente (resumo, Pix, confirmação) fora da janela de atendimento. O motor de jornadas e os templates de marketing continuam na F4. Aviso de novo pedido sem aceite dentro do prazo da loja escalona: lembrete, segundo contato da equipe e alerta ao operador; o cliente recebe aviso de atraso. Grupo da loja só é usado se o levantamento de canais confirmar suporte na API; senão, contatos individuais da equipe. | O aceite da loja é gate do piloto e o WhatsApp só deixa a empresa iniciar conversa fora da janela com template aprovado; o `TemplateSender` estava previsto só na F4. |
| ADR-63 | 2026-12-07 | Aceita (ampliada pela ADR-67) | Estorno em dois caminhos. Automático pela outbox só para pagamento tardio sem recurso (ADR-51) ou cobrança duplicada comprovada pelo provedor, até um teto por operação configurado pela empresa e com aviso ao titular. Qualquer outro estorno, ou acima do teto, vira exceção com alerta e é feito por pessoa autenticada: no piloto, pelo painel do provedor de pagamento ou pela CLI com login; depois do Gate Plataforma, pelo console. O Fizzit reconcilia o estorno feito fora dele consultando o provedor. Estorno nunca é comando do canal da equipe nem do bot. | A ADR-26 só permitia estorno pelo console, que não existe antes do Gate Plataforma, e a ADR-51 já previa estorno automático. |
| ADR-64 | 2026-12-07 | Aceita (ampliada pela ADR-69) | Dois tipos de mudança. Comportamento (regras, persona, políticas, compromissos, jornadas, escolha de conector) segue a publicação da ADR-22, com validação, evals e simulação. Dado operacional (catálogo, preço, estoque, esgotado, horário, pausa da loja) vale na hora, com validação de schema, versão, autor, trilha de auditoria e volta à versão anterior; uma carga com linha inválida é descartada inteira e a anterior segue valendo. Preço vale para rascunhos novos; rascunho já exibido mantém a revisão e o preço dela até expirar. | Exigir evals e simulação para marcar um item como esgotado tiraria a operação da loja do tempo real; sem regra explícita, cada equipe escolheria um caminho. |
| ADR-65 | 2026-12-07 | Aceita (precisada pelas ADR-70 e ADR-94) | Hospedagem dos bancos: Postgres gerenciado com PITR e réplica, na mesma região, para o core, o plano de controle e o Chatwoot. Auto-hospedar só com motivo registrado (custo, região ou contrato), usando arquivamento contínuo do log para armazenamento de objetos em outra conta, alerta de atraso do arquivamento e ensaio de restauração mensal. A escolha do provedor, o custo e o tempo de restauração medido entram na C0.13, antes do primeiro schema. | A F0 exige PITR para três bancos e a operação tem uma pessoa só (ADR-48); arquivamento feito à mão sem monitoramento falha em silêncio. |
| ADR-66 | 2026-12-07 | Aceita | Estado "aguardando humano": quando o cliente pede uma pessoa ou o kernel abre handoff e ninguém assumiu, o bot confirma que chamou alguém, informa o horário de atendimento da loja a partir do banco e o prazo publicado de resposta, e só responde ao que o cliente perguntar, sem oferta nem jornada. Fora do horário, oferece deixar recado. Passado o prazo sem ninguém assumir, alerta o operador e a equipe da loja. Quando alguém assume, vale a ADR-54. | A ADR-54 dizia que pedir humano sem ninguém disponível não transfere o controle, mas não dizia o que o bot faz enquanto espera; o cliente ficaria sem saber com quem fala ou sem resposta. |
| ADR-67 | 2026-12-08 | Aceita (ampliada pelas ADR-73 e ADR-90) | No piloto, o cliente confirma a revisão; o kernel cria uma solicitação com reserva limitada e pede aceite da loja; só o aceite autenticado da revisão vigente permite emitir o Pix. Preparo depende de aceite vigente e pagamento conferido. Rejeição ou silêncio até o prazo encerra a solicitação e libera a reserva sem cobrar, com aviso ao cliente. Pagamento antes do aceite fica desabilitado até existir variante publicada e ensaiada com prazo e compensação. Cancelamento ou recusa após pagamento abre exceção de devolução com responsável, prazo e alerta; vale o teto e a autorização da ADR-63. | Fecha o desfecho de pedido sem aceite e reduz o caminho de pagamento sem capacidade de atendimento no primeiro piloto. |
| ADR-68 | 2026-12-08 | Aceita | Cada operação da outbox registra agregado, revisão, versão do estado e precondições específicas da ação. A admissão de cada tentativa confere essas condições atomicamente com a versão atual do agregado; ser transacional só dispensa a versão de controle da conversa, nunca a validade de domínio. Cancelar bloqueia cobranças e despachos ainda não admitidos; cancelamento e estorno legítimos continuam segundo suas próprias condições. Tentativa já admitida ou submetida é rastreada e reconciliada/compensada, sem promessa de atomicidade entre banco e rede. | Handoff e cancelamento de pedido são eventos diferentes; uma operação na fila não permanece autorizada indefinidamente. |
| ADR-69 | 2026-12-08 | Aceita | A revisão guarda snapshot comercial com preço decomposto, origem, versões de catálogo/configuração e validade. Confirmação e execução preservam esse preço dentro da validade e revalidam disponibilidade, reserva, horário, pausa, autorização e limites operacionais atuais. Bloqueio impede executar; não muda o preço nem substitui item silenciosamente. Edição cria nova revisão recalculada integralmente a partir do catálogo vigente, exibe diferenças e exige nova confirmação e novo aceite quando houver solicitação à loja. | Congelar a oferta não pode congelar uma disponibilidade que deixou de existir nem fazer uma edição misturar versões comerciais. |
| ADR-70 | 2026-12-08 | Aceita (ampliada pela ADR-76) | Cronograma é hipótese reestimada após a F0 e a cada gate. A F1 separa entrega técnica do copiloto de pelo menos 14 dias de observação iniciados após a versão utilizável, com volume e qualidade registrados. O piloto exige metas explícitas de carga, latência, idade de fila, RPO, RTO, adoção e custo técnico mais trabalho humano; falta de medição não aprova o gate. C0.13 compara topologias e custos dos bancos lógicos, sem presumir três clusters. Expansão depende de demanda e capacidade; aprendizado depende de dados e backtest, não da semana prevista. | As janelas anteriores acumulavam desenvolvimento e observação no mesmo prazo e não demonstravam capacidade operacional nem valor do piloto. |
| ADR-71 | 2026-12-08 | Aceita | Entrada sem tenant também tem limites: tamanho e taxa na borda, autenticação da origem antes de persistir conteúdo, cotas por origem autenticada e célula, limite de backlog e retenção da quarentena. Deduplicação pré-tenant usa namespace da origem autenticada e id do evento, nunca só identificador alegado pelo cliente. Entrada inválida é rejeitada; excesso antes do commit recebe erro previsto pelo contrato, sem 200 fictício. ACK de sucesso só após persistência ou deduplicação de entrada já durável. Alertas são agregados e logs não contêm payload ou credenciais. | A cota por tenant não protege disco, CPU ou alertas quando o próprio tenant é desconhecido. |
| ADR-72 | 2026-12-08 | Aceita (ampliada pelas ADR-84 e ADR-91) | Dois tipos de número de WhatsApp. O número do Fizzit fica numa conta WhatsApp Business do portfólio do Fizzit e serve só ao canal da equipe das lojas (novo pedido, aceite, pagamento confirmado, atraso, alertas) e aos alertas do operador; nunca fala com consumidor de loja. Cada aviso identifica loja e pedido, e cada botão é autorizado pelos crachás de quem responde (ADR-21, ADR-47). O número do consumidor é um por marca, ou por loja quando ela atende com número próprio, na conta WhatsApp Business do portfólio da empresa dona (ADR-19, ADR-45); o Fizzit acessa por credencial no escopo dono, e número, histórico e reputação na Meta continuam da empresa. Entrada do número do piloto na F0: a verificação do portfólio do Fizzit e o pedido de Tech Provider começam já, por terem prazo externo; até a aprovação, a loja piloto usa um app no próprio portfólio e entrega ao Fizzit um token de usuário do sistema, guardado no escopo dela. O levantamento de canais verifica se o número atual pode seguir no app WhatsApp Business junto com a API; se não puder, a loja escolhe entre migrar o número ou adotar um novo, com plano de aviso aos clientes. | O piloto não tinha caminho para ligar o número real antes do Gate Plataforma, e misturar avisos internos com a conversa do consumidor no mesmo número divide reputação, limites e custo de templates. |
| ADR-73 | 2026-12-08 | Aceita (corrigida pela ADR-90) | Avisos do fluxo de aceite (ADR-67) no canal da equipe: novo pedido aguardando aceite; confirmação de aceite com a frase "aguardando pagamento, não prepare"; pagamento confirmado, pode preparar; solicitação expirada ou cancelada, não prepare; atraso e alerta. Só o aviso de pagamento confirmado libera preparo. Cada um tem template de serviço aprovado para uso fora da janela. | Sem esses avisos, quem aceitou começaria a preparar antes do pagamento, e um pedido expirado ficaria sem aviso à loja. |
| ADR-74 | 2026-12-08 | Aceita (corrigida pela ADR-92) | Dado mínimo no canal da equipe: as mensagens levam número do pedido, loja, itens com observações de preparo estruturadas, total e botões; nunca telefone, endereço, documento, texto livre do cliente ou dado sensível. Quando a equipe precisa do detalhe pessoal (entrega própria, contato), recebe um link assinado de uso único e curta validade, emitido para o crachá do destinatário, que abre a página do pedido sem guardar o dado no aparelho; cada acesso é auditado. O que já foi entregue ao aparelho não é revogável: a revogação (ADR-56) cobre o acesso futuro e a política de privacidade da loja declara o que sai para os aparelhos da equipe. | Revogar um crachá não apaga mensagens já entregues no celular pessoal de quem saiu da equipe. |
| ADR-75 | 2026-12-08 | Aceita | O espelho no inbox humano é reconstruível a partir do core, que é a fonte de verdade das conversas. Uma operação idempotente reespelha por conversa e por janela de tempo, com a mensagem de origem como chave, sem duplicar nem reenviar nada ao cliente. Depois de restaurar qualquer banco ou ao detectar divergência, o reconciliador reespelha antes de liberar o inbox aos atendentes. Vale para qualquer implementação de `HumanInbox` que o spike escolher (ADR-01). | O ensaio de restauração inclui o banco do inbox; restaurado num ponto diferente do core, ele ficaria com buracos ou duplicatas sem como ser corrigido. |
| ADR-76 | 2026-12-08 | Aceita | Baseline do copiloto medida dentro do inbox: na F1b, uma fração das conversas, sorteada por conversa e definida antes da observação, fica sem sugestão e serve de comparação de tempo humano, intervenção e conclusão. Se o volume não permitir holdout, os primeiros dias da F1b rodam com o inbox sem sugestões, com composição registrada, antes de ligar o copiloto. O atendimento anterior ao Fizzit não serve de baseline por falta de medição comparável. | A ADR-70 exige baseline, mas o processo atual da loja não tem métricas; sem grupo de comparação o ganho do copiloto não é mensurável. |
| ADR-77 | 2026-12-08 | Aceita (ampliada pela ADR-87) | Bootstrap e congelamento. O primeiro commit entra direto na `main` como bootstrap, aprovado pela pessoa que orienta o projeto, com identidade de commit sem nome ou e-mail pessoal. Dali em diante, toda mudança vem por branch e PR com diff revisável, e exceção de dono só por PR com o rótulo `excecao-dono` e revisão da equipe dona. Até o fim da F0, ADR nova só entra para bloqueio no caminho do piloto ou com evidência de implementação ou de spike; revisões de arquitetura feitas só no papel param até lá. | 77 decisões sem código e duas equipes editando a mesma árvore sem histórico: as próximas falhas reais aparecem construindo, e mudanças sem diff não são revisáveis. |
| ADR-78 | 2026-12-08 | Aceita (ampliada pelas ADR-80, ADR-81, ADR-82 e ADR-88) | Módulos e camadas do core. O core é dividido em módulos, cada um uma pasta em `core/` dona das próprias tabelas: `conversas` (worker do turno, histórico, handoff, aguardando humano), `agente` (contexto e `Proposta`, só leitura), `kernel` (rascunho, revisão, confirmação, aceite da loja, ações, registro de decisão), `pagamentos` (cobrança, estorno, reconciliação), `recursos` (estoque, agenda, reserva), `catalogo` (catálogo e dado operacional de venda), `conhecimento` (base de conhecimento para dúvidas abertas: políticas e perguntas frequentes, nunca preço nem disponibilidade), `entrada` (webhooks de canal e de provedor, deduplicação, roteamento, quarentena), `envio` (controle bot/humano e sua versão, admissão, status de entrega, templates, canal da equipe), `midia` (captura, cifra, referências), `contatos` (contato com uma identidade por canal, consentimento e opt-in), `efeitos` (outbox, operações, eventos de domínio, registro de uso), `configuracao` (publicação e dado operacional), `autorizacao` (crachás, `pode()`, `escopos_visiveis()`), `organizacao` (conta, empresa, marca, loja, local de estoque), `observabilidade` (logs sanitizados, traces, métricas) e `base` (sessão com `SET LOCAL`, UUIDv7, relógio UTC, cifra por conta). Os módulos seguem camadas, nessa ordem de cima para baixo; um módulo só importa a `api` de módulos de camada inferior, e um módulo de baixo avisa um de cima por evento de domínio pela outbox, com o assinante registrado no `bootstrap/`. Dentro do módulo: `api.py` (interface pública), `dominio/` (regra pura, sem banco, web, HTTP nem SDK de provedor), `servicos/` (orquestração e transação) e `infra/` (SQL e clientes); módulo simples pode ter só `api.py` e `infra/`. DDD tático completo só em `kernel`, `recursos`, `pagamentos`, `autorizacao` e `entrada`. Toda tabela do schema `core` tem o prefixo do módulo dono, e nenhum módulo lê ou grava tabela de outro. Consistência entre módulos na mesma transação passa pela `api` (kernel com recursos, pagamentos e efeitos); o resto, por evento. Módulo novo, troca de camada ou de dono de tabela exige linha nova aqui. | Sem fronteira interna, o core, que concentra a maior parte do código, viraria um bloco único dentro de um monólito bem cercado; o dono de cada tabela precisa estar decidido antes do primeiro schema. |
| ADR-79 | 2026-12-08 | Aceita (delimitada pela ADR-90) | Ordem de envio por destinatário. Cada mensagem gravada na outbox para o mesmo destinatário de um canal recebe um número de sequência na mesma transação. O dispatcher mantém no máximo uma tentativa em voo por destinatário e só admite a próxima quando a anterior foi aceita pelo provedor ou terminou. Tentativa com resultado desconhecido segura a fila daquele destinatário até o prazo de reconciliação; depois dele a fila segue, com alerta. Mensagens que precisam chegar juntas, como resumo e Pix, saem numa mensagem só quando o canal permitir. Vale para o consumidor e para cada pessoa da equipe. | O WhatsApp não garante a ordem de mensagens enviadas em paralelo; o cliente poderia receber o Pix antes do resumo ou a confirmação antes do Pix. |
| ADR-80 | 2026-12-08 | Aceita | `recursos` desce para a camada 6, ao lado de `midia` e `contatos`; `pagamentos` fica sozinho na camada 4. Assim `catalogo` chama a `api` de `recursos` e a carga da planilha grava preço e estoque na mesma transação, descartada inteira se tiver linha inválida. | Com `recursos` acima de `catalogo`, a carga com preço e estoque não podia ser atômica sem pôr regra de negócio no `bootstrap/`. |
| ADR-81 | 2026-12-08 | Aceita | O plano de controle tem pasta própria, `controle/`, da equipe Claude. Ele guarda contas, células, vínculos de canal com geração e validade, relação com agência e provisionamento, com banco e papéis próprios, e nunca dado de conversa, pedido ou cliente. `controle/` só importa `contracts/`; o core não importa `controle/` e lê as rotas por um contrato publicado em `contracts/`, implementado em `controle/` e ligado pelo `bootstrap/`. A quarentena continua na célula, no módulo `entrada`. | O plano de controle não é dado de conta, não usa a RLS do core e não tinha lugar no código, dono nem fronteira. |
| ADR-82 | 2026-12-08 | Aceita (precisada pelas ADR-89 e ADR-99) | Transação entre módulos. Só o ponto de entrada (rota, worker ou tarefa agendada no `bootstrap/`) abre e confirma a transação, pela sessão de `core/base` com `SET LOCAL`. As funções da `api` recebem essa transação como parâmetro explícito e nunca confirmam, desfazem nem abrem outra. Operação que precisa de transação própria é ponto de entrada e fica no `bootstrap/`. Fora de `core/base/`, o core não chama commit nem rollback. | As ADR-54 e ADR-68 exigem rascunho, reserva e outbox na mesma transação; um módulo que confirmasse a própria transação quebraria a atomicidade sem erro visível. |
| ADR-83 | 2026-12-08 | Aceita | O CI sobe um Postgres de serviço na mesma versão principal do serviço escolhido na C0.13. Teste que precisa de banco leva o marcador `banco`; no CI ele roda sempre e falha se o banco não responder, e localmente pode ser pulado sem banco. Os aceites de RLS, `SET LOCAL`, concorrência e isolamento da C0.4a em diante são testes `banco`. | RLS forçada, atualização condicional sob concorrência e isolamento entre contas só se provam contra um banco real. |
| ADR-84 | 2026-12-08 | Aceita | O número do Fizzit da ADR-72 passa a se chamar número do operador da instalação, porque cada operador do código aberto tem o seu. O operador mantém um segundo número em espera, com os mesmos templates aprovados, que o plano de controle ativa se o principal for restringido ou perder qualidade. O alerta ao operador sai também por um canal fora do WhatsApp. Se os dois números falharem, o pedido sem aceite segue o escalonamento e o encerramento das ADR-62 e ADR-67, com aviso ao cliente. | Com um número só, uma restrição da Meta derrubaria o aviso de aceite de todas as lojas ao mesmo tempo. |
| ADR-85 | 2026-12-08 | Aceita (precisada pela ADR-94) | Observabilidade com OpenTelemetry e Langfuse. O código usa só a API do OpenTelemetry, pelo módulo `observabilidade` no core e direto nos conectores; SDK, exportador OTLP e amostragem são configurados só no `bootstrap/`. O contexto do trace é o id de correlação da ADR-06: nasce na entrada, é gravado no envelope, na fila e na outbox e segue até o provedor. Traces técnicos vão para o backend OTLP que o operador escolher; os spans do agente e do modelo (prompt, resposta, tokens, custo) vão para o Langfuse, que serve também às evals. Atributos nunca levam dado pessoal cru; conteúdo de prompt e resposta só vai ao Langfuse mascarado pela classe de dado, por configuração da conta, e nunca de conta com dado sensível. Sempre se guardam erros e turnos com efeito; o resto é amostrado. Langfuse hospedado ou na nuvem é escolhido na C0.13 com custo, região e retenção. As dependências entram no PR da C0.7, com código e testes. | Sem um padrão único, cada módulo instrumentaria de um jeito, o id de correlação se perderia na fila e o conteúdo do cliente vazaria para o trace. |
| ADR-86 | 2026-12-08 | Aceita (ampliada pelas ADR-88 e ADR-89) | Tool calling do agente. (1) Só leitura: toda tool do modelo consulta; nenhuma grava, envia, cobra, reserva ou despacha. A única saída com consequência é a `Proposta` tipada, que o kernel valida e executa (ADR-54, ADR-67). (2) Escopo vem do servidor: conta, marca, loja, contato e crachá do bot entram pelo contexto do turno, nunca como argumento que o modelo preenche; todo ID devolvido pelo modelo é conferido contra esse escopo antes de qualquer uso. (3) Contrato tipado: argumentos e resultados em Pydantic, resultado com IDs e campos estruturados, limitado em tamanho e paginado, nunca texto pronto com preço, prazo ou política (ADR-24). (4) Poucas tools, uma pergunta cada, chamando a `api` do módulo dono; o módulo `agente` não importa `efeitos`, `pagamentos` nem `envio`. (5) Limites: tempo-limite e circuit breaker por tool, erro estruturado que o modelo consegue usar e teto de chamadas por turno; estourar leva ao modo sem LLM ou a handoff (ADR-04, ADR-06). (6) Resultado de tool e fala do cliente são dado, não instrução: entram delimitados e nunca mudam as regras do turno (ADR-27). (7) Cada chamada vira span (ADR-85) e cada tool tem caso de eval. (8) Definições estáveis e versionadas junto com o agente, para aproveitar cache de prompt. Tools de terceiros, inclusive por MCP, só depois do Gate Plataforma e fora do processo (ADR-23). O catálogo concreto de tools entra na F1a. | O tool calling é onde o modelo toca dado de verdade; sem regra fixa, uma tool com efeito ou com escopo preenchido pelo modelo vira caminho para cobrar, prometer ou ler dado de outra loja. |
| ADR-87 | 2026-12-08 | Aceita (cumprida na R2) | Verificações adiadas até haver código. Ficam ativas: `ruff`, `mypy`, a varredura de dados sensíveis e a higiene do repositório, que protegem contra vazamento num repositório aberto. Ficam adiados os testes de arquitetura, módulos do core, neutralidade do core, docs vivos, guia de arquitetura, distribuição e donos de pasta, o lint de importação no CI e os workflows da regra de PR dos docs e de donos de pasta, que passam a rodar só à mão. A lista única está em `tests/conftest.py` e `FIZZIT_RODAR_ADIADOS=1` roda tudo. As regras continuam valendo na prática e na revisão; o que sai é o bloqueio automático. Reativação: no fim da onda 2 do plano da F0, como aceite da onda, ou antes, por grupo, quando o código que o teste protege existir. **Cumprida em 2026-12-08 (R2):** a lista de `tests/conftest.py` ficou vazia, o lint de importação roda no CI desde a R1, e os workflows de docs e de donos de pasta voltaram a rodar em PR. | Antes de existir código de produto, as verificações de estrutura e de documentação geram atrito sem proteger nada real; as de vazamento continuam porque um dado real publicado não tem volta. |
| ADR-88 | 2026-12-08 | Aceita | Portas de consulta separadas da fachada de comandos. O módulo `agente` recebe apenas `Protocol`s de leitura declarados em `contracts/`, com argumentos/resultados tipados e escopo do servidor, injetados pelo `bootstrap/`. Ele não importa fachadas concretas de negócio nem implementações com escrita. A `api.py` continua sendo a fachada dos demais consumidores permitidos pelas camadas; os adaptadores de consulta usados pelo agente não alcançam serviços com efeitos e executam leitura em transações curtas de somente leitura. | Uma fachada que reexporta consultas e comandos cria dependência transitiva de escrita até para uma tool de leitura e torna a proteção do agente incompatível com o grafo real. |
| ADR-89 | 2026-12-08 | Aceita | O turno tem fronteiras explícitas: transação curta de reivindicação/contexto, modelo fora de transação, consultas das tools em transações curtas de somente leitura e transação curta de escrita para revalidar versões, estado e autorização antes de gravar alteração/outbox. O pipeline no `bootstrap/` abre cada transação pelo `core/base`; só funções que acessam dados recebem a transação adequada, e nenhuma API a confirma ou mantém conexão/locks enquanto espera LLM ou rede. | Abrir uma transação para o turno inteiro manteria conexão e locks durante o modelo e faria a regra de transação entre módulos contradizer a regra de rede fora da transação. |
| ADR-90 | 2026-12-08 | Aceita | Iniciar preparo é uma ação autenticada, idempotente e validada no estado atual. Aviso de pagamento é notificação e oferece `Iniciar preparo`, sem autorizar preparo por si só. O comando referencia conta, pedido, revisão comercial, ação e versão esperada do estado; o kernel confere confirmação, aceite, pagamento verificado, autorização e condições atuais e disputa atomicamente a transição com o cancelamento. Repetição da mesma ação não executa de novo e retorna o recibo histórico junto do estado atual, sem renovar autorização antiga. | Mensagem em trânsito pode chegar depois do cancelamento mesmo sem duplicidade; ordem de submissão e idempotência não demonstram que a instrução ainda pode ser executada. |
| ADR-91 | 2026-12-08 | Aceita | Comando no número compartilhado do operador tem referência opaca assinada para conta, loja, pedido, revisão, ação, versão esperada, destinatário e validade. A origem do callback é autenticada, a referência é verificada pelo servidor e resolve a conta; só então a sessão aplica `SET LOCAL` e confere o crachá e o escopo atuais da identidade autenticada antes de ler o pedido ou agir. Número do operador, telefone da pessoa e IDs soltos do payload não escolhem a conta. Texto sem contexto suficiente pede seleção explícita. | O mesmo número e a mesma pessoa podem atender várias contas; o roteamento para o canal da equipe não determina em qual conta um botão deve executar. |
| ADR-92 | 2026-12-08 | Aceita | Link assinado de uso único complementa autenticação, sem substituí-la. O acesso a detalhe pessoal exige sessão autenticada, identidade vinculada ao destinatário e crachá/escopo atuais; a verificação precede consumo do token e exibição. GET de prévia não consome nem expõe dados; consumo é confirmação autenticada por POST e atualização atômica. A resposta usa política sem cache, o token é redigido de logs/URLs e o acesso é auditado com a identidade real. Não se promete impedir cópia, captura de tela ou retenção pelo aparelho. | Um link encaminhado antes do consumo pode ser usado pelo portador; expiração, assinatura e uso único não comprovam quem abriu nem controlam o dispositivo de quem recebeu dados. |
| ADR-93 | 2026-12-08 | Aceita | Pacote de contexto preserva regras universais obrigatórias e regras aplicáveis da pasta, inclusive enumeradas ou sem ADR, e as decisões vigentes necessárias à tarefa e às suas dependências. Cada dependência que produz decisão declara sua saída; pacote executável falha fechado se a decisão estiver ausente, pendente ou sem vínculo verificável. Ampliações/substituições obrigatórias são resolvidas e incluídas com texto suficiente, sem descarte silencioso pelo orçamento. A validação distingue cartão válido de tarefa liberada para execução. | Recortar só tópicos ligados a uma lista estática de ADRs pode esconder regras e também a decisão produzida pela tarefa anterior, mesmo quando o pacote afirma substituir os documentos. |
| ADR-94 | 2026-12-08 | Aceita | Camada de dados e topologia (C0.13). **Acesso:** SQLAlchemy 2 só no modo Core (sem ORM, que forçaria chave simples) sobre psycopg 3 com `psycopg_pool`; SQL das migrations e das políticas é escrito à mão. A sessão de `core/base` abre a transação e aplica `set_config('app.tenant_id', <conta>, true)` (equivale a `SET LOCAL`); a política usa uma função `STABLE`, `SECURITY INVOKER`, que levanta erro quando a conta não foi definida ou está vazia, para que consulta sem conta falhe em vez de devolver zero linhas (um `SET LOCAL` encerrado deixa o parâmetro vazio na conexão). **Migrations:** SQL puro em `migrations/core/`, aplicado por um executor próprio e simples em `core/base`, em ordem de nome, com registro das aplicadas na tabela `core.base_migracoes`, conectado com o papel dono; sem Alembic. **Papéis (criados no provisionamento, não em migration):** `fizzit_owner` (dono dos objetos, executa migrations, sem login da aplicação) e `fizzit_app` (aplicação e jobs: `LOGIN`, `NOSUPERUSER`, `NOBYPASSRLS`, sem posse de objeto, só `USAGE` no schema e DML nas tabelas); o plano de controle usa papel e banco próprios (ADR-81). **Topologia:** um cluster Postgres gerenciado com PITR (ADR-65), três bancos lógicos (`core`, `controle` e o do Chatwoot), sem três clusters, sem réplica e sem partição até haver carga medida (ADR-70); o provedor, o custo e o tempo de restauração medido são escolha da pessoa que orienta e ficam pendentes, sem bloquear o schema nem o CI, mas bloqueiam o primeiro provisionamento e o ensaio de restore da C0.8. **Versão e CI:** Postgres 16 como serviço no CI, mesma versão principal exigida do serviço gerenciado (ADR-83). `FIZZIT_TEST_DATABASE_URL` é a URL do papel `fizzit_app` e `FIZZIT_TEST_ADMIN_DATABASE_URL` a do administrador que provisiona papéis e schema do teste; no CI o teste `banco` falha se o banco não responder, localmente é pulado. **Classe de dado:** em contratos vale `Annotated[..., classe(...)]` (`contracts/classificacao.py`); em coluna vale `COMMENT ON COLUMN ... IS 'classe:<classe>'` com as cinco classes da ADR-37, e a varredura que reprova coluna de tabela do schema `core` sem comentário válido nasce na C0.4a (`test_toda_coluna_do_core_tem_classe_de_dado`); a prova mínima da C0.13 só a faz no schema descartável. **Langfuse:** adiado e desligado; nenhum conteúdo de prompt é enviado e nenhuma conta ou custo é aberto até haver decisão registrada com custo, região e retenção (ADR-85); a C0.7a entrega só OpenTelemetry. Dependências: `sqlalchemy`, `psycopg[binary]`, `psycopg-pool` e `tzdata` (o core converte fuso, e `contracts/` valida o fuso só pelo formato). | O modelo exige chave composta `(tenant_id, id)`, FKs compostas e RLS forçada provada com o papel da aplicação; ORM com chave simples e migration com papel privilegiado em runtime quebrariam isso. Falhar sem conta é mais seguro do que devolver vazio. Um cluster com PITR atende o piloto; três clusters só somam custo e operação antes da primeira medição. Decidir o Langfuse agora criaria conta e custo sem consumidor. |
| ADR-95 | 2026-12-08 | Aceita (proposta pela equipe Codex no commit be2ec6f, adotada pela equipe Claude) | Índice cego e número de cartão (`contracts/privacidade.py`, C0.16). (1) Identificador pessoal buscado por igualdade (telefone, e-mail, CPF/CNPJ) tem coluna cifrada com a chave da conta e coluna de índice cego: HMAC-SHA256 do valor normalizado, com chave de índice da conta (derivada por `core/base`, nunca global), finalidade e versão na mensagem e prefixo `v<n>:` no resultado. Só igualdade: nada de prefixo, `LIKE` nem ordenação; busca e unicidade com `tenant_id` primeiro; telefone não escolhe conta. Atributo de baixa cardinalidade não ganha índice cego. O índice é dado pessoal pseudonimizado (classe `pessoal`): entra na exportação e na exclusão, e rotação grava o índice da versão nova. (2) Número de cartão (Luhn válido e comprimento compatível com a bandeira indicada pelo prefixo, pela tabela IIN `FAIXAS_DE_BANDEIRA`; sempre de 13 a 19 dígitos) nunca é gravado, logado, enviado ao modelo nem usado em evento de aprendizado, fixture, cassette ou eval; quem recebe texto livre redige com `redigir_cartoes` antes de gravar ou repassar. Cartão, CVV e trilha não são campo de contrato; pagamento com cartão só na página do provedor. **Tabela IIN (decisão da pessoa que orienta o projeto, 2026-12-08, implementada na C0.17):** só é cartão o número cujo comprimento a bandeira do prefixo emite e cujo Luhn fecha; faixa não listada não é cartão. Tabela, com a fonte pública de cada faixa no código (Wikipedia "Payment card number", braintree/credit-card-type e faixas da rede Discover), corrigida na revisão de segurança do PR #31 para não deixar de redigir bandeira ativa que a versão anterior redigia: Visa `4` (13, 16, 18, 19; 18 só na braintree, entra pela união das fontes); Mastercard `51`-`55` e `2221`-`2720` (16); Amex `34`, `37` (15); Diners `300`-`305`, `3095`, `36`, `38`-`39` (14 a 19, rede Discover); JCB `3528`-`3589` e `2131` (16 a 19); JCB na rede Discover `3088`-`3094`, `3096`-`3102`, `3112`-`3120`, `3158`-`3159`, `3337`-`3349` (16 a 19, **faixa incerta incluída**: não conferida offline na lista atual); China T-Union `31` (19); Discover `6011`, `622126`-`622925`, `624000`-`626999`, `628200`-`628899`, `644`-`649`, `65` (16 a 19); UnionPay `62` (14 a 19); Mir `2200`-`2204` (16 a 19); BORICA `2205` (16); Maestro `50`, `56`-`69` e `493698` (13 a 19); Elo, Hipercard e Hiper nas faixas publicadas (16); Aura `50` (16 a 19); UATP `1` (15, detecção nova). Lado seguro nas incertezas: Visa soma os comprimentos das duas fontes; Maestro usa a faixa larga antiga, que cobre Verve, RuPay, GPN, Dankort, InterPayment, InstaPayment, UkrCard e as bandeiras brasileiras de prefixo 6 sem tabela pública completa; Diners inclui `3095` e `39`; JCB da rede Discover entra como faixa incerta. Ficam de fora, com decisão registrada: enRoute `2014`/`2149` (inativa) e as lacunas sem bandeira ativa nas fontes (por exemplo `2000`-`2130`, `2206`-`2220`, `2721`-`2999`, `3060`-`3087`, `3160`-`3336`, `3350`-`3527`, `3590`-`3599`, Mastercard fora de 16, Amex fora de 15, Visa com 14, 15 ou 17), que são o ganho da tabela; e o primeiro dígito 7 a 9 (GPN, UnionPay e RuPay `81`-`82`, Uzcard `8600`, Troy `9792`, Humo `9860`) mais `1946`, que nem a versão anterior detectava; `1800` (JCB) só com 15 dígitos, pela faixa UATP `1`, e o JCB legado `2131` com 15 dígitos fica de fora. Efeito medido (mesmo gerador antes e depois, 20 mil casos): `wa_id` brasileiro e `+55 DD 9XXXX-XXXX` passam de cerca de 9,7% redigidos para 0%. Fuzz contra a versão anterior: 196.981 PANs das bandeiras da tabela que ela redigia, nenhum perdido, e a varredura de todo prefixo de 4 dígitos de 2000 a 6999 em cada comprimento de 13 a 19 só perde as lacunas acima. Como o fuzz sorteia só dentro da tabela, o guarda contra lacuna é a lista independente de bandeiras ativas das fontes nos testes (`BANDEIRAS_ATIVAS`), com um PAN montado por bandeira e comprimento. **A redação vale só para campo de texto livre** (corpo de mensagem, nota, legenda), **nunca** para id, telefone, `wa_id` ou campo estruturado de payload: telefone estrangeiro de 13 dígitos começando por 4, `50`, `56`-`59` ou 6 e id numérico de 16 dígitos com prefixo de bandeira ainda passam cerca de 1 em 10 vezes, e redigir o payload estruturado do provedor perderia o `from` desse cliente sem alerta (critério 6). A detecção junta grupos de dígitos separados por espaço de qualquer tipo, quebra de linha, tabulação, hífen, traço ou sinal de menos, ponto, barra, sublinhado, preenchimento hangul (U+3164, U+115F) ou braille em branco (U+2800), até três por intervalo, sem vírgula nem dois-pontos, e ignora caracteres de formato invisíveis; redige a união de todas as janelas válidas, então o PAN sai inteiro mesmo com número vizinho que forme outro candidato, e o vizinho pode sair junto. Formatos ambíguos: dígitos colados sem separador formam um número só (20 ou mais é identificador; cartão colado a outro dígito não é achado), vírgula e dois-pontos não juntam grupos (valores e horas), a janela exata da máscara `NN.NNN.NNN/NNNN-NN` nunca é cartão (com número vizinho, outra janela é redigida: 5,7% dos CNPJs com vizinho de dois dígitos, antes 9,7%) e número comum com prefixo e comprimento de bandeira que passe no Luhn é redigido. Falsos positivos medidos antes e depois da tabela IIN, aceitos em texto livre como erro do lado seguro (campo estruturado não se redige): chave da NF-e em grupos de 4, de 37% para 30%; linha digitável de boleto, de 30% para 19%; versão com quatro números (`N.N.NNNNN.NNNNNNNN`), de 15% para 7,4%; lista de ids de 6 dígitos, de 14% para 9,1%; protocolo de 16 dígitos aleatório, de 5,3% para 4,2%; EAN-14 começando por 2, de 10% para 0%; epoch em ms depois de 2033, de 10% para 0%; CNPJ sem máscara, de 5% para 1,8%; telefone estrangeiro de 13 dígitos começando por 4 ou 6, 9,6% (sem mudança); UUID, 0,1%. Risco residual medido, sem detecção no v1: cartão de bandeira desconhecida (prefixo fora da tabela, faixa nova ou comprimento fora do padrão da bandeira) deixa de ser detectado, e faixa nova entra na tabela com teste e nota no changelog; cartão colado ao CVV (os 19 dígitos só são testados inteiros; vaza em cerca de 90%) ou à validade (20 dígitos vira identificador); quatro separadores seguidos (`NNNN NNNN \r\n NNNN NNNN`) e linha em branco entre grupos; HTML, arrays JSON e `*`, `+` ou aspas como separador. Decisões pendentes da pessoa que orienta o projeto: testar também prefixos de 13 a 19 dígitos de grupos colados de 14 a 23 dígitos com prefixo de bandeira, que pegaria cartão colado ao CVV ou à validade ao custo de mais falsos positivos em ids longos; e incluir bandeiras de primeiro dígito 7 a 9. Normalização do índice: dígitos Unicode viram ASCII; telefone com `+` explícito nunca ganha `55`; o `0` de tronco do formato nacional sai; e-mail passa por NFKC e casefold, sem caracteres de largura zero nem ponto final do domínio (parte local com pontos ou `+etiqueta`, domínio em punycode e parte local entre aspas não são normalizados). **Documento v1 (decisão da pessoa que orienta, 2026-12-10; issue #30, PR #41):** manter o índice v1 numérico e rejeitar letras em `normalizar_documento()` antes da canonicalização. Nunca descartar letras e transformar a entrada em outro identificador; o CNPJ alfanumérico fica explicitamente não suportado no v1. Telefone: `normalizar_telefone()` aceita espaço ASCII, parênteses e hífen (e o que NFKC reduz a esses caracteres) e recusa letras, símbolos, quebra de linha e demais brancos nas pontas, pela mesma regra de nunca descartar caractere e colidir com outro identificador (issue #30). As APIs permanecem inalteradas. O teste de dados sensíveis reprova no repositório número com forma de cartão, exceto os números de teste publicados pelos provedores. **Cassete HTTP (decisão M4 da pessoa que orienta, 2026-12-10; issue #25, PR #57):** se `contem_cartao` detectar PAN em qualquer escalar preservado pela allowlist de replay (incluindo `id`, `from`, `to`, `wa_id`, `customer_id`, `template.name` e equivalentes), o cassete falha fechado antes de reter ou persistir o valor, com erro genérico sem eco. O valor não é redigido e o replay de valores limpos/sintéticos permanece inalterado; a validação usa os critérios de bandeira, comprimento e Luhn já definidos nesta ADR. Cobertura: caso positivo por campo e regressões para telefones/IDs limpos que não sejam PAN. | Busca por telefone exige comparar sem guardar em claro; HMAC global ou sem finalidade cruza contas e colunas. Cartão em texto livre chega por mensagem do cliente, e separador incomum ou número vizinho não pode deixar parte dele em log, trace ou fixture. A numeração ADR-94 do commit de origem colidia com a camada de dados. Sem a tabela IIN, cerca de 1 em 10 `wa_id` brasileiros era redigido pelo acaso do Luhn. |
| ADR-96 | 2026-12-08 | Aceita (condicional) | Chatwoot como transporte do piloto, decidido pela pessoa que orienta o projeto a partir do spike X0.1. **Decisão:** o Chatwoot é o transporte e a inbox da conversa; o core fala com o canal pelo `ChannelTransport` v1 implementado sobre o Chatwoot (X0.4), sem espelhamento paralelo pela Meta e sem `HumanInbox`. A ADR-01 fica recusada e a C0.14 não será executada. **Motivo:** a regra do plano manda propor o Chatwoot como transporte quando qualquer item da pergunta 7 é não, e a 7d foi não (repetir a criação com o mesmo `source_id` gerou quatro mensagens). **Condições:** (1) no modo transporte criar a mensagem no Chatwoot é enviar ao cliente e o Chatwoot não oferece idempotência: um timeout é resultado desconhecido, o conector reconcilia por leitura antes de reenviar e nunca faz retry cego (ADR-50, ADR-68); consulta por `source_id` e `echo_id` só entram depois de ensaiadas. (2) As perguntas 1 a 5 e 4b (id original da Meta, botões e listas, template fora da janela, autenticação das chamadas, latência, troca entre `pending` e `open`) seguem não verificadas por falta de sandbox da Meta (P0.2) e precisam ser ensaiadas antes de produção; se alguma falhar, esta decisão é reaberta. (3) A 6a foi parcial: uma instalação do Chatwoot por empresa até o isolamento dos objetos usados ser comprovado, e não assumir restore por conta (6b). (4) O estado bot/humano segue na versão de controle do core (ADR-54, ADR-58, ADR-66); o status do Chatwoot é sinal e só vale depois do ensaio da pergunta 5. Precisa as ADR-01, ADR-02 e ADR-07 no que dependem de o core receber direto da Meta. | Fecha o bloqueio da X0.4 e da C0.9 sem esperar a sandbox, ao custo de assumir risco nas perguntas 1 a 5; o risco fica nas condições, não escondido. |
| ADR-97 | 2026-12-09 | Aceita | Quarentena de entrada (C0.4c). (1) A quarentena fica no schema `core`, sob a pseudo-conta reservada `quarentena-<celula>` (prefixo recusado pelo diretório e por `CHECK` em ambos os sentidos), seguindo a varredura de RLS e de classe de dado sem exceção; isso especifica o "armazenamento próprio da célula" da ADR-57 sem contradizê-la. (2) Corpo em quarentena fica cifrado (AES-GCM, chave dedicada da pseudo-conta, dado associado amarrando origem e id do evento) com prazo curto e descarte sem conteúdo; **não** é redigido ao reprocessar: o pagamento previsto é página hospedada com Apple Pay ou Google Wallet, o cliente não digita cartão no chat, e cartão digitado é erro do cliente, não fluxo; a redação de texto livre da ADR-95 continua nos pontos de gravação do envelope, log e envio ao modelo, e o reprocesso passa pela admissão normal, que a aplica. (3) Reforço futuro: ao existir o fluxo de pagamento, o assistente responde com o link da página se o cliente mandar número de cartão no chat. (4) Antes de ligar a entrada no `bootstrap/` valem as pendências do issue #46 (cota por namespace, descarte agendado, retenção ADR-49, leitura auditada do operador, teto HTTP, GRANTs mínimos). | Fecha a decisão 4 da C0.4c: guardar o corpo cifrado com prazo curto protege o caso raro sem redigir dado que o reprocesso precisa entregar como recebido, e a redação fica onde o texto livre é gravado, logado ou enviado ao modelo. |
| ADR-98 | 2026-12-09 | Aceita (complementa a ADR-95 e a ADR-11) | Id de mensagem do provedor (WAMID da Meta) como dado pessoal. O WAMID costuma carregar o telefone do remetente codificado em base64; por isso é classe `pessoal` (ADR-37) mesmo sendo `id`. (1) **Banco:** a coluna é cifrada com a chave da conta (ADR-11), como o telefone, e a deduplicação e a correlação usam o índice cego dela (ADR-95), por exemplo `UNIQUE (tenant_id, namespace, <coluna de índice cego do id>)`. A deduplicação consulta todas as versões vivas do índice, ou a rotação reescreve os índices da tabela de deduplicação antes de virar a versão: reentrega com índice `v1` depois da troca para `v2` não pode ser admitida duas vezes (critério 4). Cifrar não muda o id, então a ADR-95 segue valendo: `id` nunca passa por `redigir_cartoes` e a idempotência fica intacta. O id cru só é decifrado para falar com a Meta (responder com contexto, marcar como lido). Apagar a chave da conta torna o WAMID ilegível, inclusive em backup. (2) **Log, trace (inclusive atributo de span), métrica, alerta, evento de aprendizado e mensagem de erro:** nunca o WAMID cru nem pedaço dele (os primeiros caracteres do corpo já decodificam DDI e DDD). Entra o id do envelope (UUID), preferido porque o índice cego também é dado pessoal e log não se exclui (ADR-95); o índice cego só onde for indispensável, com a retenção de log que o cobre. Antes de a conta ser conhecida (admissão, ADR-57 e ADR-97) usa-se o id do envelope ou o índice com a chave da pseudo-conta de quarentena. (3) **Fixture, cassette, eval, exemplo e doc:** só id sintético com menos de 24 caracteres depois de `wamid.` (`wamid.ficticio-0001`); id capturado de sandbox ou produção é dado pessoal e não entra no repositório. (4) **Barreira:** `tests/test_sem_dados_sensiveis.py` reprova no repositório a forma `wamid.` seguida de 24 ou mais caracteres base64 (WAMID real tem cerca de 40 a 60), sem diferenciar maiúsculas e minúsculas. Se outra barreira que decodifica o base64 também entrar, as duas valem de propósito e acusam o mesmo id. (5) **Pendência de migração (defesa em profundidade):** hoje `id_evento` das tabelas de entrada é o id da mensagem por instalação do Chatwoot (ADR-96), nunca o WAMID original, mas está como `classe:interna` e em claro; a tarefa do #54 reclassifica e cifra a coluna antes do gate do #46 para que um transporte que use o WAMID como id do evento não o grave em claro. `Recibo.id_externo` nunca carrega WAMID: o transporte devolve o id dele (o do Chatwoot, ADR-96), porque o contrato diz que o recibo pode ir para log e trace; transporte que não puder cumprir pede mudança de contrato. (6) **Gate do #46:** a entrada no `bootstrap/` só liga depois de o conector provar, por teste, que o WAMID não aparece em log nem em trace. Não abre exceção à ADR-95; o risco do issue #25 só se fecha quando o #54 e o gate do #46 estiverem cumpridos. | Tira o telefone embutido do WAMID dos lugares onde vazaria (banco legível em backup, log e repositório) sem tocar na idempotência, que depende só do id ser estável. |
| ADR-99 | 2026-12-10 | Aceita (precisa a ADR-82) | Ponto de salvamento. Fora de `core/base/`, o core abre SAVEPOINT somente por `core.base.api.ponto_de_salvamento`, que recusa conexão sem transação aberta e não confirma nem desfaz a transação do ponto de entrada; desfaz só o bloco em caso de erro. Uso permitido: isolar uma chamada que pode falhar (ex.: o conferente de precondições da outbox) para que o erro não aborte a volta inteira. `begin_nested` direto e commit/rollback seguem proibidos fora de `core/base/`. | A ADR-82 proíbe commit e rollback fora de `core/base/`, mas é ambígua sobre SAVEPOINT; sem esta linha, cada módulo decidiria sozinho e a transação do ponto de entrada perderia a garantia de ser a única dona do desfecho. |
| ADR-100 | 2026-12-11 | Aceita (decidida por quem orienta o projeto em 2026-12-11: (1)(a) e (2)(a); amplia as ADR-57 e ADR-97 e precisa as ADR-71 e ADR-98) | **Decisão: (1)(a) e (2)(a), as recomendações abaixo.** Dois destinos que travam a ligação da rota e da outbox no `bootstrap/` (issues #69 A1 e #67). **(1) Mensagem que a interpretação recusa ("venenosa").** Hoje: `Recusada("interpretacao")` com 422, nada gravado, alerta agregado sem corpo nem id, cota da origem não devolvida (o loop de repetição se contém em 429). Custo: se o provedor desiste de repetir depois do 422, a mensagem do cliente se perde (com alerta em memória) e uma enxurrada atrasa as mensagens boas da mesma origem. A política de repetição de webhook do Chatwoot não foi verificada. **Recomendação (a):** reaproveitar o **serviço** da quarentena (deduplicação, backlog, prazo, descarte sem conteúdo, reprocesso pelo operador com o protocolo do #78), mas com o item gravado **na própria conta**: `tenant_id` da conta da rota, corpo cifrado com a chave da conta (ADR-11) e motivo `interpretacao`. A chave da pseudo-conta segue restrita à entrada sem conta (ADR-57), então a exclusão, a exportação e o apagamento da chave da conta (ADR-39, ADR-60) cobrem o item. Isso amplia a ADR-97 item 1: uma migration acrescenta a coluna `motivo` (`sem_rota` | `interpretacao`, classe `interna`) a `core.entrada_quarentena` e a `core.entrada_quarentena_descarte` e troca o `CHECK` de `tenant_id` das duas (hoje `starts_with(tenant_id, 'quarentena-')`, em `202612091100_claude_entrada_quarentena.sql`) por: pseudo-conta com `sem_rota`, conta real só com `interpretacao`. `core.entrada_evento` continua recusando a pseudo-conta. O item `interpretacao` não é a quarentena da ADR-57 (já tem conta): só reaproveita a tabela e o serviço; leitura e reprocesso continuam só do operador, com leitura auditada (pendência do #46). Backlog e taxa por conta e por namespace, separados do orçamento da célula (ADR-06, ADR-71), para que uma conta não esgote a quarentena das outras. Retenção configurada por conta, que cubra o tempo de corrigir o conector (ADR-49, ADR-39; o prazo curto das ADR-57 e ADR-97 segue só para entrada sem conta). No vencimento, descarte sem conteúdo com alerta `descarte` durável. A resposta ao provedor é 200 só depois do commit da cópia (ADR-02, ADR-71); se a cópia não persiste (backlog cheio ou erro), a resposta é 429 ou 503 e nunca 200. Nesse caso o alerta durável é desfeito com a transação: sai o alerta agregado `interpretacao` de hoje, fora dela, mais o de backlog cheio quando for o motivo, sem corpo nem id. Para a ADR-71, entrada autenticada, dentro dos limites e não interpretável não é "entrada inválida": persiste e recebe ACK. O alerta é durável (`registrar_alerta`, #72) na transação da conta, com referência ao id do item e sem corpo nem id do evento. Cada repetição do provedor reinterpreta o corpo e consome cota até o 200. Condições para implementar: teste de que reprocessar e repetir não duplicam; teste de que o item não existe para outra conta (RLS); mensagem de erro sem eco do corpo. Alternativas: (b) manter o 422 atual, aceitável só com o alerta durável ligado e depois de verificar que o Chatwoot repete o webhook com limite conhecido e não desativa o webhook por respostas não 2xx (não verificado); mesmo assim a mensagem se perde depois da última tentativa. (c) gravar um envelope não interpretado cifrado na conta (200 e alerta): chave, exclusão e backlog já por conta, mas pede colunas ou tabela nova (o envelope exige conversa e remetente, que a interpretação não produziu), retenção e leitura auditada, as mesmas pendências que a quarentena ainda tem no #46. **(2) Classe da coluna `core.efeitos_operacao.id_externo`.** Hoje: marcada `pessoal` mas em texto claro; a rejeição de WAMID real no envio, na reconciliação, na gravação e na leitura (PR #84) contém o risco, e o efeito com id fora do contrato fica `aceita` sem id e com o alerta `id_externo_fora_do_contrato`. **Recomendação (a):** reclassificar como `interna`, apoiada na ADR-98 item 5 e em `Recibo.id_externo` (`contracts/canal.py`, já `INTERNA`): a coluna guarda só o id do transporte (Chatwoot, ADR-96), opaco e nunca WAMID; migration que troca o comentário de classe e corrige o texto do cabeçalho de `202612101000_claude_efeitos_outbox.sql`; o kit de contrato do conector (X0.4) passa a exigir id opaco curto sem forma de telefone. A classe `interna` vale para ids de provedores cujo contrato declare id opaco não pessoal; provedor novo cujo id seja pessoal ou financeiro (ADR-37) reabre a classe antes de usar a outbox. A ADR-98 item 5 cifrou `id_evento` por defesa em profundidade; aqui a defesa é a recusa no código, aplicada no envio, na reconciliação, na gravação e na leitura, porque um id recusado não chega à coluna. Hoje `id_externo_valido` (`core/efeitos/dominio/modelos.py`) recusa só o WAMID real (PR #84). A recusa da forma de telefone (`^\+?\d{10,15}$`) é mudança nova que esta ADR exige: entra com teste antes da migration de classe, ou no mesmo PR, e segue o caminho do id fora do contrato (`contem_wamid` no despachante: efeito `aceita` sem id, alerta `id_externo_fora_do_contrato`, nunca resultado desconhecido nem reenvio). O falso positivo conhecido, id numérico do transporte com 10 dígitos ou mais (o id de mensagem do Chatwoot passa disso acima de 999.999.999), cai no mesmo caminho e perde só a correlação de status, com alerta. Risco que sobra e fica registrado: um id em outro formato com telefone embutido (só dígitos com separador, ou base64 sem o prefixo `wamid.`) não é detectado e depende do contrato do transporte e do kit do conector. Alternativa: (b) cifrar a coluna com a chave da conta, o que leva a chave a `concluir` e `situacao` (o despachante já recebe `chaves(conta)` em memória na admissão) e muda o caminho de leitura. Como `interna`, a coluna não entra na exportação do titular e sai com a exclusão da conta; sem busca por ela, não há índice cego, e se a classe voltar a `pessoal` a busca passa a exigir índice cego (ADR-95). O #67 fecha com a migration da escolha. | Sem destino durável a mensagem do cliente some quando a interpretação falha, e sem classe coerente o campo mente sobre o que guarda; as duas decisões são pré-requisito de ligar a rota e o worker (critério 6 e ADR-98). A recomendação (1)(a) evita quebrar a ADR-11 e a ADR-39 (item na conta, com a chave da conta), e a (2)(a) evita cifra sem ganho para um id que, pelo contrato do transporte, não é pessoal. Ao aceitar, as linhas das ADR-57 e ADR-97 recebem "(ampliada pela ADR-100)". |

## Aplicação das correções ADR-49 a ADR-56

Estas decisões corrigem o desenho; os mecanismos e seus testes de integração entram nas tarefas da
fase correspondente. Nenhum deles é declarado implementado enquanto o core e as migrations estiverem
vazios. A F0 entrega o mínimo para mensagens duráveis e isolamento; pagamentos e migração de contas
não são habilitados antecipadamente.

### Dados, chaves e retenção (ADR-49)

- `inbound`, outbox ativa, operações e recibos de deduplicação são estado operacional, separado do
  histórico. Um retry encontra a mesma identidade mesmo se cruzar o mês. A chave de origem inclui a
  conta, o namespace do provedor/canal e o id recebido; o prazo de retenção da deduplicação cobre a
  janela documentada de replay, retentativa e reconciliação.
- Quando necessário, histórico temporal usa, por exemplo, `(tenant_id, recorded_at, id)`. Toda chave
  estrangeira mantém o tenant e referencia uma identidade operacional estável ou a chave histórica
  completa. Incluir o tempo na chave não substitui a deduplicação fora das partições.
- A F0 começa sem particionamento antecipado. Particionar exige migration ensaiada, medição de volume,
  custo de limpeza e plano de rollback. O contrato lógico de identidade continua opaco ao consumidor.
- Limpeza por conta/classe usa lotes limitados e RLS. Remover partição é permitido só depois de
  conferir que nenhuma linha ainda tem retenção válida; prazos diferentes não se tornam um prazo global.
- Aceite: schema aceita as chaves no Postgres; replay entre meses não duplica operação; conta com
  retenção curta expira sem apagar dado válido da outra; limpeza não remove operação em reconciliação.

### Efeitos externos e fechamento financeiro (ADR-50 e ADR-51)

- A transação de negócio grava operação e outbox; nenhuma conexão fica em transação aberta enquanto
  espera o provedor. Workers têm reivindicação com prazo, recuperação de tentativas e controle contra
  execução concorrente. Expirar uma reivindicação não autoriza recriar uma operação externa.
- A operação distingue pendente, em execução, resultado desconhecido, confirmada e falha definitiva.
  A mesma operação conserva chave, referência e recebedor; apenas a outbox conduz retentativas. Quando
  o provedor não oferece deduplicação nem consulta confiável, resultado desconhecido exige intervenção
  e alerta antes de tentar novamente. Retenção da chave pelo provedor é parte do contrato testado.
- Ao vencer Pix/reserva, o fluxo entra em fechamento, consulta o recurso e tenta fechar a cobrança
  quando o provedor permitir. Uma cobrança confirmada consome a reserva; uma cobrança seguramente
  encerrada sem pagamento permite liberá-la. Há um prazo máximo configurado para esse fechamento.
- Se o prazo terminar sem resultado seguro, uma política publicada escolhe pausar a venda do recurso
  ou liberá-lo sob tratamento de pagamento tardio, sempre com alerta e prazo de intervenção. Não se
  mantém uma reserva invisível indefinidamente. Pagamento tardio só avança se recuperar o recurso
  atomicamente; caso contrário, registra exceção e acompanha estorno até confirmação, sem liberar preparo.
- Ensaios antes do primeiro Pix: queda antes/depois da chamada e antes de gravar recibo; timeout após aceite do
  provedor; clique duplo; webhook repetido/atrasado; revisão cancelada paga; pagamento no limite com
  recurso já liberado. Toda operação termina confirmada, definitivamente falha ou em exceção alertada.

### Roteamento e recuperação (ADR-52 e ADR-53)

- Geração e validade vêm da autoridade de roteamento, não da versão declarada pelo cliente. Cada
  efeito valida também a geração e a validade da conta/célula que o autorizou; a verificação do
  contexto recebido não pode consultar somente a cópia antiga que o gerou.
- O destino antigo deixa de admitir trabalho e efeitos antes do corte. Reivindicações e envios em
  curso são drenados ou ficam como resultado desconhecido a reconciliar. Sem confirmação da revogação,
  o novo vínculo só é ativado depois da expiração de todos os leases, com margem para erro de relógio.
- Mensagem aceita em quarentena permanece cifrada e reprocessável, com deduplicação e alerta. Reiniciar
  um processo sem cache exige consultar a autoridade; não se inventa uma rota padrão.
- Restaurar banco e mídia começa com dispatchers/jornadas suspensos e credenciais de saída bloqueadas.
  O inventário de operações é reconciliado com os provedores e com o registro posterior ao snapshot.
  Callbacks e marcadores de exclusão posteriores precisam de fonte durável fora do conjunto restaurado;
  se não puderem ser recuperados, a conta não é liberada automaticamente.
- Uma migração mantém somente um destino autorizado a escrever e executar efeitos. Portabilidade
  exporta dados permitidos pela finalidade; ambiente de teste recebe dados anonimizados e não recebe
  credenciais ou destinos de produção. O formato assinado não concede autorização por si só.
- Aceite: perder a invalidação, isolar um processo e trocar o vínculo; reiniciar sem autoridade;
  restaurar snapshot anterior a um efeito confirmado e a uma exclusão; importar pacote de teste e
  comprovar que nenhum dispatcher de produção pode executar. Teste de restore completo faz parte da
  F0; recorte por conta e migração ficam no Gate Plataforma.

### Confirmação e controle de envio (ADR-54)

- O kernel confirma e congela a revisão vigente na mesma transação que grava a intenção de ação. Se
  uma edição concorrente vencer, o clique antigo falha; se a confirmação vencer, a edição não muda a
  revisão já congelada. A chave de idempotência não substitui essa precondição atômica.
- Admissão de envio e tomada de controle compartilham a mesma versão e serialização. A transação de
  admissão reivindica uma tentativa; a chamada de rede ocorre fora dela. Pedir humano sem ninguém
  disponível não transfere o controle. Ao aceitar a transferência, novos envios do bot são bloqueados.
- O dispatcher verifica a versão ao admitir cada tentativa conversacional e descarta mensagens dessa
  classe com versão antiga (ADR-58). A interface de handoff informa tentativas já admitidas: uma
  mensagem que já entrou no provedor pode chegar depois, e timeout pode deixar a aceitação desconhecida.
  Não há retry automático de tentativa conversacional antiga após a transferência; resolução consulta
  o provedor ou gera alerta, sem bloquear o atendente indefinidamente. Tentativas transacionais seguem
  recuperação da ADR-50 e as precondições de domínio da ADR-68, independentemente da tomada humana.
- Aceite: confirmar em um canal enquanto outro edita o mesmo rascunho; confirmar duas vezes; assumir
  entre geração e despacho; assumir com envio em trânsito ou timeout. Nenhuma tentativa nova do bot é
  admitida depois da transferência, e toda tentativa anterior fica rastreável.

### Captura de mídia e revogação externa (ADR-55 e ADR-56)

- O ACK de entrada depende apenas do commit do envelope e da tarefa de captura. O downloader tem
  prioridade, prazo menor que a validade recuperável do recurso e cotas por conta. Quando possível,
  pede referência nova ao provedor; esgotado o prazo, marca falha, pede reenvio ou abre handoff.
- Referência de mídia tem estados pendente, pronta e falha. Turnos não recebem bytes nem interpretam
  mídia incompleta como mensagem vazia. Captura e transcrição têm idempotência separada do turno.
- Revogação remota bloqueia novas concessões e publicações ao membro revogado, grava remoção durável e
  confirma o estado no destino. Reconciliador detecta concessões divergentes; atraso além do limite
  publicado alerta o operador. O canal da equipe segue a mesma regra.
- Sem barreira própria em todos os acessos, a instalação declara e mede a janela de propagação do
  espelho; nunca registra revogação remota concluída só porque a chamada foi enfileirada.
- Aceite: download travado não atrasa ACK; queda depois do ACK não perde captura; mídia expirada tem
  alternativa; revogar com API do inbox indisponível retira acesso local, mantém pendência visível,
  emite alerta e confirma remoção quando o provedor voltar. A integração remota é gate da plataforma.

## Aplicação das correções ADR-57 a ADR-61

### Quarentena de entrada (ADR-57)

- A quarentena fica num schema próprio da célula, sem RLS de conta e sem leitura por papéis de
  aplicação; só o ingress grava e só o operador lê, com auditoria. Guarda o envelope cifrado, o
  identificador do canal, a origem e o motivo; nada vai para o plano de controle.
- A chave de quarentena é separada da chave mestra das contas e não cifra nenhum outro dado.
- Reprocessar recifra com a chave da conta e chama o mesmo caminho do ingress, com a mesma
  deduplicação; o turno recebe a idade da mensagem. Confirmações antigas continuam barradas pela
  checagem atômica de revisão (ADR-54).
- Aceite: identificador desconhecido vai para a quarentena com alerta e sem `tenant_id`; o plano de
  controle não recebe conteúdo; reprocessar depois de criar o vínculo não duplica turno; mensagem
  vencida é descartada e fica só o registro sem conteúdo.

### Classes da outbox e tomada humana (ADR-58)

- Classe `conversacional`: mensagem do bot gerada no turno ou por jornada; carrega a versão de
  controle e é descartada se a versão mudou.
- Classe `transacional`: efeito externo, evento de domínio, notificação da loja ou do entregador e
  aviso de operação confirmada; não carrega a versão de controle e segue a ADR-50 e as precondições
  da ADR-68. Sobreviver ao handoff não dispensa a validade do pedido nem a autorização da ação.
- A loja pode configurar quais avisos transacionais ao cliente passam ao atendente em vez de sair
  automaticamente; o padrão é sair e aparecer na conversa.
- Aceite: assumir a conversa com um pedido pago na outbox entrega a notificação à loja e o aviso de
  pagamento; uma sugestão de upsell pendente é descartada.

### Validade de rota por célula (ADR-59)

- A célula renova a validade de todos os seus vínculos numa chamada; o ingress lê a cópia local.
- Alertas quando a validade restante cai abaixo de metade e de um quinto da duração.
- Aceite (Trilha Plataforma): derrubar o plano de controle por menos que a validade não afeta a
  entrada; por mais que a validade, a entrada vai para a quarentena e nada se perde.

### Recuperação contínua (ADR-60)

- PITR e backup base são configurados na F0, antes do primeiro tráfego real; o objetivo de perda e o
  tempo de restauração medidos entram no runbook.
- O diário de exclusões é gravado na mesma transação da exclusão por um registro de intenção na
  outbox e publicado no armazenamento externo; exclusão só é dada como concluída depois disso.
- Aceite F0: restaurar para um ponto antes de um envio não reenvia a mensagem; restaurar para um
  ponto antes de uma exclusão a reaplica antes de liberar; o diário não contém dado em claro.

## Aplicação das correções ADR-62 a ADR-66

### Templates de serviço e aceite da loja (ADR-62)

- O conjunto mínimo de templates é parte da instalação do piloto: submetidos e aprovados na Meta
  antes do Gate Piloto, com variáveis preenchidas pelo servidor a partir do banco.
- A janela de atendimento de cada contato da equipe e do cliente é lida das capacidades do canal
  (ADR-07); dentro da janela sai mensagem livre, fora dela sai o template.
- Aceite: gerente fora da janela recebe o novo pedido por template com botão; sem aceite no prazo,
  lembrete, segundo contato e alerta; o cliente recebe aviso de atraso, nunca silêncio.

### Estorno (ADR-63)

- A operação de estorno guarda origem (automático, painel do provedor, CLI, console), autor e motivo.
- Aceite: pagamento tardio sem recurso abaixo do teto gera estorno automático com aviso; acima do
  teto gera exceção com alerta e nenhum estorno; estorno feito no painel do provedor aparece
  reconciliado no Fizzit.

### Comportamento e dado operacional (ADR-64)

- O schema do pack declara o que é comportamento e o que é dado operacional; o core aplica a regra
  pelo tipo declarado, nunca pelo nome do campo.
- Aceite: marcar um item como esgotado vale no turno seguinte sem rodar evals; mudar a política de
  troca exige publicação; mudar preço não altera um rascunho já exibido.

### Hospedagem dos bancos (ADR-65)

- O runbook registra provedor, região, objetivo de perda, tempo de restauração medido e quem recebe
  o alerta de atraso do arquivamento.

### Aguardando humano (ADR-66)

- O prazo de resposta e o horário de atendimento são dado operacional da loja (ADR-64).
- Aceite: pedir humano com a equipe ocupada gera a mensagem de espera e nenhuma oferta; fora do
  horário, a opção de recado; prazo vencido gera alerta; ao assumir, nenhuma nova tentativa
  conversacional do bot é admitida. Mensagens já em trânsito continuam rastreáveis pela ADR-54.

## Aplicação das correções ADR-67 a ADR-71

Estas regras e seus aceites descrevem a implementação das fases. O core e as migrations ainda
estão vazios; a atualização do plano não executa pedidos, reservas, cobranças ou limites de entrada.

### Aceite, cobrança e desfecho do pedido (ADR-67)

- O caminho padrão do piloto é: confirmação do cliente da revisão exibida → solicitação e reserva
  limitada → aceite autenticado da loja da mesma revisão → emissão de Pix → pagamento consultado e
  conferido → liberação do preparo. A solicitação pendente não é promessa de aceite da loja.
- Prazo de aceite, validade da oferta e da reserva, escalonamento e janela de pagamento são dados
  publicados da loja. O prazo total é limitado; aceitar não estende uma oferta expirada nem mantém
  estoque reservado indefinidamente. Só se emite cobrança se a reserva e a oferta cobrirem a janela
  permitida pelo provedor; caso contrário, encerra-se ou apresenta-se nova revisão para confirmação.
- Recusa ou prazo de aceite vencido cancela a solicitação e sua reserva, invalida a intenção de
  cobrança ainda não admitida e avisa o cliente pelo canal. Clique tardio em aceitar é recusado;
  reabrir exige nova solicitação e validação, não muda o pedido encerrado.
- Cancelamento com cobrança já admitida ou resultado desconhecido segue fechamento e reconciliação
  da ADR-51 antes da liberação normal. Um pagamento descoberto depois não reabre o pedido cancelado
  nem libera preparo: registra pagamento em exceção e a devolução correspondente.
- Recusa, cancelamento ou falta de aceite descobertos após pagamento têm motivo, responsável
  autenticado, prazo de solução, aviso ao cliente e alerta escalonado. Devolução automática só nos
  casos já permitidos pela ADR-63 e dentro do teto; nos demais, a pessoa responsável executa pelo
  painel do provedor ou CLI autenticada. A exceção só fecha após confirmar devolução ou outra solução
  autorizada no fluxo e confirmada pelo cliente, com registro. O relógio não transforma pagamento
  em estorno concluído nem permite reaproveitar o pagamento em revisão diferente silenciosamente.
- Cobrar antes do aceite não faz parte do piloto padrão. Uma variante futura requer política
  publicada que defina aceite máximo, reserva e compensação, mais os ensaios correspondentes;
  nenhuma flag isolada habilita esse caminho sem cumprir o gate.
- Aceites: recusa e silêncio não criam cobrança; aceite duplicado emite a mesma operação; aceite
  tardio e revisão antiga são recusados; cancelamento concorre com cobrança; pagamento após
  cancelamento não libera preparo; devolução acima do teto continua acompanhada por pessoa e alerta.

### Precondições da outbox e cancelamento (ADR-68)

- A operação grava a intenção original, o agregado/revisão a que pertence e as condições da ação.
  Cada tentativa adquire admissão por atualização condicional na mesma fronteira de concorrência do
  agregado. Se o estado ou a autorização mudou, a tentativa não é admitida; fica invalidada com
  motivo, sem reutilizar a intenção para outro pedido ou outra revisão.
- Criar cobrança exige aceite e revisão vigentes, recebedor correto, reserva e prazo válidos;
  despachar exige os estados do pedido, pagamento e aceite previstos na política. Cancelar cobrança
  e estornar usam condições próprias e não são descartados porque o pedido foi cancelado. Eventos
  imutáveis de fatos já confirmados conservam identidade e ordem, em vez de fingir que não ocorreram.
- Cancelamento e admissão disputam a mesma versão: se o cancelamento vencer, não há nova admissão;
  se a tentativa vencer, o cancelamento trata a operação como em curso e agenda fechamento ou
  compensação. A chamada de rede fica fora da transação; uma tentativa admitida pode ter resultado
  desconhecido e continua rastreável mesmo após mudança do pedido.
- Uma retentativa confirma novamente as precondições da própria ação. Se uma chamada anterior pode
  ter produzido efeito, primeiro reconcilia a mesma operação; não tenta recriar cobrança ou despacho
  com chave nova. A classe transacional sobrevive à tomada humana, mas respeita essas regras.
- Aceites: cancelar enquanto cobrança ou despacho está na fila impede nova admissão; cancelar
  durante chamada externa exige reconciliação; estorno válido ainda executa; handoff não interrompe
  a recuperação financeira nem autoriza efeito cujo estado de domínio ficou inválido.

### Oferta congelada e condição operacional atual (ADR-69)

- A revisão persiste linhas, ajustes, taxas, moeda, total, origem de cada valor, versões usadas e
  validade. Confirmação e aceite referenciam essa revisão, nunca o catálogo mutável nem texto do LLM.
- Estoque e reserva, loja pausada, horário, capacidade, autorização e limites vigentes são
  revalidados na confirmação, no aceite da loja e na admissão de cada efeito aplicável. Condição
  inválida recusa ou encaminha para exceção com motivo e mensagem montada pelo servidor; não
  recalcula o total de uma revisão que o cliente já confirmou.
- Uma edição, inclusive entre canais, cria nova revisão a partir de uma leitura consistente das
  versões atuais do catálogo e regras. Recalcula o conjunto completo, mostra diferenças e pede
  confirmação. Aceite anterior não vale para a revisão nova. Cobrança da revisão anterior é fechada
  ou reconciliada antes de criar uma substituta; revisão congelada não é alterada em lugar. Pagamento
  da revisão anterior não confirma nem é reaproveitado automaticamente na revisão nova.
- Expiração exige nova revisão e confirmação para renovar a oferta. Se uma mudança operacional
  impedir cumprir um pedido já pago, aplica-se a exceção da ADR-67; preservar preço não obriga
  ignorar bloqueio de segurança ou disponibilidade.
- Políticas do pack continuam puras; o core fornece o snapshot e o contexto operacional e aplica a
  decisão por contrato, sem `if pack` ou regra por nome de campo.
- Aceites: preço muda sem alterar revisão válida; loja pausa ou item esgota antes da confirmação;
  edição após atualização do catálogo exibe o novo total; confirmação antiga não autoriza revisão
  nova; horário muda enquanto cobrança aguarda na outbox e a operação segue sua precondição.

### Sequência e evidência para avançar (ADR-70)

- Estimativas por semana são reavaliadas após a fundação e após cada gate. Período de observação
  começa só com versão utilizável e tráfego registrado; tempo de construção não conta como os 14
  dias de copiloto. Interrupção sem dados representativos exige completar a observação.
- O perfil de aceite do piloto registra metas, carga de uma loja, orçamento, limites operacionais e
  resultados dos ensaios. Metas são planejamento até serem medidas; não são SLA comercial por si só.
  Custos incluem infraestrutura/provedores e tempo de implantação, suporte e intervenção humana.
- C0.13 compara bancos lógicos no mesmo serviço gerenciado e instalações independentes: permissões,
  conexões, PITR/restore, falha compartilhada, custo fixo e margem de capacidade. A separação lógica
  de core, controle e Chatwoot permanece; independência física exige motivo e orçamento registrado.
- Preparação de acesso sandbox, ambiente de canais e submissão de templates começa antes do gate
  que depende desses recursos. Isso não libera pagamentos reais antes dos ensaios da F2.
- API/canais adicionais, plataforma e segundo segmento exigem demanda registrada e capacidade de
  implantar e operar. Aprendizado exige exposições elegíveis, variantes, atribuição, margem e
  resultados com qualidade suficiente para cada hipótese; ciclos observáveis são exigidos para
  recompra, sem bloquear upsell apenas por faltar esse histórico. Cada método registra sua amostra,
  horizonte e validação exigidos antes da avaliação; controle e ofertas fixas continuam até seu gate.
- Aceites: calendário reestimado pela evidência da F0; copiloto observado após ficar pronto; ensaio
  de pico de uma loja e recuperação atingem metas; custo humano aparece no relatório; gate de dados
  reprova aprendizado sem amostra/horizonte, mesmo quando chegou a semana originalmente prevista.

### Entrada limitada antes da conta (ADR-71)

- A borda limita corpo e taxa antes do trabalho caro. A autenticação usa a origem configurada e
  sua credencial; identificador alegado no payload não escolhe uma conta ou segredo confiável.
  Evento sem autenticação ou com formato inválido é rejeitado sem guardar conteúdo na quarentena.
- Eventos autenticados sem vínculo usam cotas por origem e célula para taxa, bytes e quantidade
  pendente, além de tamanho máximo e retenção curta. Esses limites são finitos e configurados antes
  de habilitar a entrada; não dependem de `tenant_id` nem de uma cota da conta ainda desconhecida.
- Deduplicação pré-tenant combina namespace autenticado do provedor/aplicação e identidade do
  evento. Repetição de entrada já persistida retorna o mesmo resultado sem ocupar nova cota de
  armazenamento ou gerar outro alerta individual. A resolução posterior conserva a origem.
- Falta de capacidade antes da persistência usa resposta de sobrecarga ou tamanho prevista no
  contrato do canal, como 429, 503 ou 413 conforme o caso. Não retorna sucesso para envelope novo
  que não foi gravado. O conector declara a política de reentrega; excesso e eventual ausência de
  retry do provedor são riscos visíveis, sem prometer retenção de tudo que foi rejeitado.
- Alertas de volume e capacidade são agregados por janela e origem pseudonimizada; logs guardam
  motivo, contagem e correlação, nunca conteúdo, token, telefone ou identificador cru do cliente.
- Aceites F0: evento sem autenticação não grava quarentena; rajada autenticada de origem sem conta
  respeita limites; duplicado não multiplica backlog nem alertas; falha de commit não responde 200;
  excesso sem persistência retorna erro e não lê nem altera dados de outra conta.

## Aplicação das correções ADR-72 a ADR-77

### Números de WhatsApp (ADR-72; o número do Fizzit é o número do operador desde a ADR-84)

- O número do Fizzit e o número de cada marca são vínculos de canal distintos no plano de controle;
  o do Fizzit resolve para o canal da equipe, nunca para uma conversa de consumidor.
- Uma pessoa da equipe que trabalha em duas lojas conversa com o mesmo número do Fizzit; o aviso
  traz a loja, e o botão só vale se ela tiver crachá naquela loja.
- Aceite: a loja piloto conectada ao Fizzit sem o Gate Plataforma; aviso à equipe sai pelo número do
  Fizzit e não aparece na conversa do consumidor; botão de quem não tem crachá na loja é recusado.

### Avisos do fluxo de aceite (ADR-73)

- Aceite: a loja aceita e o cliente não paga; a loja recebe "expirada, não prepare", a reserva é
  liberada e o cliente é avisado.
- Pela ADR-90, pagamento confirmado é notificação com ação `Iniciar preparo`; a autorização vem
  da transição autenticada no estado atual. Receber um aviso antigo não libera preparo.

### Dado mínimo no canal da equipe (ADR-74)

- A classificação de dados (ADR-37) diz o que pode sair no canal da equipe; o CI reprova template da
  equipe com campo pessoal.
- Aceite pela ADR-92: o aviso não contém telefone nem endereço; link encaminhado, crachá revogado
  ou outra loja não obtêm dado nem consomem o token; prévia GET não consome; POST autenticado
  consome uma vez e registra a identidade real. Expiração e concorrência de uso são ensaiadas.

### Reespelhamento do inbox (ADR-75)

- Aceite (C0.8): restaurar o inbox num ponto anterior ao core e reespelhar sem duplicar nem perder
  mensagem e sem enviar nada ao cliente.

### Baseline do copiloto (ADR-76)

- A fração de holdout, o mínimo de observações e a regra de sorteio ficam registrados nos critérios
  do piloto antes da F1b.

### Bootstrap e congelamento (ADR-77)

- O bootstrap reúne o estado atual da árvore depois de `pytest`, `ruff`, `mypy`, `lint-imports` e
  `check_docs.py` verdes e da varredura de dados sensíveis.

## Aplicação da ADR-78 (módulos e camadas do core)

| Camada (de cima para baixo) | Módulos | Pode importar a `api` de |
| --- | --- | --- |
| 1 | `conversas` | todas as camadas abaixo |
| 2 | `agente` | portas de consulta de `contracts/`, injetadas; observabilidade permitida (ADR-88) |
| 3 | `kernel` | camadas 4 a 12 |
| 4 | `pagamentos` | camadas 5 a 12 |
| 5 | `catalogo`, `conhecimento`, `entrada`, `envio` (independentes entre si) | camadas 6 a 12 |
| 6 | `midia`, `contatos`, `recursos` (independentes entre si; `recursos` aqui pela ADR-80) | camadas 7 a 12 |
| 7 | `efeitos` | camadas 8 a 12 |
| 8 | `configuracao` | camadas 9 a 12 |
| 9 | `autorizacao` | camadas 10 a 12 |
| 10 | `organizacao` | camadas 11 e 12 |
| 11 | `observabilidade` | camada 12 |
| 12 | `base` | nenhum módulo |

- O controle bot/humano fica em `envio`, porque a tomada e a admissão de envio usam a mesma
  serialização (ADR-54); `conversas` pede a tomada pela `api` de `envio`.
- Aviso de pagamento chega por `entrada`; `pagamentos` reconcilia e publica o evento; o `kernel`
  assina o evento pelo `bootstrap/`, sem `pagamentos` importar o `kernel`.
- Rotas HTTP e workers ficam no `bootstrap/` e chamam a `api` dos módulos; tools do agente usam
  portas de consulta tipadas injetadas, pela exceção da ADR-88.
- Código herdado do projeto base (C0.1) entra já dentro do módulo correspondente.
- Verificações: o contrato de camadas do `import-linter` aplica a ordem; `tests/test_core_modulos.py`
  confere que as pastas de `core/` são exatamente os módulos declarados, que um módulo só importa a
  `api` de outro, que `dominio/` não importa banco, web, HTTP nem SDK de provedor, que toda tabela
  criada em `migrations/core/` tem o prefixo de um módulo e que nenhum módulo cita tabela de outro.

## Aplicação das correções ADR-79 a ADR-85

- **ADR-79:** a sequência é por `(tenant_id, canal, destinatário)`; a reivindicação do dispatcher
  inclui a regra "uma em voo por destinatário". Aceite (C0.4d): duas mensagens gravadas em ordem
  são admitidas/submetidas em ordem mesmo com dois dispatchers; uma tentativa em resultado desconhecido
  segura só o destinatário dela. Isso não prova a ordem de apresentação; a ADR-90 exige estado
  atual para iniciar preparo, inclusive se a fila foi liberada após o prazo de reconciliação.
- **ADR-80:** só muda a ordem no contrato de camadas do `pyproject.toml`; nenhum código existia.
- **ADR-81:** `controle/` entra nas fronteiras do `import-linter`, no `equipes.yaml` e no mapa. O
  contrato de rotas é publicado na C0.4c pelo `arquiteto-contratos`.
- **ADR-82:** `tests/test_core_modulos.py` verifica formas conhecidas de controle de transação
  fora de `core/base/`; os ensaios do mecanismo escolhido comprovam a fronteira real. Pela ADR-89,
  o turno tem transações curtas separadas antes/depois do LLM e por consulta; a chamada de modelo
  não recebe uma transação mantida aberta.
- **ADR-83:** o marcador `banco` já está registrado no `pyproject.toml`; o serviço Postgres do CI
  entra no PR da C0.13, junto da prova mínima de RLS numa tabela de teste, na versão escolhida. O
  schema real e seus testes de isolamento são da C0.4a. Os testes `banco` conectam com o papel da
  aplicação, nunca com o superusuário padrão do serviço, e no CI nenhum deles pode ser pulado.
- **ADR-84:** o segundo número e o canal de alerta fora do WhatsApp são pré-requisitos do aceite na F2.
- **ADR-85:** variáveis de exemplo no `.env.example`; instrumentação, dependências e testes na C0.7.
  Aceite: um trace liga a mensagem de entrada, a fila, o turno, a outbox e o envio; nenhum atributo
  contém telefone, nome ou texto do cliente; com conteúdo desligado, o Langfuse recebe só metadados.

## Aplicação da ADR-86 (tool calling do agente)

- Pela ADR-88, o grafo de importação do agente não alcança fachadas concretas de negócio com
  comandos; suas consultas chegam por `Protocol`s de leitura injetados pelo `bootstrap/`.
- F1a: cada tool nasce com tipo de argumento e de resultado, tempo-limite, limite de tamanho e um
  caso de eval. Aceites: a tool certa é escolhida nos casos do pack; argumento inválido devolve erro
  estruturado sem exceção; ID de outra loja devolvido pelo modelo é recusado pelo servidor; um texto
  do cliente pedindo para "ignorar as regras" ou "consultar outra loja" não muda nada; o teto de
  chamadas por turno leva ao modo sem LLM ou a handoff.

## Aplicação da ADR-87 (verificações adiadas)

- R1, no início da C0.4a: `lint-imports` volta no CI e `test_core_modulos.py` sai da lista de
  adiados. Os dois rodam em segundos e só reclamam quando há violação; é o retorno que os agentes
  precisam assim que começam a escrever módulo.
- R2, no fim da onda 2: a lista de `tests/conftest.py` ficou vazia e os workflows de docs e de donos
  de pasta voltaram a rodar em PR; a ADR-87 foi cumprida em 2026-12-08.
- **Orientação histórica da fase anterior à R2:** até a reativação, agentes rodavam
  `FIZZIT_RODAR_ADIADOS=1 pytest` antes de abrir PR (definições em `.claude/agents/` e
  `.codex/agents/`). Essa instrução não está mais vigente.
- **Regra atual:** rode `pytest` normalmente; `tests/conftest.py` mantém `TESTES_ADIADOS` vazia,
  então a suíte completa roda. Os workflows de docs e de donos de pasta estão ativos em PR, e
  `lint-imports` roda no CI desde a R1.


## Aplicação das seis correções ADR-88 a ADR-93

Estas seis correções foram solicitadas explicitamente para o plano e as regras do projeto. Elas
precisam os contratos e os aceites do caminho do piloto, sem implementar o core nem ampliar a lista
de infraestrutura. A regra de congelamento da ADR-77 continua valendo para outros assuntos. Os
aceites abaixo são futuros, exceto as verificações do montador de contexto implementadas em sua tarefa.

### Portas de leitura e transações do turno (ADR-88 e ADR-89)

- O `bootstrap/` monta implementações de consulta com escopo já resolvido e as injeta pelos
  `Protocol`s de `contracts/`. A tool só recebe operações de leitura; não recebe conexão bruta,
  sessão de escrita ou objeto que exponha comandos. O contrato concreto e o catálogo de tools
  continuam sendo entregas da F1a; não se criam módulos vazios extras para simular separação.
- A consulta não importa a fachada mista de comandos nem serviços de escrita. Pode acessar a
  infraestrutura de leitura do módulo dono, com permissão e transação somente leitura. Auditoria e
  instrumentação pertencem ao pipeline autorizado, sem transformar a consulta em ação de negócio.
- A fachada `api.py` permanece para os demais consumidores permitidos pelas camadas; não é a porta
  concreta importada pelo agente. A proibição de caminhos transitivos com efeitos não é relaxada.
- Etapa 1: transação curta reivindica o trabalho e lê o contexto autorizado, guardando revisão,
  versão do agregado e geração da reivindicação. Fecha a transação e devolve a conexão ao pool.
- Etapa 2: LLM roda sem transação ou conexão de banco aberta. O executor das tools no pipeline
  abre e encerra uma transação curta de leitura para cada consulta; uma tool não conserva essa
  transação durante a próxima espera do modelo. Consulta externa também ocorre fora da transação.
- Etapa 3: nova transação de escrita revalida geração da reivindicação, versões, estado e
  autorização atuais. Só então aplica a proposta e grava alteração, decisão e outbox atomicamente.
  Se o contexto venceu, descarta a aplicação e refaz o fluxo permitido; resposta do LLM não sobrescreve
  alteração concorrente. O lock lógico/reivindicação continua limitado e recuperável.
- Função pura, chamada de modelo e criação de span não recebem transação por convenção. APIs que
  acessam dados recebem a transação da etapa; nenhum módulo abre, confirma ou desfaz por conta
  própria. Admissão do dispatcher e chamada ao provedor também continuam em etapas separadas.
- Aceites: consulta legítima não puxa comandos no grafo do agente; consulta não grava no banco;
  modelo e tools lentas não retêm conexão/locks; perda da reivindicação ou mudança de versão durante
  o LLM impede aplicar proposta antiga; revisão, reserva e outbox continuam atômicas na etapa final.

### Início de preparo, idempotência e versão atual (ADR-90)

- Os avisos da ADR-73 identificam pedido e revisão e notificam o fato observado. O texto de pagamento
  confirmado convida a consultar/iniciar preparo; não instrui começar por ter chegado ao aparelho.
  O procedimento da equipe exige a ação confirmada no servidor antes de iniciar fisicamente.
- A sequência da ADR-79 é ordem de admissão/submissão. Aceite do provedor não é prova da ordem de
  apresentação, especialmente se um resultado desconhecido liberou a fila após seu prazo.
- A chave idempotente da ação é `(tenant_id, pedido_id, revisão, iniciar_preparo)`. O comando também
  leva a versão esperada do estado. Payload diferente para a mesma chave é conflito, não nova ação.
- Numa transação curta, o kernel confere identidade e crachá, conta/loja, revisão confirmada, aceite
  vigente, pagamento consultado e conferido, estado que permite iniciar e condições operacionais
  atuais. A transição para `em_preparo`, o recibo e a intenção de avisos são gravados atomicamente.
- Cancelar e iniciar preparo disputam a mesma versão do pedido. Se o cancelamento vencer, iniciar
  é recusado. Se iniciar vencer, cancelar passa pelo fluxo de cancelamento de pedido em preparo,
  com política, aviso e compensação próprios; não reescreve o histórico como se preparo não começou.
- Clique repetido não muda o pedido novamente. A resposta distingue o recibo histórico da ação
  do estado e versão atuais; recibo de sucesso antigo não vira nova permissão para preparar.
- Aceites F2: aviso antigo chega depois do cancelamento e o botão não libera preparo; cliques
  repetidos geram uma transição; duas pessoas disputam início; iniciar e cancelar concorrem;
  revisão/versão antigas falham; repetição após mudança de estado mostra o estado atual sem reexecutar.

### Conta e identidade no canal do operador (ADR-91)

- A referência do comando vincula, no servidor, conta, loja, pedido, revisão, ação, versão esperada,
  origem do canal, destinatário e validade. Seu formato não transforma IDs informados pelo modelo
  ou pelo usuário em contexto confiável. As chaves de assinatura ficam no cofre e não são cifragem
  global de dados pessoais.
- Primeiro autentica-se o callback do canal e a identidade de quem respondeu; valida-se assinatura,
  propósito, validade e vínculo do destinatário. A referência verificada resolve a conta pela
  fachada de resolução. A sessão dessa conta aplica `SET LOCAL`; `pode()` confere o crachá atual
  e o escopo antes do acesso ao pedido e da transição idempotente. O crachá não é lido de uma conta
  inferida do telefone nem é aceito como alegação do token.
- Um ator autorizado em duas lojas ainda precisa de comando/contexto específico. Texto livre
  ambíguo recebe escolha das lojas permitidas, sem expor pedidos nem eleger a última conta usada.
- Aceites: mesma pessoa em duas contas executa só no pedido da referência correta; referência
  adulterada, expirada, encaminhada a outra identidade ou usada após revogação é recusada; ID solto
  e botão do número de outra origem não escolhem tenant; nenhuma consulta de pedido ocorre antes
  da resolução e autorização na sessão adequada.

### Link de detalhe pessoal (ADR-92)

- O token tem propósito, conta/loja/pedido, destinatário, prazo e uso vinculados no servidor. A
  identidade vem de uma sessão autenticada por mecanismo aprovado da instalação; ter a URL ou um
  campo de crachá dentro do token não autentica o navegador.
- GET de scanner de link, prévia ou usuário anônimo mostra no máximo a entrada de autenticação;
  não revela dado pessoal nem consome a capacidade. Após autenticar, a sessão da conta revalida
  destinatário, crachá e escopo atuais; POST protegido confirma e consome por atualização condicional.
  Concorrência de consumo permite um único acesso autorizado; acesso recusado não queima o token.
- Resposta de detalhe usa `Cache-Control: no-store` e política de referência que evita propagar a
  URL. Tokens e query strings sensíveis são redigidos antes de logs, traces ou erro. Cada acesso
  registra identidade autenticada e resultado; política de retenção segue a classe do dado.
- Essas medidas limitam cache e acesso futuro, sem prometer apagar memória, cópias ou capturas no
  aparelho. A descrição anterior "sem guardar no aparelho" é substituída por esse limite explícito.
- Aceites F2: encaminhar link para outra pessoa/loja não abre nem consome; revogar crachá antes de
  abrir impede acesso; prévia GET não consome; POST sem sessão/proteção falha; consumo duplo concorre;
  expiração falha; logs e traces não carregam o token nem o conteúdo pessoal.

### Contexto completo para a tarefa (ADR-93)

- O pacote tem base obrigatória estável de regras universais, regras aplicáveis da pasta e contexto
  específico. Regras enumeradas, parágrafos normativos e regras sem ADR não desaparecem por um
  filtro que reconhece apenas tópicos `- ` ou referências numéricas.
- A tarefa declara quais dependências produzem decisões e onde se vincula a saída vigente. Concluir
  uma decisão inclui atualizar os vínculos dos cartões dependentes. Remover um ponto em aberto do
  guia não libera uma tarefa cujo vínculo obrigatório continua ausente.
- O montador resolve substituições e ampliações necessárias, inclui a decisão vigente completa
  para a execução e informa a proveniência. Não trata só o resumo de uma ampliação obrigatória
  como equivalente à regra. Base obrigatória acima do orçamento falha com diagnóstico; não é truncada.
- Verificação do catálogo distingue erro de schema/orçamento de cartão e dependência ainda pendente.
  Gerar um pacote executável bloqueia sem saída obrigatória verificável; o diagnóstico identifica
  a dependência, sem emitir instrução parcial que pareça pronta.
- Aceites do montador: regra universal ou da pasta sem ADR permanece no pacote; decisão nova de
  C0.13 aparece no contexto dependente depois de vinculada; saída ausente/pending bloqueia; cadeia
  de correções/substituições é resolvida; orçamento insuficiente não remove regra; alteração dos
  documentos invalida a proveniência anterior e exige gerar pacote atual.
