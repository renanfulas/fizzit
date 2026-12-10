# Instruções para agentes (equipe Claude e equipe Codex)

Este repositório é o **Fizzit**: núcleo de atendimento e vendas multicanal (WhatsApp primeiro, depois site,
Instagram e qualquer canal por API) que instalamos e operamos para negócios de vários segmentos
(estilo FDE). Duas equipes de agentes
trabalham nele em paralelo: a **equipe Claude** (Claude Code) cuida do core, dos contratos e da
integração; a **equipe Codex** cuida de conectores, packs de segmento e aprendizado. Este arquivo
vale para as duas. O Claude Code o lê via `CLAUDE.md`; o Codex o lê direto.

## Leia antes de qualquer mudança (leitura por tarefa)

Leia o que a tarefa pede, não tudo. Um agente que lê o repositório inteiro gasta contexto e mistura
regra antiga com nova.

1. A tarefa. Se ela tem cartão em `docs/equipes/tarefas/`, rode `python scripts/contexto.py <ID>`.
   Só execute com pacote completo e geração bem-sucedida: regras universais e da pasta são
   obrigatórias, junto das decisões vigentes da tarefa e das dependências (ADR-93). Dependência
   sem decisão publicada bloqueia a execução; prévia e validação estrutural não liberam o trabalho.
   Sem cartão, siga os itens abaixo.
2. `docs/arquitetura/README.md`: as regras que não se quebram (seção 1), a linha da tarefa em
   "onde cada coisa entra" (seção 5) e os pontos em aberto (seção 7), onde não se constrói ainda.
3. O `AGENTS.md` da pasta em que você vai trabalhar (`core/`, `controle/`, `contracts/`,
   `connectors/`, `packs/`, `learning/`).
4. Só as ADRs citadas pela tarefa, pela linha do guia ou pela tabela "Regras por assunto" abaixo,
   em `docs/decisoes.md`, mais as que a coluna de situação diz que as ampliam, corrigem ou
   substituem. Não leia o arquivo inteiro; em conflito, vale a ADR mais recente. Não
   reabra decisão sem motivo novo; para mudar, acrescente uma linha.
5. `equipes.yaml` para saber o dono de cada pasta, e o guia da sua equipe: `CLAUDE.md` (Claude) ou
   `.codex/LIDER.md` (Codex).

Para planejar uma fase, e não para executar uma tarefa: `docs/MAPA.md` (o que existe),
`docs/equipes/divisao-por-fase.md`, `docs/equipes/protocolo.md`, `docs/equipes/criterios-piloto.md`
e o resumo do plano em `docs/plano.md`.

## Documentação viva (faz parte de pronto)

Uma tarefa só está pronta quando os docs descrevem o código como ele ficou. Isso vale para toda
mudança, por menor que seja. O CI bloqueia a falta deles desde a R2 (ADR-87 cumprida); os passos abaixo valem para toda mudança.

No mesmo PR da mudança:

1. Rode `python scripts/check_docs.py --write` e faça commit do `docs/MAPA.md` e do
   `docs/arquitetura/README.md` regenerados.
2. Atualize o texto escrito à mão do `docs/MAPA.md` se a fase, o que está pronto ou o próximo passo
   mudou, e o do guia de arquitetura se um fluxo, processo, falha ou ponto em aberto mudou.
3. Atualize o `AGENTS.md` ou o `README.md` da pasta se uma regra, um comando ou um uso mudou.
4. Mudou contrato: nota em `contracts/CHANGELOG.md`. Mudou decisão: linha nova em `docs/decisoes.md`.
   Terminou ou mudou tarefa: `docs/equipes/divisao-por-fase.md`.
5. Rode `python scripts/check_docs.py` antes de abrir o PR.

Quando reativado, o CI reprova: mapa desatualizado, link quebrado, ADR citada que não existe, pasta com regras sem
`AGENTS.md`, contrato alterado sem changelog e PR que muda código sem mudar nenhum doc. A única
exceção é o rótulo `sem-impacto-em-docs`, com a justificativa escrita na descrição do PR. Na dúvida,
atualize o doc: um parágrafo a mais custa menos que um doc que mente.

## Princípio que não se negocia

O código monta o contexto, o modelo interpreta e **propõe**, o kernel **decide e executa**, o
registro de decisão guarda tudo. Em concreto:

- O modelo nunca escreve preço, horário, disponibilidade, prazo nem política. Ele devolve IDs e
  intenções; o texto com esses dados é montado pelo servidor a partir do banco.
