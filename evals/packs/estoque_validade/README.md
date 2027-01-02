# Validade e reposição · ensaio offline

Abra [index.html](index.html) em um navegador. A página usa apenas lotes fictícios, fica
na memória da aba e não compra nada. Ela ensaia a extensão de estoque por lote descrita
no plano de produto, sem mudar o catálogo da loja nem os contratos atuais.

## Por descrição ou áudio

Cole a descrição em **Conte o que chegou**. O ensaio reconhece referência, custo explícito
por caixa, caixas por lote e validades absolutas com ano. A ordem dos campos pode variar.
Informações incertas ficam em branco. Uma soma divergente pede conferência explícita.
Quando os dados estiverem completos, aparece a revisão para aprovar. Até esse toque,
nenhuma unidade entra no saldo.

Com teclado, o título da revisão recebe foco quando a entrada, campanha ou compra
aparece. Ao confirmar ou aprovar, a mensagem com o resultado recebe foco.

Para gravar ou anexar um WAV de teste, use o reconhecedor local já reutilizado pelo gerente.

```sh
python -m evals.packs.gerente --lotes --abrir --modelo PASTA_WHISPER
```

A fala passa pelo Whisper no computador e por extração local de campos. A tela mostra a
transcrição. O ensaio usa o cadastro fictício de água com gás em lata e até dois lotes por
descrição. Datas relativas, custo sem unidade e códigos ambíguos exigem conferência humana.

## Roteiro

1. Sem confirmar a entrada, a loja tem 66 latas livres, 6 reservadas e 24 a caminho.
   No ritmo habitual de seis unidades por dia, a simulação recomenda duas caixas.
2. Confira a entrada de cinco caixas a R$ 50,00 por caixa. O cadastro confirma 12
   latas por caixa. A revisão separa 24 latas com uma validade e 36 com outra, total
   de 60 latas e R$ 250,00. O saldo anterior permanece até **Confirmar entrada simulada**.
3. Após confirmar, a sugestão muda para aguardar. No ritmo de três unidades por dia,
   a projeção mostra R$ 196,90 em sobra a custo e identifica os lotes envolvidos.
   Tente reenviar a mesma referência para conferir a deduplicação.
4. Recarregue e selecione cinco saídas diárias. A simulação recomenda negociar porque
   uma caixa pode ajudar antes da próxima revisão e o fornecedor exige duas.
5. Desmarque **Saídas registradas por completo**. A estimativa de sobra e a sugestão
   deixam de ser exibidas enquanto a cobertura estiver incompleta.

## Comparar cotações e revisar compras

Com seis saídas por dia, a tela compara duas ofertas fictícias. A primeira tem caixa
a R$ 50,00 e frete de R$ 8,00, com duas caixas por R$ 108,00. A segunda tem caixa a
R$ 42,00, mas exige três caixas quando só duas cabem no giro seguro. Ao mudar o
ritmo para nove saídas diárias, confira os totais e o efeito da compra na falta
projetada de cada opção.

O botão **Revisar compra** guarda fornecedor, quantidade, prazo, validade e o preço
total. Se o estoque, o cenário ou a cotação mudar, é preciso abrir outra revisão.
**Aprovar pedido simulado** registra apenas a chegada prevista na mesma aba.

Para conciliar a entrega de um pedido aprovado, use a referência mostrada nessa
lista. A quantidade e o custo da mercadoria precisam corresponder ao que foi
aprovado. O frete aparece na revisão de compra e fica separado do custo da
mercadoria neste ensaio. A confirmação remove a previsão e registra os lotes reais
da amostra na mesma operação. Se quantidade ou custo divergirem, o saldo fica como
estava. Se a validade recebida for menor, a tela destaca a diferença na revisão.

## Transformar a sobra prevista em campanha

Com **3 · Lento** e sem lançar uma entrada nova, o cenário projeta 12 latas em
risco no lote A. Abra **Revisar oferta do lote A**. A revisão indica até 12 latas
por R$ 4,50 cada, com retirada até 31/12, véspera do vencimento. Ao aprovar, as
66 latas livres continuam no estoque.

Em **Latas retiradas**, registre quatro. A sobra projetada cai de 12 para 8,
o saldo livre vai a 62 e a campanha soma R$ 18 de receita e R$ 5,20 de margem
bruta dos itens. Registrar a mesma referência pela simulação devolve o mesmo
recibo. A ação de encerrar mantém os resultados registrados.

A amostra usa preço habitual de R$ 6,00 e olha lotes já recebidos com validade
nos próximos 30 dias. A oferta precisa cobrir o custo por unidade, e a data
limite de retirada fica um dia antes do vencimento. Estoque reservado, vencido
ou ainda a caminho fica fora. Antes de cada retirada, o ensaio confere a sobra
projetada atual e o teto da revisão aprovada. A margem exibida cobre receita
menos custo dos itens e não estima o efeito causal da campanha.

Para levar o fluxo à loja, o catálogo fornece o preço, e o saldo da operação
confirma lote, reserva e retirada. A campanha comercial usa consentimento,
atribuição e guardas de envio da F4. Público, disparo, pagamentos e vendas
reais ficam a cargo das respectivas integrações desse fluxo.

## Premissas

- A data do ensaio é 21/12/2026. A validade informada é o último dia permitido para
  venda na simulação. Lotes vencidos e unidades já reservadas não atendem à demanda.
  Uma entrega prevista entra no início da data informada.
- A projeção consome cada demanda diária uma vez, pelos lotes disponíveis com menor
  validade primeiro. Calcula o custo da sobra em centavos, proporcionalmente à
  quantidade do lote, com arredondamento no fim de cada conta por lote.
- A compra fictícia chega em três dias, pode ser vendida por nove dias a partir da
  chegada e é comparada com esperar até a revisão em 21 dias. Só considera caixas
  completas que reduzem falta na janela de revisão e não deixam sobra nova nem
  aumentam a sobra dos lotes que já estavam no estoque.
- A referência deve ser a mesma se a mesma entrega aparecer na nota, na conversa
  ou numa captura futura. Repetir a referência com dados diferentes pede conferência.
  A tela não tenta adivinhar que duas referências diferentes são a mesma entrega.
- O risco é uma projeção com saídas constantes. Nenhum valor representa perda contábil
  realizada, disponibilidade contratual ou orçamento aprovado do fornecedor.

## Passagem para a extensão futura

O ensaio prepara a revisão de uma entrega a partir de dados já lidos. Câmera, OCR,
compras reais, saldo compartilhado entre lojas e notificações dependem da fonte de
estoque, de decisão publicada e dos contratos. A integração terá que conferir
estoque disponível, reservas, identidade, fonte e revisão vigentes. Ela segue o
[guia de arquitetura](../../../docs/arquitetura/README.md) no tratamento de recursos
e efeitos externos.

```sh
node --test evals/packs/estoque_validade/*.test.js
```
