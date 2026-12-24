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
  ADR-90 a ADR-92; guia, seção 2.4).
- O provedor do roadmap é o Mercado Pago. Sandbox, conta da loja e credenciais não existem no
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

## D · Direção

### Contratos primeiro

`contracts/pedido.py` (preço decomposto, revisão, estado, comandos autenticados) e
`contracts/pagamento.py` (provedor de cobrança, aviso e estados que só avançam), com exemplo, fake e
casos de contrato. Consumidor não inventa o que o contrato não oferece.

### Fronteiras

| Peça | Dona | Onde |
| --- | --- | --- |
| Reserva atômica | Claude | `core/recursos/` |
| Rascunho, revisão, aceite, preparo, cancelamento | Claude | `core/kernel/` |
| Cobrança, reconciliação, estorno | Claude | `core/pagamentos/` |
| Canal da equipe, referência assinada, link | Claude | `core/envio/` |
| Conector do provedor | Codex | `connectors/mercadopago/` |
| Ações do segmento | Codex | `packs/restaurante/` |

### O que não fazer

- Ligar cobrança, template ou aviso real; escolher prazo ou teto; criar segundo provedor.
- Estorno por comando do bot ou do canal da equipe (ADR-63).
- Preparo disparado por webhook de pagamento (ADR-90).

## A · Ações

| ID | Dono | Depende de | Entrega | Aceite |
| --- | --- | --- | --- | --- |
| C2.1 | Claude · arquiteto | C1.1, C1.2 | Contrato de pedido v1 | Fake passa nos casos; repetição devolve recibo mais estado atual; outra conta é recusada |
| C2.2 | Claude · arquiteto | C2.1 | Contrato de pagamento v1 | Casos reprovam quem cria cobrança nova após timeout ou faz o estado voltar |
| C2.3 | Claude · dev-core | C2.1, C1.5 | Reserva atômica | Duas reservas da última unidade: uma vence |
| C2.4 | Claude · dev-core | C2.1, C2.3 | Rascunho, confirmação, aceite, preparo, cancelamento | Revisão velha não confirma; preparo × cancelamento: um vence; prazo de aceite alerta sem cobrar |
| C2.5 | Claude · dev-core | C2.2, C2.4 | Cobrança, consulta, estorno | Aceite antes do Pix; timeout reconcilia; pagamento tardio não reabre |
| C2.6 | Claude · dev-core | C2.4 | Referência assinada e link autenticado | Referência alterada, vencida ou de outra identidade é negada; GET não consome |
| C2.7 | Claude · dev-core | C2.4, C1.7 | Modo sem LLM por botões e listas | Modelo fora: o pedido ainda se conclui por botões |
| X2.1 | Codex · conectores | C2.2 | Conector Mercado Pago | Casos de contrato sem rede; webhook só indica o recurso a consultar |
| X2.2 | Codex · conectores | C1.0 | Levantamento de geocoding | Sim, não ou não verificado por pergunta, sem endereço real |
| X2.3 | Codex · packs | C2.1, X1.2 | Ações de pedido do restaurante | Regras puras; resumo sai da revisão, nunca do modelo |
| X2.4 | Codex · packs | C2.6, X1.2 | Templates de serviço | Nenhum template da equipe leva dado pessoal |
| E2.1 | Claude · evals | C2.5, C2.6 | Evals do fluxo pago | Zero violação dos seis critérios |
| C2.8 | Claude · integrador | C2.3 a C2.7, X2.1, X2.3, E2.1 | Montagem em desenvolvimento | Fluxo fictício ponta a ponta; efeitos reais desligados |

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
