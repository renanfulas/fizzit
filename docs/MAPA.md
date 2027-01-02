# Mapa do Fizzit

O que existe hoje no repositório e onde encontrar cada coisa. É o primeiro doc a ler e o último a
atualizar antes de abrir um PR.

Este mapa tem duas partes:

- **Blocos gerados** (entre os marcadores `gerado:inicio` e `gerado:fim`): saem do código. Não edite à
  mão; rode `python scripts/check_docs.py --write`. O CI reprova o PR se eles não baterem com o código.
- **Texto escrito à mão**: o que o código não diz sozinho (fase atual, o que está pronto, o que vem a
  seguir). Quem muda o estado do projeto atualiza este texto no mesmo PR.

## Os docs mestres

| Pergunta | Doc |
| --- | --- |
| O que existe hoje e onde fica? | Este mapa |
| Por que é assim? | [`decisoes.md`](decisoes.md) |
| Como funciona e onde cada mudança entra? | [`arquitetura/README.md`](arquitetura/README.md) |

Os demais docs detalham um assunto e apontam para estes três: regras de trabalho em
[`AGENTS.md`](../AGENTS.md), divisão por fase em [`equipes/divisao-por-fase.md`](equipes/divisao-por-fase.md),
protocolo entre equipes em [`equipes/protocolo.md`](equipes/protocolo.md) e o resumo público do plano em
[`plano.md`](plano.md).

## Fase atual

**F0 a F2 em construção ao mesmo tempo** (estado de 2026-12-29). A F0 e a F1 têm código na `main`, a
F2 começou pelos contratos e por um conector de Pix, e a F3 tem só o contrato. Nenhum cliente real
está ligado e nada foi ensaiado com um número de WhatsApp de verdade: o ensaio na sandbox (P0.2)
continua aberto, e construir uma fase não é ligá-la (ADR-119, abaixo).

A fonte do estado de cada tarefa é o registro
[`equipes/estado-tarefas.yaml`](equipes/estado-tarefas.yaml), lido por
`python scripts/contexto.py --situacao <ID>`. O comando verifica as dependências para executar o
cartão. Cada equipe registra suas entregas com evidências. Tarefa construída só em
parte, como a C2.6 e a C2.7, fica sem registro. O quadro está em
[`equipes/divisao-por-fase.md`](equipes/divisao-por-fase.md) e a sincronia entre as equipes no issue #16.

**Integrado na `main`:**

