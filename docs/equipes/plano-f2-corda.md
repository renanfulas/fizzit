<!--
ARQUIVO: plano da F2 (pedido e Pix), no formato C.O.R.D.A., com os prompts das duas equipes.

TIPO DE DOCUMENTO:
- decomposição em tarefas, dependências, aceites e prompts (entrada de scripts/contexto.py)

AUTORIDADE:
- subordinado a docs/decisoes.md, docs/arquitetura/README.md, docs/plano.md e criterios-piloto.md
- a ADR-119 autoriza construir antes dos gates; não autoriza ligar nada
-->

# C.O.R.D.A. · F2, pedido e Pix

## C · Contexto

- A F1 entrega catálogo publicado, proposta do agente, pack de restaurante e copiloto.
- A F2 entrega o primeiro fluxo pago: confirmação da revisão vigente, reserva, aceite da loja,
  Pix pela conta da loja, pagamento consultado e `Iniciar preparo` autenticado (ADR-67 a ADR-69,
  ADR-90 a ADR-92; guia, seção 2.4). O cliente confirma e paga por um link com a página da loja
  (ADR-136).
- O provedor padrão é o Mercado Pago; a empresa pode trocar por configuração (ADR-137).
  Sandbox, conta da loja e credenciais não existem no
  repositório: o conector é escrito contra a documentação pública, com respostas sintéticas.
- Prazos (aceite, reserva, validade do Pix), teto de estorno e texto de política são do negócio:
  entram como configuração obrigatória da conta, sem valor padrão no código (ADR-119).

## O · Objetivo

Um pedido fictício percorre o fluxo inteiro contra Postgres real e provedores simulados, e cada
ensaio de [`criterios-piloto.md`](criterios-piloto.md) que não dependa de provedor real tem um teste
que o reprova.

## R · Riscos

1. **Cobrança duplicada.** Timeout é desconhecido; consulta antes de repetir, mesma chave.
2. **Preparo por aviso velho.** Só o comando com revisão, versão e estado atuais libera (ADR-90).
3. **Corrida preparo × cancelamento.** Uma atualização condicional vence.
4. **Valor vindo do modelo.** Todo valor exibido sai da revisão gravada.
5. **Comando no número compartilhado.** Conta só da referência assinada verificada (ADR-91).
6. **Falha silenciosa.** Todo prazo vencido gera alerta (critério 6).
7. **Página aberta à internet.** É a primeira tela pública; defesas em "Segurança do link" e
   "Segurança da página pública" (ADR-136).
8. **Estoque preso sem pagamento.** Muitos pedidos confirmados e não pagos prendem a reserva: há
   limite de pedidos abertos por cliente e por loja, em configuração.

## D · Direção

### Contratos primeiro

`contracts/pedido.py` (preço decomposto, revisão, estado, comandos autenticados) e
`contracts/pagamento.py` (provedor de cobrança, aviso e estados que só avançam), com exemplo, fake e
casos de contrato. Consumidor não inventa o que o contrato não oferece. Antes da C2.4, a
C2.9 acrescenta o que o link pede e o contrato ainda não tem.

### Fronteiras

| Peça | Dona | Onde |
| --- | --- | --- |
| Reserva atômica | Claude | `core/recursos/` |
| Rascunho, revisão, aceite, preparo, cancelamento | Claude | `core/kernel/` |
| Cobrança, reconciliação, estorno | Claude | `core/pagamentos/` |
| Canal da equipe, referência assinada, link | Claude | `core/envio/` |
| Link de pagamento e execução da confirmação | Claude | `core/kernel/`, `core/envio/` |
| Página pública de pagamento | Claude | `bootstrap/`, em processo próprio |
| Conector do provedor | Codex | `connectors/mercadopago/` |
| Ações do segmento | Codex | `packs/restaurante/` |

### O que não fazer

- Ligar cobrança, template ou aviso real; escolher prazo ou teto; construir o cartão antes de o Pix
  fechar.
- Estorno por comando do bot ou do canal da equipe (ADR-63).
- Preparo disparado por webhook de pagamento (ADR-90).

## A · Ações

