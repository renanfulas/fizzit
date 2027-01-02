# Cliente da cafeteria · ensaio de vendas

Uma conversa local permite pedir por áudio ou texto, consultar o preço, mudar de ideia e
conferir uma única revisão para retirada. O cardápio e os saldos de disponibilidade são
fictícios. O ensaio termina na confirmação simulada. Não envia mensagens, cria pedidos
reais, reserva estoque, cobra, aciona cozinha nem altera o catálogo do gerente.

## Abrir

Na raiz, com Python 3.12 e o ambiente de desenvolvimento, use o cardápio sem modelos.
Pedidos claros de um único produto, como “Quero um café”, funcionam também nesse
modo. Para frases mais abertas, o modo simples indica o caminho pelos botões.

```sh
python -m evals.packs.vendas --abrir
```

Para fala livre, use os mesmos [modelos locais do gerente](../gerente/README.md).
O reconhecimento usa Whisper Small com `faster-whisper` no ambiente de ensaio. A leitura
de falas abertas usa o modelo Qwen3 4B Instruct 2507 com llama.cpp. Preços, disponibilidade,
respostas sobre o pedido e decisões ficam no código. Os pesos e os áudios não entram no Git.

```sh
python -m evals.packs.vendas --abrir --modelo PASTA_WHISPER --runtime LLAMA_SERVER --llm MODELO_GGUF --exemplo PEDIDO.opus --exemplo TROCA.opus
```

Os dois exemplos opcionais são áudios OGG/Opus fictícios na ordem do roteiro abaixo.
Em máquinas com outras instâncias do modelo, ajuste `--camadas-gpu` para dividir a carga
com a CPU. O programa imprime o endereço em uma porta livre de `127.0.0.1`. Feche com
Ctrl+C. Nunca exponha esta porta ou use dados reais de clientes.

## Roteiro para testar como cliente

Para testar o pedido enquanto o gerente muda preços ou disponibilidade, abra o
[ensaio com o cardápio compartilhado](../loja_cliente/README.md).

Para conferir a unidade de venda, adicione um café. O resumo mostra **Xícara de 150 ml**.
No gerente, importe e publique uma planilha com o mesmo café (`CF`) e a unidade
**Copo de 200 ml**. Reabra o cardápio do cliente e confira a nova unidade.
Toque no total do pedido para rever a xícara da revisão original. Adicione outro café e
confira que a nova revisão mostra dois copos. Cada item traz a descrição da sua
revisão, inclusive depois de confirmar.

Itens novos publicados por CSV entram na conversa pelo nome da loja. Com dois
bolos no cardápio, **Quero dois bolos** pede o sabor antes de criar a revisão.
**O de limão** completa a escolha preservando a quantidade. A consulta de preço
continua separada da inclusão e o modelo só recebe os nomes e códigos citados,
sem preços. Apelidos da cafeteria original valem enquanto o nome do item não
muda. Nomes incompletos ou muito parecidos podem exigir consulta ao cardápio.

1. Clique em **Enviar áudio de exemplo** ou diga “Quero dois cafés coados e um suco de
   laranja”. Confira R$ 17,50. Para gravar, toque no microfone e toque de novo para
   enviar. Também é possível anexar um áudio de até 6 MB e 30 segundos que o navegador
   consiga decodificar. A transcrição aparece junto à mensagem.
2. Antes de confirmar, toque em **Testar mudança por áudio** ou diga “Pensando bem,
   deixa só um café e tira o suco. Coloca um pão de queijo no lugar”. Confira um café
   e um pacote com seis pães de queijo, total de R$ 11,50. Abra o pedido anterior para
   comparar. Só a revisão mais recente pode ser confirmada.
3. Experimente “Quanto deu?”, “Mais um café”, “O que recomenda?” e os botões de quantidade.
   Depois de ajustar pelo botão, o foco acompanha o controle equivalente na revisão atualizada.
   No cardápio, o menu permanece aberto e o foco acompanha a mesma ação. Se o item sair
   do pedido, o foco volta ao campo de mensagem. A sugestão é uma combinação
   simples da cafeteria. Uma consulta ou sugestão exige uma escolha para adicionar o item.
   Dizer “sim” não confirma a compra.
4. Em **Novo pedido**, tente “Quero uma torta grande e um café”. A grande esgotou. Diga
   “Pode ser a pequena” para manter o café e trocar a torta. O total deve ser R$ 18,50.
   Recusar a alternativa preserva o pedido anterior. Outro caso de consulta é “Queria
   uma torta grande pra retirar. Se não tiver, dá pra levar duas pequenas?” seguido de
   “Pensando bem, só uma. Quanto fica?”.
5. Tente pedir desconto, prazo de entrega ou confirmação de ingredientes. O ensaio
   não autoriza essas promessas. Pedir uma pessoa encerra a simulação automática e
   avisa que não há atendente conectado.
6. Toque em **Confirmar pedido**. O recibo encerra a simulação. Para continuar na mesma
   aba, use **Começar outro pedido** no recibo; **Novo pedido** na barra superior também
   abre uma conversa vazia. Cada carregamento cria uma conversa nova.

## Limites e integração

O navegador reutiliza a captura de áudio do [ensaio do gerente](../gerente/README.md).
O servidor do cliente expõe somente os arquivos do ensaio, transcrição, início e turnos
da conversa. O modelo recebe a fala, IDs e quantidades do pedido, sem ferramentas de
execução. O servidor confere os itens e as quantidades, trata omissão do tamanho da
torta, rejeita trocas incompletas e soma centavos inteiros em BRL. Os botões de
confirmação apontam para uma revisão opaca com validade de dez minutos. Uma correção
invalida a revisão anterior. Uma transcrição ou interpretação errada ainda pode parecer
plausível. Confira itens e quantidades antes de decidir.

