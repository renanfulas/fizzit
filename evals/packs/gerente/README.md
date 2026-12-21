# Gerente da loja · ensaio local

Uma pessoa fala ou escreve uma mudança, confere a revisão e decide. O mesmo ensaio
apresenta reposição, aprovação de uma sugestão de compra e um resumo semanal.
O relógio começa na sexta-feira, 18 de dezembro de 2026, às 14h de São Paulo. Cada
confirmação avança um segundo para ordenar os fatos. Todos os dados são fictícios.

## Abrir

Com Python 3.12 e as dependências de desenvolvimento do projeto, execute na raiz do repositório.

```sh
python -m evals.packs.gerente --abrir
```

O comando abre uma porta livre em `127.0.0.1`. O terminal imprime o endereço. Feche com
Ctrl+C. Todas as abas dessa instância compartilham a mesma loja, sem login. Reiniciar
descarta todas as alterações. Use `--consulta` em outra execução para testar a visão
da equipe, com indicadores de unidades e sem valores do relatório ou decisões de gestão.

Para voz, em um ambiente de ensaio separado com as dependências do projeto, adicione
`faster-whisper==1.2.1` e forneça uma pasta de modelo CTranslate2 multilíngue já baixada.
O ensaio foi exercitado com Whisper Small em CPU e dois exemplos WAV sintéticos em português.
Os pesos e arquivos de fala ficam fora do repositório.

```sh
python -m evals.packs.gerente --modelo CAMINHO_DO_MODELO --abrir
```

Opcionalmente inclua `--exemplo PRECO_E_FALTA.wav --exemplo CADASTRO.wav` nessa ordem.
Com microfone permitido, toque para iniciar e de novo para terminar. Também é possível
abrir áudio de até 6 MB em formato aceito pelo navegador. O limite é de 30 segundos.
O navegador gera PCM mono de 16 kHz, sem nome de arquivo, e a transcrição roda na máquina.
Sem modelo use texto. Só utilize material fictício. A redação de números de cartão na
transcrição não protege uma gravação que já contenha dados sensíveis.

## Roteiro de avaliação

1. **Conversa.** Use “A torta pequena foi pra treze e cinquenta e acabou a grande. Me
   lembra de comprar na segunda.” Confira R$ 12,50 → R$ 13,50, a torta grande esgotada e
   o aviso de segunda às 8h. Descarte e confira que nada mudou. Depois confirme. Em áudio,
   uma frase reconhecida abre a revisão com a transcrição. Para novos itens, experimente
   “Cadastrar bolo de limão por dezesseis reais”. O valor precisa estar explícito. Use
   uma frase por cadastro. A unidade do item novo é mostrada na revisão.
2. **Reposição.** “Comprei” programa a conferência para o dia seguinte. “Recebi” reativa
   o item depois de confirmado. “Encerrar” só tira o lembrete. “Acabou o café coado”
   cria aviso imediato por ser item crítico. O ensaio calcula a agenda, sem disparar avisos.
3. **Central.** Escolha “Decidir depois”. Confira em Aprovações. Corrigir substitui a
   revisão ao reenviar o texto. Descartar cancela a proposta. Abra duas propostas e aprove
   uma. A outra fica desatualizada, por simplicidade a versão é global da loja. O comando
   de decisão leva o identificador da proposta armazenada. Repetir a mesma decisão entrega
   o recibo sem reaplicar. A sessão preserva até 20 pendências e mostra as 20 últimas decisões.
4. **Perdas e compras.** Dois lotes de latas a R$ 3,20. Com duas saídas por dia faltará
   vender 60 do lote A antes da validade, R$ 192,00 em risco. Com quatro, o risco zera.
   Com seis, a sugestão é de 36 unidades. Se 24 já estão a caminho, cai para 12.
   A demanda é consumida uma vez, pelo lote de menor validade disponível. Os saldos já
   excluem reservas. Trânsito e nova compra chegam após três dias e duram 30 dias de venda.
   A recomendação cobre a falta até o dia 30 mais um dia de segurança, limitada ao giro
   até o vencimento e arredondada para baixo em caixas de 12. A simulação bloqueia
   compra com cobertura parcial e permite aprovar uma única cotação fictícia por sessão.
   Aprovação não recebe mercadoria nem faz pagamento. Este cenário independente das tortas
   usa taxas constantes, sem modelo de previsão.
5. **Semana.** Período fechado de 7 a 13 de dezembro e comparação com os sete dias
   anteriores. Os fatos de venda vêm de uma amostra conhecida e deduplicada por origem
   no escopo da conta e loja. O relatório distingue falta de vendas de indisponibilidade,
   separa pendências de hoje e permite baixar texto local. Nenhum destinatário é acionado.

## Limites de integração

- `fala.py` reconhece um conjunto fechado de frases e valores. Uma frase parcial, um nome
  ambíguo ou um preço inválido exige correção. A transcrição pode trocar palavras e valores.
  O fluxo de voz usa reconhecimento de fala e regras, sem interpretação livre por LLM.
- `loja.py` guarda fatos confirmados e usa a [agenda de reposição](../reposicao/README.md).
  A tela usa a [comparação da revisão de cardápio](../revisao_cardapio/README.md) para
  exibir as diferenças. A API local serve somente o ensaio, sem banco ou provedor.
- O [plano da F1](../../../docs/equipes/plano-f1-corda.md) e a
  [divisão por fase](../../../docs/equipes/divisao-por-fase.md) regem a integração.
  As versões locais não definem contratos do produto. Produção exige fonte de estoque,
  autenticação e autorização por ação, revisão vigente confirmada no kernel, transação
  durável, agendamento e revalidação no envio. O relatório depende de fatos com cobertura
  conhecida e política de entrega. Não importar este pacote em produção.

## Verificar na raiz

```sh
python -m pytest -q evals/packs/gerente evals/packs/reposicao
node --test evals/packs/revisao_cardapio/revisao.test.js
python -m ruff check evals/packs/gerente
python -m mypy --strict --explicit-package-bases evals/packs/gerente
```

Os testes HTTP usam uma porta efêmera local e uma transcrição injetada. Não exigem
modelo nem serviço externo. O roteiro acima também permite validar a interface manualmente.