| ID | Dono | Depende de | Entrega | Aceite |
| --- | --- | --- | --- | --- |
| C2.1 | Claude · arquiteto | C1.1, C1.2 | Contrato de pedido v1 | Fake passa nos casos; repetição devolve recibo mais estado atual; outra conta é recusada |
| C2.2 | Claude · arquiteto | C2.1 | Contrato de pagamento v1 | Casos reprovam quem cria cobrança nova após timeout ou faz o estado voltar |
| C2.3 | Claude · dev-core | C2.1, C1.5 | Reserva atômica | Duas reservas da última unidade: uma vence |
| C2.4 | Claude · dev-core | C2.1, C2.3, C2.9 | Rascunho, confirmação, aceite, preparo, cancelamento | Revisão velha não confirma; preparo × cancelamento: um vence; prazo de aceite alerta sem cobrar |
| C2.5 | Claude · dev-core | C2.2, C2.4 | Cobrança, consulta, estorno | Aceite antes do Pix; timeout reconcilia; aviso perdido é achado pela consulta agendada; pagamento tardio não reabre |
| C2.6 | Claude · dev-core | C2.4 | Referência assinada e link autenticado | Referência alterada, vencida ou de outra identidade é negada; GET não consome |
| C2.7 | Claude · dev-core | C2.4, C2.10, C1.7 | Modo sem LLM por botões e listas | Modelo fora: os botões levam ao link e o pedido ainda se conclui |
| X2.1 | Codex · conectores | C2.2 | Conector Mercado Pago | Casos de contrato sem rede; webhook só indica o recurso a consultar |
| X2.2 | Codex · conectores | C1.0 | Levantamento de geocoding | Sim, não ou não verificado por pergunta, sem endereço real |
| X2.3 | Codex · packs | C2.1, X1.2 | Ações de pedido do restaurante | Regras puras; resumo sai da revisão, nunca do modelo |
| X2.4 | Codex · packs | C2.1, X1.2 | Templates de serviço | Nenhum template da equipe leva dado pessoal. Os avisos distinguem destinatário, solicitação e confirmação da devolução |
| E2.1 | Claude · evals | C2.5, C2.6, C2.11 | Evals do fluxo pago | Zero violação dos seis critérios |
| C2.9 | Claude · arquiteto | C2.1 | Ajustes de contrato para o link | E-mail na transação da confirmação; origem "pelo link" no recibo; negativa por limite e por endereço não mostrado; recusa neutra e correção de e-mail; leitura das cobranças por período |
| C2.10 | Claude · dev-core | C2.4, C2.5, C2.9 | Link de pagamento e execução da confirmação | Dois toques, duas pessoas ou banco restaurado: uma cobrança; pedido forjado ou vencido não executa; link nunca chega ao modelo |
| C2.11 | Claude · dev-core | C2.10 | Página pública de pagamento, só com Pix | Abrir não confirma nem cobra; processo invadido não alcança outbox nem dado pessoal |
| C2.13 | Claude · arquiteto | C1.1, C2.1 | Contrato do comando de disponibilidade da equipe (ADR-128, ADR-143) | Comando com revisão e versão; repetição não reaplica; outra conta é recusada |
| C2.14 | Claude · dev-core | C2.13, C1.5 | Pausa e volta de item no core | A pausa sobrevive à planilha; nada muda sem confirmação; só titular e gerente |
| X2.6 | Codex · packs | C2.13, X1.2 | Comandos do gerente no pack restaurante | Intenção e ids; ambiguidade vira pergunta |
| C2.15 | Claude · integrador | C2.14, X2.6, C1.8, C1.9 | Gerente pausa por áudio numa caixa de teste | Lista o que pausar à mão; nunca diz que pausou no app |
| X2.5 | Codex · conectores | C2.9, X2.1 | Ajustes do conector para o link | E-mail inválido vira recusa neutra; lista por período incompleta é erro |
| C2.8 | Claude · integrador | C2.3 a C2.7, C2.11, X2.1, X2.3, X2.5, E2.1 | Montagem em desenvolvimento | Fluxo fictício ponta a ponta; efeitos reais desligados |
| C2.12 | Claude · dev-core | C2.3, C2.6 | Pausa por limite de estoque com aviso à equipe (ADR-141) | No limite, o item não é vendido nem oferecido; um aviso por chegada; sem resposta, segue pausado |

### Cobrança: o que não pode ficar no meio

- **Aviso.** Queda entre guardar e aplicar é retomada por varredura. Cada aviso leva a uma leitura:
  "criada" e "paga" trazem o mesmo id de cobrança, que nunca é chave de repetição.
- **Fila de efeitos.** A de hoje só guarda o id externo e descarta número de 10 a 15 dígitos, por parecer
  telefone: perderia o código Pix e o id. Concluir a cobrança grava id, código e estado na mesma
  transação. Operações do mesmo pedido saem uma por vez: cancelar com cobrança em voo espera a resposta
  e então a encerra. Cobrança ou devolução escalada não tem reenvio: a pessoa registra o que viu no
  provedor.
