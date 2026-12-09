# core/entrada

Camada 5 do core (ADR-78): admissão de webhooks antes da conta, com limites, autenticação da
origem, deduplicação, roteamento pela cópia local dos vínculos e quarentena cifrada (ADR-57,
ADR-59, ADR-71). Regras gerais em [`core/AGENTS.md`](../AGENTS.md); cifra e sessão em
[`core/base/README.md`](../base/README.md). O envelope da conta, o worker do turno e a resposta 200
do ponto de entrada entram na C0.6.

## Fluxo (o `bootstrap/` faz o papel do ponto de entrada)

1. `preparar(requisicao)`, **sem transação**, nesta ordem:
   1. tamanho do corpo acima de `tamanho_maximo`, ou campo alegado acima do máximo (namespace 128,
      conexão e id do evento 256): `Recusada("tamanho")`, **antes** de autenticar;
   2. campo alegado fora do formato (`[A-Za-z0-9._:-]` no namespace, ASCII imprimível sem espaço
      nos outros): `Recusada("invalida")`;
   3. autenticação: o `Autenticador` devolve `OrigemAutenticada` exata ou nada vale
      (`Recusada("nao_autenticada")`, sem consultar o diretório e sem guardar nada);
   4. cotas por origem autenticada e por célula, em janela fixa (`Recusada("taxa_origem")` ou
      `Recusada("taxa_celula")`); recusa não consome cota;
   5. rota pela porta de consulta (`DiretorioDeRotas.resolver`, só a cópia local da célula). Sem
      rota válida, `Preparado.conta` é a pseudo-conta da quarentena.
2. `gravar(tx, preparado)` na transação que o `bootstrap/` abriu com `preparado.conta`:
   - rota conhecida: registra `(namespace autenticado, id_evento)` em `core.entrada_evento`
     (deduplicação durável, nunca pelo id da Meta lido do corpo, ADR-96) e chama
     `entregar(tx, EventoAdmitido)`; repetido dá `Duplicada` sem `entregar`;
   - conta desconhecida: trava consultiva da quarentena, deduplicação, backlog por origem e por
     célula (`Recusada("backlog_origem" | "backlog_celula")`, devolvendo a cota), e grava o corpo
     cifrado pela `CifraDaQuarentena` com `expira_em = recebido_em + retencao`.
3. Só `Admitida`, `Duplicada` e `EmQuarentena` têm `ack=True`; o `bootstrap/` responde 200 só
   depois do commit. `Recusada` tem `ack=False`: nada persistiu e a resposta é o erro do contrato,
   nunca 200 (ADR-71).

A `api` nunca abre, confirma nem desfaz transação (ADR-82) e nunca loga. O que a operação precisa
sai por `drenar_alertas()`: um `AlertaAgregado(motivo, celula, origem, quantidade)` por
`(motivo, origem)`, sem corpo, credencial nem id de evento; `origem` é `None` nos motivos de célula e
nos anteriores à autenticação. O motivo `quarentena` sinaliza cliente sem resposta (critério 6) e
`descarte`, item vencido. O dicionário de alertas guarda até 1024 chaves; o excedente agrega sem
origem.

## Quarentena (ADR-57)

- Mora no schema `core`, sob a pseudo-conta reservada `quarentena-<celula>`
  (`Entrada.conta_da_quarentena`), com a RLS por conta de sempre. A célula precisa caber no formato
  da conta (`[a-z0-9-]`, até 53). Nenhuma rota leva a ela: o diretório recusa vincular conta com o
  prefixo `quarentena-`, rota recebida para conta reservada vai para a quarentena, e o banco recusa
  o prefixo trocado nos dois sentidos.
- O conteúdo cifrado leva a origem e o id do evento junto do corpo: um cifrado copiado para outra
  linha levanta `ConteudoDivergente` no reprocesso.
- Reprocesso (job do operador): `listar_quarentena(tx, origem)` na transação da pseudo-conta;
  `preparar_reprocesso(item)` decifra e resolve a rota (`None` se segue desconhecida); `gravar` na
  transação da conta, pela admissão normal (sem a taxa da borda), com `recebido_em` da primeira
  chegada e `atrasado` se passou do `frescor`; só então `apagar_da_quarentena(tx, item)` em outra
  transação. Queda entre as duas etapas não duplica: o reprocesso seguinte dá `Duplicada`.
- `descartar_vencidas(tx, *, lote=1000)` apaga, em lotes, o que tem `expira_em <= agora` e grava
  `core.entrada_quarentena_descarte` sem conteúdo; repetir não duplica o registro.
- Cifra: `CifraDaQuarentena` é injetada. Em produção, `CifraDaQuarentenaPorChave(chave, celula=...)`
  usa a cifra de `core/base` com a chave da pseudo-conta (`chave_da_conta(cofre, mestra,
  conta_da_quarentena(celula))`); chave de outra conta levanta `ChaveDeOutraConta`. O corpo
  decifrado segue para `entregar`, que recifra com a chave da conta (C0.6).

## Tabelas (`migrations/core/202612091100_claude_entrada_quarentena.sql`)

| Tabela | Colunas | Observação |
| --- | --- | --- |
| `core.entrada_evento` | `tenant_id`, `id`, `namespace`, `conexao`, `id_evento`, `recebido_em`, `admitido_em` | Único por `(tenant_id, namespace, id_evento)`; conta real, nunca `quarentena-` |
| `core.entrada_quarentena` | `tenant_id`, `id`, `namespace`, `conexao`, `id_evento`, `conteudo_cifrado` (`pessoal`), `recebido_em`, `expira_em` | Só `quarentena-*`; único por `(tenant_id, namespace, id_evento)` |
| `core.entrada_quarentena_descarte` | `tenant_id`, `id`, `namespace`, `conexao`, `id_evento`, `recebido_em`, `descartado_em` | Sem conteúdo; único por `(tenant_id, namespace, id_evento, recebido_em)` |

Todas com chave `(tenant_id, id)` UUIDv7, RLS forçada com a política de `core/base`, classe em cada
coluna e origem com `COLLATE "C"`.

## Pendências

- Retenção de `core.entrada_evento` e de `core.entrada_quarentena_descarte`: crescem sem limpeza
  até a tarefa de retenção por conta e classe (ADR-49).
- Número de cartão no corpo em quarentena (ADR-95): hoje fica cifrado, com prazo e descarte sem
  conteúdo; decisão aberta com a pessoa que orienta o projeto (decisão 4 do cartão C0.4c).
- Leitura da quarentena só pelo operador, com auditoria (ADR-57): a autorização e a trilha entram
  com o ponto de entrada do operador no `bootstrap/`.
- As cotas ficam em memória por processo: com vários processos na célula, o limite efetivo é por
  processo até haver cota compartilhada.
