# Fizzit · Pausar item nos apps de venda pela conversa do gerente

**Estado: decisão aceita (ADR-128)** (2026-12-25). Nada aqui libera cartão, contrato,
integração ou efeito real. Complementa o [gerente da loja por conversa](../spikes/plano-gerente.md);
os [critérios do piloto](criterios-piloto.md) e os gates continuam valendo (ADR-119).

## O problema

Numa loja do segmento alimentício, quando acaba um produto (morango, paçoca), o gerente entra em
cada app de venda (iFood, 99Food, Keeta) e pausa um por um. Ele descreve isso como o maior problema
da operação. O pedido é falar uma vez e o Fizzit resolver.

## O que já existe e o que falta

| Parte | Situação |
| --- | --- |
| Gerente fala, confere a revisão e confirma | Proposto no plano do gerente, com ensaio local em branch separada, sem WhatsApp nem loja real |
| Item disponível ou esgotado no Fizzit | No contrato de catálogo; a publicação no core e a transcrição de áudio são tarefas da F1 |
| Canal da equipe no WhatsApp | Previsto para a F2 |
| Levar a pausa aos apps de venda | **Falta.** O iFood só aparece como opção de entrega na F3 |
| Complementos (adicionais) no catálogo | **Falta.** Há item e variação; o preço precisa ser maior que zero |
| Confirmar respondendo "sim" | **Falta.** O plano do gerente confirma por toque |

## Como funciona

> **Gerente** (áudio): "Acabou o morango."
>
> **Fizzit:** "Loja Norte. Vou pausar o adicional Morango e o Milkshake de morango no iFood, na
> 99Food e na Keeta. Confirma?"
>
> **Gerente:** "Pode."
>
> **Fizzit:** "iFood: pausado. 99Food: aviso enviado, ainda sem confirmação. Keeta: pause no app,
> não consigo daqui."

1. O modelo devolve só a intenção: pausar, voltar ou consultar, os IDs, os apps e até quando. Ele
   não tem tool com efeito (ADR-86) e não escreve o que o servidor lê do banco.
2. O servidor confere conta, loja e crachá, monta a lista com os nomes do catálogo e a mostra. Áudio
   solto não escolhe a conta: sem referência assinada, o Fizzit pede a escolha antes (ADR-91).
3. Depois do "sim", o kernel grava a disponibilidade no catálogo (ADR-64) e, na mesma transação, um
   efeito por app na fila de saída, cada um com chave de idempotência (ADR-50, ADR-68).
4. A resposta diz o estado de cada app. **Nunca** "pausado" sem confirmação do app. Falha ou demora
   gera alerta e fica visível até alguém resolver.
5. "Voltou o morango" reativa o que aquele pedido pausou. "O que está pausado?" é consulta.

### O "sim"

- Vale só para pausar e voltar disponibilidade, por pessoa da equipe autorizada. Pedido, preço,
  pagamento e estorno não mudam.
- Aplica-se à única revisão pendente daquela pessoa, naquela conta, dentro da validade. Se houver
  duas ou nenhuma, o Fizzit pergunta.
- Quem reconhece é o código, numa lista fechada de afirmações, sobre o texto digitado ou a
  transcrição. "Sim, mas só no iFood" não confirma: vira revisão nova.
- O botão continua funcionando. Repetir o "sim" mostra o recibo e o estado atual, sem reenviar.
- Risco aceito se aprovado: uma transcrição errada pode parecer um "sim". O efeito é reversível e o
  resultado é repetido ao gerente, mas isso precisa ser medido com áudio de verdade.

## O que a documentação pública mostra

Levantamento de 2026-12-24, sem cadastro, homologação nem ensaio.