- **Chave.** A que vai ao provedor nasce de conta, pedido, revisão e tentativa, e não da operação. A
  tentativa só sobe por atualização condicional, com prova de que a anterior foi recusada. Antes de
  emitir, busca todas até o teto; chave já usada é cobrança existente: lê, não cria.
- **Vencimento.** Soma folga ao mínimo do provedor, porque o tempo corre até o envio. Prazo sem folga é
  recusado na publicação.
- **Leitura sem solução.** Valor diferente, pago a mais, disputa ou provedor fora: no prazo configurado
  alerta com responsável, e o cliente vê que o pagamento está em conferência.
- **Resultado desconhecido.** A busca do provedor não prova ausência. Se o código Pix nunca foi exibido e
  o vencimento passou, o pedido encerra com aviso ao cliente, a reserva solta e a leitura continua; achado
  o pagamento, vira devolução com responsável. Nunca sai uma segunda cobrança.
- **Onde a cobrança nasceu.** Cobrança e operação guardam o provedor e a conta recebedora. Ler, cancelar,
  devolver e aplicar aviso usam os gravados, nunca a configuração atual. Cobrança já lida que o
  provedor deixa de achar é alerta, não inexistente.
- **Depois de pago.** Sem preparo no prazo configurado, alerta a loja e depois o operador. Leitura
  devolvida, contestada ou sem solução impede iniciar preparo.
- **Devolução.** A chave nasce da cobrança e do motivo. Pedida não é feita: é acompanhada até efetivar,
  recusa ou atraso alerta, e o cliente é avisado ao pedir e ao concluir.
- **Conferência diária dos dois lados.** Pago aqui e não no provedor, pago ou estornado no provedor e não
  aqui: qualquer diferença vira alerta para uma pessoa e nunca muda o estado sozinha. Lê também a lista
  do provedor no período, para achar a cobrança que um banco restaurado perdeu. Não rodou: alerta.
- **Banco restaurado.** A conta só é liberada depois de ler no provedor as cobranças desde o ponto
  restaurado e de uma pessoa resolver cada cobrança sem par, com alerta e registro.

### Avisos de estorno: o que a montagem resolve antes de enviar