- O modelo não tem tool com efeito. Ações (pedido, pagamento, despacho, agendamento) são executadas
  pelo kernel a partir do rascunho gravado, depois da confirmação da revisão exibida.
- A confirmação por botão (`confirmar:<rascunho>:<revisão>`) vai direto ao kernel, sem modelo.
- Nada de `if pack == ...` no core, nem de `if tenant == ...` em pack. Pack e conector não se
  conhecem: o pack declara capacidades, o tenant escolhe o conector.

## Fronteiras de pasta

| Pasta | Dono | Pode importar | Não pode importar |
| --- | --- | --- | --- |
| `contracts/` (inclui `contracts/fakes/`) | claude | só biblioteca padrão e `pydantic` | qualquer outra pasta do repo |
| `core/` | claude | `contracts/` | `connectors/`, `packs/`, `learning/` |
| `connectors/<nome>/` | codex | `contracts/` | `core/`, `packs/`, outro conector |
| `packs/<nome>/` | codex | `contracts/` | `core/`, `connectors/`, outro pack |
| `learning/` | codex | `contracts/` | `core/`, `connectors/`, `packs/` |
| `controle/` | claude | `contracts/` | `core/`, `connectors/`, `packs/`, `learning/` (plano de controle, ADR-81) |
| `bootstrap/` | claude | tudo | — (é o ponto de montagem: liga core, conectores e packs conforme a configuração do tenant) |
| `cli/` | claude | `bootstrap/`, `core/`, `contracts/` | `connectors/`, `packs/`, `learning/` direto |

O lint de importação (`import-linter`) e o teste de imports permitidos em `contracts/` aplicam esta
tabela no CI. O teste permite apenas biblioteca padrão, Pydantic e imports internos de contratos.
Quem precisa de algo que o contrato não oferece abre um pedido de contrato (ver protocolo);
não contorna a fronteira.

Exceção restrita aos módulos `tests` de conectores e packs: podem importar o kit
`connectors/_testing/` para rodar a mesma suíte contra fake e implementação. Código de produção não
importa esse kit nem módulos de teste. O CI coleta testes de todos os módulos com modo `importlib`
para permitir arquivos de teste homônimos em plugins diferentes.

Higiene do repositório: a suíte também inspeciona o inventário do Git, incluindo fontes novas antes
do primeiro commit. Cache, ambiente virtual, log, backup, banco local, fixture bruta, configuração
privada e marcador de merge pendente reprovam mesmo quando o arquivo é adicionado com `git add -f`.
Artefatos legítimos do produto precisam de dados fictícios e revisão do seu conteúdo. O wheel é
construído em diretório temporário e inspecionado nos testes: não distribui suítes nem arquivos locais.

Subpacotes Python dentro das raízes monitoradas precisam de `__init__.py`, inclusive suas suítes de
testes: o CI rejeita pastas invisíveis ao grafo do lint. A pasta `tests/` da raiz é suíte de
infraestrutura e pode usar o modo `importlib` sem virar pacote distribuído.

## Regras por assunto

O texto completo de cada regra está na ADR, em `docs/decisoes.md`; o resumo do que vale no core está
em `core/AGENTS.md`, e as regras que não se quebram, no guia de arquitetura. Esta tabela diz onde
procurar.

