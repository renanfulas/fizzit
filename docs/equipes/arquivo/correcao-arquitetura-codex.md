# Correção da revisão de arquitetura · equipe Codex

> **Arquivado em 2026-12-15.** Registro histórico: não é fonte de regra, plano nem estado. O que vale hoje está nos docs mestres ([`MAPA`](../../MAPA.md), [`decisoes`](../../decisoes.md), [`arquitetura`](../../arquitetura/README.md)).

## Autorização e estado

A orientação do projeto autorizou nesta conversa: "corrija tudo isso" e "Pode corrigir tudo que os
subagentes encontraram". A autorização inclui as correções apontadas em arquivos da equipe Claude.
Esta é uma exceção de ownership restrita a esta entrega. Os donos em `equipes.yaml` continuam
valendo; um futuro PR precisa do rótulo `excecao-dono`, revisão da equipe dona e aprovação humana.
Não houve publicação de issue ou PR, commit, push ou merge.

Branch de trabalho: `codex/f0-corrige-arquitetura`. O repositório ainda não tem commit inicial;
portanto não há base de comparação nem hash de entrega. Este registro descreve a mudança local.

O core, os contratos e as migrations ainda não estão implementados. Esta entrega corrige o desenho,
suas dependências e as proteções executáveis existentes. Os cenários de falha do produto são gates
das respectivas fases; documentação aprovada não significa garantia operacional já demonstrada.

## Cobertura dos achados

| Achado | Correção | Evidência de execução necessária |
| --- | --- | --- |
| Pagamento antes de outbox e recuperação | Outbox e operações duráveis precedem efeitos; F2 exige reconciliação | Crash antes e depois da chamada externa; resultado desconhecido sem nova cobrança |
| Chave primária incompatível com partição | Operacional/deduplicação sem partição temporal; histórico inclui chave temporal | Migration real aceita no Postgres e deduplicação preservada entre meses |
| Retenção por conta versus remoção de partição global | Expiração por conta/classe; remover partição só com todas as linhas expiradas | Duas contas com prazos diferentes preservam a de prazo maior |
| Pix tardio e reserva já liberada | Fechamento da cobrança antes da liberação normal; exceção limitada e monitorada | Pagamento antes do vencimento e aviso posterior não confirma recurso revendido |
| Roteador com cache desatualizado | Geração, validade e bloqueio do vínculo anterior; quarentena durável | Processo isolado perde invalidação e não escreve no dono antigo após troca |
| Restore repete efeitos e ressuscita exclusões | Modos de importação e estado suspenso, reconciliação e reaplicação | Backup anterior a pagamento/despacho e exclusão não repete efeito nem devolve dado apagado |
| Confirmação concorrente entre canais | Comparação atômica de revisão/estado por rascunho | Alteração e confirmação em canais diferentes disputam a mesma revisão |
| Bot envia durante tomada humana | Serialização e versão de controle; distinguir envio em trânsito | Assunção durante despacho bloqueia novos envios e cancela pendentes antigos |
| Download bloqueia ingress | Envelope e tarefa de captura na transação curta; downloader prioritário | Provedor de mídia indisponível não bloqueia o ACK após persistência |
| Revogação remota prometida como imediata | Confirmação no inbox, retry durável, reconciliação e janela monitorada | Remoção remota falha sem restaurar acesso no core; alerta acompanha pendência |
| Testes de plugins não coletados | Coleta padrão inclui todos os módulos e regressão em projeto temporário | Testes de conectores, packs e aprendizado são descobertos sem argumentos extras |
| Importação entre plugins permitida | Independência entre conectores e entre packs; kit só em testes | Plugin que importa outro falha no lint; teste pode usar o kit |
| Contratos aceitam dependências externas além de Pydantic | Lista de imports permitidos validada por AST; fakes e exemplos incluídos | Imports diretos, aninhados e de tipagem de dependência proibida reprovam |
| Subpacote sem `__init__.py` invisível ao lint | Guarda exige pacotes explícitos nas raízes monitoradas, inclusive suítes | Remover `__init__.py` faz o teste de arquitetura reprovar |
| Contrato `HumanInbox` sem tarefa produtora | Contrato, fake, exemplo e dependência condicionados ao spike | X0.4 só é liberada com o contrato escolhido publicado |
| `.env` real versionado ignorado | Inventário Git e rejeição pelo caminho, sem imprimir conteúdo | Arquivo forçado no índice é rejeitado; arquivo local ignorado permanece privado |
| C0.4 grande demais e sem ordem clara | Fatias de dados com dependências e aceite próprios | Entregas pequenas, camada de dados decidida antes das migrations |

