# Campanha de recompra · ensaio local

A cafeteria fictícia quer testar R$ 1,00 de desconto no suco de laranja com quem
costuma comprar o item toda semana. A prévia alterna entre a proposta inicial, um
descadastro depois da revisão e a falta de estoque. Nenhum botão envia mensagens.

```sh
python -m evals.packs.campanha_recompra --saida caminho/para/campanha.html
```

## O que observar

- **Antes da aprovação.** O público usa as três datas distintas mais recentes de
  compra paga do produto na loja. As compras precisam ter intervalos de cinco a
  nove dias. A última precisa estar entre seis e nove dias atrás. São parâmetros
  fictícios para testar uma oferta fixa. O histórico de exemplo já veio datado no
  fuso da loja. Uma compra no dia da revisão também conta e tira a pessoa do ciclo.
- **Quem fica de fora.** A adesão é da marca e do canal WhatsApp. Sem adesão, com
  descadastro ou com contato de marketing nos últimos sete dias, a pessoa não entra
  na oferta. Contas, marcas e lojas são recortadas antes dos cálculos e a prévia
  exibe só contagens. Reentregas de uma compra não mudam o público.
- **Grupo de controle.** Uma atribuição estável por contato, marca e experimento
  usa uma fração de 25% para controle no ensaio. O controle não recebe a oferta.
  Essa fração não garante que exatamente um quarto de uma amostra pequena cairá
  no controle. As duas variantes precisam de pessoas para a prévia passar.
- **Cliente se descadastra.** A revisão anterior não é mais utilizável. A seleção
  pode ser revista sem transferir ninguém do controle para a oferta.
- **Produto esgota.** A oferta para mesmo depois de revisada. Estoque livre, teto
  de gasto e margem mínima são verificados. A conta usa centavos em BRL, um
  resgate por pessoa e o custo máximo de uma mensagem por convite.

## Encaixe na F4 e F5

A [F4](../../../docs/plano.md) prevê jornadas, consentimento, eventos e experimentos.
O ensaio antecipa casos fictícios e a interface de revisão. Os tipos desta pasta são
da amostra. A integração precisa de fontes operacionais autorizadas de consentimento,
pedido pago e estorno, custo, saldo, opt-out e frequência. Também depende de revisão
vigente, template aprovado, autorização, deduplicação e admissão no envio via outbox.
A página não valida o provedor, disponibilidade real, atribuição nem eficácia.

Para avaliar a oferta, registrar previamente a janela de observação e o mínimo de
amostra por hipótese, reter a atribuição original inclusive nos casos de falha de
entrega, comparar recompra e margem por pessoa nos dois grupos e descontar estornos,
descontos e mensagens. Treino e backtest ficam no Gate de Dados da F5.

```sh
python -m pytest -q evals/packs/campanha_recompra
python -m ruff check evals/packs/campanha_recompra
python -m mypy --strict --explicit-package-bases evals/packs/campanha_recompra
```