| Assunto | ADRs |
| --- | --- |
| Entrada, webhooks, limites antes da conta e quarentena | ADR-02, ADR-55, ADR-57, ADR-71, ADR-97 |
| Canais, capacidades e identidade por canal | ADR-07 |
| Números de WhatsApp e canal da equipe | ADR-72, ADR-74, ADR-84 |
| Comandos do operador com resolução segura de conta | ADR-91 |
| Entrega de mensagem, templates e ordem por destinatário | ADR-32, ADR-62, ADR-79 |
| Início do preparo, idempotência e estado atual do pedido | ADR-90 |
| Handoff, controle no envio e aguardando humano | ADR-54, ADR-58, ADR-66 |
| Rascunho, revisão, reserva e preço guardado | ADR-20, ADR-51, ADR-54, ADR-69 |
| Aceite da loja e Pix no piloto | ADR-62, ADR-67, ADR-73 |
| Preço decomposto, pagamento e estorno | ADR-09, ADR-10, ADR-25, ADR-63 |
| Efeitos externos e outbox | ADR-50, ADR-68 |
| Modelo, tools, portas de consulta e modo sem LLM | ADR-04, ADR-27, ADR-34, ADR-86, ADR-88, ADR-89 |
| Compromissos com o consumidor | ADR-24 |
| Organização da conta | ADR-19 |
| Tenancy, chaves e armazenamento | ADR-18, ADR-41, ADR-49 |
| RLS, camada de dados e cadastros | ADR-42, ADR-43, ADR-44 |
| Módulos, camadas e transação do core | ADR-78, ADR-80, ADR-82, ADR-88, ADR-89 |
| Plano de controle e roteamento | ADR-52, ADR-59, ADR-81 |
| Autorização por crachás e revogação | ADR-21, ADR-47, ADR-56 |
| Links de acesso autenticados e consumo de token | ADR-92 |
| Classificação de dados e cifra por conta | ADR-11, ADR-37 |
| Configuração publicada e dado operacional | ADR-12, ADR-22, ADR-64 |
| Credenciais no escopo dono | ADR-45 |
| Mídia | ADR-14, ADR-55 |
| Registro de uso e eventos de saída | ADR-15, ADR-16 |
| Isolamento operacional e observabilidade | ADR-06, ADR-85 |
| Pacote de conta, exclusão, backup e restore | ADR-38, ADR-39, ADR-53, ADR-60, ADR-65, ADR-75 |
| Packs, versões e plugins | ADR-03, ADR-17, ADR-23, ADR-33 |
| Aprendizado e gate de dados | ADR-05, ADR-70 |
| Testes, CI e verificações adiadas | ADR-29, ADR-83, ADR-87 |
| Escopo, avanço e congelamento de decisões | ADR-36, ADR-61, ADR-70, ADR-77 |
| Contexto obrigatório, manifesto de decisões e orçamento | ADR-93 |
| Índice cego, número de cartão e PII (LGPD) | ADR-11, ADR-37, ADR-95 |
| Dono do canal e transporte | ADR-01 (recusada), ADR-96 |

## Repositório aberto

O Fizzit é open source e é reutilizado por empresas diferentes. Nada aqui pode identificar cliente,
parceiro ou pessoa:

- Nenhum nome real de empresa cliente ou parceira. Use "empresa XXXX" com o segmento
  ("empresa XXXX, segmento alimentício"). Fornecedores públicos (Meta, Chatwoot, Mercado Pago,
  Uber, iFood, Google) podem ser citados.
- Nenhum telefone, e-mail, CPF, CNPJ, endereço, token, link privado ou caminho de máquina pessoal.
- Catálogos, conversas, fixtures e casos de eval usam dados fictícios ou anonimizados.
- Dados e configuração de cliente vivem só na instalação de quem opera (banco, cofre e, se quiser,
  um repositório privado de tenant), nunca neste repositório.
- `tests/test_sem_dados_sensiveis.py` barra esses padrões no CI. Cada pessoa pode manter uma lista
  local de termos proibidos em `.termos-proibidos.local.txt` (fora do git) para checar nomes reais.

## Regras de código

- Python 3.12, tipagem estrita (`mypy --strict` nas pastas novas), `ruff` limpo.
- Pydantic nas fronteiras: entrada de webhook, saída do modelo, payload de pack, resposta de provedor.
- Dinheiro em centavos inteiros (`int`), sempre com a moeda. Nunca `float` para valor.
- Datas em UTC no banco; exibição no fuso do tenant. Nunca use o fuso do servidor.
- Toda tabela de dados de conta tem `tenant_id`. Acesso aos dados só pela camada que faz `SET LOCAL app.tenant_id`
  dentro da transação; nunca `SET` de sessão.
- Toda chamada externa com efeito leva chave de idempotência. Retry só via outbox, nunca no turno.
- Idempotência conserva o resultado da operação; não torna vigente uma autorização antiga.
  `Iniciar preparo` é comando autenticado que confere revisão, versão e estado atuais do pedido,
  aceite e pagamento, disputando a transição com cancelamento (ADR-90). Aviso recebido não autoriza
  trabalho físico por si só. Repetição mostra recibo histórico e estado atual, sem reexecutar.
- APIs que acessam dados recebem transação curta do ponto de entrada; modelo e rede ficam fora
  dela. Claim/contexto e aplicação da proposta são transações distintas; tools usam consultas
  curtas só de leitura e a gravação revalida as versões capturadas (ADR-89).
- Tools recebem Protocols de consulta injetados; não importam fachadas concretas de negócio nem
  recebem sessão de escrita ou provedor com efeito (ADR-88).
- Comando do número compartilhado resolve conta por referência assinada verificada, nunca pelo
  número do operador. Depois de abrir a sessão da conta, confira identidade, crachá e escopo atuais
  antes da ação (ADR-91). Token de link não substitui autenticação do navegador (ADR-92).
