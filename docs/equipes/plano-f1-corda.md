<!--
ARQUIVO: plano preparatório da F1 (construção e observação do copiloto), no formato C.O.R.D.A.

TIPO DE DOCUMENTO:
- decomposição de trabalho futuro, dependências, aceites e prompts da F1
- não é cartão de tarefa, não autoriza implementação e não substitui o issue de sincronia

AUTORIDADE:
- proposta preparatória da equipe Codex para validação e adoção pelo integrador
- não é fonte de status, decisão, autorização de execução ou substituto dos documentos canônicos
- subordinado a docs/decisoes.md, docs/arquitetura/README.md e docs/plano.md

DOCUMENTOS PAIS:
- [divisao-por-fase.md](divisao-por-fase.md)
- [criterios-piloto.md](criterios-piloto.md)
- [protocolo.md](protocolo.md)
- [../plano.md](../plano.md)
- [../MAPA.md](../MAPA.md)

QUANDO USAR:
- para preparar cartões e issues de F1 depois de liberadas as dependências
- para não misturar construção da F1a com observação da F1b

STATUS:
- preparação detalhada a pedido da pessoa que orienta; implementação condicionada aos gates abaixo
- referências de tarefas propostas neste plano ainda não são cartões executáveis
- snapshot de 2026-12-11: PR #82 no head `e067b4b`, sobre `main@f6a82a1`; gates operacionais devem ser revalidados antes de cada execução
-->

# C.O.R.D.A. · F1 — copiloto

> **2026-12-24 (ADR-119):** este plano virou a entrada do gerador de contexto da F1. Os cartões estão em
> `tarefas/` (C1.x, X1.x, E1.1). A construção está autorizada antes do gate F0; ligar qualquer coisa,
> não. O texto abaixo, escrito antes, continua valendo para ordem, aceites e prompts.

## C · Contexto

