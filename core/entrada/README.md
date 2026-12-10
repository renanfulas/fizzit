# core/entrada

Camada 5 do core (ADR-78): admissão de webhooks antes da conta, com limites, autenticação da
origem, deduplicação, roteamento pela cópia local dos vínculos e quarentena cifrada (ADR-57,
ADR-59, ADR-71, ADR-97). Regras gerais em [`core/AGENTS.md`](../AGENTS.md); cifra e sessão em
[`core/base/README.md`](../base/README.md). O envelope da conta, o worker do turno e a resposta 200
do ponto de entrada entram na C0.6.

## Fluxo (o `bootstrap/` faz o papel do ponto de entrada)

1. `preparar(requisicao)`, **sem transação**, nesta ordem:
   1. tamanho do corpo acima de `tamanho_maximo`, credencial acima de `MAXIMO_CREDENCIAL` (4096
      bytes), ou campo alegado acima do máximo (namespace 128, conexão e id do evento 256):
      `Recusada("tamanho")`, **antes** de autenticar;
   2. campo alegado fora do formato (`[A-Za-z0-9._:-]` no namespace, ASCII imprimível sem espaço
      nos outros): `Recusada("invalida")`;
   3. autenticação: o `Autenticador` devolve `EventoAutenticado(origem, id_evento)` exato, com
      `OrigemAutenticada` exata, ou nada vale (`Recusada("nao_autenticada")`, sem consultar o
      diretório e sem guardar nada); id do evento autenticado fora do formato dá
      `Recusada("invalida")`. Daqui em diante vale só o id **autenticado**, nunca o alegado na
      requisição (ver "Premissas do autenticador");
   4. cotas por origem autenticada e por célula, em janela fixa (`Recusada("taxa_origem")` ou
      `Recusada("taxa_celula")`); recusa não consome cota;
   5. rota pela porta de consulta (`DiretorioDeRotas.resolver`, só a cópia local da célula). Sem
      rota válida, `Preparado.conta` é a pseudo-conta da quarentena.
2. `gravar(tx, preparado)` na transação que o `bootstrap/` abriu com `preparado.conta`:
   - rota conhecida: confere que a conta é a da rota, registra `(namespace autenticado, id_evento
     autenticado)` em `core.entrada_evento` (deduplicação durável, nunca pelo id da Meta lido do
     corpo, ADR-96) e chama `entregar(tx, EventoAdmitido)`; repetido dá `Duplicada` sem
     `entregar`, e repetido com conteúdo diferente dá também o alerta `colisao`;
   - conta desconhecida: trava consultiva da quarentena, deduplicação, backlog por origem e por
     célula (`Recusada("backlog_origem" | "backlog_celula")`, devolvendo a cota), e grava o corpo
     cifrado pela `CifraDaQuarentena` com `expira_em = recebido_em + retencao`.
3. Só `Admitida`, `Duplicada` e `EmQuarentena` têm `ack=True`; o `bootstrap/` responde 200 só
   depois do commit. `Recusada` tem `ack=False`: nada persistiu e a resposta é o erro do contrato,
   nunca 200 (ADR-71).

## Premissas do autenticador

O `Autenticador` é injetado pelo `bootstrap/` (um por namespace). Ele garante:

- o `id_evento` que devolve está coberto pela credencial: entra no que a assinatura cobre, ou é
  lido do corpo assinado. Id alegado fora disso (cabeçalho solto, por exemplo) não pode voltar:
  quem repete uma requisição válida trocando o id admitiria o mesmo evento outra vez;