As regras detalhadas ficam em [`../decisoes.md`](../../decisoes.md),
[`divisao-por-fase.md`](../divisao-por-fase.md), [`../../core/AGENTS.md`](../../../core/AGENTS.md)
e nas instruções de conectores, packs e aprendizado. As proteções existentes têm regressões em
`tests/`; ainda não há teste ponta a ponta do produto.

## Validação e passagem

Validação integrada no ambiente local:

- `.venv/Scripts/python -m pytest -q`: **61 passed**. Inclui projetos temporários que demonstram
  coleta de todas as áreas, falha real de fronteira, imports permitidos em contratos, subpacotes
  invisíveis ao lint e arquivos locais forçados no índice Git.
- `.venv/Scripts/ruff check .`: passou.
- `.venv/Scripts/mypy`: passou, 18 arquivos de código verificados.
- `.venv/Scripts/lint-imports --no-cache`: 10 regras mantidas, nenhuma quebrada.
- `.venv/Scripts/python scripts/check_docs.py --write`: mapa regenerado e validação passou.

Também foram corrigidas linhas longas existentes e a função sem tipo no gerador de mapa para
permitir a execução integral de Ruff e Mypy. A varredura de e-mail de exemplo usa o domínio exato,
com regressão para domínio que apenas termina com o mesmo texto.

Esses resultados verificam os guardas e a consistência documental. Ensaios de Postgres, pagamentos,
handoff, restauração e provedores reais aguardam as implementações descritas nos gates.

A revisão independente dos documentos e guardas terminou sem bloqueador no escopo local. Não
substitui a revisão da equipe dona nem a aprovação humana de um futuro PR. Os testes adicionais
pedidos depois desta correção têm registro próprio em
[`higiene-repositorio-codex.md`](higiene-repositorio-codex.md).

```text
Fase e tarefa: F0 · corrige achados da revisão de arquitetura
Branch e commit: codex/f0-corrige-arquitetura; sem commit inicial ou commit desta entrega
Arquivos: pyproject.toml, tests/, scripts/, AGENTS.md, README.md, core/AGENTS.md, docs/, instruções Codex
Cenário demonstrado: coleta e lint reprovam violações reais; Git barra ambiente real versionado
Comandos e resultado: pytest → 61 passed; ruff ok; mypy ok; lint-imports → 10 kept; check_docs ok
Contratos usados: nenhum publicado; dependência HumanInbox corrigida no planejamento
Docs: ADR-49 a ADR-56, quadro de fases, mapa, instruções e memória atualizados
Pendências: implementar e ensaiar os mecanismos do core nas fases e gates correspondentes
Precisa da outra equipe: revisão Claude da exceção de ownership antes do merge
```

## Correção do plano técnico · 2026-12-08

A orientação pediu "Faça todas as correções, por favor" após a discussão do plano. A autorização
abrange as correções apontadas nesta conversa, inclusive os documentos da equipe Claude; mantém os
donos de pasta e a revisão exigida antes de merge. Foi adotado como padrão de planejamento do piloto
o aceite da loja antes de emitir Pix. Isso não publica configuração de conta nem executa pagamento.

| Ponto da discussão | Correção aplicada no plano |
| --- | --- |
| Calendário e observação do copiloto | Construção e observação separadas; 14 dias contam após versão utilizável; calendário reestimado após F0 |
| Pedido pago sem aceite | Aceite antes da cobrança no piloto; recusa/silêncio encerra sem cobrar; cancelamento pago tem responsável, prazo e devolução reconciliada |
| Outbox após cancelamento | Precondição por agregado/revisão/estado na admissão; classe transacional não autoriza efeito incompatível |
| Preço congelado e disponibilidade atual | Snapshot com origem/versões/validade, revalidação operacional e revisão nova integral com nova confirmação/aceite |
| Metas e custo do piloto | Critérios numéricos iniciais propostos, perfil de pico obrigatório, ensaios e custo incluindo trabalho humano |
| Custo dos bancos | Comparar bancos lógicos e clusters independentes, conexões, recuperação e finalidade da réplica antes de provisionar |
| Crescimento e aprendizado por calendário | Expansão por demanda/capacidade, um provedor de entrega primeiro e gate de dados antes de ML |
| Quarentena sem cota de conta | Autenticação, limites por origem/célula, tamanho, deduplicação e rejeição explícita antes de persistir |

Fontes atualizadas: [`../decisoes.md`](../../decisoes.md), [`../plano.md`](../../plano.md),
[`divisao-por-fase.md`](../divisao-por-fase.md), [`criterios-piloto.md`](../criterios-piloto.md) e instruções
do core e das áreas Codex. O core, os contratos e as migrations continuam nas respectivas tarefas;
as regras novas incluem aceites de implementação futura, sem testes que finjam executar o produto.

### Validação desta etapa

Validação integrada desta etapa:

