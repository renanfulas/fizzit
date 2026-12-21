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

## Fala livre com modelo local

É opcional. Para testar com texto, indique o executável do servidor do llama.cpp
e o arquivo GGUF. Para usar o microfone, acrescente também o modelo de voz.

```sh
python -m evals.packs.gerente --abrir --runtime CAMINHO_DO_LLAMA_SERVER --llm CAMINHO_DO_GGUF --modelo CAMINHO_DO_WHISPER
python -m evals.packs.gerente.avaliar --runtime CAMINHO_DO_LLAMA_SERVER --llm CAMINHO_DO_GGUF
```

O ensaio usou [Qwen3 4B Instruct 2507](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507)
na [quantização Q4_K_M](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/tree/a06e946bb6b655725eafa393f4a9745d460374c9)
e [llama.cpp b7580](https://github.com/ggml-org/llama.cpp/releases/tag/b7580) com Vulkan.
O formato da conversa é específico dessa família. Use binários e pesos locais verificados,
fora do Git. A inicialização cria um subprocesso na interface de loopback com credencial
efêmera, sem downloads. Ao fechar o ensaio com Ctrl+C, ele também é encerrado.

1. Experimente “Ó, o cafezinho agora vai sair por sete e cinquenta. E o suco de laranja
   já era, acabou tudo.” Confira os dois produtos e o lembrete. Nenhum item deve mudar
   antes do toque de confirmação.
2. Diga “Põe a torta por quinze reais”. Escolha o tamanho sem repetir a frase.
3. Diga “Vamos subir um pouco o preço do café”. Se o sistema pedir o valor, responda
   pelo microfone ou digite só o preço. Uma correção como “oito, pera aí, nove reais”
   deve trazer o valor final ou pedir esclarecimento.
4. Tente uma consulta, uma hipótese e uma mudança futura. Este ensaio atende mudanças
   imediatas de cadastro, preço absoluto e disponibilidade. A agenda mantém o dia fixo
   de reposição e a regra de itens críticos.

`livre.py` preserva o caminho exato para frases já cobertas por `fala.py`. Para as demais,
o servidor identifica as quantias explícitas e oferece referências ao modelo, junto com
os códigos e nomes do catálogo fictício. A resposta propõe intenções com referências
à fala. O servidor confere IDs, trechos, valores, escopo e versão antes de abrir a revisão.
Nem a confirmação, nem o recebimento de mercadoria passam pelo LLM. Uma leitura inválida
não grava uma proposta parcial. Se o processo falhar, há uma opção de modo simples.

Os testes comuns injetam uma função de inferência. O segundo comando acima roda casos
de texto no fluxo completo com o runtime real, inclusive recusas locais. Esse conjunto
pequeno não estima acurácia com voz humana. Uma transcrição errada ainda pode parecer
válida. A pessoa precisa conferir produto, preço e disponibilidade na revisão.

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

- Sem os argumentos `--runtime` e `--llm`, o modo simples usa a gramática de `fala.py`.
  A leitura livre é um adaptador experimental exclusivo do ensaio, sem ferramentas com efeito.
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