- o id do evento é único no namespace (o id da mensagem por instalação do Chatwoot, por exemplo;
  nunca o id original da Meta, ADR-96; a coluna ainda será cifrada como defesa em profundidade, ADR-98 e #54). A deduplicação é por `(namespace, id_evento)`; o mesmo par
  com conteúdo diferente (comparado pelo `resumo`, SHA-256 do corpo como recebido) não entra, recebe
  ACK e gera o alerta agregado `colisao`. Provedor que muda bytes do corpo no retry também gera
  `colisao`: o alerta é para investigar, o evento repetido nunca é admitido duas vezes.

## Alertas

A `api` nunca abre, confirma nem desfaz transação (ADR-82) e nunca loga. O que a operação precisa
sai por `drenar_alertas()`: um `AlertaAgregado(motivo, celula, origem, quantidade)` por
`(motivo, origem)`, sem corpo, credencial nem id de evento; `origem` é `None` nos motivos de célula e
nos anteriores à autenticação. O motivo `quarentena` sinaliza cliente sem resposta (critério 6) e
`descarte`, item vencido; `colisao`, mesmo `(namespace, id_evento)` com conteúdo diferente;
`conteudo_divergente`, cifrado da quarentena que não abre (`CifraIlegivel`) ou não é da linha
(`ConteudoDivergente`) no reprocesso. O dicionário de alertas guarda até 1024 chaves; o excedente agrega sem
origem.

## Quarentena (ADR-57, ADR-97)

- Código em `servicos/quarentena.py` (`Quarentena`), montada e chamada pela fachada `Entrada` de
  `servicos/admissao.py`; quem chama de fora usa só a `api`.
- Mora no schema `core`, sob a pseudo-conta reservada `quarentena-<celula>`
  (`Entrada.conta_da_quarentena`), com a RLS por conta de sempre. A célula precisa caber no formato
  da conta (`[a-z0-9-]`, até 53). Nenhuma rota leva a ela: o diretório recusa vincular conta com o
  prefixo `quarentena-`, rota recebida para conta reservada vai para a quarentena, e o banco recusa
  o prefixo trocado nos dois sentidos.
- O conteúdo cifrado leva a origem e o id do evento junto do corpo: um cifrado copiado para outra
  linha levanta `ConteudoDivergente` no reprocesso.
- Reprocesso (job do operador): `listar_quarentena(tx, origem)` na transação da pseudo-conta lista
  só o que ainda está no prazo (`expira_em > agora`), mesmo que o descarte não tenha rodado;
  `preparar_reprocesso(item)` decifra e resolve a rota (`None` se segue desconhecida ou se o item
  venceu); cifrado ilegível ou de outra linha levanta a exceção e anota `conteudo_divergente`;
  `gravar` confere o prazo de novo (`QuarentenaVencida`, nada gravado) e grava na
  transação da conta, pela admissão normal (sem a taxa da borda), com `recebido_em` da primeira
  chegada e `atrasado` se passou do `frescor`; só então `apagar_da_quarentena(tx, item)` em outra
  transação. Queda entre as duas etapas não duplica: o reprocesso seguinte dá `Duplicada`.
- `descartar_vencidas(tx, *, lote=1000)` apaga, em lotes, o que tem `expira_em <= agora` e grava
  `core.entrada_quarentena_descarte` sem conteúdo; repetir não duplica o registro.
- Número de cartão (ADR-95, ADR-97): o corpo fica cifrado com prazo curto e descarte sem conteúdo
  e **não** é redigido ao reprocessar. O pagamento previsto é página hospedada com Apple Pay ou
  Google Wallet (o cliente não digita cartão no chat); a redação de texto livre segue nos pontos de
  gravação do envelope, log e envio ao modelo, e o reprocesso passa pela admissão normal.
- Cifra: `CifraDaQuarentena` é injetada. Em produção, `CifraDaQuarentenaPorChave(chave, celula=...)`
  usa a cifra de `core/base` com a chave da pseudo-conta (`chave_da_conta(cofre, mestra,
  conta_da_quarentena(celula))`); chave de outra conta levanta `ChaveDeOutraConta`. O corpo
  decifrado segue para `entregar`, que recifra com a chave da conta (C0.6).

## Tabelas (`migrations/core/202612091100_claude_entrada_quarentena.sql`)

| Tabela | Colunas | Observação |
| --- | --- | --- |
| `core.entrada_evento` | `tenant_id`, `id`, `namespace`, `conexao`, `id_evento`, `resumo` (`pessoal`), `recebido_em`, `admitido_em` | Único por `(tenant_id, namespace, id_evento)`; conta real, nunca `quarentena-` |
| `core.entrada_quarentena` | `tenant_id`, `id`, `namespace`, `conexao`, `id_evento`, `conteudo_cifrado` (`pessoal`), `resumo` (`pessoal`), `recebido_em`, `expira_em` | Só `quarentena-*`; único por `(tenant_id, namespace, id_evento)` |
| `core.entrada_quarentena_descarte` | `tenant_id`, `id`, `namespace`, `conexao`, `id_evento`, `recebido_em`, `descartado_em` | Sem conteúdo; único por `(tenant_id, namespace, id_evento, recebido_em)` |

Todas com chave `(tenant_id, id)` UUIDv7, RLS forçada com a política de `core/base` e classe em cada
coluna. `namespace`, `conexao` e `id_evento` usam `COLLATE "C"` (teste de catálogo): a igualdade já
seria exata com qualquer colação determinística, que é o caso da colação do banco; o `"C"` fixa
também a ordem byte a byte nos índices, sem depender da colação do banco. `resumo` é o SHA-256 do
corpo, sem chave: classe `pessoal`, porque texto curto pode ser confirmado por tentativa.

## Antes de ligar a entrada no `bootstrap/` (issue #46, ADR-97)

- Cota e backlog por namespace, com orçamento separado da célula (hoje as cotas são por origem e
  por célula, em memória por processo: com vários processos, o limite efetivo é por processo).
- Descarte agendado (`descartar_vencidas` em job periódico); a leitura já ignora item vencido.
- Retenção ADR-49 de `core.entrada_evento` e de `core.entrada_quarentena_descarte`, que hoje
  crescem sem limpeza.
- Leitura da quarentena só pelo operador, com autorização e trilha de auditoria (ADR-57).
- Visão só de consulta das rotas montada no `bootstrap/` (a `Entrada` já embrulha e recusa
  objeto que cadastra vínculos).
- Teto HTTP de tamanho antes de ler o corpo (a `Entrada` só confere depois de recebido).
- `drenar_alertas` ligado a um destino de alerta (o motivo `quarentena` é cliente sem resposta,
  critério 6).
- Ponto de entrada do `bootstrap/` sem variáveis locais com corpo ou credencial no traceback.
- GRANTs mínimos do papel da aplicação nas tabelas `core.entrada_*`.
- Issue #54 concluído e teste do conector provando que o WAMID não vai a log nem a trace (ADR-98).

## Nota de gatilho

`servicos/` está dividido em `admissao.py` (autenticar, limitar, rotear, deduplicar, admitir; a
fachada `Entrada`) e `quarentena.py` (guardar, listar, preparar reprocesso, apagar, descartar),
dentro do módulo `entrada`. Dividir a quarentena em módulo próprio quando ela ganhar retenção e
leitura pelo operador, ou quando um arquivo de serviço passar de ~500 linhas, o que vier primeiro.