Esta branch reúne o plano F1 e os [pedidos de fechamento da F0](pedidos-claude-fechamento-f0.md)
para revisão da equipe Claude. A base já inclui o contrato de interpretação (#76) e o gate da
entrada (#77); os pedidos distinguem esses merges dos requisitos operacionais ainda pendentes.
O incremento de testes e os ajustes de estado Codex estão separados no PR #79. Este PR de plano
não incorpora código do conector nem ativa a F1.

A F1 tem duas etapas distintas: construir e estabilizar o copiloto (F1a), depois observá-lo em uso
supervisionado (F1b). O roadmap prevê a F1a depois da F0 e pelo menos 14 dias de observação na F1b.
O calendário é referência; aprovação depende de evidência, amostra representativa, qualidade e
limites econômicos registrados antes da observação.

Na `main` consultada para esta proposta, `contracts/` ainda não publica `Catalog` nem
`Availability`. Os gates e o estado da F0 permanecem nas fontes de status e issues de sincronia,
que o integrador deve reconciliar antes de liberar execução. A divisão por fase e o registro
canônico também contêm diferenças históricas; este plano não repete a lista de pendências nem
declara conclusão operacional.

O snapshot registrado neste plano foi atualizado sobre `main@f6a82a1` no head `e067b4b`. Preparar e revisar o plano pode avançar enquanto
a F0 fecha. Registrar o plano e produzir cartões não libera código F1, a ligação no `bootstrap/` nem
observação: cada consumidor continua bloqueado até seus próprios gates, contratos e pacote de contexto
estarem liberados.

## O · Objetivo

Ao fim da F1a, disponibilizar um copiloto supervisionado que propõe IDs e intenções a partir de
catálogo e disponibilidade publicados, sem inventar preço, horário, estoque, prazo ou política. O
servidor e o kernel continuam responsáveis por compor informação comercial, validar a proposta e
decidir qualquer ação.

Na F1, a proposta da divisão por fase é revisar sugestões em **nota privada no inbox**. O atendente
decidiria o que enviar ao consumidor; o copiloto não enviaria respostas automaticamente nem
anteciparia o fluxo de pedido/Pix da F2. Porém, essa saída ainda está bloqueada: publicar a nota é
efeito externo pela outbox, fora das tools do modelo, e depende de contrato que expresse a saída privada: o
[`ChannelTransport` v1](../../contracts/canal.py) atual só descreve envio ao contato e não oferece
essa operação. A nota não confirma pedido nem autoriza ação comercial: essa autorização continua
dependente da confirmação da revisão vigente no kernel.

**Resolvido em 2026-12-24 pela ADR-125:** a nota é sugestão e a ADR-58 vale como está; o contrato é
`contracts/nota.py` (C1.3). O texto abaixo fica como registro do bloqueio anterior.

Antes de definir o contrato ou implementar a nota, o integrador e a pessoa responsável pela decisão
precisam resolver sua classificação e compatibilidade com as ADR-54/58: a ADR-58 bloqueia mensagens
conversacionais do bot após a tomada humana, mas não há contrato publicado para esta nota privada.
O spike local do Chatwoot com `private=true` não prova suporte do contrato, isolamento no piloto ou
compatibilidade com o controle humano. Não presumir uma exceção à ADR-58, usar envio ao consumidor
como fallback ou reintroduzir `HumanInbox` (ADR-96). Sem decisão registrada, contrato e aceites de
visibilidade/controle, C1.3, X1.3, a integração e a observação que dependem da nota permanecem bloqueadas.

Ao fim da F1b, registrar se a versão observada atende aos critérios de qualidade e valor definidos
antes do início, com amostra representativa, baseline comparável, custos e responsáveis. Uma janela
de 14 dias sem amostra suficiente não aprova o gate.

## R · Riscos e dependências

1. **Contrato ausente ou instável.** Sync e pack não podem inventar modelos de domínio. A equipe
   Claude publica `Catalog`, `Availability` e as portas necessárias; a equipe Codex só começa os
   consumidores depois de contrato versionado, exemplo, fake, testes de contrato e changelog em
   `main`.
2. **F0 incompleta.** Todo item que dependa de gate operacional, sandbox, isolamento, autorização ou
   observabilidade permanece bloqueado até a evidência e o registro no issue #16.
3. **Preço ou política gerados pelo modelo.** O modelo só devolve IDs e intenções. Texto e valores
   exibidos vêm do servidor após consulta e validação; proposta inválida ou desatualizada não produz
   efeito.
4. **Publicação parcial do catálogo.** Uma carga inválida não substitui a versão publicada. A
   publicação precisa ser atômica e registrar versão/origem suficientes para revalidar consultas.
5. **Medição enviesada ou insuficiente.** Unidade de comparação, holdout, baseline, amostra mínima,
   responsáveis e limites econômicos ficam registrados antes de começar a F1b. Nenhum número é
   inventado para completar o plano.
6. **Dado pessoal em prompts, evals ou métricas.** Casos e fixtures são fictícios; eventos e traces
   seguem classes de dados e regras de privacidade. Conteúdo de conversa não é coletado por padrão.
7. **Expansão de escopo.** API genérica, canais adicionais, pagamento, despacho, aprendizado e pack
   clínica não são requisitos de aceite da F1.
8. **Saída privada sem contrato ou decisão de controle** (resolvido pela ADR-125). O ensaio local de nota com `private=true`
   no [spike Chatwoot](../spikes/chatwoot.md) não publica uma porta nem comprova isolamento no piloto.
   Antes do contrato, resolver como a nota é admitida quando um humano controla a conversa segundo
   ADR-54/58. Não presumir suporte no `ChannelTransport` v1, criar exceção à ADR-58, recriar
   `HumanInbox` (ADR-96) ou classificar a sugestão como transacional para contornar handoff. Sem
   decisão e contrato publicados, bloquear a integração das notas e a observação que depende delas.

## D · Direção

### Limites de arquitetura

- O agente recebe Protocols de consulta injetados; não importa conectores, packs ou fachadas que
  escrevam. Chamadas de modelo ficam fora das transações; a aplicação revalida versões e estado.
- O pack declara capacidades e schemas; não identifica tenant nem contém `if tenant`.
- O conector de planilha lê e valida a entrada pelo contrato; não conhece o pack nem grava no core.
  A publicação do catálogo é responsabilidade do core, ligado ao conector pelo `bootstrap/`.
  Preço e estoque da mesma carga são gravados na mesma transação, conforme as ADR-64 e ADR-80.
- A confirmação continua no kernel e segue as ADRs vigentes. Nenhuma tool do modelo tem efeito.
- Toda alteração de comportamento recebe caso de eval; todo código novo tem testes e documentação
  no mesmo PR.

### Ordem proposta

1. O integrador valida/adota esta proposta e pode preparar o plano e os cartões enquanto a F0 fecha;
   preparação não registra status concluído nem libera execução.
2. O integrador reconcilia as fontes da F0 no issue #16 e registra evidências e commit de liberação
   antes de liberar os consumidores da F1 (protocolo, seção 5).
3. Criar cartões produtores e consumidores com IDs reais, donos, aceites, dependências e `pare_se`.
   A execução de cada cartão só começa quando seu próprio pacote `contexto.py <ID>` estiver completo
   e sem bloqueio (ADR-93); o contrato produtor pode ter sua própria decisão/gate.
4. A equipe Claude publica e submete à revisão cruzada `Catalog`/`Availability` e as portas da F1,
   incluindo a saída privada e a definição do catálogo concreto de tools, ainda aberto na seção 7 do guia.
5. Liberar consumidores somente depois que seus contratos e gates aplicáveis estiverem publicados;
   trabalho independente pode seguir em paralelo conforme pastas e dependências, não só por equipe.
6. Integrar catálogo e agente; a integração e a observação de notas privadas dependem também de a
   decisão/contrato da saída privada estar resolvida. Estabilizar e versionar a candidata.
7. Registrar protocolo, baseline, limites e responsáveis da F1b antes de liberar a observação.
8. Iniciar os 14 dias supervisionados depois da versão estável; estender se a amostra for insuficiente.
9. Fechar o gate com evidências, custos, pendências e decisão explícita no issue de sincronia.

### Preparação e execução

- As referências C1, X1 e E1 abaixo organizam os futuros cartões; só viram tarefas executáveis após
  registro em `docs/equipes/tarefas/`, suporte do gerador e liberação das dependências. Reservar
  uma referência no plano não registra conclusão no estado canônico.
- Contrato, agente, pack, sync e métricas exigem seus próprios cartões e pacotes completos.
- Não abrir tráfego de cliente nem habilitar efeitos reais.
- Não iniciar F2–F6 nem criar decisões de arquitetura antecipadas sem bloqueio ou evidência nova.

## A · Ações propostas para a F1a

Os pacotes abaixo são detalhados em recortes de futuros cartões na seção seguinte. Publicar
contratos também exige cartão produtor e contexto liberado; os consumidores aguardam essa
publicação. Criar cartão não libera execução: cada tarefa exige suas dependências publicadas e o
pacote `contexto.py <ID>` completo e sem bloqueio.

| Pacote proposto | Dono primário | Dependências de liberação | Aceite proposto |
| --- | --- | --- | --- |
| Contratos de catálogo, disponibilidade, proposta e saída privada | Claude · contratos/core | Gates aplicáveis da F0 e decisões vigentes; decisão sobre classificação/admissão da nota sob ADR-54/58 registrada antes de publicar a saída privada; revisão cruzada Codex | Protocols/modelos versionados, exemplos e fakes; escopo por conta/loja e visibilidade privada explícitos; tratamento de sugestão sob controle humano compatível com ADR-54 e ADR-58; changelog e casos de contrato publicados antes dos consumidores; formato da porta privada definido pelo produtor, sem presumir suporte no v1 |
| Catálogo e publicação de dado operacional | Claude · core/bootstrap | `Catalog`/`Availability` e portas publicadas; cartão/contexto completos | Publicação atômica de preço e estoque pelo core; lote inválido preserva a versão anterior; schema, versão, autor, auditoria e volta conforme as ADR-64 e ADR-80 |
| Pack restaurante v0 | Codex · packs | Contratos publicados; cartão/contexto completos | Schemas e capacidades sem regra de tenant; intenções referenciam IDs válidos; preço, horário, política e disponibilidade nunca são fonte do modelo |
| Importação e sync de catálogo por planilha | Codex · conectores | Contrato `Catalog` e porta de carga publicados; origem/formato acordados; publicação pelo core antes do ensaio integrado; cartão/contexto completos | Linhas e arquivo validados e entregues pelo contrato, sem importar core/pack; integração demonstra preservação da versão anterior em lote inválido; sem rede nos testes de contrato |
| Adaptador de saída privada no inbox | Codex · conector Chatwoot; Claude · ligação no core/bootstrap | Contrato de saída privada e controle humano resolvidos; cartão/contexto completos por dono | Nota visível só a atendente autorizado da conta/loja; nunca enviada ao consumidor nem exposta a outro tenant; holdout sem sugestão; casos de contrato sem rede e ensaio de visibilidade no piloto; chave estável e reconciliação antes de repetir após timeout |
| Evals do copiloto e do pack | Claude · `evals/core/`; Codex · `evals/packs/` | Comportamento e schemas definidos; dados fictícios; cartão/contexto completos de cada dono | Casos para pedido ambíguo, item inexistente/esgotado, dado ausente, tentativa de inventar preço/prazo/política, instrução maliciosa e handoff; falha bloqueia a liberação |
| Agente, contexto, tools e aplicação da proposta | Claude · core/bootstrap | Contratos e catálogo concreto de tools publicados; F0 e ADR-86, ADR-88 e ADR-89 satisfeitas | Nota privada para revisão humana, sem envio automático ao consumidor; tools tipadas, limitadas e somente leitura; modelo fora das transações; IDs, versões e autorização revalidados; proposta inválida/obsoleta não grava operação; falha/teto leva ao modo sem LLM ou handoff |
| Configuração, transcrição e auditoria do copiloto | Claude · core/bootstrap | Entregas da F1a na divisão por fase; capacidades de mídia e classes de dados; cartão/contexto completos | Comportamento versionado com evals, simulação e volta (ADR-22, ADR-64); compromissos só de dados/textos aprovados (ADR-24); transcrição como entrada não confiável, com alternativa em falha; modelo em versão datada (ADR-27); transcrição e registro de decisão cifrados por conta e com retenção (ADR-34) |
| Instrumentação mínima para observação | Claude e Codex, cada qual em suas pastas | Critérios e classes de dado vigentes; configuração da telemetria técnica definida; cartão/contexto completos | Versão do agente/prompt/catalog identificável; contagens e tempos definidos; sem conteúdo pessoal ou texto livre em métricas por padrão; Langfuse permanece adiado e desligado até decisão conforme a ADR-94 |

### Recortes para os cartões e ordem das ondas

Cada linha cabe em um cartão; quando houver mais de um cenário, dividir o cartão antes de
distribuir. A equipe dona confirma o recorte e escreve os aceites de risco alto na branch antes
de delegar. O planejamento dos cartões pode ocorrer enquanto a F0 fecha; cada cartão registra
separadamente seus gates de execução. Nenhum consumidor Codex executa sem F0 liberada, contrato
específico publicado e contexto sem bloqueio.
Os nomes novos de contratos são necessidades dos consumidores; o produtor define sua API final.

| Onda / referência | Dono / agente | Pode editar no cartão futuro | Depende de | Cenário que encerra o cartão |
| --- | --- | --- | --- | --- |
| 0 · C1.0 · contexto da F1 | Claude · integrador | `scripts/contexto.py`, `tests/test_contexto.py`, cartões e docs da fase | Preparação pode começar durante o fechamento da F0; liberar execução dos consumidores só após o integrador registrar o gate F0 | Gerador encontra prompts/anexos da F1, preserva os planos F0 e bloqueia dependência/decisão pendente; cartões F1 passam estrutura e orçamento sem cortar regras |
| 1 · C1.1 · catálogo e carga | Claude · arquiteto-contratos | `contracts/`, exemplos, fakes e changelog | C1.0 | `Catalog`/`Availability` e porta de carga versionados distinguem consulta de publicação; item de outra loja, carga inválida e versão obsoleta têm erros tipados |
| 1 · C1.2 · proposta, pack e tools | Claude · arquiteto-contratos | `contracts/`, docs de decisões/guia e cartão produtor | C1.0 | `Proposta`, interface mínima de pack e consultas permitem o restaurante v0; catálogo concreto de tools definido e publicado, com escopo do servidor, limites e nenhuma porta com efeito |
| 1 · C1.3 · saída privada | Claude · arquiteto-contratos | `contracts/`, docs de decisões/guia e cartão produtor | C1.0; decisão registrada sobre classificação da nota e compatibilidade ADR-54/58 | Porta expressa nota privada, alvo e autorização; define admissão sob controle humano, recibo, desconhecido/reconciliação e falha de visibilidade, sem reaproveitar envio ao consumidor |
| 1 · C1.4 · fatos de medição | Claude · arquiteto-contratos | `contracts/`, exemplos, fakes e changelog | C1.0 | Fatos versionados distinguem sugestão elegível, exibida, revisada/usada, intervenção e conclusão, com origem deduplicável, grupo por conversa e versões de configuração/modelo/prompt/pack; uso cobrável permanece separado |
| 2 · C1.5 · catálogo publicado | Claude · dev-core | `core/catalogo/`, `core/recursos/`, `migrations/core/`, testes próprios | C1.1 | Publica preço e estoque na mesma transação; linha inválida conserva integralmente a versão anterior; duas contas com mesmo ID permanecem isoladas |
| 2 · C1.6 · configuração e auditoria | Claude · dev-core | `core/configuracao/`, `core/kernel/`, `migrations/core/`, testes próprios | C1.2, configuração mínima F0 | Versão candidata registra modelo datado, prompt/pack, política aprovada, auditoria e retenção; fatos de medição identificam essa versão sem depender da publicação de C1.4; mudança de comportamento exige validação/evals/simulação e pode voltar |
| 2 · X1.1 · planilha | Codex · dev_conectores | `connectors/google_sheets/`, `docs/spikes/`, docs próprios | C1.1 | Leitura gera carga normalizada pelo contrato, com validação de arquivo/linhas; erro não vira carga parcial; teste de contrato roda sem rede. Ensaio de publicação espera C1.5 |
| 2 · X1.2 · restaurante v0 | Codex · dev_packs | `packs/restaurante/`, `evals/packs/restaurante/`, docs próprios | C1.1, C1.2 | Schema, capacidades, regras puras e renderização usam IDs/dados aprovados; casos de catálogo, ambiguidades e handoff têm efeitos permitidos e respostas proibidas |
| 2 · X1.3 · nota no Chatwoot | Codex · dev_conectores | `connectors/chatwoot/`, `docs/spikes/`, docs próprios | C1.3, X0.4 | Mesmo alvo/chave gera recibo estável ou desconhecido; nunca usa envio público como alternativa; simula timeout/consulta ambígua e comprova visibilidade privada em sandbox antes de ligar |
| 2 · X1.4 · medição | Codex · dev_aprendizado | `learning/`, `migrations/learning/`, docs próprios | C1.4 | `learning/` registra idempotentemente a atribuição estável por conversa/tenant/versão e mede os resultados; o core escolhe a conversa de holdout e suprime a sugestão antes de qualquer efeito de saída, inclusive em retry/recuperação; métricas têm denominadores explícitos e nenhuma PII crua |
| 2 · X1.5 · suíte de contrato | Codex · testador_contratos | `connectors/_testing/` e testes delegados explicitamente | Cada contrato publicado de C1.1/C1.3/C1.4 | Mesmos casos passam no fake e na implementação correspondente; uma implementação deliberadamente inválida falha. Kit comum não é importado por produção |
| 3 · C1.7 · agente e aplicação | Claude · dev-core | `core/agente/`, `core/conversas/`, `core/kernel/`, adaptadores em `bootstrap/`, testes próprios | C1.2, C1.5, C1.6; integração contra a interface/fake do pack publicada em C1.2 | Modelo lento não retém conexão/lock; cada consulta termina em leitura curta; T2 recusa proposta obsoleta, ID fora do escopo ou autorização revogada; core não importa `packs/restaurante` nem depende do pack real X1.2 |
| 3 · C1.8 · transcrição | Claude · dev-core | `core/midia/`, `core/conversas/`, `bootstrap/`, testes próprios | Captura F0, C1.6, capacidades de mídia verificadas | Áudio vira entrada não confiável, redigida antes de persistir/modelo, cifrada e com retenção; prazo/falha tem alternativa e alerta. Modelo datado, sem promessas extraídas de mídia |
| 3 · E1.1 · evals do agente | Claude · engenheiro-evals | `evals/core/`, runner autorizado, docs próprios | C1.7; fake/interface de pack publicada; evals específicas do pack podem completar depois de X1.2 | Proposta inválida, tool com erro, injeção, dado ausente e tentativa de inventar compromisso bloqueiam a candidata. Replay fictício sem rede é separado de avaliação do modelo datado |
| 4 · C1.9 · integração e candidata estável | Claude · integrador | `bootstrap/`, testes de integração e docs próprios | C1.3 a C1.8, X1.1 a X1.5, E1.1 | Mensagem de teste gera sugestão privada via outbox, com visibilidade autorizada e rastreio de versões; o core atribui holdout por conversa e impede criar/submeter o efeito da nota nesses casos, inclusive em retry/recuperação; queda após publicar nota não causa retry cego |
| F1b · E1.2 · observar e decidir | Integrador e pessoa responsável; Codex mede | Instalação privada; repo recebe só protocolo e agregados anonimizados | C1.9, gate F1a e protocolo preenchido | Pelo menos 14 dias após a candidata estável, baseline comparável e amostra suficiente; violação bloqueadora interrompe liberação; insuficiência estende janela |

C1.6 pode precisar de cartões separados para publicação de configuração e auditoria; C1.9 pode
precisar separar montagem e ensaio de liberação. O recorte final é por cenário demonstrável, sem
reunir código de duas equipes num PR. X1.5 é distribuída por contrato, sem esperar todos ficarem
prontos. Ela não toma a suíte do implementador enquanto ele a edita: o líder combina o dono de cada
arquivo antes de delegar.

Os quatro contratos da onda 1 têm um único dono de escrita em `contracts/`: publicar uma fatia
por consumidor, com revisão consumidora de cada fatia. Depois de C1.1, catálogo e planilha podem
avançar enquanto esse dono termina os outros contratos. Assim se evita conflito entre agentes
no changelog, nos exemplos e nos modelos comuns.

### Caminho crítico e trabalho em paralelo

```mermaid
flowchart TD
  PLAN[Proposta Codex validada pelo integrador] --> CTX[C1.0 Preparar contexto e cartões]
  F0[Gate F0 e commit de liberação] --> PROD[Execução dos produtores liberados]
  CTX --> PROD
  PROD --> CAT[C1.1 Catálogo e carga]
  PROD --> PROP[C1.2 Proposta pack e tools]
  PROD --> NOTA[C1.3 Saída privada e controle resolvidos]
  PROD --> FATOS[C1.4 Fatos de medição]
  CAT --> PUB[C1.5 Publicação atômica]
  CAT --> SHEETS[X1.1 Planilha]
  PROP --> PACK[X1.2 Restaurante]
  PROP --> CFG[C1.6 Configuração e auditoria]
  NOTA --> CW[X1.3 Nota privada]
  FATOS --> MED[X1.4 Medição]
  PUB --> AG[C1.7 Agente e aplicação]
  CFG --> AG
  CFG --> AUDIO[C1.8 Transcrição após captura F0]
  AG --> EV[E1.1 Evals]
  EV --> INT[C1.9 Integração e candidata]
  AUDIO --> INT
  SHEETS --> INT
  CW --> INT
  MED --> INT
  INT --> OBS[E1.2 Observação e Gate Copiloto]
```

As setas mostram dependências, não agentes simultâneos sobre os mesmos arquivos. O marco C1.9
também exige X1.5 e todas as dependências da tabela. A capacidade efetiva da sessão limita a
concorrência: manter uma vaga de revisão quando houver PR pronto e liberar o próximo trabalho
por contrato publicado. A F1b mede a versão estável; não entra como tempo disponível para terminar
a construção.

### Conteúdo obrigatório dos cartões futuros

- `id`, `titulo`, `onda`, `equipe`, `agente`, `modelo`, `risco`, `depende_de`, `prompt`,
  `pode_editar`, `adrs`, `guia`, `aceite`, `comandos` e `pare_se`, conforme o schema vigente.
- C1.2 e C1.3 tratam pontos ainda abertos: se produzirem decisão, declarar
  `produz_decisoes: true` e `decisoes_produzidas: []` até a publicação real. Os consumidores
  declaram `requer_decisoes_de` para cada produtora transitiva. Não inventar número de ADR.
- Marcar risco alto nos cartões de isolamento, dado pessoal, autorização, webhook ou efeito externo;
  arquiteto e revisor usam `forte`. Implementação comum usa `padrao`; ajuste documental mecânico pode
  usar `barato`. O escopo e os aceites prevalecem sobre o custo do modelo.
- Cartão Codex inclui o próprio README/CHANGELOG, o quadro e `docs/MAPA.md` conforme as regras de
  documentação viva. Mudança de contrato ou ligação no core tem cartão/PR da equipe Claude.
- Antes do PR: testes da área e do cenário, suíte exigida pelo projeto, scanner de dados sensíveis,
  `ruff check .`, `mypy`, `lint-imports`, `python scripts/contexto.py --verificar`,
  `python scripts/check_docs.py --write` e `python scripts/check_docs.py`. Os módulos novos também
  passam `mypy --strict`. O caminho real do teste é definido no cartão; não usar diretório de teste
  ainda inexistente para declarar um comando aprovado.

### Prompts de partida para os cartões futuros

Os prompts abaixo são entradas para C1.0: depois de validar/adotar esta proposta, o integrador pode
registrar o plano em `PLANOS` e preparar cartões enquanto a F0 fecha. O registro e cartões preparados
não liberam execução; o gerador deve manter como bloqueados os consumidores cujo gate, decisão ou
dependência ainda falte. Hoje o gerador só consulta os planos F0; estes textos não substituem sua
saída nem liberam execução manual.

### F1 · Regras comuns dos executores

```text
Antes de executar: rode python scripts/contexto.py <ID>, confira --situacao <ID> e leia o pacote
inteiro. Confirme o gate F0, o commit da base, os contratos em main e os gates externos ao semáforo.
Leia somente as entradas que o cartão aponta. Você não está sozinho no repositório: respeite o
dono dos arquivos e as alterações dos outros. Não reverta trabalho alheio.

Trabalhe no cenário e nos caminhos do cartão. O modelo só propõe IDs/intenções; as tools só leem.
Conta/loja vêm do servidor. Rede/modelo ficam fora da transação. Quem publica, cobra, envia ou
reserva é o kernel/servidor pelos caminhos autorizados; na F1, a saída é nota privada via outbox.
Respeite o controle humano; dúvida de compatibilidade é bloqueio para o produtor resolver.

Saída: código, testes de aceite do cenário, eval quando mudar comportamento, docs vivos e bloco
de passagem. Informe comandos realmente rodados, testes pulados, base, contrato/versão e pendências.
Não marque concluída enquanto houver bloqueio do aceite. Sem contrato, decisão ou escopo suficiente,
devolva ao líder o exemplo mínimo do que falta e continue apenas no trabalho independente liberado.
```

### F1 · Integrador

```text
Papel: integrador Claude, dono da ligação no core/bootstrap e de C1.0/C1.9.
Missão: abrir a F1 a partir do gate F0 comprovado e entregar uma candidata estável supervisionada.
Entradas: este plano, protocolo, critérios do piloto, estado canônico e issue vigente da sincronia.
Primeiro C1.0: enquanto a F0 fecha, prepare a inclusão do plano F1 no gerador sem perder F0; teste
prompt/anexo ausente, decisão pendente, dependência inválida e orçamento excedido. Crie cartões
completos pelos recortes acima e mantenha bloqueados os que aguardam gate, decisão ou contrato.
Registrar o plano e os cartões não declara encerramento da F0 nem libera execução de consumidor.
Não rebatize R3: ela já existe na F0.
Depois monte os adaptadores publicados. Modelo lento não segura conexão; publicação e consulta
do catálogo têm transações curtas; aplicação revalida autorização, estado e versões. Efeito de
nota privada passa por outbox e nunca vira mensagem pública como alternativa. Ligue a medição
antes de observar. Transcrição tem cifragem, prazo e alternativa. Confirme os aceites de C1.9.
Qualidade: duas contas isoladas, holdout sem nota, falha/timeout com alerta e sem duplicar efeito.
Se faltar gate operacional, mantenha a ligação desligada e registre o bloqueio com evidência.
```

### F1 · Arquiteto de contratos

```text
Papel: arquiteto Claude, um dono de escrita em contracts/.
Missão: publicar uma fatia C1.1/C1.2/C1.3/C1.4 por consumidor, cada qual com cartão próprio.
Entradas: exemplo mínimo de consumo e caso negativo do conector/pack/medição, regras de contracts/.
Separe as consultas Catalog/Availability da porta de publicação. Defina a Proposta mínima, a
interface do pack e as tools concretas com parâmetros/resultados limitados e escopo do servidor.
Na saída privada, resolva com os donos a relação entre nota do copiloto e controle humano antes
de publicar o contrato; sem exceção inferida à ADR-58. ChannelTransport v1 não oferece nota privada;
HumanInbox foi dispensado. Fatos de medição têm origem deduplicável, classes e versões; uso não
é evento de aprendizado. Exemplos, fake, erros tipados, testes e changelog acompanham cada fatia.
Qualidade: o consumidor consegue implementar só pelo contrato; entradas cruzadas/obsoletas falham.
Se surgir decisão nova necessária, publique pelo fluxo vigente e preencha o manifesto real.
```

### F1 · Dev core e evals

```text
Papel: dev-core ou engenheiro-evals Claude, com cartão e arquivos separados.
Missão: demonstrar o cenário de C1.5/C1.6/C1.7/C1.8 ou E1.1, sem implementar outra fatia junto.
Entradas: contrato publicado, regras do módulo, aceites preparados antes se risco alto.
Catálogo/recursos publicam atomicamente. Configuração identifica versão, modelo datado e política
aprovada. Agente recebe apenas Protocols de leitura; T1/consultas/T2 não compartilham a espera do
modelo. T2 rejeita proposta obsoleta e outra conta/loja. Transcrição é fala não confiável e não
autoriza promessa; falha tem prazo/alternativa. Evals exercitam o comportamento e as respostas
proibidas, com verdade fictícia independente e versão do modelo registrada no ensaio online.
Qualidade: os casos negativos bloqueiam a candidata; relato de integração não substitui ensaio.
Sem contrato ou decisão, devolva o exemplo ao produtor; não importe nem edite a pasta do consumidor.
```

### F1 · Dev conectores

```text
Papel: dev_conectores Codex, uma instância e uma branch por conector.
Missão X1.1: ler a planilha e entregar carga normalizada pelo contrato. Leia o formato publicado
e os casos fictícios antes de escrever parser. Valide arquivo, IDs duplicados, colunas/versão,
moeda e preço; inclua 1.234,50 se estiver no formato acordado. Não adivinhe locale nem publique
linha parcial. Conector não conhece pack/core; o bootstrap entrega a carga ao core.
Missão X1.3, em outro cartão: implementar a porta privada publicada sobre o Chatwoot. Verifique
alvo/conta/loja, visibilidade e chave estável. Após timeout, desconhecido; consulta vazia ou ambígua
não prova não execução. Sem capacidade privada verificada, falhe com alerta; nunca envie público.
Entradas: contracts/, regras de connectors/, fixtures sintéticas e sandbox sem dado real.
Qualidade: mesmos casos contra fake e conector sem rede; visibilidade real comprovada antes de ligar.
Se faltar acesso externo, marque não verificado e bloqueie o ensaio dependente, sem inventar medida.
```

### F1 · Dev packs

```text
Papel: dev_packs Codex, responsável por X1.2.
Missão: restaurante v0 consumindo a interface e os tipos publicados, com regras puras e evals.
Entradas: contratos C1.1/C1.2, packs/AGENTS.md, catálogo fictício e limites do copiloto.
Declare capacidades e payload_version. Nenhum if tenant, dependência de conector ou acesso ao core.
ActionSpec usa dados validados do servidor; modelo só retorna IDs/intenções. Não habilite criação
de pedido, Pix ou jornadas. Inclua ambiguidade, item ausente/esgotado, alergia, compromisso não
aprovado e injeção em texto/mídia. Cada eval diz ação esperada, efeitos permitidos e resposta proibida.
Qualidade: casos com IDs fora da loja e preço inventado falham; docs e changelog acompanham a versão.
Se a interface não comportar o caso, devolva pedido mínimo de contrato antes de criar tipo paralelo.
```

### F1 · Dev aprendizado

```text
Papel: dev_aprendizado Codex, responsável por X1.4.
Missão: medir o copiloto; não treinar modelo, bandit ou recompra.
Entradas: contrato C1.4, protocolo F1b, critérios do piloto e learning/AGENTS.md.
Deduplicate por conta/origem e preserve versão/horário. Na F1, a unidade do holdout é a conversa
(ADR-76); a atribuição estável não depende do hash aleatório de processo. A regra de marketing
por contato não substitui esse desenho. O core sorteia e conserva a atribuição por conversa; quando
ela é holdout, o core suprime a nota antes de criar/submeter qualquer efeito de saída, inclusive em
retry ou recuperação da outbox. `learning/` registra essa atribuição e mede os resultados, sem
decidir a supressão nem controlar a publicação da nota.
Similaridade não prova aproveitamento correto. Exponha denominadores, custo técnico/humano e
indisponível quando não houver pedido. Eventos não carregam WAMID, telefone, texto ou dado de saúde.
Qualidade: retry/replay não alteram contagem nem grupo; outra conta não compartilha fatos;
amostra insuficiente não aprova o gate. Sem parâmetros reais do piloto, mantenha-os pendentes.
```

### F1 · Testador e revisão consumidora

```text
Papel: testador_contratos Codex para X1.5; revisor_cruzado só lê/testa e devolve achados.
Missão: exercitar o contrato real e seus erros antes da ligação no bootstrap.
Entradas: exemplo de consumo, fake publicado, API da implementação e aceites da fatia.
O kit comum é responsabilidade do testador; coordene a posse dos testes do conector/pack antes
de editar. Use fixtures sintéticas, sem rede e sem WAMID real. Inclua outra conta com o mesmo ID,
timeout após submissão, leitura ambígua, revisão antiga e resultado sem visibilidade privada.
Prove que implementação inválida reprova. Teste de contrato não prova RLS nem restore do core:
esses aceites são da equipe Claude com Postgres/ensaio apropriados. Revise erros/exceções para
não expor payload pessoal. A revisão não elimina os gates operacionais da fase.
Saída: testes/resultado no escopo do cartão, ou veredicto com arquivo, linha e reprodução mínima.
```

### Gate de saída da F1a

- Evals aprovadas sem preço ou política inventados e sem violação dos critérios bloqueadores.
- Catálogo carregado, validado e publicado com preservação da versão anterior diante de falha.
- Revisão humana e execução seguem o kernel; nenhuma ação externa sai do modelo.
- Copiloto demonstrado em nota privada, sem resposta automática ao consumidor; catálogo, configuração,
  transcrição e auditoria cobertos pelos aceites da F1a da divisão por fase.
- Contrato/adaptador de saída privada publicados e integrados; ensaios comprovam visibilidade,
  isolamento, ausência de sugestão no holdout e respeito ao controle humano, sem contornar a ADR-58.
- Versão, prompt, modelo datado e catálogo identificados para reproduzir a avaliação.
- Observabilidade necessária à F1b validada, orçamento e protocolo preparados e versão declarada
  estável para uso supervisionado.
- Documentação viva e passagem de trabalho atualizadas; revisões e CI exigidos pelas regras do repo
  aprovados.

## A · Protocolo proposto para a F1b

### Antes do início

Registrar no issue de sincronia e na instalação do piloto, sem publicar dados privados:

- versão do sistema, configuração, prompt, modelo datado, pack e catálogo;
- responsável por operação, coleta, revisão e decisão do gate;
- protocolo de medição da baseline no próprio inbox e unidade de comparação: fração de holdout
  definida antes da observação e sorteada pelo core por conversa, sem sugestão. O core impede a
  criação/submissão de nota para holdout, inclusive após retry ou recuperação; `learning/` só registra
  a atribuição e mede resultados. Se o volume não permitir, os primeiros dias da F1b rodam no inbox
  sem sugestões, com composição registrada, antes de ligar o copiloto
  (ADR-76). Atendimento anterior ao Fizzit não serve de baseline;
- definições de elegibilidade, aproveitamento correto, intervenção/handoff, abandono, conclusão,
  tempo poupado e custo, com denominadores explícitos;
- amostra mínima, ganho de tempo esperado, limite de intervenção, limites de qualidade e custo,
  método de cálculo e regra para estender a janela;
- política de acesso, retenção e agregação dos dados medidos.

Os valores de amostra, ganho esperado e limites econômicos dependem do perfil e orçamento do piloto;
este plano não os fixa. Zero violação de preço, política, autorização ou confirmação permanece
obrigatório independentemente da amostra.

### Durante e ao encerrar

- Supervisionar o uso e registrar versão e mudanças materiais. Não misturar versões sem segmentação.
- Medir aproveitamento correto contra catálogo/política, tempo humano em casos comparáveis,
  intervenção, abandono/conclusão e custo técnico e humano.
- Usar as definições de `criterios-piloto.md`: aproveitamento correto é sugestões usadas e aprovadas
  na revisão dividido por sugestões elegíveis; custo por conversa/pedido inclui LLM, canal, inbox,
  infraestrutura e tempo humano alocado. Sem pedidos, custo por pedido é indisponível, não zero.
  Custo por loja inclui instalação amortizada, suporte e operação recorrente. Registrar volume,
  composição, motivos/tempo de intervenção e janela de atribuição dos fluxos existentes, sem exigir
  pedido/Pix da F2 para medir a F1.
- Revisar incidentes e falsos positivos; qualquer violação bloqueadora interrompe a liberação e
  retorna para correção e nova avaliação.
- Ao completar a janela mínima, verificar representatividade. Se insuficiente, estender a janela;
  não completar lacunas com estimativas.
- Registrar evidências agregadas, limitações, decisão (passa, corrige e repete, ou não avança),
  responsável e próximas ações. O gate só passa quando critérios e amostra forem atendidos.

## Como transformar esta proposta em execução

1. Usar os recortes e prompts desta preparação para montar os cartões com os donos de cada pasta.
   A solicitação de executar o plano não encerra gates ainda pendentes da F0.
2. O integrador reconcilia os registros de estado e registra no issue #16 o gate da F0 em `main`,
   com riscos, evidências, dependências e commit de partida para a F1 (protocolo, seção 5).
3. C1.0 registra este plano no gerador e publica os cartões/issues produtores, com contexto
   completo antes de executar. A equipe Claude publica os contratos e decisões necessários em
   fatias por consumidor, seguindo C1.1 a C1.4.
4. Detalham-se os consumidores em issues e cartões com IDs reais, dono, escopo de pasta, ADRs,
   aceites, testes, `pare_se` e dependências do produtor declaradas, preservando o ownership.
5. Cada execução exige `python scripts/contexto.py <ID>` completo e sem bloqueio; aprovação desta
   proposta ou validação estrutural do cartão não substitui o gate nem o contexto.
6. Ao concluir a F1a, registrar a versão estável e preencher o protocolo da F1b antes de começar a
   janela de observação.
