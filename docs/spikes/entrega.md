# Levantamento de entrega: Uber Direct e iFood · X3.1

Data de acesso de todas as fontes: **2026-12-24**. Só documentação pública: sem cadastro, sem
chamada de API, sem sandbox, sem contrato comercial. O que está aqui é o que o provedor publica, e
não o que o Fizzit testou. Não há conector de entrega.

**Este documento não escolhe o provedor.** A pergunta para quem decide está no fim.

Como ler as respostas:

- **Sim** ou **não**: página oficial lida nesta data.
- **Não verificado**: não foi achado nas páginas lidas, a página não carregou, ou a única pista veio
  de resumo de buscador. Não serve de base para código.

O portal `developer.ifood.com.br` recusou a leitura automatizada (HTTP 403), e a recusa não foi
contornada. O que se diz dele abaixo veio de resumo de busca e fica como **não verificado**. Quem
decidir pelo iFood precisa abrir essas páginas no navegador antes do conector.

O iFood tem mais de um produto para pedido de fora do aplicativo, e eles não se confundem:

- **Sob Demanda** (nome comercial: Entrega Fácil): o parceiro do iFood chama um entregador por
  pedido.
- **Envios iFood:** logística com API para quem não precisa vender no app. Foi apresentado a varejo e
  e-commerce; para restaurante, ver o aviso na seção dele.
- **Entrega Dedicada:** entregadores em turnos agendados. Não é sob demanda e não entra no quadro.

## Quadro resumido

| Capacidade | Uber Direct | iFood Envios | iFood Sob Demanda |
| --- | --- | --- | --- |
| Disponível no Brasil | Sim | Sim | Sim, na área da logística do iFood |
| Usável sem vender no app do iFood | Sim | Sim; para restaurante, não verificado | Sim, segundo uma das páginas |
| Exige cadastro de parceiro do iFood | Não | Não verificado | Sim |
| API para pedido de fora do app | Sim | Sim | Sim, por sistema integrado; rotas não verificadas |
| Cotação antes de pedir | Sim | Sim | Sim |
| Validade da cotação publicada | Sim: 15 min | Não verificado (há validade, sem duração) | Não verificado |
| Idempotência na criação | Sim: `idempotency_key` | Não verificado | Não verificado |
| Busca pela nossa referência depois de resposta perdida | Não | Não verificado | Não verificado |
| Estados da entrega publicados | Sim | Não verificado | Não verificado |
| Cancelamento por API | Sim | Não verificado | Não verificado |
| Custo do cancelamento publicado | Sim: R$ 5,00 em casos definidos | Não verificado | Não verificado |
| Aviso por webhook | Sim | Sim | Não verificado |
| Assinatura do webhook publicada | Sim | Não verificado | Não verificado |
| Ambiente de teste | Sim | Sim | Não verificado |
| Prova de entrega | Sim | Sim | Sim |
| Limites de uso publicados | Só do sandbox e de pedidos de token | Não verificado | Não verificado |

## Uber Direct

