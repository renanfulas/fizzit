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
node --test evals/packs/estoque_validade/validade.test.js evals/packs/estoque_validade/fala.test.js
```
