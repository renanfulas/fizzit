<!--
ARQUIVO: plano da F3 (entrega), no formato C.O.R.D.A., com os prompts das duas equipes.

TIPO DE DOCUMENTO:
- decomposição em tarefas, dependências, aceites e prompts (entrada de scripts/contexto.py)

AUTORIDADE:
- subordinado a docs/decisoes.md, docs/arquitetura/README.md, docs/plano.md e criterios-piloto.md
- a ADR-119 autoriza construir antes dos gates; não autoriza ligar nada
-->

# C.O.R.D.A. · F3, entrega

## C · Contexto

- A F2 deixa o pedido pago e em preparo. A F3 despacha por um provedor escolhido entre Uber Direct
  e iFood, com taxa por zona, plano B e reentrega (`divisao-por-fase.md`).
- A escolha do provedor é do negócio e **não está feita**. Contrato, core e levantamento avançam sem
  ela; o conector do provedor não.

## O · Objetivo

Despacho pedido pelo kernel, pela outbox, contra um provedor simulado, com plano B quando ele falha,
sem entrega duplicada.

## R · Riscos

1. **Dois entregadores para um pedido.** Chave por pedido e revisão; desconhecido é consultado.
2. **Endereço fora do lugar.** Dado pessoal cifrado; vai só ao provedor, nunca a log ou template.
3. **Falha silenciosa.** Sem entregador no prazo, a loja é alertada e o plano B assume.

## D · Direção

`contracts/entrega.py` descreve cotar, despachar, consultar e cancelar, com estados que só avançam e
aviso que apenas indica o recurso a consultar. O core decide o gatilho e o plano B; o conector não
decide área, preço nem prazo.

Não fazer: escolher o provedor, inventar tabela de taxa, habilitar canal novo ou despacho real.

## A · Ações

| ID | Dono | Depende de | Entrega | Aceite |
| --- | --- | --- | --- | --- |
| C3.1 | Claude · arquiteto | C2.1 | Contrato de entrega v1 | Casos reprovam quem despacha duas vezes ou faz o estado voltar |
| X3.1 | Codex · conectores | C1.0 | Levantamento Uber Direct e iFood | Sim, não ou não verificado por capacidade, com fonte pública |
| C3.2 | Claude · dev-core | C3.1, C2.4 | Despacho pela outbox e plano B | Timeout não duplica; sem entregador no prazo vira plano B com alerta |
| E3.1 | Claude · evals | C3.2 | Evals de entrega | Duplicidade, atraso, cancelamento e outra conta sem violação |
| X3.2 | Codex · conectores | C3.1, X3.1 | Conector do provedor escolhido | Só depois de a pessoa escolher; casos de contrato sem rede |

### Prompts

### F3 · Regras comuns dos executores

```text
Antes de executar: rode python scripts/contexto.py <ID> e leia o pacote inteiro. A ADR-119 deixa
construir, não ligar. Endereço e telefone são dado pessoal: cifrados no core, entregues só ao
provedor, fora de log, trace, template e mensagem de erro. Timeout é desconhecido e se consulta.
```

### F3 · Arquiteto de contratos

```text
Publique contracts/entrega.py v1 com cotação com validade, despacho com chave de idempotência,
consulta, cancelamento, estados que só avançam, aviso que indica o recurso e falhas tipadas. Exemplo,
fake, casos de contrato e nota no CHANGELOG.
```

### F3 · Dev core

```text
Despacho como operação da outbox, com precondições do pedido conferidas na admissão. O gatilho vem
da configuração da conta. Sem entregador no prazo, registra alerta e passa ao plano B manual.
Cancelamento do pedido cancela o despacho ainda não admitido e consulta o já submetido.
```

### F3 · Dev conectores

```text
Levantamento (X3.1): só documentação pública, sem cadastro nem chamada com efeito; marque o que não
foi verificado. Conector (X3.2): não comece sem a escolha registrada em docs/decisoes.md.
```

### F3 · Evals

```text
Quebre o despacho em cada etapa: chave repetida, queda entre gravar e chamar, resposta perdida,
aviso fora de ordem, cancelamento em corrida e pedido de outra conta.
```

## Gates para ligar

Despacho real exige o Gate Piloto, o Gate Operação Estável, a escolha do provedor, conta e sandbox,
e o plano B ensaiado pela loja.