A sessão por página é efêmera, sem login. Há até 32 sessões por processo, expiração
por inatividade de 30 minutos e deduplicação dos últimos 64 eventos por sessão em
memória. O microfone e a leitura livre são opcionais. Se o modelo falhar, use o
cardápio e os botões. Um navegador fechado ou servidor reiniciado perde o pedido.

Este material antecipa cenários do [plano da F1](../../../docs/equipes/plano-f1-corda.md).
Não é o pack de produção, um transporte WhatsApp ou uma liberação de fase. A F1 prevê
o copiloto em nota privada e a medição com atendimento humano. Em produção, o agente
receberá consultas autorizadas por conta e loja. A revisão, confirmação, reserva, aceite
da loja e Pix dependem do kernel e dos contratos do [plano técnico](../../../docs/plano.md).
O exercício local não valida esses componentes.

## Verificações

```sh
python -m pytest -q evals/packs/vendas
python -m pytest -q evals/packs/loja_cliente/test_planilha_integrada.py
python -m ruff check evals/packs/vendas
python -m mypy --strict --explicit-package-bases evals/packs/vendas
node --check evals/packs/vendas/vendas.js
node --test evals/packs/vendas/vendas.test.js
```

Os testes usam respostas injetadas e HTTP local. Para verificar o reconhecimento e o
modelo em conjunto, execute também o roteiro com os modelos e amostras indicados.

### Avaliar o modelo com diálogos repetíveis

```sh
python -m evals.packs.vendas.avaliar --runtime LLAMA_SERVER --llm MODELO_GGUF --camadas-gpu 0
```

A avaliação abre uma conversa por caso e examina todos os turnos até a primeira
divergência. Confere itens, quantidades, total, escolha ainda pendente, confirmação
e transferência. Para repetir só uma conversa, passe `--caso ID_DO_CASO`. O código
de saída é 1 quando algum diálogo diverge. A saída identifica caso, turno, campo
e tempo total, sem gravar transcrições nem IDs de sessão.

Para acrescentar o primeiro diálogo por voz, use as duas falas fictícias do roteiro,
na mesma ordem, em WAV PCM de 16 bits, mono e 16 kHz.

```sh
python -m evals.packs.vendas.avaliar --runtime LLAMA_SERVER --llm MODELO_GGUF --camadas-gpu 0 --whisper PASTA_WHISPER --wav PEDIDO.wav TROCA.wav
```

As durações de transcrição e de diálogo são medidas separadas. Este conjunto curto
verifica regressões do protótipo com as amostras escolhidas. Voz espontânea, sotaques,
ruído, Chatwoot e copiloto supervisionado precisam de ensaio próprio.

### Ensaiar o contrato de canal antes do teste no WhatsApp

O roteiro usa duas falas fictícias em WAV PCM de 16 bits, mono e 16 kHz. A primeira faz
o pedido de dois cafés e um suco. A segunda deixa um café, remove o suco e inclui um
pacote de pão de queijo. O teste liga o áudio de cada mensagem à referência de mídia
de uma `MensagemRecebida`. O Whisper transcreve, o modelo interpreta e o servidor
monta a revisão de R$ 17,50 seguida da de R$ 11,50. A saída percorre `Envio`,
`Escolha` e `Opcao` no transporte fictício.

```sh
python -m evals.packs.vendas.avaliar --canal --runtime LLAMA_SERVER --llm MODELO_GGUF --camadas-gpu 0 --whisper PASTA_WHISPER --wav PEDIDO.wav ALTERACAO.wav
```

O ensaio repete todos os eventos, testa o botão antigo e verifica que dizer “sim”
preserva a revisão aberta. Só o botão da revisão vigente confirma. Quando o áudio
falha, o cliente pode repetir, escrever ou reabrir a revisão com **Ver pedido**. Se o
pedido já estava aberto e uma alteração deixa uma dúvida, como qual sabor de bolo
incluir, o botão anterior fica indisponível até o esclarecimento ou uma nova revisão.

As mensagens representam a entrada depois de normalizada pelo conector, com a mídia
já acessível. A resposta de botão é uma fixture separada de texto e mídia. Cada
execução usa uma conversa e um transporte em memória. O teste real, com o número de
sandbox e o Chatwoot, precisa comprovar captura do áudio, retorno do ID da opção e
renderização dos botões. O roteiro local não exige credenciais nem publica mensagens.

### Recusa de envio no canal fictício

Se o transporte comprovar que recusou a mensagem por um motivo temporário,
`CanalFicticio.receber` informa a recusa e guarda o envio numa outbox de uma vaga
em memória. O roteiro `--canal` chama `despachar_pendente()` uma vez depois do turno.
Esse passo usa o mesmo conteúdo, destino, horário de entrada e chave. A reentrega
do evento só consulta o recibo. O áudio e o pedido são processados uma vez.

Uma segunda recusa temporária mantém o envio pendente e interrompe o roteiro.
Outra entrada aguarda o despacho. A tentativa verifica a versão da conversa,
o controle humano, a validade da revisão, a disponibilidade e a oferta aplicável.
Uma resposta desatualizada é descartada com erro. Uma recusa definitiva encerra
o envio. Se o resultado for desconhecido, o ensaio bloqueia novas entradas porque
não há reconciliação. O estado dura só até o fim da execução.

Rode `python -m pytest -q evals/packs/vendas/test_canal.py` para simular essas
falhas sem arquivos de áudio, modelos ou acesso à rede.
