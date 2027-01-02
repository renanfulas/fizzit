# Loja e cliente no mesmo ensaio

Abre uma página inicial para a conversa da equipe, o atendimento do cliente, o
estoque, as campanhas e os relatórios. A loja fictícia mantém um cardápio em
memória e o cliente consulta o que foi publicado, inclusive pela planilha. São
duas portas locais. O endereço do cliente serve apenas a conversa e o estado da
própria solicitação.

```sh
python -m evals.packs.loja_cliente --abrir
```

Abra **Cliente** ou **Gerente** a partir do início do ensaio. **Pedidos desta
semana no ensaio** reflete a fila desta execução, inclusive o valor das revisões
aceitas e seus itens. O resumo de vendas conciliadas tem uma amostra própria de
recebimentos e estornos. As prévias de recompra e apuração usam a mesma amostra
entre si. Recebimento, compras e campanha por validade compartilham os lotes
fictícios da aba de estoque.

## Experimente

1. Na tela do cliente, diga **Quero um café**. A revisão mostra R$ 5,00.
2. Na tela do gerente, diga **O café coado custa 7 reais**. Abra o cardápio do cliente
   antes da confirmação para ver R$ 5,00. Após **Confirmar** na tela do gerente, reabra
   o cardápio. Ele mostra R$ 7,00. O pedido já exibido preserva R$ 5,00 dentro da sua
   validade. Adicionar um item recalcula a revisão inteira pelo cardápio atual.
3. Em **Novo pedido**, peça **Quero dois sucos** e adicione um café. No gerente, diga
   **Acabou o suco de laranja** e confirme. A revisão do cliente não pode ser
   confirmada com o suco. Use **Remover** ao lado do item indisponível para conferir
   e confirmar uma revisão nova.
4. No gerente, diga **Voltou o suco de laranja** e confirme. Reabra o cardápio do cliente
   para verificar que o item voltou e confira a agenda do gerente.
5. Faça uma consulta de preço antes de outro reajuste. Se tentar aceitar a oferta após
   o reajuste, o ensaio pede para consultar novamente antes de adicionar.
6. Confirme um pedido no cliente. Na conversa da equipe, abra **Pedidos** e confira
   os itens e o preço da revisão. Use **Aceitar** ou **Recusar**. O cliente acompanha
   o resultado na mesma conversa sem enviar outra mensagem. Se a tentativa de decisão
   terminar sem resposta, os botões ficam bloqueados. Use **Atualizar** e confira a fila
   antes de decidir novamente.
7. Em **Importar cardápio**, baixe o CSV de exemplo e anexe o arquivo. Confira o preço
   novo do café, a pausa do suco e a inclusão do bolo. Publique. Abra o cardápio
   do cliente e adicione o bolo pelo botão ou diga **Quero uma fatia de bolo de limão**.
   Se também publicar um bolo de chocolate, experimente **Quero dois bolos** e
   responda **O de limão**. A quantidade fica pendente até a escolha.

## Aceite e contagem da semana

O ensaio guarda uma solicitação por revisão confirmada. A precisão dos preços e a
disponibilidade são verificadas antes de colocá-la na fila. A equipe vê o recorte do
pedido e decide em até cinco minutos, prazo escolhido para a demonstração. O prazo
é conferido na leitura ou em uma tentativa de decisão. Quando um item esgota antes
do aceite, o pedido só pode ser aceito após o item voltar ou pode ser recusado.

A fila usa o mesmo relógio fictício da loja para a semana de segunda a domingo.
Ela conta solicitações pela data de entrada e mostra quantas estão aguardando,
aceitas, recusadas ou expiradas. O valor e os itens dos aceitos são de pedidos
simulados. Eles aparecem na página **Pedidos desta semana no ensaio** quando ela
é aberta ou atualizada.