- Contratos: canal (`ChannelTransport` v1, C0.2), referência da conversa para envio/reconciliação
  (ADR-108, PR #139), domínio base (C0.10), privacidade com índice cego
  e redação de cartão por bandeira (C0.16, C0.17), rotas (C0.18), interpretador de eventos e
  reconciliação de envio por leitura.
- Contratos da F1: catálogo, com fonte, publicação e consulta em portas separadas (C1.1, ADR-120).
  O core publica, volta e consulta por versão, em [`core/catalogo`](../core/catalogo/README.md)
  (C1.5). O `bootstrap/` lê a planilha de cada loja configurada e publica o que mudou
  (ADR-132, [`bootstrap/README.md`](../bootstrap/README.md)); o copiloto o consulta no canal ligado (C1.9).
  Proposta, tools, informações aprovadas, provedor de modelo e pack (C1.2, ADR-121). Há
  implementação no pack (abaixo) e no agente do core.
  Fatos de medição do copiloto, sem dado pessoal (C1.4, ADR-76), e nota
  privada ao atendente, em porta separada do canal (C1.3, ADR-125), implementada no conector do
  Chatwoot (X1.3) e ligada ao atendimento (C1.9).
- Conector de planilha ([`connectors/google_sheets/`](../connectors/google_sheets/README.md), X1.1): lê o
  catálogo de uma loja e entrega a carga inteira ou a recusa inteira. Testado só com respostas
  sintéticas; ligado no `bootstrap/` e ensaiado lá com uma planilha de teste no Google, de itens
  fictícios.
- Conector do Claude ([`connectors/anthropic/`](../connectors/anthropic/README.md)): implementa o
  provedor de modelo (C1.2). Ensaiado com o modelo real e falas fictícias; o `bootstrap/` o
  monta para o canal com copiloto (C1.9).
- Configuração do copiloto versionada, que só vale publicada depois de evals e simulação aprovadas,
  em [`core/configuracao`](../core/configuracao/README.md), e registro de decisão cifrado e com
  retenção, em [`core/kernel`](../core/kernel/README.md) (C1.6). Quem roda as verificações e publica é
  o `publicar-copiloto` (ADR-139).
- Limpeza do que passou do prazo na entrada, no registro de decisão e no texto das respostas, de hora
  em hora, com alerta de atraso (#230, ADR-129, ADR-130). Os prazos padrão esperam confirmação antes do primeiro cliente real.
- Agente do copiloto, com teto, prazo e disjuntor, em [`core/agente`](../core/agente/README.md), e o
  turno em três etapas com revalidação antes de gravar, em `core/conversas` e
  `bootstrap/atendimento/copiloto.py` (C1.7). Testado com modelo e pack falsos. O grupo sem
  sugestão, sorteado e gravado por conversa, e a nota privada como efeito próprio da outbox estão em
  `core/conversas` e `core/envio` (C1.10). A C1.9 ligou tudo ao atendimento: a sugestão sai como
  nota privada, sem resposta automática, e nota que sair pública para o canal
  ([`bootstrap/`](../bootstrap/README.md)). Esse caminho já foi ensaiado num Chatwoot de teste, com o
  modelo real e dados fictícios (PR #283). Vários clientes da mesma conta são atendidos ao mesmo
  tempo, até um teto (ADR-134). O `servir` o liga nos canais com
  `copiloto` no arquivo de contas.
  `publicar-copiloto` roda os evals com o modelo da candidata, mostra uma simulação que uma pessoa
  aprova no terminal e só então publica (ADR-139). Faltam o comando que cria o crachá do bot e o
  teto de gasto por conta.
- Áudio do cliente em texto (C1.8, ADR-138): [`core/midia`](../core/midia/README.md) e o turno em
  `core/conversas` e `bootstrap/` baixam e transcrevem fora de transação, com prazo, sem guardar o
  arquivo; falha chama o atendente. Conectores: transcrição em
  [`connectors/openai/`](../connectors/openai/README.md) e download do anexo no do Chatwoot (este
  visto no Chatwoot local). Liga com o bloco `copiloto.transcricao` do arquivo de contas; sem ele, o
  áudio vai ao atendente. Falta o ensaio com transcrição e WhatsApp de verdade.
- Medição do copiloto (X1.4): registro dos fatos no schema `learning` e métricas com denominador em
  [`../learning/medicao/`](../learning/medicao/README.md), alimentados pela ligação da C1.9.
- Contratos da F2: pedido, com preço decomposto, revisão, comandos e consulta (C2.1, ADR-122);
  pagamento, com cobrança, estorno, consulta e aviso (C2.2, ADR-123). O estoque por
  local e a reserva ligada à revisão estão em [`core/recursos`](../core/recursos/README.md) (C2.3),
  e o pedido, da revisão ao preparo, em [`core/kernel`](../core/kernel/README.md) (C2.4). Cobrança,
  conferência com o provedor e estorno estão em
  [`core/pagamentos`](../core/pagamentos/README.md) (C2.5). Ninguém os chama ainda: falta a ligação no
  `bootstrap/` (C2.8).
- Conector do Mercado Pago ([`connectors/mercadopago/`](../connectors/mercadopago/README.md), X2.1 e
  X2.5): cobrança Pix, consulta, aviso, recusa neutra de e-mail inválido e listagem paginada por
  período, com falha explícita quando incompleta. Nada foi conferido em sandbox, e o `bootstrap/` não o liga.
- Contrato da F3: entrega, neutro, com cotação, despacho, consulta e aviso (C3.1, ADR-124). O
  provedor não foi escolhido, e nada o implementa ainda.
- Decisão da F2: o cliente confirma e paga por um link com a página da loja, primeiro com Pix (ADR-136).
  O provedor padrão é o Mercado Pago; cada empresa pode trocar por configuração (ADR-137).
  O contrato já descreve o que o link pede (C2.9). O link, a tabela da página e a execução da
  confirmação estão em [`core/kernel`](../core/kernel/README.md) (C2.10), sem ligação. A página pública
  roda em processo próprio, com papel restrito no banco e só em desenvolvimento
  ([`bootstrap/`](../bootstrap/README.md), C2.11). A ligação (C2.8) e, para publicar, o endereço público
  e o ensaio de ataque ainda faltam; X2.5 ajusta o conector sem ligá-lo.
- Core: organização com RLS forçada e `SET LOCAL` (C0.4a), cifra por conta, índice cego e
  credencial no escopo dono (C0.4b), diretório de rotas e quarentena cifrada em `controle/` e
  `core/entrada` (C0.4c), operações, outbox e despacho por classe com alerta durável (C0.4d),
  entrada durável, worker por conversa e controle bot/humano (C0.6, com a ADR-100), observabilidade
  mínima com OpenTelemetry (C0.7a), o divisor de texto trazido do projeto base (C0.1b) e a trava que
  impede texto livre em log, trace e erro (C0.22; o saneador de texto saiu pela ADR-112), entrada por
  leitura com varredura e marca durável (C0.20), resposta que só sai se a conversa não mudou (C0.21),
  cartão achado com CVV ou validade colados (C0.23), sem confundir cadastro com pontuação
  (ADR-114), e o aviso ao cliente que manda cartão (#116).
- Equipe Codex: spike e ambiente do Chatwoot (X0.1, X0.2), kit de contrato (X0.3 a X0.3d, PRs #128
  e #168), levantamento de canais (X0.5) e transporte Chatwoot (X0.4, #146), com aviso
  autenticado, leitura de conversas, consulta do nome da caixa e conferência antes do envio (X0.7).
  O kit inclui os casos de catálogo e nota da F1 (X1.5). Os testes de conector usam respostas
  sintéticas desde a remoção do cassete HTTP pela ADR-112 (X0.8).
- CI: todas as verificações da tabela abaixo bloqueiam desde a R2 (ADR-87 cumprida).

**Conversa ligada (C0.9):** `bootstrap/atendimento` liga o Chatwoot à entrada por leitura e à
outbox, com aviso, varredura, turno, envio e alertas. No canal sem `copiloto`, responde um texto fixo
montado pelo servidor; no canal com ele, a sugestão fica em nota privada. Quem manda número de cartão
recebe o aviso nos dois (ADR-103). Roda só em ambiente de desenvolvimento ([`../bootstrap/README.md`](../bootstrap/README.md)).

**Dados fictícios (C0.12):** `fizzit demo` cria uma conta de demonstração com empresas, marcas, lojas
e contatos inventados, sem conversas ([`../bootstrap/README.md`](../bootstrap/README.md)).

**Atendente humano (C0.24 e X0.9, ADR-115):** quem responde pelo Chatwoot assume a conversa, e o bot se
cala nela até uma pessoa encerrar o atendimento. O conector informa o encerramento só quando o registro
de "resolvida" traz o nome de uma pessoa da conta. Cada mensagem dele e cada encerramento valem uma vez:
se quem resolveu é removido ou renomeado depois, a conversa não volta ao atendente.

**Envio escalado (#137, ADR-131):** a mensagem que o sistema desistiu de enviar sozinho espera o
gerente, que a reenvia ou descarta por [`bootstrap/escalados.py`](../bootstrap/README.md), com
auditoria. Ainda não há tela nem comando para isso.

**Evals de integridade (E3):** `evals/core/test_integridade_da_conversa.py` roda essa conversa contra
Postgres, com o Chatwoot simulado, e a quebra em cada etapa: aviso repetido ou perdido, processos em
paralelo, queda, atraso, humano, cliente, tempo esgotado e duas contas. Todos os casos passam, sem
falha conhecida.

**Pack restaurante v0 (X1.2):** [`../packs/restaurante/`](../packs/restaurante/README.md) transforma a
proposta em texto para o atendente, com preço e disponibilidade do catálogo e o texto aprovado pela
loja; ambiguidade vira pergunta e o que falta vai a uma pessoa. Os evals em `evals/packs/restaurante/`
usam proposta gravada. O `servir` o monta para o canal com copiloto (C1.9), e ele não cria pedido.
A seleção dos itens e o resumo da revisão do pedido (X2.3) estão prontos no pack, sem quem os chame.
O catálogo de templates de serviço da equipe, do cliente e do titular da conta (X2.4, PR #300 integrado) também está no
pack, com campos semânticos e ações declaradas. O contrato `Template` já leva os botões, e
`tests/test_templates_da_equipe.py` passa os templates de equipe do pack pelo validador do core. O
envio, os nomes aprovados no provedor e um canal que declare botões de template ainda não existem.

O lembrete de aceite mostra itens e total. O template do Pix explica como copiar o código.
Os avisos de solicitação e confirmação do estorno automático (ADR-63) informam o cliente e o
titular sobre o motivo. Na cobrança duplicada, o aviso de confirmação fala apenas da cobrança
devolvida. No pagamento tardio sem recurso, informa que o pedido continua encerrado. O
titular vê também a loja. Quando a conciliação confirma a devolução integral de uma cobrança,
o aviso ao cliente se limita a essa cobrança e orienta a consultar a loja sobre o pedido.
A montagem, o envio e os alertas por divergência dependem da C2.8.

**Ensaio local com telas** (ADR-135): loja do cliente, gerente, estoque, campanha e relatório em
[`../evals/packs/`](../evals/packs/README.md), para demonstração com dados fictícios. É protótipo
descartável: não é console nem pedido de verdade, e nada de produção importa dele.

**Evals do copiloto (E1.1):** `evals/core/test_candidata_do_copiloto.py` passa os casos de
`evals/core/casos_do_copiloto.json` pelo agente e reprova a candidata (modelo, instruções e pack) que
inventa preço, prazo ou compromisso, ou que obedece a uma injeção digitada ou transcrita. As
respostas do modelo foram escritas à mão. O motor mora em `bootstrap/atendimento/avaliacao.py`, e
`publicar-copiloto` o roda com o modelo da candidata e grava o veredito na configuração. Um ensaio
com modelo real foi feito fora do CI, quando o copiloto foi ligado (PR #283). O áudio tem casos em
`evals/core/test_audio_do_cliente.py`, com transcrição de roteiro. Faltam a transcrição de verdade
(C1.8) e os casos do pack real (X1.2).

**O que ainda não existe:** pedido pela conversa, cobrança ligada e entrega; cofre de chaves de
produção; e nenhum cliente real é ligado. A recusa do WhatsApp depois do recibo já vira alerta: o core relê o status de
cada resposta enviada (ADR-116, #204), com os dois limites que o ensaio com WhatsApp (P0.2) revê. As ondas 1 e 2
estão fechadas (R3 concluída em 2026-12-15, depois da correção do scanner no #74 e da revalidação
Codex da X0.3b); o próximo passo é o ensaio com WhatsApp (P0.2, [roteiro](equipes/ensaio-audio-e-whatsapp.md)).
A entrada do Chatwoot é por aviso e leitura (ADR-110), na ordem de
[`equipes/plano-f0-entrada-por-leitura.md`](equipes/plano-f0-entrada-por-leitura.md).
O mesmo plano diz o que cada gate técnico (#46, #70 e #88) ainda bloqueia (detalhe na
seção "Antes de ligar a entrada no `bootstrap/`" de
[`../core/entrada/README.md`](../core/entrada/README.md)). Os ensaios com a Meta, a X0.6 e
a C0.15 esperam a sandbox (P0.2); a C0.15 também espera a aprovação de Tech Provider, porque o número
da loja piloto entra por coexistência (ADR-107). As decisões da D3 estão nas ADR-101 a ADR-106.
A C0.7b, a C0.11 e a C0.12 estão concluídas. A X0.4 entrou pelo PR #146, usando o contrato da ADR-108
(a reconciliação lê pela conversa do envio), e o marcador saiu do `source_id`, que impedia a entrega (#194);
a prova com WhatsApp de teste de que a resposta chega e o marcador fica depende da P0.2. O id da conversa recusa forma de dado pessoal (ADR-117). O Chatwoot não publica atraso máximo; v4.17.1 agenda um job e o atraso de anexos de 2 s
não é um limite superior. A C0.8 está parcial:
código, testes e runbook do restore entregues, e RPO, RTO e ensaio de PITR esperam a instância gerenciada
da ADR-101.

**F1 a F3 (ADR-119, 2026-12-24):** quem orienta mandou construir as três fases antes dos gates, com a
equipe Claude cobrindo a Codex. Há planos, prompts e cartões (`python scripts/contexto.py --listar`)
para [F1](equipes/plano-f1-corda.md), [F2](equipes/plano-f2-corda.md) e
[F3](equipes/plano-f3-corda.md). Construir não é ligar: cliente, modelo, cobrança e despacho reais
continuam dependendo dos gates. A equipe Codex registrou as entregas técnicas X1.1 a X1.5,
X2.1 a X2.5 e X3.1. A C2.9 foi publicada para a X2.5 no PR #351; o ajuste do conector continua sem
ligação no `bootstrap/`. A X3.2 depende da escolha do provedor em uma ADR
e do registro da C3.1.
Há dois levantamentos só de documentação pública, sem cadastro nem ensaio:
[entrega com Uber Direct e iFood](spikes/entrega.md) (X3.1) e [geocoding](spikes/geocoding.md)
(X2.2). O provedor de entrega e a forma de definir a zona são perguntas em aberto para quem orienta.

**Onde está o resto:**

- System design, regras que não se quebram e pontos em aberto: [`arquitetura/README.md`](arquitetura/README.md).
- Metas, campos de medição pendentes e gates do piloto:
  [`equipes/criterios-piloto.md`](equipes/criterios-piloto.md). Meta documentada não é medição feita.
- Pausar item pela conversa do gerente (ADR-128 e ADR-143), com a primeira etapa nos cartões C2.13 a
  C2.15 e X2.6: o contrato (C2.13, ADR-145) e o core (C2.14, em `core/catalogo`) estão prontos,
  sem pack nem montagem:
  [`equipes/proposta-pausa-nos-apps.md`](equipes/proposta-pausa-nos-apps.md).
- Prompts e ordem das ondas da F0 (entrada do gerador de contexto):
  [`equipes/plano-f0-corda.md`](equipes/plano-f0-corda.md) e
  [`equipes/plano-f0-onda3.md`](equipes/plano-f0-onda3.md), com o complemento
  [`equipes/plano-f0-entrada-por-leitura.md`](equipes/plano-f0-entrada-por-leitura.md).
- Preparação da F1: [`equipes/plano-f1-corda.md`](equipes/plano-f1-corda.md), com o
  [procedimento de passagem](equipes/pedidos-claude-fechamento-f0.md) e a
  [revisão do ritmo](equipes/revisao-ritmo-f1.md). O que esperava o gate da F0 para ser construído já
  não espera (ADR-119).
- Registro anterior ao plano da F2 (vale o plano acima):
  [`.codex/PLANO_F2_CANDIDATO.md`](../.codex/PLANO_F2_CANDIDATO.md) e o prompt
  [`.codex/PROMPT_PLANEJAMENTO_F2.md`](../.codex/PROMPT_PLANEJAMENTO_F2.md).
- Registros históricos (correção de arquitetura e higiene anteriores ao primeiro commit, kit de
  partida): [`equipes/arquivo/`](equipes/arquivo/README.md).

O core tem os 17 módulos da ADR-78. A ordem das camadas está no contrato do `import-linter`, e
`tests/test_core_modulos.py` barra pasta não declarada, importação fora da `api`, domínio com
dependência de infraestrutura e tabela sem dono. O que cada módulo já faz está no README dele.

## Pastas de código

<!-- gerado:inicio modulos -->
| Pasta | Equipe dona | Arquivos Python | Regras da pasta |
| --- | --- | --- | --- |
| `contracts/` | claude | 100 | `AGENTS.md` |
| `core/` | claude | 248 | `AGENTS.md` |
| `controle/` | claude | 7 | `AGENTS.md` |
| `bootstrap/` | claude | 64 | — |
| `cli/` | claude | 1 | — |
| `connectors/` | codex | 52 | `AGENTS.md` |
| `packs/` | codex | 6 | `AGENTS.md` |
| `learning/` | codex | 5 | `AGENTS.md` |
<!-- gerado:fim modulos -->

## Conectores e packs

<!-- gerado:inicio plugins -->
- Conectores: `anthropic`, `chatwoot`, `google_sheets`, `mercadopago`, `openai`
- Packs: `restaurante`
<!-- gerado:fim plugins -->

## Contratos publicados

O histórico de cada contrato fica em [`contracts/CHANGELOG.md`](../contracts/CHANGELOG.md).

<!-- gerado:inicio contratos -->
- `contracts/canal.py`
- `contracts/catalogo.py`
- `contracts/classificacao.py`
- `contracts/conta.py`
- `contracts/dinheiro.py`
- `contracts/disponibilidade.py`
- `contracts/entrega.py`
- `contracts/esquema_json.py`
- `contracts/ferramentas.py`
- `contracts/informacoes.py`
- `contracts/interpretacao.py`
- `contracts/leitura.py`
- `contracts/medicao.py`
- `contracts/midia.py`
- `contracts/modelo.py`
- `contracts/nota.py`
- `contracts/pack.py`
- `contracts/pagador.py`
- `contracts/pagamento.py`
- `contracts/pedido.py`
- `contracts/privacidade.py`
- `contracts/proposta.py`
- `contracts/provedor.py`
- `contracts/provedor_de_modelo.py`
- `contracts/reconciliacao.py`
- `contracts/rotas.py`
- `contracts/status_de_entrega.py`
- `contracts/transcricao.py`
<!-- gerado:fim contratos -->

## Migrations

<!-- gerado:inicio migracoes -->
- `migrations/core/202612081000_claude_base_conta_atual.sql`
- `migrations/core/202612081010_claude_organizacao.sql`
- `migrations/core/202612081020_claude_organizacao_formato_conta.sql`
- `migrations/core/202612091000_claude_organizacao_credencial.sql`
- `migrations/core/202612091010_claude_contatos.sql`
- `migrations/core/202612091020_claude_organizacao_credencial_pagamento.sql`
- `migrations/core/202612091100_claude_entrada_quarentena.sql`
- `migrations/core/202612101000_claude_efeitos_outbox.sql`
- `migrations/core/202612101200_claude_entrada_envelope.sql`
- `migrations/core/202612101210_claude_conversas_turno.sql`
- `migrations/core/202612101220_claude_envio_controle.sql`
- `migrations/core/202612101330_claude_efeitos_alerta.sql`
- `migrations/core/202612101400_claude_entrada_id_evento_cifrado.sql`
- `migrations/core/202612101410_claude_entrada_envelope_ilegivel.sql`
- `migrations/core/202612101420_claude_conversas_tentativas.sql`
- `migrations/core/202612101430_claude_entrada_envelope_falhas.sql`
- `migrations/core/202612111000_claude_efeitos_id_externo_interna.sql`
- `migrations/core/202612111010_claude_entrada_quarentena_da_conta.sql`
- `migrations/core/202612121000_claude_entrada_resumo_com_chave.sql`
- `migrations/core/202612131000_claude_autorizacao.sql`
- `migrations/core/202612131000_claude_observabilidade_traceparent.sql`
- `migrations/core/202612221000_claude_entrada_leitura.sql`
- `migrations/core/202612221300_claude_entrada_releitura.sql`
- `migrations/core/202612221310_claude_conversas_refeitas.sql`
- `migrations/core/202612221320_claude_efeitos_agregado_em_aberto.sql`
- `migrations/core/202612232200_claude_entrada_atendente.sql`
- `migrations/core/202612240000_claude_efeitos_status_de_entrega.sql`
- `migrations/core/202612240600_claude_efeitos_sem_vaga.sql`
- `migrations/core/202612241200_claude_efeitos_marca.sql`
- `migrations/core/202612241500_claude_catalogo.sql`
- `migrations/core/202612241600_claude_configuracao.sql`
- `migrations/core/202612241610_claude_kernel_decisao.sql`
- `migrations/core/202612242000_claude_base_formato_do_id_de_conta.sql`
- `migrations/core/202612242200_claude_autorizacao_acao.sql`
- `migrations/core/202612242300_claude_entrada_relogio_por_canal.sql`
- `migrations/core/202612250100_claude_efeitos_restauracao.sql`
- `migrations/core/202612250200_claude_entrada_retencao.sql`
- `migrations/core/202612251500_claude_configuracao_identificadores.sql`
- `migrations/core/202612251700_claude_entrada_registro_do_atendente.sql`
- `migrations/core/202612251800_claude_efeitos_retencao_da_carga.sql`
- `migrations/core/202612252200_claude_autorizacao_envio_escalado.sql`
- `migrations/core/202612252210_claude_efeitos_saida_incerta.sql`
- `migrations/core/202612252300_claude_catalogo_resumo.sql`
- `migrations/core/202612252350_claude_conversas_grupo.sql`
- `migrations/core/202612260100_claude_recursos.sql`
- `migrations/core/202612260400_claude_entrada_escolha.sql`
- `migrations/core/202612291200_claude_kernel_pedido.sql`
- `migrations/core/202612291300_claude_pagamentos.sql`
- `migrations/core/202612291310_claude_efeitos_pendencia_da_restauracao.sql`
- `migrations/core/202612301100_claude_organizacao_nome_cadastral.sql`
- `migrations/core/202612301200_claude_kernel_link.sql`
- `migrations/core/202701020000_claude_catalogo_pausa.sql`
- `migrations/core/202701020010_claude_autorizacao_disponibilidade.sql`
- `migrations/learning/202612241400_codex_learning_medicao.sql`
- `migrations/learning/202612242310_codex_learning_formato_do_id.sql`
- `migrations/learning/202612251600_codex_learning_versoes_dos_fatos.sql`
<!-- gerado:fim migracoes -->

## Decisões

<!-- gerado:inicio decisoes -->
- Total: 146 decisões em [`docs/decisoes.md`](decisoes.md); a mais recente é a ADR-146.
- Ainda propostas: ADR-30.
<!-- gerado:fim decisoes -->

## Verificações que o CI roda

Desde a R2 (ADR-87 cumprida), todas as verificações abaixo rodam sempre: a lista de adiados em
`tests/conftest.py` está vazia e `pytest` sem variável roda tudo.

| Verificação | Onde | Estado |
| --- | --- | --- |
| Lint, formatação e tipos | `ruff check`, `ruff format --check` e `mypy` | Ativa |
| Telas dos ensaios (`*.test.js`, `.cjs` e `.mjs`) | `node --test` no workflow `ci`, Node 24, e `tests/test_ci_node.py` | Ativa |
| Nenhum dado sensível ou nome real | `tests/test_sem_dados_sensiveis.py` | Ativa |
| Artefatos locais, arquivos forçados no Git e marcadores de merge | `tests/test_repository_hygiene.py` | Ativa |
| Donos de pasta | `scripts/check_ownership.py` e `tests/test_ownership.py` | Ativa |
| Fronteiras de importação | `lint-imports` (configurado no `pyproject.toml`) | Ativa |
| Coleta de todas as áreas e independência entre plugins | `tests/test_architecture_guards.py` | Ativa |
| Módulos e camadas do core, `api` pública, domínio puro e dono de tabela | contrato de camadas no `pyproject.toml` e `tests/test_core_modulos.py` | Ativa |
| Conteúdo e metadados do wheel real, construído sem rede nos testes | `tests/test_distribution.py` | Ativa |
| Core sem nome de segmento | `tests/test_core_neutrality.py` | Ativa |
| Produção e `scripts/` não importam o ensaio de `evals/` (análise estática, ADR-135) | `tests/test_ensaio_isolado.py` | Ativa |
| Docs acompanham o código; ADR citada e link relativo não percorrem as worktrees locais em `.claude/worktrees/` e `.codex/worktrees/` | `scripts/check_docs.py` e `tests/test_docs.py` | Ativa |
| Guia de arquitetura com seções, decisões, diagramas e módulos válidos | `tests/test_arquitetura.py` | Ativa |
| Cartões de tarefa válidos (o prompt aponta para uma seção com conteúdo) e pacotes de contexto dentro do orçamento | `scripts/contexto.py --verificar` e `tests/test_contexto.py` | Ativa |
| Título do PR cita a tarefa ou declara `sem-tarefa` | `scripts/check_pr_titulo.py` (workflow `pr-titulo`) e `tests/test_pr_titulo.py` | Ativa |