| Capacidade | Resposta | O que a documentação diz | Fonte (acesso 2026-12-24) |
| --- | --- | --- | --- |
| Cobertura no Brasil | **Sim** | Há termos próprios da API para o Brasil, com taxas em reais, atualizados em 06/04/2026. Um texto da própria Uber de 2020 cita os 27 estados; é antigo. | [Termos da API no Brasil](https://www.uber.com/legal/en/document/?country=brazil&lang=pt-br&name=uber-direct-api-terms-and-conditions) · [blog de 2020](https://www.uber.com/br/pt-br/blog/uber-direct/) |
| Lista atual de cidades atendidas | **Não verificado** | O guia manda confirmar a disponibilidade regional com o contato comercial. | [Get started](https://developer.uber.com/docs/deliveries/get-started) |
| Requisitos de cadastro | **Sim** | Conta em `direct.uber.com`, aceite dos termos, faturamento e aprovação antes da produção; criação de conta só em regiões selecionadas. Os termos do Brasil pedem conta corporativa em 30 dias e integração em 90. | [Get started](https://developer.uber.com/docs/deliveries/get-started) · [Termos, cl. 2](https://www.uber.com/legal/en/document/?country=brazil&lang=pt-br&name=uber-direct-api-terms-and-conditions) |
| Autenticação da API | **Sim** | OAuth 2.0 `client_credentials`, escopo `eats.deliveries`, token de 30 dias, no máximo 100 pedidos de token por hora. A conta tem um `customer_id`, que pode variar por organização ou loja. | [Authentication](https://developer.uber.com/docs/deliveries/guides/authentication) · [FAQ](https://developer.uber.com/docs/deliveries/faq) |
| Cotação | **Sim** | `POST /v1/customers/{customer_id}/delivery_quotes` confere se entrega e devolve taxa, previsão, `created` e `expires`. | [Direct API](https://developer.uber.com/docs/deliveries/api-reference/daas) |
| Validade da cotação | **Sim** | 15 minutos. | [FAQ](https://developer.uber.com/docs/deliveries/faq) |
| Criação da entrega | **Sim** | `POST /v1/customers/{customer_id}/deliveries`, com `quote_id` opcional; nome, endereço e telefone da coleta e do destino, mais os itens, são obrigatórios. | [Direct API](https://developer.uber.com/docs/deliveries/api-reference/daas) |
| Idempotência | **Sim** | Campo `idempotency_key` no corpo, por conta, com retenção **padrão de 60 minutos**. A combinação `manifest_reference` + `external_id` também precisa ser única; há erro 409 `duplicate_delivery`. | [Direct API](https://developer.uber.com/docs/deliveries/api-reference/daas) |
| Repetir a mesma chave devolve a entrega original | **Não verificado** | A página não diz se volta o recibo original ou o 409. | [Direct API](https://developer.uber.com/docs/deliveries/api-reference/daas) |
| Consulta de status | **Sim** | `GET .../deliveries/{delivery_id}` e listagem por estado. | [Direct API](https://developer.uber.com/docs/deliveries/api-reference/daas) |
| Busca pela nossa chave ou referência | **Não** | A listagem filtra só estado, `external_store_id` e datas. Perdida a resposta da criação, não há consulta direta pela chave. | [Direct API](https://developer.uber.com/docs/deliveries/api-reference/daas) |
| Estados | **Sim** | `pending`, `pickup`, `pickup_complete`, `dropoff`, `delivered`, `canceled`, `returned`. A devolução é outra viagem, com id próprio. | [Aviso de status](https://developer.uber.com/docs/deliveries/daas/references/api/webhooks/delivery-status-webhook) |
| Agendamento | **Sim** | Janelas de coleta e entrega com menos de 30 dias de antecedência. | [Direct API](https://developer.uber.com/docs/deliveries/api-reference/daas) |
| Cancelamento | **Sim** | `POST .../deliveries/{delivery_id}/cancel`, com motivo de lista fechada ou `other`. A ajuda diz que se cancela a qualquer momento. | [Direct API](https://developer.uber.com/docs/deliveries/api-reference/daas) · [Ajuda](https://help.uber.com/merchants-and-restaurants/article/issues-with-deliveries-uber-direct-?nodeId=1d5914c7-b638-4d4b-8a18-d2e3cb29217a) |
| Custo do cancelamento | **Sim** | R$ 5,00 se a empresa cancela depois de o entregador chegar à coleta, ou se ele cancela após esperar mais de 10 minutos; a espera acima de 10 minutos também pode ser cobrada. Reajuste anual com 60 dias de aviso. | [Termos, cl. 6](https://www.uber.com/legal/en/document/?country=brazil&lang=pt-br&name=uber-direct-api-terms-and-conditions) |
| A resposta da API informa o custo do cancelamento | **Não verificado** | Não há campo de taxa de cancelamento na resposta de exemplo. | [Direct API](https://developer.uber.com/docs/deliveries/api-reference/daas) |
| Webhooks | **Sim** | Status da entrega e posição do entregador (a cada 20 s), configurados no painel, em HTTPS. | [Webhooks](https://developer.uber.com/docs/deliveries/guides/webhooks) · [FAQ](https://developer.uber.com/docs/deliveries/faq) |
| Autenticação do webhook | **Sim** | Cabeçalho `x-uber-signature`, HMAC-SHA256 do corpo bruto com uma chave por webhook. | [Webhooks](https://developer.uber.com/docs/deliveries/guides/webhooks) |
| Reentrega do webhook | **Sim** | Repete em 500, 502, 503, 504, tempo esgotado ou erro de rede, até 3 envios. Outros códigos não repetem; a recomendação é consultar a entrega. | [Webhooks](https://developer.uber.com/docs/deliveries/guides/webhooks) |
| Ordem dos avisos garantida | **Não verificado** | Não dito. | [Webhooks](https://developer.uber.com/docs/deliveries/guides/webhooks) |
| Sandbox | **Sim** | Credenciais de teste sem entrega real; o "Robo Courier" (`test_specifications`) simula os estados e até o cancelamento. Não serve para teste de carga. | [Get started](https://developer.uber.com/docs/deliveries/get-started) · [RoboCourier](https://developer.uber.com/docs/deliveries/guides/robocourier) |
| Prova de entrega | **Sim** | Assinatura, foto, código de barras, documento e PIN. Há rota que devolve a imagem em Base64. Assinatura guardada por 30 dias. A Uber pode mudar os métodos sem aviso (termos, cl. 4.9). | [Proof of delivery](https://developer.uber.com/docs/deliveries/guides/proof-of-delivery) · [Termos](https://www.uber.com/legal/en/document/?country=brazil&lang=pt-br&name=uber-direct-api-terms-and-conditions) |
| Limites de uso | **Sim**, do sandbox | 200 chamadas a cada 10 minutos por aplicação. Em produção, variam por rota e devolvem 429, e os números **não** são publicados. O de pedidos de token está em Autenticação. | [FAQ](https://developer.uber.com/docs/deliveries/faq) |
| Limites do pacote | **Sim** | Cabe no veículo escolhido, até 20 kg; proibidos, entre outros, tabaco, dinheiro, vale-presente e produtos perigosos; álcool só para maior de 18. | [Termos, cl. 4](https://www.uber.com/legal/en/document/?country=brazil&lang=pt-br&name=uber-direct-api-terms-and-conditions) |
| Distância máxima | **Não verificado** | A cotação responde se o endereço é atendido; não achei um raio publicado. | [Direct API](https://developer.uber.com/docs/deliveries/api-reference/daas) |
| Termos tratam de dados pessoais (LGPD) | **Sim** | Uber e empresa são controladoras independentes; vale a Lei 13.709/2018. | [Termos, cl. 11](https://www.uber.com/legal/en/document/?country=brazil&lang=pt-br&name=uber-direct-api-terms-and-conditions) |

Sobre endereço: a Uber geocodifica o destino por conta própria. Latitude e longitude são opcionais e
recomendadas; se ficarem a mais de 1 km do endereço, ela troca pelas dela
([FAQ](https://developer.uber.com/docs/deliveries/faq),
[guia de geocoding](https://developer.uber.com/docs/deliveries/guides/geocoding), 2026-12-24).

## iFood

### Envios iFood

| Capacidade | Resposta | O que a documentação diz | Fonte (acesso 2026-12-24) |
| --- | --- | --- | --- |
| Cobertura no Brasil | **Sim** | Mais de 900 cidades (comunicado de 08/12/2026). A lista não é publicada. | [Comunicado](https://institucional.ifood.com.br/releases/envios-ifood-chega-a-1-milhao-de-pedidos/) |
| Sem vender no app do iFood | **Sim** | Atende pedido de canal próprio de quem não vende no app. | [O que é o Envios](https://blog-parceiros.ifood.com.br/envios-ifood/) |
| Elegibilidade de restaurante | **Não verificado** | A mesma página diz que o Envios foi apresentado ao varejo e ao e-commerce; que restaurantes e bares com canais próprios contam com as modalidades do iFood Entrega, como a Dedicada e a Sob Demanda; e que o Envios leva a logística a outros negócios, fora do food service. Diz também que o iFood não detalhou como o Envios se aplica a restaurantes. | [O que é o Envios](https://blog-parceiros.ifood.com.br/envios-ifood/) |
| Requisitos de cadastro | **Sim** | Registro no portal do desenvolvedor, habilitação do aplicativo pelo iFood, homologação e produção. | [Integração](https://blog-parceiros.ifood.com.br/como-integrar-entrega-expressa-ao-ecommerce/) |
| Autenticação da API | **Sim** | OAuth 2.0. | [Integração](https://blog-parceiros.ifood.com.br/como-integrar-entrega-expressa-ao-ecommerce/) |
| Cotação | **Sim** | Antes do pedido, informa área e entregadores; o valor cotado é o cobrado. | [Integração](https://blog-parceiros.ifood.com.br/como-integrar-entrega-expressa-ao-ecommerce/) |
| Validade da cotação (duração) | **Não verificado** | A cotação tem prazo, mas o texto não diz qual. | [Integração](https://blog-parceiros.ifood.com.br/como-integrar-entrega-expressa-ao-ecommerce/) |
| Criação da entrega | **Sim** | Por API, com dados completos; o telefone do cliente é obrigatório, porque gera o código de entrega. Rotas e campos **não verificados**. | [Integração](https://blog-parceiros.ifood.com.br/como-integrar-entrega-expressa-ao-ecommerce/) |
| Idempotência | **Não verificado** | Não citada em nenhuma página lida. | [Integração](https://blog-parceiros.ifood.com.br/como-integrar-entrega-expressa-ao-ecommerce/) |
| Consulta de status | **Sim** | Eventos por webhook ou consultas periódicas. Lista de estados **não verificada**. | [Integração](https://blog-parceiros.ifood.com.br/como-integrar-entrega-expressa-ao-ecommerce/) |
| Assinatura e reentrega do webhook no Envios | **Não verificado** | Não achei documentação técnica específica do Envios. | [Integração](https://blog-parceiros.ifood.com.br/como-integrar-entrega-expressa-ao-ecommerce/) |
| Cancelamento e custo | **Não verificado** | Só se cita cancelamento e devolução como casos a testar. | [Integração](https://blog-parceiros.ifood.com.br/como-integrar-entrega-expressa-ao-ecommerce/) |
| Ambiente de teste | **Sim** | Credenciais e ambiente de testes liberados pelo iFood; conteúdo não publicado. | [Integração](https://blog-parceiros.ifood.com.br/como-integrar-entrega-expressa-ao-ecommerce/) |
| Prova de entrega | **Sim** | Foto no local, nome de quem recebeu, PIN opcional, localização e horário; a página de integração cita também o documento de quem recebeu, e o rastreio e o código enviados ao cliente. | [O que é o Envios](https://blog-parceiros.ifood.com.br/envios-ifood/) · [Integração](https://blog-parceiros.ifood.com.br/como-integrar-entrega-expressa-ao-ecommerce/) |
| Preço | **Não verificado** | Sem tabela; varia por distância, região e volume. | [Página do serviço](https://negocios.ifood.com.br/entrega) |
| Limites de uso, peso e distância | **Não verificado** | O texto remete à documentação da API. | [Integração](https://blog-parceiros.ifood.com.br/como-integrar-entrega-expressa-ao-ecommerce/) |
| Termos tratam de dados pessoais (LGPD) | **Não verificado** | Não li os termos do Envios. | [Página do serviço](https://negocios.ifood.com.br/entrega) |

### Sob Demanda

| Capacidade | Resposta | O que a documentação diz | Fonte (acesso 2026-12-24) |
| --- | --- | --- | --- |
| Cobertura no Brasil | **Sim** | Loja em área atendida pela logística do iFood e com entregador disponível na hora. | [Sob Demanda](https://blog-parceiros.ifood.com.br/sob-demanda/) |
| Exige cadastro de parceiro | **Sim** | Lojas parceiras com acesso ao Gestor de Pedidos e forma de pagamento aceita para a entrega; o serviço fica no Portal do Parceiro. | [Sob Demanda](https://blog-parceiros.ifood.com.br/sob-demanda/) · [Contratar motoboy](https://blog-parceiros.ifood.com.br/como-contratar-motoboy-para-entrega/) |
| Exige vender no app do iFood | **Não** | Uma página diz que não é preciso, necessariamente, vender pela plataforma do iFood. A do Sob Demanda fala só em lojas parceiras: se dá para virar parceiro sem vender no app fica **não verificado**. A primeira é mais antiga (16/12/2024, atualizada em 07/07/2025). | [Contratar motoboy](https://blog-parceiros.ifood.com.br/como-contratar-motoboy-para-entrega/) · [Sob Demanda](https://blog-parceiros.ifood.com.br/sob-demanda/) |
| Entrega Fácil é o mesmo serviço | **Sim** | A página diz que Entrega Fácil é o nome comercial do Sob Demanda. | [Entrega Fácil](https://blog-parceiros.ifood.com.br/materiais-gratuitos/entrega-facil-ifood/) |
| Pedido de fora do app | **Sim** | Modalidade para WhatsApp, site e telefone, pedida à mão no Gestor de Pedidos ou por sistema de gestão integrado. | [Sob Demanda](https://blog-parceiros.ifood.com.br/sob-demanda/) · [Entrega Fácil](https://blog-parceiros.ifood.com.br/materiais-gratuitos/entrega-facil-ifood/) |
| Preço | **Sim** | Frete por distância. Em pedido de fora do app há taxa de 4% do valor do pedido, entre R$ 0,20 e R$ 6,70. As páginas divergem sobre quando: uma liga a taxa ao pedido solicitado **pelo** Gestor de Pedidos; a outra, à solicitação **fora** dele. | [Entrega Fácil](https://blog-parceiros.ifood.com.br/materiais-gratuitos/entrega-facil-ifood/) · [Contratar motoboy](https://blog-parceiros.ifood.com.br/como-contratar-motoboy-para-entrega/) |
| Taxa de 4% em solicitação por sistema integrado ou API | **Não verificado** | Nenhuma das duas páginas resolve. | [Entrega Fácil](https://blog-parceiros.ifood.com.br/materiais-gratuitos/entrega-facil-ifood/) · [Contratar motoboy](https://blog-parceiros.ifood.com.br/como-contratar-motoboy-para-entrega/) |
| Cotação | **Sim** | Disponibilidade e frete aparecem antes da confirmação. | [Entrega Fácil](https://blog-parceiros.ifood.com.br/materiais-gratuitos/entrega-facil-ifood/) |
| Distância máxima | **Sim** | Até 10 km. | [Contratar motoboy](https://blog-parceiros.ifood.com.br/como-contratar-motoboy-para-entrega/) |
| Prova de entrega | **Sim** | Código de entrega (os 4 últimos dígitos do telefone cadastrado), código de coleta e link de rastreio. | [Sob Demanda](https://blog-parceiros.ifood.com.br/sob-demanda/) |
| Cancelamento da solicitação | **Não verificado** | A busca indica cancelamento só antes do aceite do entregador; sobre custo, os resumos divergem. A página da loja só avisa que cancelado sem entrega confiável pode não ser reembolsado. | [Shipping, portal (403)](https://developer.ifood.com.br/en-US/docs/food/guides/modules/shipping/inside) · [Sob Demanda](https://blog-parceiros.ifood.com.br/sob-demanda/) |
| Termos do serviço | **Não verificado** | O documento recusou a leitura (403). | [Termos de 01/10/2024](https://s3.amazonaws.com/nws.ifood.com.br/regulamento/2024/out/tc_sob_demanda.html) |

### Entrega Dedicada

Citada porque o iFood a indica a restaurantes com canais próprios. Não foi levantada a fundo.

| Capacidade | Resposta | O que a documentação diz | Fonte (acesso 2026-12-24) |
| --- | --- | --- | --- |
| Pedido de fora do app | **Sim** | Atende pedidos do iFood e de outros canais de venda. | [O que é o Envios](https://blog-parceiros.ifood.com.br/envios-ifood/) |
| Entregador por pedido | **Não** | Funciona em turnos agendados de 3 a 6 horas. | [O que é o Envios](https://blog-parceiros.ifood.com.br/envios-ifood/) |
| API, preço e cancelamento | **Não verificado** | Não levantados. | [O que é o Envios](https://blog-parceiros.ifood.com.br/envios-ifood/) |

### API do portal do desenvolvedor (não lida)

Pistas de resumo de busca, para quem for conferir no navegador. **Todas não verificadas.**

| Assunto | Pista | Onde conferir (2026-12-24, HTTP 403 ou não aberto) |
| --- | --- | --- |
| Módulo Shipping | Entregador do iFood também para pedido de fora, contratado no Portal do Parceiro; cotação com `quoteId` e `expirationAt`. | [Introdução](https://developer.ifood.com.br/en-US/docs/food/guides/modules/shipping/intro) · [pedido do app](https://developer.ifood.com.br/en-US/docs/food/guides/modules/shipping/inside) |
| Limites | Alguns milhares de chamadas por minuto na disponibilidade; menos no cancelamento. | [Rate limit](https://developer.ifood.com.br/en-US/docs/getting-started/documentation/rate-limit/) |
| Webhook | Cabeçalho `X-IFood-Signature`, entrega "ao menos uma vez", nova tentativa em 5xx por até 15 minutos, resposta em até 5 s. | [Webhook](https://developer.ifood.com.br/en-US/docs/guides/modules/events/webhook-overview) |
| Consulta periódica | Eventos a cada 30 s com confirmação de leitura; eventos expiram em horas. | [Polling](https://developer.ifood.com.br/pt-BR/docs/guides/modules/events/polling-overview/) |
| Autenticação e homologação | Token de 6 horas; app e loja de teste; homologação exige conta com CNPJ. | [Autenticação](https://developer.ifood.com.br/en-US/docs/guides/authentication/) · [Homologação](https://developer.ifood.com.br/en-US/docs/food/guides/modules/order/homologation) |

## O que muda no contrato de entrega (C3.1)

### Vale para qualquer escolha

- **Taxa do cliente:** vem da tabela da loja, entra na revisão com a origem e não muda depois de
  confirmada (ADR-09, ADR-69). A cotação do provedor é o custo do despacho e pode vencer (15 minutos
  na Uber) entre o aceite, o Pix e o preparo; quem absorve a diferença é decisão de negócio.
- **Cotação:** a validade vem do provedor, sem duração fixa no core. Cotação vencida pede outra.
- **Despacho desconhecido:** o Fizzit sempre gera a chave, mas não pode contar com a busca por ela.
  "Desconhecido" termina em alerta, sem reenvio automático fora da janela que o provedor garante.
  Antes de chamar outro pelo plano B, a pessoa confere no provedor e cancela a entrega viva; senão
  saem dois entregadores.
- **Reentrega:** é outra entrega e leva chave nova. Repetir a chave vale só para a mesma tentativa.
- **Cancelamento:** três respostas possíveis (cancelado, recusado, desconhecido). O custo pode não
  vir na resposta; não pode ser campo obrigatório.
- **Estados:** o contrato define os próprios e o conector traduz. Precisa existir devolução depois da
  coleta e falha sem entregador (gatilho do plano B).
- **Aviso:** só indica o recurso. Reconciliação por leitura é obrigatória, porque aviso se perde.
- **Dado pessoal:** nome, telefone e endereço do cliente vão ao provedor. O que voltar sobre o
  entregador (a Uber publica a posição; nome, telefone e placa não foram verificados) também é dado
  pessoal. Imagem de prova, documento e código de entrega idem: guardar referência ou indicador,
  nunca em log ou template.

### Se for Uber Direct

- A chave do despacho vai em `idempotency_key` e, como segunda guarda, em `external_id` com
  `manifest_reference`. Depois de 60 minutos (padrão) a primeira já não protege, e o prazo da segunda
  não é publicado: o core precisa parar de reenviar antes disso.
- O erro 409 `duplicate_delivery` não é falha nem motivo para gerar outra chave: pode haver uma
  entrega viva, e o conector consulta antes de qualquer coisa.
- Sem busca pela chave, o conector teria de listar por loja e período e comparar o `external_id`.
  Se a listagem devolve o campo como o esperado, falta ensaiar no sandbox.
- Credencial: client id, secret e `customer_id` no escopo dono; token de 30 dias em cache.
- O webhook tem assinatura documentada e simulador de estados; dá para escrever o conector com
  respostas sintéticas.

### Se for Envios iFood

- Para restaurante, a elegibilidade não está confirmada: o iFood aponta para as modalidades do iFood
  Entrega (Dedicada e Sob Demanda). Confirmar com o comercial antes de considerar o Envios.
- O conector **não** deve começar sem a documentação técnica: idempotência, estados, assinatura,
  cancelamento e limites estão em aberto.
- O contrato precisa aceitar um provedor sem idempotência: um envio só, e "desconhecido" vira alerta.

### Se for iFood Sob Demanda

- Exige cadastro de parceiro com Gestor de Pedidos; vender no app, segundo uma das páginas, não é
  obrigatório. Vale até a distância atendida.
- Se o que a busca indica se confirmar (**não verificado**), o cancelamento é recusado depois do
  aceite do entregador: a entrega segue viva e a loja precisa ser avisada.
- Pedido de fora do app pode ter 4% sobre o valor, além do frete; em solicitação por sistema, não
  verificado.
- Se os eventos vierem por consulta periódica, o conector lê e só confirma depois de gravar; o
  contrato precisa de uma porta de leitura, e não só de webhook.
- Homologação e termos precisam ser lidos por uma pessoa antes do conector.

## Pergunta para quem decide

**A F3 usa Uber Direct, Envios iFood ou iFood Sob Demanda?**

Atenção antes de responder "Envios": o iFood o apresentou a varejo e e-commerce. Para restaurante,
aponta as modalidades do iFood Entrega, a Sob Demanda e a Dedicada (esta em turnos agendados, fora
desta comparação).

Ajudam a decidir quatro fatos da loja piloto, que não estão no repositório: a cidade ou região, se é
food service, se tem cadastro de parceiro no iFood e a distância máxima de entrega.
