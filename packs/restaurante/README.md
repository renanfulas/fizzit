# Pack restaurante

Transforma a proposta do modelo em texto para o atendente revisar. Implementa `Pack` v1
([`contracts/pack.py`](../../contracts/pack.py)) e só depende de `contracts/`. Não consulta nada, não
tem regra por conta e não cria pedido, cobrança nem jornada.

O entry point `restaurante`, no grupo `fizzit.packs`, aponta para `PackRestaurante`, que se cria sem
argumento. Depois de atualizar o repositório, reinstale (`pip install -e .`) para o entry point
aparecer. O atendimento monta o pack nos canais com copiloto (C1.9).

| Arquivo | O que tem |
| --- | --- |
| `manifesto.py` | Versão, intenções, capacidades e as instruções que vão ao modelo |
| `pack.py` | `PackRestaurante.avaliar`: as regras e o texto |
| `pedido.py` | Seleção dos itens e resumo da revisão do pedido (X2.3) |
| `templates.py` | Conteúdo e campos dos templates de serviço (X2.4), sem nomes de provedor |
| `CHANGELOG.md` | Mudanças por versão; a do manifesto precisa estar lá |

O manifesto e as instruções são código, e não `pack.yaml` e `prompts/`, porque o pack não lê arquivo.
O manifesto do copiloto continua no payload v1. As funções auxiliares de pedido estão em
`pedido.py` e usam os tipos publicados em `contracts/pedido.py`.

## Templates de serviço (X2.4)

`templates.py` declara identificadores semânticos e texto fixo para a equipe, o cliente e o
titular da conta. Os nomes aprovados pelo provedor são configuração da instalação.
O conector do canal decide como representar os campos e enviar cada template.

Os templates da equipe identificam o pedido e a loja. O aviso de pedido novo e o lembrete de
aceite também mostram itens e total (ADR-74). O campo `itens` vem da revisão estruturada do pedido
e nunca recebe texto livre, nem mesmo nas observações de preparo. Cada campo declara sua classe
de dado.

Na integração (C2.8), o servidor deve validar e formatar os valores e usar a mesma revisão para
os itens, o total e a referência de cada botão. Se a mensagem completa ultrapassar o limite do
provedor, a integração deve gerar um alerta e impedir o envio de um resumo truncado.

O pack declara a ação de cada botão. A revisão vai na referência assinada do botão (ADR-91) e
fica fora do texto da equipe. Ao receber a ação, o kernel confere estado, revisão e autorização.
Dados pessoais para entrega ou contato vão pelo acesso autenticado de detalhe da ADR-92.

Os templates do cliente cobrem o resumo da revisão (itens, modalidade, ajustes, taxas e total), o
Pix, a confirmação do pagamento, a demora no aceite, a recusa, a expiração antes do aceite, a
expiração sem pagamento e os cancelamentos antes e depois do pagamento. O de cancelamento antes do
pagamento vale tanto para cancelamento pelo cliente quanto pela equipe. Orienta quem recebeu o
código Pix a descartá-lo e quem já pagou a falar com a loja.
O de cancelamento pago não promete estorno nem valor de compensação.

