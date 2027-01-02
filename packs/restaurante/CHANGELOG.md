# Mudanças do pack restaurante

## Em desenvolvimento

- Adiciona a seleção de itens para revisão e o resumo comercial do pedido (X2.3).
  As duas funções trabalham com dados conferidos pelo servidor. A confirmação permanece
  no kernel. O resumo diz se o pedido é para retirada ou entrega.
- Testa o resumo completo no limite de texto do canal e a recusa antes do envio quando
  um emoji faz o texto exceder o limite em uma unidade UTF-16.
- Exibe a variação gravada na revisão comercial e recusa a seleção quando a loja ainda
  não publicou o catálogo.
- Mostra itens e total à equipe no lembrete de aceite.
- Avisa sobre cancelamento antes do pagamento sem atribuí-lo à loja ou ao cliente.
- Substitui `estorno_automatico_confirmado_do_cliente` por
  `estorno_pagamento_tardio_sem_recurso_do_cliente` (pedido encerrado) e
  `estorno_cobranca_duplicada_do_cliente` (só a cobrança duplicada). Os dois avisos usam o valor
  do estorno efetivado nessa operação e orientam o cliente a falar com a loja.
- Substitui `devolucao_pedida_do_cliente`, `devolucao_pedida_do_titular` e
  `estorno_automatico_confirmado_do_titular` por variantes para cobrança duplicada e pagamento
  tardio sem recurso. A solicitação informa que a devolução ainda aguarda confirmação. O titular
  vê a loja, o pedido e o motivo. O valor aparece só na confirmação do estorno automático.
- Inclui `devolucao_confirmada_na_cobranca_do_cliente` para a devolução integral de uma
  cobrança, verificada na conciliação de uma exceção. O aviso orienta o cliente a consultar
  a loja sobre o pedido. Assim como a confirmação de estorno da cobrança duplicada, ele
  não informa o estado atual do pedido.
- Explica como usar o Pix Copia e Cola após o código.

## 0.2.0 (2026-12-29)

- Define templates de serviço da equipe e do cliente, com campos e ações semânticos que o servidor
  pode mapear para nomes aprovados no canal configurado.
- Inclui resumo com itens, modalidade, ajustes, taxas e revisão; aviso de Pix; mensagens de atraso,
  recusa, expiração antes do aceite, expiração sem pagamento e cancelamento após pagamento, conforme
  ADR-62, ADR-67 e ADR-73.
- Os campos declarados para a equipe são número do pedido, loja, itens e total. A
  integração deve montar os itens de forma estruturada; referências autenticadas dos botões são
  responsabilidade do kernel.

## 0.1.1 (2026-12-26)

- A pergunta do cliente determina se o copiloto consulta o cardápio, os assuntos aprovados ou
  ambos. Uma instrução na descrição do item não deve provocar outra consulta.
- O juiz da avaliação reprova consulta a outro assunto mesmo com resposta correta e exige o preço
  e o aviso de esgotado na opção correspondente. Ainda não roda sobre um turno de modelo real.

## 0.1.0 (2026-12-24)

Primeira versão (X1.2), sobre o contrato de pack v1:

- intenções `consultar_item` e `consultar_informacao`;
- resposta com preço e disponibilidade do catálogo e com o texto aprovado pela loja;
- pergunta quando há mais de uma opção, e uma pessoa quando falta dado;
- sem pedido, pagamento nem jornada.
