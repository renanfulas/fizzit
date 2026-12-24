# Levantamento de geocoding · X2.2

Data de acesso de todas as fontes: **2026-12-24**. Só documentação pública: sem cadastro, sem
chamada de API e sem endereço real. O exemplo de endereço neste documento é fictício: "Rua Exemplo,
sem número, Bairro Modelo, Cidade Fictícia, CEP 00000-000". **Não** quer dizer que a página oficial
lida diz não; **não verificado** quer dizer que não foi confirmado e não serve de base para código.
Nada aqui é parecer jurídico.

Geocoding é transformar um endereço em latitude e longitude.

## A F2 e a F3 precisam disso?

- **F2 (pedido e Pix): não.** Nenhuma tarefa do [plano da F2](../equipes/plano-f2-corda.md) calcula
  taxa por zona nem área de entrega.
- **F3 (entrega): depende de como a loja define onde entrega e quanto cobra.** O
  [plano da F3](../equipes/plano-f3-corda.md) pede taxa por zona.

| Como a zona é definida | Precisa de geocoding? | O que basta |
| --- | --- | --- |
| Lista de bairros ou faixas de CEP | **Não** | O CEP e o bairro informados pelo cliente, comparados com a tabela da loja. |
| Raio ou polígono | **Precisa de coordenada** | Localização que o cliente compartilha no canal ou, sem ela, geocoding. |
| O provedor de entrega decide o que atende | **Não** | A cotação do provedor. A Uber geocodifica o destino sozinha ([guia](https://developer.uber.com/docs/deliveries/guides/geocoding)); ver [entrega](entrega.md). |

Distância pelas ruas é outra coisa: geocoding só dá o ponto. Rota não foi levantada.

## Comparação

Cada resposta leva a sua fonte, com acesso em 2026-12-24. "Inferência" é leitura nossa da página, e
não afirmação dela.

| Pergunta | Google Geocoding API | Mapbox Geocoding | Nominatim público (OSM) | Nominatim próprio |
| --- | --- | --- | --- | --- |
| Pode guardar a coordenada sem prazo? | Não ([fonte][g-servico]) | Sim, só no modo pago `permanent` ([fonte][m-api]) | Sim ([fonte][n-politica]) | Sim ([fonte][osm-guia]) |
| Pode enviar endereço do consumidor? | Não verificado, há cláusula contrária ([fonte][g-termos]) | Não verificado ([fonte][m-priv]) | Não ([fonte][n-politica]) | Sim, por inferência ([fonte][n-inst]) |
| Preço publicado? | Sim ([fonte][g-preco]) | Sim ([fonte][m-preco]) | Sim, serviço doado ([fonte][n-politica]) | Sim, sem preço por consulta, por inferência ([fonte][n-inst]) |
| Limite de taxa publicado? | Sim ([fonte][g-limite]) | Sim ([fonte][m-api]) | Sim ([fonte][n-politica]) | Não, é o da máquina, por inferência ([fonte][n-inst]) |
| Exige conta e faturamento? | Sim ([fonte][g-cobranca]) | Não verificado ([fonte][m-preco]) | Não ([fonte][n-politica]) | Não, por inferência ([fonte][n-inst]) |
| Pode usar com mapa de outro fornecedor? | Não ([fonte][g-servico]) | Não ([fonte][m-api]) | Sim, por inferência da licença ([fonte][osm-licenca]) | Sim, por inferência da licença ([fonte][osm-licenca]) |
| Exige atribuição? | Sim ([fonte][g-politicas]) | Não verificado ([fonte][m-termos]) | Sim ([fonte][n-politica]) | Sim ([fonte][osm-licenca]) |
| Qualidade no Brasil comprovada? | Não verificado | Não verificado | Não verificado | Não verificado |

Nenhuma página lida mede a qualidade no Brasil: só um ensaio com amostra autorizada responde.

[g-servico]: https://cloud.google.com/maps-platform/terms/maps-service-terms
[g-termos]: https://cloud.google.com/maps-platform/terms
[g-preco]: https://developers.google.com/maps/billing-and-pricing/pricing
[g-limite]: https://developers.google.com/maps/documentation/geocoding/geocoding-strategies
[g-cobranca]: https://developers.google.com/maps/documentation/geocoding/usage-and-billing
[g-politicas]: https://developers.google.com/maps/documentation/geocoding/policies
[m-api]: https://docs.mapbox.com/api/search/geocoding/
[m-priv]: https://www.mapbox.com/legal/privacy
[m-preco]: https://www.mapbox.com/pricing
[m-termos]: https://www.mapbox.com/legal/service-terms
[n-politica]: https://operations.osmfoundation.org/policies/nominatim/
[n-inst]: https://nominatim.org/release-docs/latest/admin/Installation/
[osm-guia]: https://osmfoundation.org/wiki/Licence/Community_Guidelines/Geocoding_-_Guideline
[osm-licenca]: https://www.openstreetmap.org/copyright

## Google Geocoding API

| Pergunta | Resposta | O que a documentação diz | Fonte (acesso 2026-12-24) |
| --- | --- | --- | --- |
| Guardar coordenada sem prazo | **Não** | Latitude e longitude por até 30 dias; `place_id` sem prazo. Há exceção sem prazo para uso direto do próprio usuário final, isolada por usuário e sem substituir nova consulta. | [Termos do serviço, 6.3](https://cloud.google.com/maps-platform/terms/maps-service-terms) · [Políticas](https://developers.google.com/maps/documentation/geocoding/policies) |
| Enviar endereço do consumidor | **Não verificado** | A cláusula 4.4(c)(ii) diz: "Customer will not provide to Google (1) any End User's personally identifiable information". Se o endereço sozinho, sem nome nem telefone, entra nisso é pergunta para o jurídico. | [Termos, 4.4](https://cloud.google.com/maps-platform/terms) |
| Papel no tratamento de dados | **Sim** (definido) | Controlador independente, pelos termos entre controladores; o Google pode usar e reter o que recebe para melhorar os serviços. | [Termos, 4.4(a) e (b)](https://cloud.google.com/maps-platform/terms) · [Termos entre controladores](https://business.safety.google/controllerterms/) |
| Aviso e consentimento para localização | **Sim** (exigidos) | Avisar antes o que se coleta e como a localização se combina com dados de outros; não obter nem guardar a localização do usuário final sem consentimento expresso, prévio e revogável. | [Termos, 4.4(c)(iii)](https://cloud.google.com/maps-platform/terms) |
| Usar a coordenada para decidir se cai num polígono | **Não verificado** | A cláusula 3.2.3(c) proíbe criar conteúdo a partir do Google Maps; um dos exemplos é usar latitude e longitude da Places API em análise de ponto dentro de polígono. Se vale para a Geocoding API é pergunta para o jurídico. | [Termos, 3.2.3(c)](https://cloud.google.com/maps-platform/terms) |
| Preço | **Sim** | 10.000 por mês sem custo; depois US$ 5,00 por mil até 100 mil e US$ 4,00 até 500 mil. Preço em reais **não verificado**. | [Preços](https://developers.google.com/maps/billing-and-pricing/pricing) |
| Limite | **Sim** | 3.000 consultas por minuto; sem cota diária. | [Estratégias](https://developers.google.com/maps/documentation/geocoding/geocoding-strategies) |
| Conta e faturamento | **Sim** | Faturamento ativo no projeto e chave ou OAuth. | [Uso e cobrança](https://developers.google.com/maps/documentation/geocoding/usage-and-billing) |
| Usar com mapa de outro fornecedor | **Não** | Proibido junto de mapa que não seja do Google. | [Termos do serviço, 6.2](https://cloud.google.com/maps-platform/terms/maps-service-terms) |
| Atribuição | **Sim** | Ao exibir o conteúdo. | [Políticas](https://developers.google.com/maps/documentation/geocoding/policies) |

## Mapbox Geocoding

| Pergunta | Resposta | O que a documentação diz | Fonte (acesso 2026-12-24) |
| --- | --- | --- | --- |
| Guardar coordenada sem prazo | **Sim**, com `permanent=true` | O padrão é temporário e não pode ser guardado; o permanente pode, e é cobrado à parte. | [API](https://docs.mapbox.com/api/search/geocoding/) |
| Enviar endereço do consumidor | **Não verificado** | A política diz que o IP é apagado em 30 dias, mas não diz por quanto tempo o texto da busca fica. O contrato de tratamento (DPA) é um PDF que não li. Os dados são processados nos Estados Unidos, e a LGPD é citada. | [Privacidade](https://www.mapbox.com/legal/privacy) · [DPA e perguntas](https://www.mapbox.com/legal/dpa) |
| Preço | **Sim** | Temporário: 100 mil por mês sem custo, depois US$ 0,75 por mil até 500 mil. Permanente: US$ 5,00 por mil, sem faixa grátis. | [Preços](https://www.mapbox.com/pricing) |
| Limite | **Sim** | 1.000 por minuto por padrão; 429 ao passar. | [API](https://docs.mapbox.com/api/search/geocoding/) |
| Conta e faturamento | **Não verificado** | Página de cadastro não lida. | [Preços](https://www.mapbox.com/pricing) |
| Usar com mapa de outro fornecedor | **Não** | A documentação diz que a resposta só pode ser usada junto de um mapa Mapbox. Usar sem mapa nenhum, só para decidir a zona, fica **não verificado**. | [API](https://docs.mapbox.com/api/search/geocoding/) |
| Repassar o resultado permanente a terceiros | **Não** | O resultado permanente é só para uso próprio, sem distribuição nem sublicença. Se quem opera o Fizzit geocodificar para a loja, é pergunta para o jurídico. | [Preços](https://www.mapbox.com/pricing) |
| Atribuição | **Não verificado** | Os termos de produto são um PDF que não li. | [Termos de serviço](https://www.mapbox.com/legal/service-terms) |

## Nominatim público (servidor da fundação OpenStreetMap)

| Pergunta | Resposta | O que a documentação diz | Fonte (acesso 2026-12-24) |
| --- | --- | --- | --- |
| Enviar endereço do consumidor | **Não** | A política pede para não enviar dado pessoal nem confidencial. | [Política de uso](https://operations.osmfoundation.org/policies/nominatim/) |
| Guardar resultado | **Sim** | A política manda guardar em cache; o guia de licença permite armazenar com os dados usados na consulta. Juntar resultados de forma sistemática cria base derivada, com as obrigações da ODbL. | [Política](https://operations.osmfoundation.org/policies/nominatim/) · [Guia de geocoding](https://osmfoundation.org/wiki/Licence/Community_Guidelines/Geocoding_-_Guideline) |
| Preço e disponibilidade | **Sim** (doado) | Servidores doados, capacidade muito limitada, sem garantia; o acesso pode ser retirado. | [Política](https://operations.osmfoundation.org/policies/nominatim/) |
| Limite | **Sim** | No máximo absoluto 1 por segundo; sem uso pesado, em massa ou autocompletar. | [Política](https://operations.osmfoundation.org/policies/nominatim/) |
| Conta | **Não** exige | Pede `User-Agent` ou `Referer` que identifique a aplicação. | [Política](https://operations.osmfoundation.org/policies/nominatim/) |
| Atribuição | **Sim** | Exigida pela política, de forma adequada ao meio. | [Política](https://operations.osmfoundation.org/policies/nominatim/) |
| Usar com mapa de outro fornecedor | **Sim** | Inferência: a licença dos dados permite copiar e adaptar, com crédito ao OpenStreetMap. | [Licença](https://www.openstreetmap.org/copyright) |

Para o Fizzit, endereço de cliente final **não pode** ir a este servidor.

## Nominatim próprio

| Pergunta | Resposta | O que a documentação diz | Fonte (acesso 2026-12-24) |
| --- | --- | --- | --- |
| Endereço sai da instalação | **Não** | Inferência: o serviço roda na própria infraestrutura. | [Instalação](https://nominatim.org/release-docs/latest/admin/Installation/) |
| Conta e limite imposto | **Não** | Inferência: é software instalado; o limite é o da máquina. | [Instalação](https://nominatim.org/release-docs/latest/admin/Installation/) |
| Mapa de outro fornecedor e atribuição | **Sim** | Pode, por inferência da licença, e o crédito ao OpenStreetMap é obrigatório. | [Licença](https://www.openstreetmap.org/copyright) |
| Guardar resultado | **Sim** | Dados do OSM sob ODbL, com as mesmas obrigações acima. | [Guia de geocoding](https://osmfoundation.org/wiki/Licence/Community_Guidelines/Geocoding_-_Guideline) |
| Custo | **Sim** (infraestrutura) | O planeta inteiro pede 128 GB de RAM ou mais e ao menos 1 TB de disco. Para só o Brasil, o tamanho **não verificado**. | [Instalação](https://nominatim.org/release-docs/latest/admin/Installation/) |
| Acerto de endereço brasileiro | **Não verificado** | Depende da cobertura do OSM na cidade; só um ensaio com amostra autorizada responde. | [Instalação](https://nominatim.org/release-docs/latest/admin/Installation/) |

## Sem geocoding

| Pergunta | Resposta | O que a documentação diz | Fonte (acesso 2026-12-24) |
| --- | --- | --- | --- |
| O cliente pode mandar a coordenada pelo WhatsApp? | **Sim** | Há um pedido de localização; o aviso traz latitude e longitude, e endereço só se o cliente incluir. | [Meta](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/location-request-messages/) |
| O Fizzit já lê essa localização? | **Não** | O contrato de leitura entrega a mensagem de localização sem texto e sem mídia. | [`contracts/leitura.py`](../../contracts/leitura.py) |
| O Chatwoot repassa a localização recebida? | **Não verificado** | Não foi ensaiado. | [Spike do Chatwoot](chatwoot.md) |
| Dá para achar o bairro só pelo CEP? | **Sim** | O ViaCEP devolve logradouro, bairro e cidade, sem coordenada, e bloqueia uso em massa. Só o CEP é enviado. | [ViaCEP](https://viacep.com.br/) |

## LGPD

| Pergunta | Resposta | O que a lei diz | Fonte (acesso 2026-12-24) |
| --- | --- | --- | --- |
| Endereço e coordenada são dado pessoal? | **Sim** | Informação sobre pessoa identificada ou identificável (art. 5º, I). A coordenada da casa também (inferência nossa). | [Lei 13.709/2018](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709.htm) |
| Há regra para mandar o dado a fornecedor fora do país? | **Sim** | Só nas hipóteses do art. 33; a ANPD publicou cláusulas-padrão. | [Lei](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709.htm) · [Resolução CD/ANPD nº 19/2024](https://www.gov.br/anpd/pt-br/acesso-a-informacao/institucional/atos-normativos/regulamentacoes_anpd/resolucao-cd-anpd-no-19-de-23-de-agosto-de-2024) |
| Vale mandar mais que o necessário? | **Não** | Princípio da necessidade (art. 6º, III): para zona, muitas vezes bairro ou CEP bastam. | [Lei](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709.htm) |

Em qualquer opção, endereço e coordenada são cifrados com a chave da conta, ficam fora de log e
trace e entram na classificação de dados (ADR-11, ADR-37). Com o Google, a coordenada guardada
precisaria de prazo de exclusão.

## Pergunta para quem decide

**A loja piloto define a entrega por lista de bairros ou faixas de CEP, por raio ou polígono, ou
deixa o provedor de entrega decidir?**

- **Bairros ou CEP:** nenhum fornecedor de geocoding. O contrato leva CEP e bairro, e a tabela de
  zonas é dado operacional versionado da loja.
- **Raio ou polígono:** o contrato de canal precisa representar localização. Para quem não
  compartilhar, escolher entre Nominatim próprio (o dado não sai) e um serviço pago depois de
  parecer jurídico, que no Google inclui a cláusula 3.2.3(c) e no Mapbox o uso sem mapa Mapbox.
- **O provedor decide:** nada de geocoding; a cotação precisa responder "fora da área". A taxa
  mostrada ao cliente continua vindo da tabela da loja (ver [entrega](entrega.md)).
