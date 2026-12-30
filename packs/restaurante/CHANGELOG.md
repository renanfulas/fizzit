# Mudanças do pack restaurante

## Em desenvolvimento

- Adiciona a seleção de itens para revisão e o resumo comercial do pedido (X2.3).
  As duas funções trabalham com dados conferidos pelo servidor. A confirmação permanece
  no kernel. O resumo diz se o pedido é para retirada ou entrega.
- Exibe a variação gravada na revisão comercial e recusa a seleção quando a loja ainda
  não publicou o catálogo.
- Mostra itens e total à equipe no lembrete de aceite.
- Avisa sobre cancelamento antes do pagamento sem atribuí-lo à loja ou ao cliente.
- Substitui `estorno_automatico_confirmado_do_cliente` por
  `estorno_pagamento_tardio_sem_recurso_do_cliente` (pedido encerrado) e
  `estorno_cobranca_duplicada_do_cliente` (pedido ainda pago). Os dois avisos usam o valor
  do estorno efetivado nessa operação e orientam o cliente a falar com a loja.
- Inclui avisos separados para o cliente e o titular quando a solicitação de devolução é
  registrada. O único campo é o número do pedido.
- Avisa o titular da conta quando o provedor confirma o estorno automático, com o valor e o número
  do pedido em campos estruturados.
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