- `.venv/Scripts/python -m pytest -q`: **145 passed**, em 32,72 segundos.
- `.venv/Scripts/ruff check .`: passou.
- `.venv/Scripts/mypy`: passou, 20 arquivos de código verificados.
- `.venv/Scripts/lint-imports --no-cache`: 10 regras mantidas, nenhuma quebrada.
- `.venv/Scripts/python scripts/check_docs.py --write`: mapa regenerado; ADRs, links e mapa válidos.
- Revisão independente: sem bloqueador novo. Ajustes de precisão aplicados: dados por hipótese de
  aprendizado, ensaios de despacho na F3 e distinção entre tentativa aguardando admissão e efeito
  já em curso. Metas e orçamento pendentes continuam explicitamente sem aprovação operacional.

As alterações são de planejamento e instruções; não foi adicionado runtime. A suíte acima verifica
os guardas existentes e a consistência documental. Latência, carga, reserva, pagamentos e restauração
do produto precisam dos ensaios das fases indicadas, depois de implementados.

```text
Fase e tarefa: F0 · corrige plano técnico e critérios do piloto
Branch e commit: codex/f0-corrige-arquitetura; sem commit inicial ou commit desta entrega
Arquivos: docs/plano.md, docs/decisoes.md, docs/equipes/, docs/MAPA.md, core/AGENTS.md e instruções
Cenário demonstrado: desenho distingue aceite/cobrança, precondições, preço congelado e estado atual
Comandos e resultado: pytest → 145 passed; ruff ok; mypy ok; lint-imports → 10 kept; check_docs ok
Contratos usados: nenhum publicado; campos e aceites futuros especificados por fase
Docs: ADR-67 a ADR-71, critérios do piloto, cronograma, mapa e memória atualizados
Pendências: perfil e orçamento reais, implementação do core e evidências dos gates operacionais
Precisa da outra equipe: revisão Claude da exceção de ownership antes do merge
```

## Seis correções selecionadas · 2026-12-08

A orientação solicitou explicitamente: "Faça essas seis correções no plano técnico e nas regras do
projeto, incluindo idempotência, versão e validação do estado atual do pedido ao iniciar o preparo."
Isso autoriza a correção destes bloqueios do piloto, inclusive nos arquivos da equipe Claude e no
congelamento de decisões da ADR-77, sem alterar os donos nem dispensar revisão antes de merge.
As demais observações da auditoria, como os testes adiados da ADR-87 e o reespelhamento da ADR-75,
não fazem parte desta seleção.

O bootstrap já estava preparado no índice Git da `main`. Estas mudanças ficam na árvore de trabalho,
sem novo estágio, branch, commit ou publicação, preservando o índice preparado antes da tarefa.

| Correção | Regra e aceite |
| --- | --- |
| Portas de leitura | ADR-88: agente recebe Protocols de consulta por injeção; não importa fachada concreta de negócio. Regressão do lint preserva a composição no bootstrap e rejeita o caminho misto até efeitos |
| Transações do turno | ADR-89: claim/contexto curto, modelo fora de conexão/locks, tools em leitura curta e aplicação da proposta em transação nova com revalidação. APIs sem dados não recebem transação artificial |
| Início do preparo | ADR-90: notificação não autoriza; comando autenticado e idempotente confere revisão, versão, estado, aceite e pagamento. Iniciar e cancelar disputam a mesma transição; recibo repetido é histórico com estado atual |
| Conta do comando da equipe | ADR-91: referência assinada resolve conta; sessão aplica SET LOCAL e verifica o crachá/escopo atuais da identidade autenticada antes da ação. Telefone do operador não escolhe tenant |
| Links autenticados | ADR-92: autenticação e escopo antes do consumo e da exibição; preview não consome nem mostra dados, POST autenticado consome atomicamente. Encaminhamento e revogação são casos de aceite |
| Contexto obrigatório | ADR-93: regras root/pasta integrais, decisões vigentes e ampliações necessárias, manifesto do produtor e consumidores explícitos; decisão pendente ou orçamento insuficiente impede gerar pacote executável |

O manifesto usa `produz_decisoes` e `decisoes_produzidas` no produtor; consumidores declaram
`requer_decisoes_de`. A C0.13 está legitimamente pendente: a validação estrutural pode passar enquanto
a geração executável de seus consumidores é bloqueada. O teto estimado do pacote foi explicitamente
ajustado de 9 mil para 18 mil tokens para incluir as regras obrigatórias, sem truncamento; o tamanho
é estimativa, e a saída registra a condição de prévia incompleta quando falta a decisão futura.

As alterações de código desta seleção são do gerador de contexto, de suas regressões e da fronteira
de importação do agente. Nenhum comando de preparo, sessão autenticada ou serviço de pedido foi
implementado no core; os cenários correspondentes foram inseridos nos aceites da F2.

### Validação das seis correções

Resultados finais registrados após integração, regeneração e revisão independente.