O nome exibido na fila inclui a unidade da revisão confirmada. Para conferir,
confirme um café no cliente e deixe a solicitação aguardando. No gerente, publique
pela planilha o mesmo café com a unidade **Copo de 200 ml** e o mesmo preço.
Confirme outro café em **Novo pedido**. A fila deve mostrar uma xícara de 150 ml
no primeiro pedido e um copo de 200 ml no segundo. Aceite os dois. A fila e a
página da semana devem listar uma unidade de cada e somar R$ 10,00. Uma mudança
apenas de preço mantém a contagem conjunta e o valor de cada revisão.

A decisão leva versão e um identificador de evento. Repetir a mesma confirmação
do cliente não cria outra solicitação. Repetir a decisão da equipe não muda a
contagem. Cada página do cliente consulta só a solicitação da sua sessão de teste.

O roteiro funciona com texto sem carregar pesos. Para voz e frases livres, use os
[modelos locais](../gerente/README.md) e, opcionalmente, amostras fictícias.

```sh
python -m evals.packs.loja_cliente --abrir --runtime LLAMA_SERVER --llm MODELO_GGUF --whisper PASTA_WHISPER --exemplo-gerente MUDANCA.opus --exemplo-cliente PEDIDO.opus
```

## Testes da fila

Rode `node --test evals/packs/loja_cliente/pedidos.test.js` na raiz. O teste executa
o JavaScript da página com respostas fictícias. Confira se **Atualizar** e a volta
à aba consultam o estado do pedido sem repetir o envio de aceite ou recusa.
Se a resposta da decisão se perder ou a consulta falhar, **Aceitar** e **Recusar**
ficam desativados e **Atualizar** continua disponível. Uma nova falha mantém o
bloqueio. Após uma leitura válida, só pedidos aguardando decisão oferecem as duas ações.
Depois de uma decisão, a mensagem com o resultado recebe foco; a fila atualizada fica
em seguida na navegação por teclado.

A suíte simula uma recusa por item indisponível (HTTP 409) e falhas HTTP 500 na
decisão e na consulta. Confira se a tela só confirma uma decisão aceita pelo
servidor e se um novo clique envia a versão da última leitura válida. O teste
varia essa versão de propósito para detectar um valor fixo no script. Toda leitura
e tentativa de decisão tem tempo-limite de dez segundos. Se a resposta da tentativa
se perder, o estado fica incerto e os botões de decisão permanecem desativados até
**Atualizar** consultar a fila. Se o servidor já respondeu com HTTP 200 ou 409 e a
releitura falhar, a tela conserva a confirmação ou a recusa recebida e pede a
atualização antes de decidir de novo.

Os testes também cobrem corpo de resposta ilegível e interrompido tanto na leitura
da fila quanto na decisão. Um 5xx não é apresentado como recusa: a fila precisa ser
consultada para descobrir o estado. Cada teste Node tem limite de cinco segundos;
se uma regressão deixar de passar o sinal de cancelamento e a promessa ficar parada,
a suíte falha em vez de travar o CI.

Para verificar a contagem semanal e o que chega ao cliente no servidor local,
rode `python -m pytest -q evals/packs/loja_cliente/test_pedidos.py evals/packs/loja_cliente/test_roteiro.py`.

## Limites

O modelo lê a fala fora da trava da loja. Alterar o catálogo no gerente e confirmar no
cliente usam a mesma trava curta. Aplicar uma proposta de texto usa o catálogo atual
depois da interpretação. O ensaio mantém os preços de uma revisão vigente e confere a
disponibilidade antes da confirmação, conforme as ADR-64 e ADR-69 do
[guia de arquitetura](../../../docs/arquitetura/README.md). O cardápio se atualiza nos
turnos, ao voltar à aba do cliente e ao reabrir o cardápio. A prévia não envia atualizações
por push.

Use só dados fictícios. As portas são locais e sem login. O aceite é simulado.
Reserva, preparo, cobrança e venda real ficam fora deste ambiente. A F1 ainda
precisa do contrato de catálogo e do copiloto supervisionado. Pedido com efeitos
segue os gates da F2.
