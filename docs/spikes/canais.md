# Levantamento de canais · X0.5

Consulta inicial em 2026-12-09, com revisão dos botões do WhatsApp em 2026-12-30. Não houve
acesso às contas de teste Meta nem validação de ponta a ponta. Onde a documentação oficial não
confirma o comportamento necessário ou depende de elegibilidade, a capacidade fica marcada como
condicional ou não verificada. Não assumir capacidade anunciada como implementação do Fizzit.

## Capacidades para o contrato

Os campos abaixo acompanham as capacidades do `ChannelTransport` descritas na ADR-07 e no cartão
X0.5. `Não implementado` significa que não existe conector Fizzit nesta etapa; não é uma limitação
do provedor.

| Canal | Botões | Listas | Mídia | Templates | Envio proativo | Janela | Fora da janela | Status de entrega | Identidade |
|---|---|---|---|---|---|---|---|---|---|
| WhatsApp Cloud API | Sim. Até 3 respostas em mensagem interativa livre ou até 10 respostas rápidas em template de serviço. Ver limites e exibição abaixo. | Sim: mensagem interativa com até 10 opções. | Sim: tipos documentados incluem imagem, áudio, vídeo e documento; limites e formatos devem ser consultados por tipo na versão fixada da API. | Sim: mensagens iniciadas pela empresa usam template aprovado; templates interativos permitem quick reply e CTA. Templates de serviço para a loja e mensagens críticas ao cliente pertencem ao escopo da ADR-62/F2. | Sim, sujeito a template aprovado e política de opt-in/qualidade; envio livre depende da janela de atendimento. | 24 h após mensagem do usuário, para resposta livre pela Cloud API. | Template aprovado. Mensagens interativas de botão/lista não servem como notificação e ficam limitadas à janela de 24 h. | Sim: envio retorna ID; webhooks de status informam estados como enviado, entregue, lido e falha. É preciso tratar webhook como aviso e reconciliar conforme o contrato. | WhatsApp ID/identificador por conta de negócio; guardar identidade no escopo do canal, sem unir com site/Instagram sem verificação. |
| API genérica (HTTP + webhook) | Configurável pelo consumidor; capacidade não padronizada antes de um contrato/provedor concreto. | Configurável pelo consumidor; não há semântica geral garantida. | Configurável, limitada ao contrato e ao transporte do consumidor. | Não há conceito universal; consumidor declara templates e sua aprovação. | Configurável pelo consumidor e sua política; sem política comum inferível. | Definida pelo sistema conectado; não há janela padrão. | Definido pelo consumidor; nenhuma garantia universal. | Payload de retorno/webhook definido pelo consumidor; mapear para `DeliveryStatus` por integração. | ID opaco e escopado à integração/canal; não usar como identidade global. |
| Site (canal próprio futuro) | Ainda não implementado; controle web pode renderizar ações estruturadas depois que o contrato e o consumidor forem definidos. | Ainda não implementado; componente de interface próprio. | Ainda não implementado; formatos e limites dependem da UI e do endpoint de mídia aprovados. | Não se aplica como template de provedor no desenho atual; texto transacional é renderizado pelo servidor com dados atuais. | Não verificado; eventual notificação fora de uma sessão web exige opt-in e decisão de produto/infra. | Não há janela de provedor definida; sessão/autenticação e regra do canal precisam ser especificadas. | Não verificado; não assumir que sessão expirada autoriza contato externo. | Não implementado; servidor pode registrar aceitação de requisição, mas isso não equivale a entrega ao usuário. | Identificador de conta autenticada ou sessão própria, com escopo e consentimento; não unir a outra identidade sem verificação. |
| Instagram Messaging API | A API Messenger para Instagram documenta templates estruturados com botões (até 3 no changelog oficial); validar o fluxo exato no produto/login escolhido e na revisão do app. | Não verificado como lista equivalente à lista do WhatsApp. Não declarar suportada sem ensaio da API e da UI. | Sim para conteúdo suportado pelo Send API; documentação/changelog atual registra imagens, envio múltiplo de imagens e anexos PDF. Outros tipos dependem do formato aceito. | A documentação de Instagram tem páginas de templates; template utilitário/marketing aplicável a esta integração, elegibilidade e aprovação estão não verificados. Não tratar como equivalente aos templates WhatsApp. | Condicional: respostas e atualizações seguem políticas do Send API; fora da janela só exceções explicitamente permitidas, não campanha genérica. | Normalmente 24 h desde mensagem/ação que abre a janela; algumas conversas iniciadas por anúncios Click-to-Direct documentam janela de até 7 dias. | Exceção de Human Agent pode permitir resposta manual até 7 dias com permissão e para atendimento; não serve para bot ou marketing. Private Reply a comentário é uma mensagem dentro de até 7 dias, não um template de notificação recorrente. | Webhooks e Send API fornecem IDs/eventos, sujeitos à configuração; confirmar estados e erros na versão do Graph API escolhida. | Instagram-scoped ID (ou ID escopado à integração); acesso exige conta profissional e permissões/revisão; não unir com identidade WhatsApp/site sem verificação. |

