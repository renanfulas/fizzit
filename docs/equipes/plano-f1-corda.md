<!--
ARQUIVO: plano preparatório da F1 (construção e observação do copiloto), no formato C.O.R.D.A.

TIPO DE DOCUMENTO:
- decomposição proposta de trabalho futuro, dependências, aceites e gates da F1
- não é cartão de tarefa, não autoriza implementação e não substitui o issue de sincronia

AUTORIDADE:
- prepara a divisão por fase e os critérios do piloto para a F1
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
- proposta de planejamento, sem ID de tarefa e sem pacote executável
- conferida contra main em 2026-12-11, commit 2f7b32d
-->

# C.O.R.D.A. · F1 — copiloto

## C · Contexto

A F1 tem duas etapas distintas: construir e estabilizar o copiloto (F1a), depois observá-lo em uso
supervisionado (F1b). O roadmap prevê a F1a depois da F0 e pelo menos 14 dias de observação na F1b.
O calendário é referência; aprovação depende de evidência, amostra representativa, qualidade e
limites econômicos registrados antes da observação.

Na `main` consultada para esta proposta, F1 ainda não está liberada: o issue de sincronia [#16](https://github.com/renanfulas/fizzit/issues/16)
mantém gates da F0 em aberto, e `contracts/` ainda não publica `Catalog` nem `Availability`. Portanto
este documento organiza trabalho futuro, mas não cria cartões executáveis nem permite iniciar código.

## O · Objetivo

Ao fim da F1a, disponibilizar um copiloto supervisionado que propõe IDs e intenções a partir de
catálogo e disponibilidade publicados, sem inventar preço, horário, estoque, prazo ou política. O
servidor e o kernel continuam responsáveis por compor informação comercial, validar a proposta e
decidir qualquer ação.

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

## D · Direção

### Limites de arquitetura

- O agente recebe Protocols de consulta injetados; não importa conectores, packs ou fachadas que
  escrevam. Chamadas de modelo ficam fora das transações; a aplicação revalida versões e estado.
- O pack declara capacidades e schemas; não identifica tenant nem contém `if tenant`.
- O conector de planilha valida a entrada e publica o catálogo pelo contrato; não conhece o pack.
- A confirmação continua no kernel e segue as ADRs vigentes. Nenhuma tool do modelo tem efeito.
- Toda alteração de comportamento recebe caso de eval; todo código novo tem testes e documentação
  no mesmo PR.

### Ordem proposta

1. Fechar os gates da F0 e registrar a liberação no issue de sincronia.
2. Publicar e revisar os contratos `Catalog`/`Availability` e as portas de consulta da F1.
3. Só então gerar cartões com IDs, donos, dependências publicadas, aceites e pacotes de contexto.
4. Implementar em paralelo os consumidores Codex que não dividem pasta: schemas/políticas do pack,
   sync da planilha, casos de eval e medição técnica do lado Codex.
5. Integrar agente, contexto e aplicação da proposta; estabilizar e versionar a versão candidata.
6. Registrar protocolo, baseline, limites e responsáveis da F1b antes de liberar a observação.
7. Iniciar os 14 dias supervisionados depois da versão estável; estender se a amostra for insuficiente.
8. Fechar o gate com evidências, custos, pendências e decisão explícita no issue de sincronia.

### Fora de execução neste plano

- Não criar IDs de tarefa ou issues antes de dividir e aprovar os cartões.
- Não implementar o contrato, agente, pack, sync ou métricas por este documento.
- Não abrir tráfego de cliente nem habilitar efeitos reais.
- Não iniciar F2–F6 nem criar decisões de arquitetura antecipadas sem bloqueio ou evidência nova.

## A · Ações propostas para a F1a

Os nomes abaixo são pacotes de planejamento, não IDs de cartão. Cada pacote vira tarefa própria
depois que suas dependências estiverem publicadas e o pacote `contexto.py <ID>` puder ser gerado sem
bloqueio.

| Pacote proposto | Dono primário | Dependências de liberação | Aceite proposto |
| --- | --- | --- | --- |
| Contratos de catálogo, disponibilidade e proposta do agente | Claude · contratos/core | Gates aplicáveis da F0 e decisões vigentes; revisão cruzada Codex | Protocols/modelos versionados, exemplos e fakes; escopo por conta/loja definido; changelog e casos de contrato publicados antes dos consumidores |
| Pack restaurante v0 | Codex · packs | Contratos publicados; cartão/contexto completos | Schemas e capacidades sem regra de tenant; intenções referenciam IDs válidos; preço, horário, política e disponibilidade nunca são fonte do modelo |
| Importação e publicação de catálogo por planilha | Codex · conectores | Contrato `Catalog`; origem e formato de entrada acordados; cartão/contexto completos | Linhas e arquivo são validados; lote inválido não substitui versão publicada; lote válido publica versão identificável e recuperável; sem rede nos testes de contrato |
| Evals do copiloto e do pack | Codex · packs/evals, conforme ownership vigente | Comportamento e schemas definidos; dados fictícios; cartão/contexto completos | Casos para pedido ambíguo, item inexistente/esgotado, dado ausente, tentativa de inventar preço/prazo/política, instrução maliciosa e handoff; falha bloqueia a liberação |
| Agente, contexto, tools e aplicação da proposta | Claude · core/bootstrap | Contratos publicados; F0 e ADR-86/88/89 satisfeitas | Tools somente leitura; modelo fora das transações; IDs e versões revalidados; proposta inválida/obsoleta não grava operação; modo sem LLM/handoff funciona |
| Instrumentação mínima para observação | Claude e Codex, cada qual em suas pastas | Critérios e classes de dado vigentes; configuração de exportador resolvida | Versão do agente/prompt/catalog identificável; contagens e tempos definidos; sem conteúdo pessoal ou texto livre em métricas por padrão |

### Gate de saída da F1a

- Evals aprovadas sem preço ou política inventados e sem violação dos critérios bloqueadores.
- Catálogo carregado, validado e publicado com preservação da versão anterior diante de falha.
- Revisão humana e execução seguem o kernel; nenhuma ação externa sai do modelo.
- Versão, prompt, modelo e catálogo identificados para reproduzir a avaliação.
- Observabilidade necessária à F1b validada, orçamento e protocolo preparados e versão declarada
  estável para uso supervisionado.
- Documentação viva e passagem de trabalho atualizadas; revisões e CI exigidos pelas regras do repo
  aprovados.

## A · Protocolo proposto para a F1b

### Antes do início

Registrar no issue de sincronia e na instalação do piloto, sem publicar dados privados:

- versão do sistema, prompt, modelo, pack e catálogo;
- responsável por operação, coleta, revisão e decisão do gate;
- baseline e unidade de comparação;
- holdout sorteado por conversa, conforme a ADR-76, ou alternativa previamente justificada se o
  volume não permitir;
- definições de elegibilidade, aproveitamento correto, intervenção/handoff, abandono, conclusão,
  tempo poupado e custo, com denominadores explícitos;
- amostra mínima, limites de qualidade e custo, método de cálculo e regra para estender a janela;
- política de acesso, retenção e agregação dos dados medidos.

Os valores de amostra, ganho esperado e limites econômicos dependem do perfil e orçamento do piloto;
este plano não os fixa. Zero violação de preço, política, autorização ou confirmação permanece
obrigatório independentemente da amostra.

### Durante e ao encerrar

- Supervisionar o uso e registrar versão e mudanças materiais. Não misturar versões sem segmentação.
- Medir aproveitamento correto contra catálogo/política, tempo humano em casos comparáveis,
  intervenção, abandono/conclusão e custo técnico e humano.
- Revisar incidentes e falsos positivos; qualquer violação bloqueadora interrompe a liberação e
  retorna para correção e nova avaliação.
- Ao completar a janela mínima, verificar representatividade. Se insuficiente, estender a janela;
  não completar lacunas com estimativas.
- Registrar evidências agregadas, limitações, decisão (passa, corrige e repete, ou não avança),
  responsável e próximas ações. O gate só passa quando critérios e amostra forem atendidos.

## Como transformar esta proposta em execução

1. A pessoa que orienta e os donos de fase aprovam ou ajustam esta decomposição.
2. A equipe Claude publica os contratos da F1 e registra as decisões necessárias.
3. O integrador confere no issue #16 a F0, os riscos e as dependências concluídas.
4. Criam-se issues e cartões individuais com IDs reais, dono, escopo de pasta, ADRs, aceites, testes,
   `pare_se` e dependências. Cartões Codex declaram o produtor do contrato.
5. `python scripts/contexto.py <ID>` deve gerar pacote completo e sem bloqueio antes da execução.
6. Ao concluir a F1a, registrar a versão estável e preencher o protocolo da F1b antes de começar a
   janela de observação.
