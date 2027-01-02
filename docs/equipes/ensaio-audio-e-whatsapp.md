# Ensaio do áudio e do WhatsApp

Roteiro para validar o que hoje só passou em teste sintético: a transcrição de áudio (C1.8, ADR-138)
e o atendimento por um número de WhatsApp (P0.2). Só com dados fictícios e telefones da equipe;
nenhum cliente real. Anote cada item como **sim**, **não** ou **não verificado**, com a evidência.

Faça em duas etapas. A primeira não depende da Meta e isola os problemas da transcrição.

## Antes de começar (quem orienta o projeto)

- [ ] Conta na API da OpenAI com crédito e limite de gasto baixo. A chave vai direto para o ambiente
  do processo de atendimento (`OPENAI_API_KEY`), nunca por conversa, arquivo do repositório ou log.
- [ ] Ambiente de teste com Chatwoot, Fizzit com copiloto publicado e o código desta entrega.
- [ ] Bloco `copiloto.transcricao` no arquivo de contas ([`bootstrap/`](../../bootstrap/README.md)),
  com nomes de itens do cardápio em `palavras`. Reinicie o atendimento.

## Etapa 1: áudio sem WhatsApp

Mande o áudio como o cliente a uma caixa de teste do Chatwoot.

| Envie | Esperado |
| --- | --- |
| Áudio curto pedindo um item do cardápio | Sugestão em nota privada, coerente com o falado |
| O mesmo com ruído de fundo, fala rápida e gíria | Anote onde o texto erra, sobretudo nome de item e quantidade |
| Texto e áudio na mesma leva | A sugestão considera os dois |
| Imagem, ou imagem junto de um áudio | Chamado ao atendente, sem nota de sugestão |
| Áudio dizendo um número de cartão fictício, dígito a dígito | Aviso de cartão ao cliente; nada vai ao modelo |
| O mesmo cartão com "e" no meio dos grupos, ou em dois áudios com um "hum" no meio | Aviso de cartão ao cliente; nada vai ao modelo |
| O mesmo cartão dito por extenso ("quatro um um um...") ou com "depois" no meio | Anote como o provedor escreveu: por extenso ou com palavra entre os dígitos, a redação não o vê |
| Áudio ditando um telefone e um CEP fictícios, de várias formas | Anote como o provedor escreveu e quantas vezes veio o aviso de cartão (até 43% nas formas sintéticas) |
| Áudio com um pedido grande, ditando várias quantidades e preços sem dizer "reais" | Sugestão normal; anote se veio aviso de cartão e como o provedor escreveu (cerca de um terço nas formas sintéticas, mais com números maiores) |
| Áudio só com silêncio | Chamado ao atendente |
| Áudio com um atendente já na conversa | Nada: não baixa nem transcreve (confira que não há linha `transcrição:`) |
| Chave da transcrição errada de propósito | Chamado ao atendente e alerta de operador; volte a chave |

Em cada caso, confira no log a linha `transcrição:` (tempo, tamanho e segundos cobrados) e que o texto
falado não aparece em log nenhum.

## Etapa 2: número de WhatsApp

A Meta gera um número de teste ao configurar o app, sem comprar chip. A criação da conta, o aceite
dos termos e os tokens são feitos por quem orienta.

- [ ] App na Meta com o produto WhatsApp e o número de teste.
- [ ] Os telefones da equipe cadastrados como destinatários do número de teste.
- [ ] Endereço HTTPS público para o Chatwoot receber o webhook da Meta.
- [ ] Caixa do tipo WhatsApp no Chatwoot com as credenciais de teste.

Confira, nesta ordem:

1. A mensagem de texto do telefone aparece no Chatwoot, e a sugestão sai em nota privada.
2. A resposta do atendente chega ao telefone.
3. O **áudio** enviado pelo telefone chega ao Chatwoot e é transcrito. Não está confirmado que o
   número de teste entrega áudio.
4. O tempo entre o áudio enviado e a nota, em pelo menos dez áudios.
5. Os itens de "Envio" e "Marcador de reconciliação" do
   [conector do Chatwoot](../../connectors/chatwoot/README.md): o marcador continua na mensagem,
   `{{agent.email}}` chega como texto, a lista `1.`, `3.`, `4.` chega com os mesmos números, a
   resposta dada pelo celular é lida como de humano e a saudação como automática.

## Como decidir depois

- Nome de item ou quantidade errados em áudio comum: ajuste `palavras` e repita antes de usar com
  cliente.
- Cartão por extenso que chega ao modelo: abrir issue antes de cliente real.
- Áudio que não chega pelo número de teste: repetir a etapa 2 com um número próprio, que receba SMS
  ou ligação e não esteja em uso no WhatsApp.
- Resultado vai para [`docs/spikes/chatwoot.md`](../spikes/chatwoot.md) e para o
  [MAPA](../MAPA.md); número, conta e token ficam na instalação privada.