### Referências usadas para a matriz

- WhatsApp Cloud API, tipos de mensagem e capacidades da plataforma: [documentação WhatsApp Business Platform](https://developers.facebook.com/documentation/business-messaging/whatsapp/overview/).
- Botões, listas e limite de janela das mensagens interativas: [Interactive Messages](https://developers.facebook.com/docs/whatsapp/guides/interactive-messages).
- Aprovação, uso e callbacks de templates interativos: [Interactive Message Templates](https://developers.facebook.com/docs/whatsapp/api/messages/message-templates/interactive-message-templates/).
- Políticas de janela, IDs de destinatário e tipos de envio do Instagram/Messenger: [Send API e messaging windows](https://developers.facebook.com/docs/messenger-platform/send-messages/).
- Tipos de anexos e mudanças recentes no Instagram Direct: [Instagram Messaging changelog](https://developers.facebook.com/documentation/business-messaging/instagram-messaging/changelog/).
- Escopos e uso de conta Instagram profissional: [Instagram Messaging](https://developers.facebook.com/documentation/business-messaging/instagram-messaging/).

## Perguntas exigidas pelo plano

| Pergunta | Resposta | Evidência e consequência |
|---|---|---|
| A API do WhatsApp envia mensagens para grupos? | **Sim, condicional; não verificado na conta do piloto.** | A documentação atual da Meta descreve Groups API. A elegibilidade exige Official Business Account (OBA); grupos têm máximo documentado de 8 participantes e não aceitam mensagens interativas. Não está disponível a números de WhatsApp Business app / Coexistence. Portanto, o canal da equipe não pode depender de grupo: para este projeto, só habilitar depois de elegibilidade e ensaio real; contatos individuais continuam necessários. Fonte: [Groups API](https://developers.facebook.com/documentation/business-messaging/whatsapp/groups). |
| Um número já usado no WhatsApp Business app pode continuar no app junto com a Cloud API? | **Sim, com condições e limitações documentadas; não verificado para o número do piloto.** | O fluxo Embedded Signup para coexistência permite manter o mesmo número no app e na Cloud API. Exige Tech Provider ou Solution Partner, Embedded Signup e app do cliente na versão mínima publicada pela Meta; throughput fixo indicado de 20 mensagens por segundo. Chats em grupo não sincronizam com a Cloud API e alguns recursos do app ficam indisponíveis na API. Ver [Onboard WhatsApp Business app users (Coexistence)](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/onboarding-business-app-users). O número exato do piloto e o fluxo real ainda precisam de confirmação na sandbox/conta da empresa. |
| Como conectar o número de outra empresa antes e depois da aprovação como Tech Provider? | **Antes: fluxo de piloto/manual conforme ADR-72; depois: Embedded Signup como Tech Provider, sujeito a permissões/revisão.** | Antes da aprovação, a decisão vigente ADR-72 é a loja manter número e ativos no próprio portfólio empresarial e fornecer ao Fizzit um token de usuário do sistema guardado no escopo dono; sem acesso/sandbox não foi possível validar esse caminho para uma conta concreta (**não verificado operacionalmente**). Após aprovação, a Meta documenta onboarding de empresas clientes por Embedded Signup; o app precisa ser Tech Provider para solicitar acesso às permissões avançadas necessárias, e App Review/Advanced Access continua separado da verificação do negócio. Fontes: [Tech Providers](https://developers.facebook.com/docs/development/release/tech-providers/), [Embedded Signup para Tech Providers](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/onboarding-customers-as-a-tech-provider/), [onboarding de clientes](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/). |

**Versão atual do Embedded Signup (consulta em 2026-12-09):** a Meta lista v5 como a versão mais recente; v2 e v3 foram descontinuadas em 15/10/2026. Na v5, o onboarding de números do WhatsApp Business app vem habilitado por padrão e o objeto de retorno mudou para incluir `messaging_account_ids`, `primary_waac_ids` e `is_on_biz_app`. Uma implementação futura deve seguir o fluxo v5 e tratar o novo retorno; isto não comprova a elegibilidade da conta piloto. Fontes: [versionamento do Embedded Signup](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/versions) e [Embedded Signup v5](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/version-5).

### Aprovação de templates de serviço no WhatsApp

Para criar um [template de serviço](https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/utility-templates/utility-templates),
usar o WhatsApp Manager ou `/{whatsapp_business_account_id}/message_templates`. Declarar a
categoria `UTILITY` e enviar os componentes com exemplos de variáveis. Consultar o
[estado do template](https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/overview#template-status)
na conta dona antes de enviar. Só `APPROVED` permite o envio. A Meta pode reclassificar ou
rejeitar o template. A categoria e a aprovação na conta do piloto continuam sem verificação.

### Botões do WhatsApp em mensagens individuais

Consulta à documentação da Meta em 2026-12-30 para a X2.4 (ADR-62).

| Formato | Limite documentado |
|---|---|
| [Template de serviço (`UTILITY`)](https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/utility-templates/utility-templates) | Até **10 botões no total**. Todos podem ser [respostas rápidas (`QUICK_REPLY`)](https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/components#quick-reply-buttons). |
| [Chamada para ação no template](https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/components#buttons) | Até 2 botões de URL e 1 de telefone, dentro do mesmo teto de 10. Ao combinar tipos, agrupar as respostas rápidas em um bloco e os demais botões em outro. |
| [Mensagem interativa livre](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/interactive-reply-buttons-messages/) | Até **3 respostas** em `interactive.type=button`, dentro da janela de atendimento. |

Com mais de três botões, o celular mostra dois e oferece uma opção para ver os demais. Segundo
a [Meta](https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/components#buttons),
o WhatsApp Desktop pede para abrir a mensagem no celular se o template tiver quatro ou mais
botões ou combinar resposta rápida com outro tipo de botão.

**Payload por resposta rápida.** No envio de [carrosséis de marketing](https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/marketing-templates/media-card-carousel-templates),
a Cloud API permite definir um `payload` opcional por botão. O componente `type=button` usa
`sub_type=quick_reply` e `index` para indicar o botão. O valor enviado em `parameters[].payload`
com `parameters[].type=payload` volta em `messages[].button.payload` segundo a Meta.
O [SDK oficial arquivado](https://whatsapp.github.io/WhatsApp-Nodejs-SDK/api-reference/types/button_parameter_object/)
descreve esse valor como definido pelo desenvolvedor, separado do texto visível. O
[exemplo de webhook da Meta](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/button)
repete o rótulo em `button.payload` e `button.text`. Essas fontes não demonstram que a própria
Cloud API preserve um ID distinto do rótulo em templates de serviço (`UTILITY`).

**Ida e volta do ID via Chatwoot.** O [conector](../../connectors/chatwoot/transport.py)
trata os formatos separadamente conforme o [contrato](../../contracts/canal.py).

- **Template de serviço (`UTILITY`) — não verificada.** O conector força `templates=False`
  e mantém o `max_botoes_de_template` recebido (padrão `None`). Esse limite só vale com `templates=True`.
- **Mensagem interativa livre — não verificada.** O conector declara `max_botoes=0` para `Escolha`.

**Ensaio pendente do provedor.** Na sandbox da P0.2, testar pela API do Chatwoot, separadamente,
um template `UTILITY` aprovado e uma mensagem interativa livre dentro da janela.

1. Verificar se o envio aceita IDs distintos dos rótulos, por exemplo `q7mx` para “Aceitar” e
   `v2pk` para “Recusar”. Se o envio não permitir definir o ID, registrar a limitação desse formato.
2. Após cada toque, reler a conversa pela API do Chatwoot (ADR-110) e comparar o ID na resposta
   bruta com o enviado. Um rótulo sem ID não comprova o retorno da opção.
3. Registrar apenas o resultado por formato e etapa, sem gravar o payload bruto nem dados sensíveis.

O ensaio de botões cobre parte das [perguntas 2 e 3 do levantamento do Chatwoot](chatwoot.md#resultado-por-pergunta).
Ainda é preciso testar as listas (pergunta 2) e conferir as variáveis e a entrega do template
fora da janela (pergunta 3).

**Verificação futura do conector.** A [leitura atual](../../connectors/chatwoot/leitura.py)
não preenche `MensagemRecebida.opcao_id`. Quando houver implementação, conferir se cada ID
chega intacto a esse campo. O servidor confere a referência assinada e a autorização atual
antes de executar a ação (ADR-91).

## Decisões de integração para esta fase

1. O levantamento não autoriza construir conector de Instagram, site ou API genérica agora. A ADR-07 mantém
   a ordem WhatsApp (F0–F2), API genérica (F1, se houver consumidor), site (F3) e Instagram após F4 e
   revisão de app na Meta.
2. A tabela representa capacidades do provedor/desenho; os conectores Fizzit ainda não foram ensaiados
   e não podem anunciar esses recursos como disponíveis.
3. Canal da equipe: usar contatos individuais por padrão. Groups API é uma opção condicional, exige OBA,
   tem limitações de conteúdo e precisa de teste de elegibilidade e de entrega antes de ser ativada.
4. Janela, template, envio proativo, mídia e status são capacidades por canal. O core deve consumi-las
   pelo `ChannelTransport`, nunca por `if canal` (ADR-07). Falha/limite de provedor não muda a fonte de
   verdade do pedido ou da confirmação.

## Limitações do levantamento

- Não houve chamada autenticada à Graph API, sandbox do WhatsApp, app Meta revisado ou número de teste.
- Não medimos latência, taxa de entrega, coorte de falhas nem disponibilidade de qualquer endpoint.
- A decisão de conexão do número atual da empresa piloto continua dependendo da conta, elegibilidade e
  escolha da loja; a documentação pública não substitui a confirmação do número concreto.
- A API genérica e o canal de site são possibilidades de arquitetura Fizzit, não provedores testados.
- Capacidades do Instagram variam com o caminho de login (Facebook Login/Instagram Login), permissões,
  revisão e versão do app; validar as duas variantes antes de fixar o contrato de implementação.
