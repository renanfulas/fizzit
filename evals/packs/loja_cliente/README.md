# Loja e cliente no mesmo ensaio

Abre a conversa da equipe e o atendimento do cliente em duas portas locais. A loja
fictícia mantém um cardápio em memória. O cliente só consulta os cinco itens do
vocabulário do ensaio. O servidor do cliente não serve o painel nem as ações da equipe.

```sh
python -m evals.packs.loja_cliente --abrir
```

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

O roteiro funciona com texto sem carregar pesos. Para voz e frases livres, use os
[modelos locais](../gerente/README.md) e, opcionalmente, amostras fictícias.

```sh
python -m evals.packs.loja_cliente --abrir --runtime LLAMA_SERVER --llm MODELO_GGUF --whisper PASTA_WHISPER --exemplo-gerente MUDANCA.opus --exemplo-cliente PEDIDO.opus
```

## Limites

O modelo lê a fala fora da trava da loja. Alterar o catálogo no gerente e confirmar no
cliente usam a mesma trava curta. Aplicar uma proposta de texto usa o catálogo atual
depois da interpretação. O ensaio mantém os preços de uma revisão vigente e confere a
disponibilidade antes da confirmação, conforme as ADR-64 e ADR-69 do
[guia de arquitetura](../../../docs/arquitetura/README.md). O cardápio se atualiza nos
turnos, ao voltar à aba do cliente e ao reabrir o cardápio. A prévia não envia atualizações
por push.

Use só dados fictícios. As portas são locais e sem login. A confirmação do cliente
encerra a simulação, sem reserva, preparo, aceite da loja, cobrança ou venda real.
Não publique nem exponha essas portas. A F1 ainda precisa do contrato de catálogo e
do copiloto supervisionado. Pedido com efeitos pertence à F2.
