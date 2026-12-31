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

O pack declara os textos. A integração (C2.8) precisa identificar a cobrança, a conta, a loja,
o pedido e o destinatário antes de escolher um deles. Um pedido pode ter mais de uma cobrança.
Hoje `AvisoDaCobranca` informa público, assunto, pedido e chave de idempotência. Faltam os dados
da operação que comprovam qual texto se aplica (#305).

**Devolução automática (ADR-63).** Conferir o motivo registrado antes de escolher o texto.
Revalidar o estado atual do pedido no envio dos avisos que declaram esse estado. O cliente
recebe o número do pedido e orientação para falar com a loja. O titular recebe também a
identificação da loja. O motivo é fixo em cada texto. Nenhum desses avisos autoriza ou
interrompe o preparo.

| Motivo registrado | O que conferir antes do envio |
| --- | --- |
| `COBRANCA_DUPLICADA` | A devolução se refere só à cobrança duplicada. Os avisos de confirmação não dizem se o pedido segue pago; o estado atual é independente do estorno. |
| `PAGAMENTO_TARDIO_SEM_RECURSO` | O pagamento chegou fora do prazo e o pedido continua encerrado. |

- **Solicitação** (`DEVOLUCAO_PEDIDA`). O registro pode preceder a chamada ao provedor. Os
  avisos dizem que a devolução ainda está sem confirmação e omitem o valor. Revalidar essa
  condição no envio para evitar que uma solicitação atrasada chegue depois do desfecho.
  Na cobrança duplicada, os dois avisos de solicitação dizem que o pedido continua pago.
  A C2.8 precisa conferir também esse estado antes de enviar.
- **Confirmação automática** (`DEVOLUCAO_CONCLUIDA`). Exigir a leitura do provedor para a mesma
  operação com `Estorno.estado == EstadoDoEstorno.EFETIVADO`. Usar `Estorno.valor` em centavos
  e com moeda para `valor_estornado`. O acumulado `Cobranca.valor_estornado` pode reunir várias
  devoluções.

**Devolução confirmada pela cobrança.** Uma devolução pelo painel do provedor pode encerrar
uma exceção sem um estorno automático. O aviso `devolucao_confirmada_na_cobranca_do_cliente`
cabe apenas quando a consulta ao provedor mostra a cobrança inteira em
`EstadoDaCobranca.ESTORNADA` e a conciliação encerra uma exceção de dinheiro a devolver dessa
cobrança. Esse caminho de `DEVOLUCAO_CONCLUIDA` atende só o cliente. O aviso confirma a
devolução integral de uma cobrança do pedido. Por exemplo, se a loja devolveu pelo painel
o valor de uma cobrança duplicada, outra cobrança do mesmo pedido pode continuar paga.
O aviso orienta o cliente a consultar a loja sobre o pedido. Uma devolução parcial ou a
simples falta de leitura de um estorno automático não comprova esse caso.

**Pendências da C2.8 antes de ligar o envio (#305)**

- Se os dados divergirem ou faltar prova da operação, bloquear a confirmação e gerar alerta
  para conferência humana. Em particular, `JA_DEVOLVIDA` sem leitura individual do estorno
  ainda pode produzir um aviso de conclusão no núcleo. Falta criar o alerta específico.
- As duas origens da conclusão compartilham a chave do aviso ao cliente por cobrança.
  Testar que bloquear uma confirmação sem prova preserva a chave para uma confirmação válida
  posterior e que a repetição desta entrega uma única mensagem.
- Definir o canal autorizado do titular. Se o provedor recusar o estorno ou a conferência
  falhar, o núcleo já alerta a operação. Falta decidir como atualizar cliente e titular
  após a solicitação, por novo aviso ou por contato da pessoa responsável.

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
- Na entrega, `destino` é um ID opaco que fica fora do resumo. Ao registrar o envio do
  endereço, o kernel confere se o destinatário é o cliente do pedido e vincula o envio à revisão.
  Sem envio efetivado para a revisão vigente (aceito pelo canal e sem falha de entrega conhecida),
  o kernel nega a confirmação com `MotivoDaNegativa.DESTINO_NAO_MOSTRADO`, mesmo que a taxa
  não tenha mudado (ADR-140). O fake só simula o resultado. A C2.8 ainda precisa provar que a
  mensagem enviada na conversa desse cliente contém o endereço dessa revisão. A página pública
  deve avisar se o destino mudou, sem exibir o endereço (ADR-136).
- Cada linha do resumo usa o nome e a variação que o kernel gravou na revisão. Revisões antigas
  sem o campo de variação continuam usando o nome armazenado.
- O kernel ainda precisa montar a referência do botão e fazer a confirmação com revalidação
  de revisão, disponibilidade e autorização. O pack não consulta nem grava.

O catálogo v1 fornece `disponivel` e `esgotado`. A ADR-143 definiu que a pausa fica separada
do catálogo e sobrevive à publicação da planilha e à volta de versão. Só o comando de voltar
remove a pausa. Se a planilha indica que o item está esgotado, ele continua indisponível.
Para aplicar essa regra, o servidor (C2.14) ainda precisa excluir o item pausado da consulta
ou expô-lo como indisponível. Nenhuma ação de pedido está ligada ao atendimento.

## Testes

```sh
python -m pytest packs/restaurante evals/packs -q
```

`tests/` roda os casos do contrato (`casos_do_pack`) e as regras deste pack.
[`evals/packs/restaurante/`](../../evals/packs/restaurante/test_restaurante.py) leva falas fictícias,
com a proposta gravada, até a resposta, e confere que um pack que inventa preço ou cita id de fora é
reprovado. [`test_pedido.py`](../../evals/packs/restaurante/test_pedido.py) cobre a seleção e o
resumo do pedido. Nenhum teste chama um modelo.

Para reproduzir o limite de texto do canal, rode
`python -m pytest evals/packs/restaurante/test_pedido.py -k resumo_inteiro -q`.
Nos dois casos, `len(texto)` retorna 4.062. Trocar uma letra por um emoji no nome de um item
aumenta a contagem do canal em uma unidade UTF-16. No limite padrão do transporte Chatwoot
(4.096 unidades), o cliente simulado recebe o texto completo uma vez. Com 4.097, o transporte
recusa o texto antes de enviá-lo. O alerta da C2.8 ainda precisa de teste na integração.