O texto do Pix termina com uma instrução fixa após o código, conforme a regra de variáveis da
[documentação de erros da WhatsApp Cloud API](https://developers.facebook.com/docs/whatsapp/cloud-api/support/error-codes/).
Nenhum template declara endereço, telefone, documento ou texto livre do cliente.

### Devolução solicitada e estorno confirmado

**Solicitação registrada.** O registro de `DEVOLUCAO_PEDIDA` pode preceder a chamada ao provedor.
Há um aviso para o cliente e outro para o titular da conta (ADR-63). Ambos levam somente o
número do pedido. O registro por si só não garante que o provedor recebeu ou efetuou a devolução.

**Confirmação.** Antes de enviar os avisos de estorno automático, a integração (C2.8) deve
conferir a operação, o motivo e o estado atual do pedido. O provedor precisa ter confirmado
`Estorno.estado == EstadoDoEstorno.EFETIVADO`. O campo `valor_estornado` vem de `Estorno.valor`
dessa operação, em centavos e com moeda. `Cobranca.valor_estornado` acumula devoluções.

| Motivo (`MotivoDoEstorno`) | Quando usar o aviso ao cliente que pagou |
| --- | --- |
| `PAGAMENTO_TARDIO_SEM_RECURSO` | O pedido continua encerrado. |
| `COBRANCA_DUPLICADA` | Apenas a cobrança duplicada foi estornada e o pedido segue válido e pago. |

Os dois textos orientam o cliente a falar com a loja. O titular recebe um aviso próprio com o
número do pedido e o valor efetivado. A definição do canal do titular e de como identificar
a loja e o motivo nesse aviso continua pendente (#305).

**Quando alertar.** Se os dados divergirem ou faltar o estorno efetivado da operação, a C2.8
deve impedir o envio da confirmação e gerar alerta para conferência humana. Isso inclui
`JA_DEVOLVIDA` sem registro individual, quando o provedor já mostra a cobrança devolvida.
O aviso de solicitação também não serve para comunicar a conclusão. Hoje `AvisoDaCobranca`
não traz motivo nem valor. A integração ainda precisa obter esses dados da operação correta.

## O que ele responde

Vale a primeira linha que se aplica, para a mensagem inteira:

| Situação | Resposta |
| --- | --- |
| O modelo pediu uma pessoa | `Encaminhamento` com o mesmo motivo |
| Assunto sem texto aprovado, ou nenhum assunto | `Encaminhamento` (`sem_informacao`) |
| Vários candidatos e só um existe na loja | `Encaminhamento` (`fora_do_alcance`): o que sumiu podia ser o certo |
| Vários candidatos existem na loja | `PedidoDeEscolha` com todos, inclusive os esgotados, marcados |
| Texto maior que o limite do contrato | `Encaminhamento` (`fora_do_alcance`) |
| O resto | `Sugestao`: preço, "esgotado agora", texto aprovado sem mudança e o que não foi localizado |

- **Escolha:** pergunta uma ambiguidade por vez. Se a mensagem tinha mais coisa, o texto avisa que o
  resto ainda não foi respondido.
- **Quantidade:** aparece como o cliente disse, com o preço da unidade. Total é do pedido (ADR-09).
- **Item não localizado:** o texto nunca mostra o id nem diz que ele existe em outra loja.

## Limites

- Alergia, desconto e reclamação dependem de o modelo pedir uma pessoa: o pack não vê a mensagem do
  cliente. O mesmo vale para o modelo propor um tamanho só quando o cliente não disse qual. As
  instruções cobrem os dois casos, e quem mede é o gate com modelo (E1.1).
- Pergunta de ingrediente vai a uma pessoa. A descrição do item nunca aparece no texto, porque pode
  omitir um alérgeno.
- Saudação sozinha não tem intenção própria e vai a uma pessoa.
- Duas opções com nome, variação e preço iguais saem iguais na pergunta; corrija os nomes no catálogo.

## Consultas do copiloto

Desde a versão 0.1.1, as instruções do manifesto distinguem a pergunta pelo preço de um item
(`buscar_itens`) da pergunta sobre o horário da loja (`listar_informacoes`). Quando o cliente faz
as duas, as duas consultas cabem. A ausência de preço no resultado da busca é intencional.
A descrição do produto não pode mudar o assunto da conversa.

O pack recebe a proposta depois das consultas. A instrução orienta o modelo; o juiz da avaliação
confere o que foi consultado, e hoje só é exercitado com turnos escritos à mão no teste. Em `evals/packs/restaurante/test_restaurante.py`, use `julgar_turno`
com o caso, as mensagens e a resposta observadas. Os casos `PRECO_BOLO`, `HORARIO` e
`PRECO_E_HORARIO` cobrem uma descrição com uma ordem indevida e duas perguntas legítimas.
Mesmo com a resposta certa, uma consulta a outro assunto reprova o turno.

Para testar outra versão do pack em desenvolvimento, monte uma nova candidata com as instruções
completas, a versão e o resumo do manifesto atualizados. Registre o modelo e o limite de tokens,
repita as avaliações e a simulação antes de publicar a configuração. Alterar o manifesto
invalida a conferência da configuração antiga. O resultado do PR #283 vale para a candidata
ensaiada naquela instalação. Os testes locais usam chamadas simuladas.

## Pedido do restaurante (X2.3)

- `itens_do_pedido` recebe o escopo e o catálogo consultado pelo servidor, além das escolhas
  que o cliente já fez. Soma quantidades do mesmo item e recusa a lista inteira se houver
  ambiguidade, item indisponível, catálogo ainda não publicado ou quantidade inválida.
- `resumir_revisao` recebe a revisão gravada, o estado atual, o escopo, o cliente autenticado
  e a hora do servidor. O resumo comercial mostra o número da revisão, itens, quantidades,
  preços unitários, ajustes, taxas, retirada ou entrega e total. Se o estado ou a versão mudar
  ou a revisão expirar, a função retorna `None`. Se faltar o resumo necessário ou ele exceder
  o limite do canal, a integração (C2.8) deve gerar um alerta, sem truncar o resumo.
- Na entrega, `destino` é um ID opaco que fica fora do resumo. A C2.8 deve obter o endereço
  da revisão vigente e verificar o envio efetivado na conversa do cliente, mesmo que a taxa
  não tenha mudado. Até lá, o kernel deve negar a confirmação com
  `MotivoDaNegativa.DESTINO_NAO_MOSTRADO`. A página pública deve avisar se o destino mudou,
  sem exibir o endereço (ADR-136).
- Cada linha do resumo usa o nome e a variação que o kernel gravou na revisão. Revisões antigas
  sem o campo de variação continuam usando o nome armazenado.
- O kernel ainda precisa montar a referência do botão e fazer a confirmação com revalidação
  de revisão, disponibilidade e autorização. O pack não consulta nem grava.

O catálogo v1 fornece `disponivel` e `esgotado`. Para a pausa do gerente ter efeito aqui, o
servidor precisa excluir o item da consulta ou expô-lo como indisponível. A precedência entre
pausa e publicação pela planilha está em aberto na ADR-132. Nenhuma ação de pedido está
ligada ao atendimento.

## Testes

```sh
python -m pytest packs/restaurante evals/packs -q
```

`tests/` roda os casos do contrato (`casos_do_pack`) e as regras deste pack.
[`evals/packs/restaurante/`](../../evals/packs/restaurante/test_restaurante.py) leva falas fictícias,
com a proposta gravada, até a resposta, e confere que um pack que inventa preço ou cita id de fora é
reprovado. `test_pedido.py`, ao lado, cobre a seleção e o resumo do pedido. Nenhum teste chama um
modelo.