| App | Caminho provável | O que não foi confirmado |
| --- | --- | --- |
| iFood | [API de catálogo](https://developer.ifood.com.br/en-US/docs/guides/catalog/v2/), com item e complemento disponível ou indisponível | Como obter o acesso |
| 99Food e Keeta | [Open Delivery](https://abrasel.com.br/noticias/noticias/99food-e-keeta-concluem-integracao-ao-open-delivery/), padrão comum da Abrasel | A notícia só fala de pedidos; pausa e adesão não foram confirmadas |

No [Open Delivery](https://abrasel-nacional.github.io/opendelivery/openapi.yaml) é o app que busca o
cardápio no sistema de gestão, que só avisa que houve mudança. O Fizzit passaria a ser a fonte do
cardápio: precisa expor uma entrada pública para os apps, importar o cardápio atual antes de ligar
e talvez não saiba na hora se a pausa valeu.

## Evoluir sem gastar muito

A saída do modelo tem formato fixo. Confirmação e envio são código, então trocar o modelo não mexe
neles. Subir um degrau só quando o anterior não bastar:

1. **Vocabulário da loja.** O que o gerente confirma ou corrige ("morango" são estes dois itens) é
   dado da conta, versionado e com volta. Cobre o caso comum sem receita por insumo (ADR-20).
2. **Instruções e exemplos**, medidos contra frases reais anonimizadas.
3. **Modelo mais forte**, só se esses casos mostrarem erro. Aceitar os ids atuais sem data na
   configuração é uma correção à parte.

**Custo do modelo, estimado e não medido:** com 30 comandos por dia, 5 mil tokens de entrada e 500
de saída cada, cerca de US$ 0,70 por mês por loja no Claude Haiku 5.5 e US$ 13 no Claude Sonnet 5.6
([preços](https://platform.claude.com/docs/en/about-claude/pricing), 2026-12-24). A transcrição não
está na conta; o ensaio local transcreve na própria máquina, testado só com fala sintética.

## Etapas

| Etapa | Entrega | Sai quando |
| --- | --- | --- |
| 0 · Descoberta, sem código | Sistema de caixa da loja, acesso ao iFood, adesão ao Open Delivery e cerca de 20 frases do gerente | Se sabe, por app, se dá para pausar e como |
| 1 · Voz sem integração | Entende, pede o "sim", marca no Fizzit e lista o que pausar à mão em cada app | As frases viram evals; nada muda sem "sim"; erro de item medido |
| 2 · iFood | Conector, fila de saída e alerta | Em ambiente de teste: pausa, volta, repetição, demora, falha e duas contas |
| 3 · 99Food e Keeta | Open Delivery | A etapa 0 confirmou a pausa; mesmos casos da etapa 2 |

A etapa 1 depende do catálogo, da transcrição e do canal da equipe. Construir é permitido antes dos
gates; ligar não (ADR-119).

## Construção da etapa 1 (ADR-143)

Cartões, nesta ordem: C2.13 (contrato), depois C2.14 (core) e X2.6 (pack) em paralelo, e por fim C2.15
(montagem numa caixa de equipe do Chatwoot de teste). Nada é enviado a app de venda.

Fica fora desta etapa: complementos (adicionais), que o catálogo ainda não tem; "só por hoje"; e o
conector do iFood (etapa 2), que depende de a loja ter o acesso à API.

## Em aberto, para quem orienta

Respondidas na ADR-143: a loja não usa sistema de caixa ligado aos apps, e só titular e gerente pausam. Gerente de uma
só marca não pausa nem volta item de outra (ADR-145).

1. Por quanto tempo vale a escolha da loja para um áudio solto no número compartilhado (ADR-91)?
2. "Só por hoje" volta sozinho no fim do expediente ou o Fizzit pergunta antes?
3. Se alguém mexer direto no app, como o Fizzit fica sabendo?

## Alternativas descartadas

- **Pausar na hora e oferecer desfazer:** descartada por quem orienta em 2026-12-24; um item ouvido
  errado sairia de venda sem ninguém conferir.
- **O modelo chamar a API dos apps:** quebra o princípio de que o modelo só propõe (ADR-86).
- **Robô clicando no painel de cada app:** frágil e exigiria guardar a senha da loja.

## Registro da decisão

Aceita e registrada como ADR-128 em [`decisoes.md`](../decisoes.md). Onde este texto e a decisão
divergirem, vale a decisão.

