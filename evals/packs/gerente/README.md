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

O ensaio gera uma `LLAMA_API_KEY` a cada sessão. Do ambiente do terminal, só
repassa ao servidor `SYSTEMROOT`, `TEMP`, `TMP`, `TMPDIR` e os limites de
visibilidade da GPU que já estiverem definidos (`CUDA_VISIBLE_DEVICES`,
`HIP_VISIBLE_DEVICES`, `ROCR_VISIBLE_DEVICES` e `GGML_VK_VISIBLE_DEVICES`).
Um valor vazio continua vazio. Use um executável que encontre suas bibliotecas
sem depender do `PATH` ou do `LD_LIBRARY_PATH` do terminal.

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

## Conversa da equipe

Acrescente `--conversa` ao comando de abertura acima ou abra `/conversa` na mesma porta.
O painel e a conversa compartilham a loja fictícia da sessão. Para duas instâncias do
modelo na mesma máquina, `--camadas-gpu` permite reduzir a memória de vídeo usada pela
segunda. A transcrição continua na CPU.

Para ver uma mudança confirmada no cardápio do cliente, use o
[ensaio integrado da loja](../loja_cliente/README.md).

Na conversa da equipe, **Importar cardápio** abre a revisão de uma planilha: cole as
células, com os títulos na primeira linha, ou anexe um CSV UTF-8. O
[modelo de CSV](modelo-cardapio.csv) mostra os cinco dados. A planilha pode ter de 5 a
30 colunas, em qualquer ordem, e até 64 KB; quando os títulos não bastam para reconhecer
os cinco dados, a tela pede a coluna de cada um. Aceita tabulação, vírgula ou ponto e
vírgula como separador, e preço em reais com até duas casas, com ou sem `R$` e sem
separador de milhar. Se o separador de colunas também for vírgula, use aspas nos valores
que a contêm. O campo `disponivel` aceita sim/não, true/false, disponível/esgotado ou
ativo/inativo.

Uma linha inválida impede a revisão do lote. Produtos ausentes do arquivo não são
removidos. O servidor gera a revisão na versão atual e só aplica o lote por inteiro
após confirmação, usando a mesma trilha das mudanças por voz. O ensaio não se
conecta à planilha original. O sync de produção continua na F1.

Ao usar teclado, a etapa de escolher colunas recebe foco quando aparece; depois de
conferir, o título da revisão recebe foco. Ao publicar ou descartar, a mensagem com
o resultado recebe foco e anuncia a conclusão. O aviso permanece visível enquanto recebe foco e some quando a navegação sai dele.
Revisões extensas rolam dentro do diálogo na tela móvel, para manter as alterações e as ações finais alcançáveis sem deslocar a página inteira.

1. No clipe, anexe um áudio fictício salvo ou toque no microfone para gravar e de novo
   para enviar. Também dá para escrever. O comando aceita amostras `--exemplo` em WAV,
   OGG ou Opus. O teste local usou OGG com Opus mono, formato da
   [referência de mídia da Meta](https://developers.facebook.com/documentation/business-messaging/whatsapp/business-phone-numbers/media).
   O navegador precisa conseguir decodificar o arquivo. O limite local é 6 MB e 30 segundos.
2. Diga “O café coado agora vai sair por sete e cinquenta e o suco de laranja acabou”.
   Confira preço antigo, novo, pausa e lembrete. Recarregar recupera a pergunta ou revisão
   ativa. A conversa anterior não é gravada em disco.
3. **Confirmar** aplica a revisão exibida na simulação. **Corrigir** descarta a anterior e
   pede a nova fala. **Descartar** mantém a loja. Dizer “sim” nunca decide. A pergunta
   sobre o preço aceita só o valor em outro áudio. A pergunta sobre a torta permite
   selecionar o tamanho ou responder “a grande” sem repetir o preço.
4. Deixe a revisão aberta e aprove outra alteração pelo painel. O botão antigo deve ser
   recusado. Os botões também perdem validade após dez minutos do relógio real. A agenda
   usa o relógio fictício da loja.

O servidor monta `Texto` e `Escolha` com IDs opacos de `Opcao` do contrato de canal v1.
Há uma única conversa de gerente por processo. Somente a etapa atual aceita escolhas.
Os últimos 128 eventos têm deduplicação em memória, sem garantia após reinício. O navegador
representa o canal e manda a opção escolhida. Não há webhook, autenticação de operador,
envio real, acesso ao WhatsApp nem conexão com o Chatwoot. Nunca exponha o servidor local.

### O que falta para testar pelo número

O quadro de sincronia da F0 acompanha a liberação do número e da sandbox (P0.2).
A X0.6 verifica o transporte na instalação autorizada antes de habilitar capacidades.
A [API do Chatwoot](https://developers.chatwoot.com/api-reference/messages/create-new-message)
documenta escolhas com `input_select`. Ainda é preciso verificar o caminho de ida e volta
na caixa de teste, inclusive o retorno do ID da opção, áudio e intervenção humana.
O ensaio local não declara essas capacidades no conector e não substitui a X0.6.
A integração exige entrada autenticada e captura de mídia por conta, autorização atual,
referência assinada para a revisão, confirmação no kernel e resposta pela outbox, com
reconciliação em caso de resultado desconhecido (ADR-55, ADR-91, ADR-96, ADR-107 e ADR-108).

## Lista de pausa nos aplicativos

**Acabou o morango** propõe pausar todos os itens que levam morango. Depois de
**Confirmar**, a conversa mostra uma lista por aplicativo de venda. **Abrir** copia a
palavra para a busca e abre o painel em outra aba. A pessoa pausa lá, volta e toca em
**Já pausei**. A faixa no alto conta o que falta, e **Voltou o morango** cria a lista
para reativar. Um produto com tamanhos, como a torta, ainda pede a escolha.

A marcação registra só o que a pessoa disse. O ensaio não consulta nem altera os
aplicativos. Os endereços padrão são a página inicial de cada painel. Para abrir direto
no cardápio, passe `--apps CAMINHO.json`, guardado fora do repositório:

```json
[{"id": "ifood", "nome": "iFood", "link": "https://portal.ifood.com.br/"}]
```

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
   revisão ao reenviar o texto. Depois de confirmar ou descartar, a mensagem do resultado
   recebe foco visível. Abra duas propostas e aprove uma. A outra fica desatualizada, por
   simplicidade a versão é global da loja. O comando de decisão leva o identificador da
   proposta armazenada. Repetir a mesma decisão entrega o recibo sem reaplicar. A sessão
   preserva até 20 pendências e mostra as 20 últimas decisões.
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
node --test evals/packs/gerente/aprovacao.test.js evals/packs/gerente/planilha.test.js evals/packs/gerente/resultado.test.js evals/packs/revisao_cardapio/revisao.test.js
python -m ruff check evals/packs/gerente
python -m mypy --strict --explicit-package-bases evals/packs/gerente
```

Os testes de Node conferem a revisão do cardápio e o que as telas mostram antes
da aprovação. Ao mudar o preço de 500 para 755 centavos e a unidade de **Xícara**
para **Copo**, confira os dois valores (R$ 5,00 e R$ 7,55) e a troca de unidade
tanto na central de aprovações quanto na prévia da planilha.

Os testes HTTP usam uma porta efêmera local e uma transcrição injetada. Não exigem
modelo nem serviço externo. O roteiro acima também permite validar a interface manualmente.
