# C.O.R.D.A. · Proposta candidata para F2

Versão 0.1 · preparação revisável; **não é cartão, autorização de execução ou decisão de arquitetura**.

## C · Contexto verificado

- Base examinada: `main@941e025` (2026-12-19), mais o estado atualizado do issue de sincronia #16 e dos issues/PRs relacionados.
- O mapa ainda descreve F0, onda 3. A X0.4 (#141 / PR #146) está aberta no head `edb6b09`, rebaseado sobre `main@941e025`. CI de qualidade passou (3953 testes, 4 avisos); o gate `aprovacao-presa-ao-commit` falha porque falta aprovação de segurança presa ao SHA. Revisão cruzada atual e OK humano continuam pendentes; P0.2 e medição do atraso máximo do Chatwoot continuam gates funcionais. Ausência de marcador não autoriza retry.
- X0.3c (#127/#128) está integrada no código. O PR #155 registra a conclusão canônica, rebaseado sobre `main@941e025`, head `8ffb6c8`; docs/contexto passaram, lint/tipos/fronteiras e aprovação presa ao commit passaram no CI, mas o job de testes da qualidade ainda está em execução. A revisão técnica Codex foi registrada em comentário; falta revisão cruzada formal e OK humano. Até o registro entrar em `main`, X0.3d (#157/#168) permanece bloqueada pelo semáforo.
- A PR #171 (C0.1b) está no head `917c73b` sobre a base antiga `3cfb225`; CI e gate de segurança passaram, e o revisor-seguranca aprovou esse SHA. A Codex reproduziu vazamento de `nonce` e `response` quando um nome de parâmetro Digest excede 64 caracteres; o achado técnico permanece sem correção. A revisão cruzada e o OK humano continuam pendentes antes da integração.
- O #170 foi integrado e depois revertido pelo #175, que reabre a lacuna de privacidade. A correção está proposta no #173, head `950593d` sobre `main@941e025`, com CI verde; a Codex revalidou os dois exemplos mínimos diretamente e registrou comentário no head atual. Falta aprovação formal de segurança presa ao SHA e OK humano. A issue #165 já foi fechada após o merge do #170; o follow-up #172 permanece aberto.
- X0.3e (#156/#164) está no PR #174, head `9147c33` sobre `main@941e025`, com CI verde (3942 testes, 2 avisos). A revisão Codex achou e corrigiu vazamento do corpo PEM; faltam aprovação formal de segurança presa ao SHA, revisão cruzada e OK humano. #156 e #164 permanecem abertas; #164 é acompanhamento independente, sem prazo.
- X0.6 (#118) continua bloqueada por P0.2. A C0.9 ainda não está integrada e os gates operacionais da entrada continuam distintos da X0.4.
- F1 está preparada em `docs/equipes/plano-f1-corda.md`, mas suas entregas e a observação F1b não estão concluídas. O Gate Piloto da F2 exige os gates anteriores.
- Não há cartões F2 (`X2.*`, `C2.*` ou outros) em `docs/equipes/tarefas/`. Não criei nem atribuí IDs nesta proposta.
- `contracts/dinheiro.py` publica `Money`; o inventário atual não contém contratos de pedido, pagamento ou geocoding. `core/pagamentos/api.py` e `core/catalogo/api.py` são interfaces públicas vazias. O exemplo `PaymentProvider` em `docs/equipes/protocolo.md` é ilustrativo de um pedido de contrato, não um contrato aceito.
- O roadmap cita Mercado Pago e geocoding. Não encontrei decisão publicada que escolha um provedor de pagamento ou de geocoding; a menção no roadmap não os aprova.
- Metas de carga, orçamento, prazo de aceite/reserva/Pix, custos humanos e RPO/RTO continuam pendentes nos critérios do piloto. Valores reais e credenciais devem ficar na instalação privada.

## O · Objetivo proposto

Preparar, depois dos gates F0 e F1, um primeiro fluxo pago em que o cliente confirma uma revisão vigente, a loja aceita essa mesma revisão, o kernel reserva dentro da validade, emite Pix pela conta da loja, confirma o pagamento por consulta confiável e só permite iniciar preparo por comando autenticado e idempotente. A proposta não habilita cobrança real nem antecipa decisão sobre provedor, política comercial ou contrato.

## R · Regras e riscos que bloqueiam

- O modelo propõe IDs e intenções; preço, disponibilidade, prazo, política e valores monetários vêm do servidor e das fontes publicadas.
- Cancelamento e admissão da cobrança disputam o estado vigente. Timeout ou resposta perdida permanecem desconhecidos até reconciliação da mesma operação; nunca se cria outra cobrança às cegas.
- Pagamento atrasado após cancelamento não reabre pedido nem libera preparo. Estorno segue a política e o teto vigentes; acima do limite, há exceção humana e alerta.
- Repetição da confirmação ou do comando de preparo retorna recibo e estado atuais sem repetir transição nem reviver autorização antiga.
- Comando no número do operador resolve conta por referência assinada e revalida identidade, crachá e escopo atuais. Link encaminhado não revela dados.
- Sem sandbox, perfil de carga, orçamento, RPO/RTO e ensaios aprovados, não há Pix real. Geocoding não pode transmitir endereço a provedor sem finalidade, escopo e proteção decididos.

## D · Dependências, donos candidatos e limites

| Recorte candidato | Dono candidato / pasta permitida | Pré-requisitos e decisões abertas | Aceite observável proposto | Bloqueia quando |
| --- | --- | --- | --- | --- |
| Portão de entrada F2 | Integrador; `docs/equipes/` e estado canônico | F0 concluída, F1a concluída e Gate Copiloto F1b aprovado; perfil do piloto, orçamento e RPO/RTO preenchidos; P0.2/C0.15 somente para os ensaios ou capacidades que dependam de Meta, número piloto ou Tech Provider | Registro de liberação com commit, evidências, responsáveis, metas e pendências, explicitando gates gerais e específicos de cada recorte | Qualquer gate geral sem evidência; gate externo específico bloqueia o recorte correspondente; campos pendentes não viram aprovação implícita |
| Contratos do pedido, revisão, reserva, aceite e transições | Claude · arquiteto-contratos/core; `contracts/`, depois `core/` | Fluxo e validade publicados pela operação; compatibilidade com ADR-67 a ADR-70 e ADR-90; dados e classes definidos | Modelos/Protocols versionados, exemplos e fakes; testes de revisão antiga, concorrência, expiração, aceite/rejeição e cancelamento | Contrato não publicado, decisão comercial em aberto ou dependência bloqueada |
| Contratos e operação de pagamento/reconciliação/compensação | Claude · arquiteto-contratos/core; `contracts/`, depois `core/pagamentos/` e `core/efeitos/` | Decidir provedor e titularidade da credencial; registrar criação, consulta, cancelamento, idempotência, resultado desconhecido, estorno e teto conforme ADR-25, ADR-50/51, ADR-63, ADR-67/68 | Uma operação conserva identidade; aviso é confirmado consultando o recurso; falha/repetição não duplica; compensação respeita precondições | Provedor ou contrato sem decisão; sandbox não disponível; sem prova de reconciliação |
| Spike comparativo do pagamento | Codex · `dev_conectores`; `docs/spikes/` | Apenas APIs públicas/documentação e sandbox autorizado; registrar evidência sem segredo ou dado real; comparar requisitos sem escolher fornecedor | Matriz factual de operações, webhooks, idempotência, reconciliação, sandbox, limites documentados e lacunas | Fonte não comprova comportamento; escolha depende da pessoa que orienta |
| Conector de pagamento selecionado | Codex · `dev_conectores`; `connectors/<provedor-decidido>/` | Contrato produtor integrado, provedor escolhido, credencial da loja no cofre, sandbox e limites; sem importar `core/` | Testes sem rede do contrato; ensaios sandbox de duplicidade, timeout, aviso fora de ordem, consulta e compensação; sem efeito real antes do Gate Piloto | Contrato, credencial, sandbox ou autorização ausente; resposta ambígua sem reconciliação |
| Necessidade e spike de geocoding | Integrador decide necessidade; Codex · `dev_conectores`; `docs/spikes/` | Confirmar consumidor e finalidade; comparar provedores sem decidir; avaliar dado de endereço, transferência, retenção, cache, taxa, disponibilidade e custo | Evidência pública e protótipo documental sem endereço real; declarar “não verificado” onde não houver prova | Sem demanda/consumidor ou sem decisão de privacidade e provedor |
| Conector de geocoding, se aprovado | Codex · `dev_conectores`; `connectors/<provedor-decidido>/` | Contrato publicado, provedor e finalidade aprovados, política de dado e orçamento; fallback quando indisponível | Casos sem rede e sandbox do provedor; limites, cache e erros tratados conforme contrato, sem gravar endereço em log | Contrato/decisão ausente; dado transferido sem autorização; fallback não definido |
| Ações, jornada e capacidades do restaurante | Claude · kernel; Codex · `packs/restaurante/` e `evals/packs/` | Pack F1 publicado; contratos de ação aceitos; sem regra comercial no conector ou `if pack` no core | Evals para pedido ambíguo, item indisponível, pausa, revisão obsoleta, aceite tardio, preço inventado e handoff; servidor compõe dados comerciais | Pack ou contrato F1 ausente; modelo pode escrever política/valor; gate humano incompleto |
| Casos de contrato e ensaio ponta a ponta | Claude · evals/core; Codex · `connectors/_testing/` e testes de conector/pack | Contratos versionados; combinar dono dos arquivos; ambientes sandbox autorizados e dados fictícios no repositório | Duplicidade, concorrência, queda antes/depois da chamada, timeout, atraso, cancelamento, evento fora de ordem, isolamento, handoff e recuperação; carga conforme perfil aprovado | Fake usado como prova de integração real, ensaio pulado ou gate financeiro incompleto |

## A · Ordem e paralelismo

```text
F0 concluída + F1a concluída + Gate Copiloto F1b
  -> gate operacional e perfil/budget do piloto registrados
  -> contratos de pedido e pagamento publicados pela Claude
      -> core do fluxo pago pela Claude
      -> spike público de pagamento pela Codex (pode preparar sem escolher)
          -> conector do provedor decidido (só após contrato + decisão + sandbox)
  -> decisão de necessidade/provedor de geocoding
      -> contrato produtor -> eventual conector de geocoding
  -> pack restaurante consome contratos publicados
  -> casos de contrato + ensaios sandbox + carga + recuperação
  -> Gate Piloto; somente então avaliar Pix real
```

As pesquisas públicas de pagamento e geocoding podem ser recortes documentais independentes. Implementação de conectores não deve começar antes do contrato correspondente. Pack, kernel, contratos e connectors têm donos de pasta distintos; coordenar as fronteiras por issues de contrato e revisão cruzada, sem PR que atravesse ownership. O despacho de F3 não é dependência do primeiro Pix, conforme `criterios-piloto.md`.

## Decisões a responder antes dos cartões executáveis

| Pergunta mínima | Responsável indicado pelas fontes | Bloqueia |
| --- | --- | --- |
| F0/F1 e Gates do Piloto têm evidência suficiente para começar F2? | Integrador, com estado no issue de sincronia | Toda execução F2 |
| Qual provedor de pagamento atende a conta da loja e quais operações serão habilitadas primeiro? | Pessoa que orienta/integrador; ADR após comparação | Contratos finais e conector |
| Qual política publicada define aceite, validade da revisão/reserva, expiração Pix e prazo de solução? | Operação da loja/pessoa responsável; registro conforme ADR-67/69/70 | Pedido e cobrança |
| Qual teto e quais motivos autorizam estorno automático? | Pessoa que orienta/integrador conforme ADR-63 e revisão jurídica | Compensação automatizada |
| Geocoding é necessário no primeiro fluxo? Se sim, qual finalidade, provedor e política de transferência/retenção? | Integrador/pessoa que orienta | Qualquer integração de endereço |
| Qual perfil de carga, orçamento incremental, limites de custo e RPO/RTO aprovados? | Operação/integrador conforme critérios do piloto | Sandbox completo e Pix real |

Perguntas sem resposta ficam abertas. A proposta não escolhe valor, provedor, prazo nem política por conta própria.

## Transformação futura em cartões

Somente após adoção humana desta proposta e gates correspondentes, o integrador atribui IDs reais e cria um issue por tarefa. Cada cartão declara `equipe`, `agente`, `depende_de`, `requer_decisoes_de`, `decisoes_produzidas`, `pode_editar`, `adrs`, aceites observáveis, comandos e `pare_se`. O produtor publica contrato com versão, exemplo, fake e changelog antes do consumidor; a equipe Codex valida pacote completo com `python scripts/contexto.py <ID>` e `python scripts/contexto.py --verificar`. Não colocar credenciais, dados do piloto ou identificadores privados em GitHub ou no repositório.

## Autorrevisão

- Risco de decisão inventada: mitigado ao manter provedor, geocoding, tetos e políticas como perguntas abertas.
- Risco de execução implícita: mitigado pelo estado do documento, pelos portões prévios e pela proibição explícita de Pix real.
- Risco de colisão de equipe: mitigado ao separar `contracts/core`, `connectors`, `packs` e `evals` por produtor e consumidor.
- Lacunas restantes: F0/F1, dados do piloto, sandbox, escolhas externas, orçamento e prazos não estão provados; permanecem bloqueios, não aceites.
- Clareza 5/5; especificidade 4/5; robustez 5/5; concisão 4/5; testabilidade 5/5; manutenção 4/5. Média 4,5/5; nenhum item abaixo de 3.