O pack só declara os textos; quem envia é a montagem. A regra de qual texto cabe, e de quando
alertar, está no [README do pack](../../packs/restaurante/README.md). Vêm das revisões dos PRs 315,
321, 324 e 330 (#305). Onde diz "decidir", leve a quem orienta o projeto antes de ligar o envio.

- **Confirmação automática conferida.** Só sai com o estorno da operação efetivado e lido no
  provedor, e o valor é o dele, não o acumulado da cobrança. Dado divergente ou estorno ausente: não
  envia e alerta. A exceção é a devolução confirmada pela cobrança inteira estornada, com texto
  neutro, só ao cliente.
- **`JA_DEVOLVIDA` não alerta hoje.** O core marca o estorno como efetivado e emite a conclusão. Só
  bloquear a mensagem faz o caso sumir: o alerta precisa ser criado, com teste.
- **`JA_DEVOLVIDA` no Mercado Pago (decidir).** O conector não localiza estorno por chave: o que ficou
  em andamento ou sem resposta nunca ganha leitura individual, e cliente e titular ficam com "ainda
  não foi confirmada". Aceitar essa leitura como prova do texto neutro, ou o core reemitir o aviso
  depois da conferência humana.
- **Chave do aviso.** A devolução lida na cobrança e a do estorno usam a mesma chave de aviso. Um
  bloqueio não pode consumi-la, senão a confirmação válida que vem depois é descartada como repetida.
- **Motivo e valor.** `AvisoDaCobranca` não os leva: obter da operação exata.
- **Desfecho que falta (decidir).** Recusa do provedor passa o caso a uma pessoa e alerta, mas cliente
  e titular ficam com "ainda não foi confirmada". Se a pessoa devolve pelo painel, só o cliente é
  avisado.
- **Texto que não cabe (decidir).** Com o texto neutro, o cliente pode entender que o pedido caiu. Os
  avisos de solicitação da cobrança duplicada dizem "continua pago": se o pedido mudar de estado antes
  do envio, isso fica falso e nenhum texto serve.
- **Titular (decidir).** Por qual canal o aviso sai. O validador do canal da equipe recusa
  `valor_estornado`.

### Segunda etapa: cartão e carteiras (ADR-137)

Começa quando o Pix fechar o fluxo fictício, com cartões de tarefa próprios, nesta ordem:

1. **Contrato.** Hoje só descreve Pix. Ganha o meio de pagamento, a cobrança que se paga em página
   hospedada, a contestação e os meios que cada conector atende.
2. **Provedor por configuração.** A empresa publica qual provedor atende cada meio; conta nova nasce
   com o Mercado Pago. Teste: com dois provedores simulados, trocar é só publicar configuração, a
   cobrança antiga termina e se devolve onde nasceu, e meio não atendido é recusado na publicação.
   Hoje só cabe uma credencial de pagamento por empresa, e a nova substituiria a antiga: passa a ser uma
   por provedor e conta recebedora. Só o titular troca, com auditoria e aviso, e voltar a uma versão
   anterior refaz a conferência.
3. **Uma cobrança por vez.** Quem abriu o Pix e escolhe cartão só recebe o link do cartão depois que o
   Pix foi encerrado e conferido, e o contrário também. Sem essa prova, a página segue no meio em que
   está até vencer, explica ao cliente e alerta. Teste: pagar nos dois ao mesmo tempo gera
   alerta e uma devolução, nunca dois pedidos.
4. **Cartão no conector do Mercado Pago**, com respostas sintéticas. Mudou preço, meio ou provedor,
   muda a chave de idempotência, porque a resposta antiga, inclusive o erro, pode ser repetida.
5. **Estados do cartão.** Em análise não é pago; recusado deixa tentar de novo dentro do prazo do
   pedido; contestação tem estado, alerta e responsável.
6. **Conferência diária** por provedor em uso, com o mesmo relatório.

**Conector da Stripe, quando a primeira operação pedir.** Não fixar a lista de meios: pedir um que a
conta não tem derruba a página inteira. A chave de idempotência pode expirar em 24 horas: repetir
depois disso cria outra cobrança, então resultado desconhecido se resolve pela nossa referência ou por
uma pessoa (ADR-123). O Pix dela, quando a conta tiver, devolve o código para a mesma página da loja.

### Prompts

### F2 · Regras comuns dos executores

```text
Antes de executar: rode python scripts/contexto.py <ID> e leia o pacote inteiro. A ADR-119 deixa
construir, não ligar: provedor é simulado, nada novo sobe no bootstrap fora de desenvolvimento.
Dinheiro é int em centavos com moeda. Timeout é resultado desconhecido. Prazo, teto e política são
configuração obrigatória da conta, nunca constante no código. Toda saída tem teste do cenário e do
caso de borda, docs vivos e bloco de passagem. Sem contrato ou decisão, devolva o exemplo mínimo.
```

### F2 · Arquiteto de contratos

```text
Publique uma fatia por cartão em contracts/, com Protocol ou modelo v1, exemplo, fake, casos de
contrato reutilizáveis e nota no CHANGELOG. Todo campo declara classe de dado. Comando leva ação,
conta, pedido, revisão, versão esperada e validade (ADR-90, ADR-91). Resultado idempotente separa
recibo histórico de estado atual. Consulta e comando são portas separadas (ADR-88).
```

### F2 · Dev core

```text
Um módulo por cartão. Tabelas com tenant_id, RLS forçada, prefixo do módulo e classe de dado.
Transições por atualização condicional atômica de conta, id, versão e estado. Estado, intenção e
outbox na mesma transação recebida do chamador; rede nunca dentro dela. Testes marcados banco contra
Postgres real, inclusive duas contas e duas transações concorrentes.
```

### F2 · Segurança do link

```text
Cada item tem um teste que tenta o ataque e precisa falhar nele.
1. Referência assinada com chave só do link, nunca a do canal da equipe, com 128 bits aleatórios ou
   mais. Resolve a conta antes da sessão. O registro guarda o resumo e, para reenviar o
   mesmo link a quem o perdeu, o link cifrado com a chave da conta, apagado quando ele vence. Fora daí, o
   link inteiro só existe na carga cifrada da outbox e no canal. Um link vivo por pedido,
   revogável, com validade gravada junto e nunca menor que a da cobrança. Sai do texto antes de modelo, log, trace e aprendizado, também
   quando o cliente o cola de volta. O pedido que a página grava leva o segredo do link, e o atendimento
   confere de novo resumo, validade, revogação, revisão e versão. Não bateu: recusa e alerta.
2. A chave da confirmação nasce de pedido e revisão. A da cobrança, inclusive a que vai ao provedor,
   de conta, pedido, revisão e tentativa. Dois toques, duas pessoas ou um banco restaurado: uma
   cobrança só. Conta em restauração não confirma.
3. O e-mail chega selado, entra na transação da confirmação e vale o primeiro: outro
   e-mail na mesma confirmação é repetição, não erro. O botão da conversa leva
   ao link: sem o e-mail que o provedor exige, nada se confirma. Só a recusa neutra de e-mail inválido
   deixa corrigir, com teto por pedido e dentro do prazo mínimo do provedor. Outra recusa alerta a
   loja e não pede nada ao cliente.
4. O recibo diz que veio pelo link; a conversa avisa na hora, deixa cancelar e diz o nome de quem recebe,
   para o cliente comparar no banco.
5. Limite de pedidos abertos atingido gera alerta e resposta clara. Quem já confirmou sempre vê o Pix.
6. O pedido de confirmação tem prazo configurado e resposta: esperando, feito, negado ou vencido. Vencido
   não executa e alerta. Toda resposta apaga o e-mail. A resposta e a linha da página mudam na
   transação do comando: pedido confirmado nunca aparece como vencido, nem o cancelado com Pix.
7. Pedido de entrega só se confirma se a conversa mostrou o endereço daquela revisão.
```

### F2 · Segurança da página pública

```text
Cada item tem um teste que ataca a página e precisa falhar no ataque.
1. O POST aceita só referência, revisão, versão e e-mail. Valor, item e loja saem do banco.
2. Processo separado, sem a chave da conta. Lê uma tabela própria com RLS, que o atendimento escreve
   pronta para exibir e sem dado pessoal (view não serve, ADR-42), e grava só o pedido de confirmação,
   com o e-mail selado para o processo do atendimento, que executa. O papel dela no banco não alcança a
   outbox, a conversa nem o contato.
3. HTTPS, CSP sem código de terceiros, textos do catálogo escapados, proibida dentro de outro site,
   no-store, no-referrer, noindex e sem redirecionamento por parâmetro. A prévia só mostra a loja.
4. Limite por link e por IP soma todas as lojas: trocar de loja não zera a conta. Visita não gasta o
   limite da loja nem chama o provedor. Há teto de corpo. Muita gente
   divide o IP da operadora: o limite não barra link já confirmado, e bloqueio em série alerta.
5. Link errado, revogado ou de outra conta tem a mesma resposta.
6. "Pago" só aparece depois que o servidor conferiu no provedor. Voltar do banco, comprovante, foto ou
   "já paguei" não provam nada.
7. O nome de quem recebe vem do cadastro da empresa e foi conferido com um pagamento de teste. Endereço
   fixo, sem encurtador: contra página falsa, só isso e o aviso na conversa ajudam.
```

### F2 · Dev conectores

```text
Implemente o contrato publicado, sem importar core, pack ou outro conector. Chave de idempotência em
toda chamada com efeito, tempo-limite curto, sem retry próprio. Timeout depois do envio devolve
desconhecido com referência de consulta. Webhook autentica a origem e devolve só o id a consultar.
Credencial vem por parâmetro da fábrica, nunca de ambiente dentro do módulo, e não sai em log nem em
repr. Testes com resposta sintética, sem rede; o README diz o que não foi conferido em sandbox.
```

### F2 · Dev packs

```text
Ações puras sobre o contrato de pedido: sem banco, rede ou modelo. O pack declara capacidades e não
conhece conector nem conta. Texto com valor, prazo ou política é montado de dado estruturado.
Evals em evals/packs/ para item ausente, revisão velha, preço inventado e tentativa de desconto.
```

### F2 · Templates de serviço

```text
No pack, declare e teste o destinatário, o texto, os campos e os botões de cada aviso. Use dados
estruturados, sem banco, rede, modelo ou envio. Confira em packs/restaurante/README.md quais
dados sustentam cada frase. Nos avisos de devolução, só o titular recebe a identificação da loja.
Revise um pedido com duas cobranças e só uma devolvida. Na duplicidade, “continua pago” cabe
apenas na solicitação. A confirmação automática usa o valor do estorno individual. A confirmação
pela cobrança inteira trata só daquele pagamento.
Os testes do pack cobrem o conteúdo. Cabe à C2.8 provar a escolha do aviso e a origem dos dados
no envio simulado e revalidar o estado do pedido quando o texto o declarar.
```

### F2 · Evals e integrador

```text
Exercite o fluxo com dados fictícios contra Postgres real e provedores simulados: duplicidade,
concorrência, queda antes e depois da chamada, atraso, cancelamento, evento fora de ordem, outra
conta e outra identidade. Cada caso diz o efeito permitido e o proibido. Falha deixa resposta ou
alerta. A montagem fica restrita a ambiente de desenvolvimento.
```

## Gates para ligar

Nada aqui habilita Pix real. Antes dele: F0 e F1 aprovadas, sandbox do provedor, perfil de carga,
orçamento, RPO e RTO, revisão jurídica e os ensaios de
[`criterios-piloto.md`](criterios-piloto.md).