- Webhook é aviso, não verdade: consulte o recurso na API do provedor antes de mudar estado.
- Nada de segredo no código, no repo do tenant ou em log. Variável nova entra no `.env.example`.
- Telefone, nome, endereço e dado de saúde nunca crus em log, evento de aprendizado ou trace.
- Número de cartão (Luhn válido e comprimento da bandeira do prefixo pela tabela IIN
  `FAIXAS_DE_BANDEIRA`, colado ou em grupos com até três separadores, sem vírgula nem dois-pontos)
  nunca é gravado, logado nem enviado ao modelo: campo de texto livre passa por
  `contracts.privacidade.redigir_cartoes` antes de gravar; id, telefone, `wa_id` e campo
  estruturado de payload nunca passam (telefone estrangeiro e id numérico ainda podem ter forma de
  cartão). Busca por telefone, e-mail ou documento usa índice cego com chave por conta
  (`indice_cego`), nunca o valor em claro nem `LIKE` (ADR-95).
- Teste que precisa de banco leva o marcador `banco` e roda contra Postgres real no CI (ADR-83).
- Os testes de estrutura e de docs rodam sempre (a lista de adiados de `tests/conftest.py` está vazia desde a R2, ADR-87); `pytest` sem variável roda tudo.
- Toda regra nova entra com o teste dela no mesmo commit. Todo comportamento do agente entra com um
  caso de eval.

## Migrations

- Nome com data e hora: `AAAAMMDDHHMM_<equipe>_<descricao>.sql` (ex.: `202701051030_codex_learning_events.sql`).
- Equipe claude: só em `migrations/core/`, schema `core`. Equipe codex: só em `migrations/packs/`
  (schemas `pack_<nome>`) e `migrations/learning/` (schema `learning`).
- Toda tabela nova de dados de conta: `tenant_id NOT NULL`, RLS com `FORCE ROW LEVEL SECURITY` e
  política por tenant. Diretórios globais do plano de controle têm permissões próprias e não recebem
  dado de conversa, pedido ou cliente.

## Commits e branches

- Branch com o prefixo da equipe e a fase: `claude/f0-rls`, `codex/f1-sheets-sync`.
- Mensagens em português, verbo na 3ª pessoa do presente, um passo com sentido por commit
  ("Valida linha da planilha antes de publicar o catálogo"). Sem "wip" ou "fix" solto.
- `main` sempre roda. Ninguém faz merge sem CI verde, revisão cruzada e aprovação humana.

## Critérios que bloqueiam qualquer entrega

1. Dado de um tenant visível ou alterável por outro.
2. Ação executada sem confirmação da revisão vigente, ou diferente da revisão confirmada.
3. Preço, horário ou política que não veio do banco.
4. Cobrança, pedido ou despacho duplicado.
5. Bot respondendo enquanto a conversa está com um humano.
6. Falha que deixa cliente sem resposta, pagamento sem pedido ou pedido sem aceite **sem gerar alerta**.

## Passagem de trabalho

Toda entrega (PR, fim de tarefa ou bloqueio) termina com este bloco, no PR ou no issue:

```text
Fase e tarefa: F1 · sync da planilha (#12)
Branch e commit: codex/f1-sheets-sync @ abc1234
Arquivos: connectors/google_sheets/**, evals/packs/restaurante/catalogo.yaml
Cenário demonstrado: planilha com linha inválida é descartada inteira; catálogo anterior segue valendo
Comandos e resultado: uv run pytest connectors/google_sheets -q → 41 passed; ruff ok; mypy ok
Contratos usados: Catalog v1
Docs: docs/MAPA.md regenerado; connectors/google_sheets/README.md criado
Pendências: preço com vírgula no formato "1.234,50" → issue #19, dono codex
Precisa da outra equipe: nada
Ajuste de prompt sugerido: o prompt do dev_conectores não dizia o formato do preço; incluir "1.234,50"
```

A última linha fecha o ciclo de melhoria: diga "nenhum" ou qual linha do prompt, do guia ou do
`AGENTS.md` teria evitado um erro ou uma pergunta desta tarefa. O líder de cada equipe junta essas
linhas ao fim de cada onda e propõe a mudança num PR pequeno.

## Fora do escopo até nova decisão

Console visual completo (antes do Gate Plataforma só a API), multi-idioma, app mobile próprio,
integração com PDV, segundo provedor de pagamento, receita por insumo, rede de franquia. Canais novos entram como conector, pelo contrato (ADR-07).
