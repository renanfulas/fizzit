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

Uma tarefa só está pronta quando os docs descrevem o código como ele ficou (CI bloqueia, ADR-87).
No mesmo PR:

1. Rode `python scripts/check_docs.py --write` e faça commit do `docs/MAPA.md` e do
   `docs/arquitetura/README.md` regenerados; rode `python scripts/check_docs.py` antes do PR.
2. Atualize o texto à mão do `docs/MAPA.md` (fase, pronto, próximo passo) e do guia (fluxo,
   processo, falha, ponto em aberto) se mudaram, e o `AGENTS.md` ou `README.md` da pasta se uma
   regra, comando ou uso mudou.
3. Contrato: nota em `contracts/CHANGELOG.md`. Decisão: linha nova em `docs/decisoes.md`. Tarefa:
   `docs/equipes/divisao-por-fase.md`.

O CI reprova mapa desatualizado, link quebrado, ADR inexistente, pasta com regras sem `AGENTS.md`,
contrato alterado sem changelog e PR que muda código sem mudar doc; a única exceção é o rótulo
`sem-impacto-em-docs`, com justificativa na descrição. Na dúvida, atualize o doc.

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

O `import-linter` e o teste de imports de `contracts/` (só biblioteca padrão, Pydantic e imports
internos) aplicam esta tabela no CI. Quem precisa de algo que o contrato não oferece abre um pedido
de contrato (ver protocolo); não contorna a fronteira.

Exceção: módulos `tests` de conectores e packs podem importar `connectors/_testing/`; código de
produção nunca importa kit nem teste. Subpacote Python em raiz monitorada tem `__init__.py`. A suíte
inspeciona o inventário do Git: cache, venv, log, backup, banco local, fixture bruta, configuração
privada e marcador de merge reprovam, mesmo com `git add -f`. Detalhe: `docs/equipes/protocolo.md`,
seção 7.

## Regras por assunto

Texto completo na ADR (`docs/decisoes.md`); resumo no `core/AGENTS.md` e no guia de arquitetura.

| Assunto | ADRs |
| --- | --- |
| Entrada, webhooks, limites antes da conta e quarentena | ADR-02, ADR-55, ADR-57, ADR-71, ADR-97, ADR-110 |
| Canais, capacidades e identidade por canal | ADR-07 |
| Números de WhatsApp e canal da equipe | ADR-72, ADR-74, ADR-84, ADR-107 |
| Comandos do operador com resolução segura de conta | ADR-91 |
| Entrega de mensagem, templates e ordem por destinatário | ADR-32, ADR-62, ADR-79 |
| Início do preparo, idempotência e estado atual do pedido | ADR-90 |
| Handoff, controle no envio e aguardando humano | ADR-54, ADR-58, ADR-66, ADR-110, ADR-115 |
| Rascunho, revisão, reserva e preço guardado | ADR-20, ADR-51, ADR-54, ADR-69 |
| Aceite da loja e Pix no piloto | ADR-62, ADR-67, ADR-73 |
| Preço decomposto, pagamento e estorno | ADR-09, ADR-10, ADR-25, ADR-63 |
| Efeitos externos e outbox | ADR-50, ADR-68 |
| Modelo, tools, portas de consulta e modo sem LLM | ADR-04, ADR-27, ADR-34, ADR-86, ADR-88, ADR-89 |
| Compromissos com o consumidor | ADR-24 |
| Organização da conta | ADR-19 |
| Tenancy, chaves, id de conta, armazenamento | ADR-18, ADR-41, ADR-49, ADR-105, ADR-127 |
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
| Isolamento operacional e observabilidade | ADR-06, ADR-85, ADR-104 |
| Pacote de conta, exclusão, backup, restore e Postgres do piloto | ADR-38, ADR-39, ADR-53, ADR-60, ADR-65, ADR-75, ADR-101 |
| Packs, versões e plugins | ADR-03, ADR-17, ADR-23, ADR-33 |
| Aprendizado e gate de dados | ADR-05, ADR-70 |
| Testes, CI e verificações adiadas | ADR-29, ADR-83, ADR-87 |
| Escopo, avanço e congelamento de decisões | ADR-36, ADR-61, ADR-70, ADR-77 |
| Contexto obrigatório, manifesto de decisões e orçamento | ADR-93 |
| Índice cego, cartão, WAMID e saneador | ADR-11, ADR-37, ADR-95, ADR-98, ADR-102, ADR-103, ADR-111, ADR-112, ADR-113, ADR-114 |
| Canal e transporte | ADR-96, ADR-110 |

## Repositório aberto

O Fizzit é open source e é reutilizado por empresas diferentes. Nada aqui pode identificar cliente,
parceiro ou pessoa:

- Nenhum nome real de empresa cliente ou parceira. Use "empresa XXXX" com o segmento
  ("empresa XXXX, segmento alimentício"). Fornecedores públicos (Meta, Chatwoot, Mercado Pago,
  Uber, iFood, Google) podem ser citados.
- Nenhum telefone, e-mail, CPF, CNPJ, endereço, token, link privado ou caminho de máquina pessoal.
- Catálogos, conversas, fixtures e casos de eval usam dados fictícios ou anonimizados.
- Telefone de exemplo: NANP 555-0100 a 555-0199 ou Londres 020 7946 00xx (faixas reservadas para
  ficção) em qualquer arquivo; o padrão do projeto (DDD 11, celular 99999 e final 0000) e os poucos números da lista
  `TELEFONES_DE_FIXTURE` do scanner só em pasta de teste, exemplo ou fake. WAMID só sintético
  (`wamid.ficticio-0001`), inclusive escrito com escapes JSON.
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
- Idempotência conserva o resultado; não torna vigente uma autorização antiga. `Iniciar preparo`
  confere revisão, versão e estado atuais, aceite e pagamento; aviso recebido não autoriza trabalho
  físico; repetição mostra recibo histórico e estado atual, sem reexecutar (ADR-90; guia, regra 12).
- Modelo e rede ficam fora da transação curta; claim/contexto e aplicação da proposta são
  transações distintas (ADR-89; guia, regra 11). Tools recebem Protocols de consulta injetados, sem
  fachada de negócio, sessão de escrita nem provedor com efeito (ADR-88).
- Comando do número compartilhado resolve conta por referência assinada, nunca pelo número do
  operador; confira identidade, crachá e escopo atuais na sessão da conta (ADR-91). Token de link
  não substitui autenticação do navegador (ADR-92; guia, regra 13).
- Webhook é aviso, não verdade: consulte o recurso na API do provedor antes de mudar estado.
- Nada de segredo no código, no repo do tenant ou em log. Variável nova entra no `.env.example`.
- Telefone, nome, endereço, saúde e texto livre nunca crus em log, trace, erro ou aprendizado.
- Número de cartão (Luhn válido e comprimento da bandeira do prefixo pela tabela IIN
  `FAIXAS_DE_BANDEIRA`, colado, em grupos ou na forma impressa com separador repetido, ADR-111)
  nunca é gravado, logado nem enviado ao modelo: campo de texto livre passa por
  `contracts.privacidade.redigir_cartoes` antes de gravar; id, telefone, `wa_id` e campo
  estruturado de payload nunca passam (telefone estrangeiro e id numérico ainda podem ter forma de
  cartão). Busca por telefone, e-mail ou documento usa índice cego com chave por conta
  (`indice_cego`), nunca o valor em claro nem `LIKE` (ADR-95).
  WAMID embute o telefone: nunca cru em log nem trace (ADR-98).
- Teste que precisa de banco leva o marcador `banco` e roda contra Postgres real no CI (ADR-83).
- Testes de estrutura e de docs rodam sempre (lista de adiados vazia desde a R2, ADR-87).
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
- O título do PR cita o ID da tarefa entre parênteses ("Cria o schema com RLS (C0.4a)"); PR de
  integração lista todos os IDs que traz, "(C0.6, C0.17)"; PR sem tarefa escreve `(sem-tarefa)` no
  título ou leva o rótulo `sem-tarefa`. ID solto fora de parênteses não conta. O workflow
  `pr-titulo` (`scripts/check_pr_titulo.py`) reprova o resto;
  é esse ID que `python scripts/contexto.py --situacao <ID> --github` usa para achar os PRs.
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
Arquivos: connectors/google_sheets/**
Cenário demonstrado: linha inválida descarta a planilha inteira; catálogo anterior segue valendo
Comandos e resultado: uv run pytest connectors/google_sheets -q → 41 passed; ruff ok; mypy ok
Contratos usados: Catalog v1
Docs: docs/MAPA.md regenerado; README da pasta criado
Pendências: preço "1.234,50" → issue #19, dono codex
Precisa da outra equipe: nada
Ajuste de prompt sugerido: incluir no prompt do dev_conectores o formato "1.234,50"
```

A última linha fecha o ciclo de melhoria: "nenhum" ou qual linha do prompt, do guia ou do
`AGENTS.md` teria evitado um erro ou pergunta desta tarefa; o líder junta essas linhas ao fim de
cada onda e propõe a mudança num PR pequeno.

## Fora do escopo até nova decisão

Console visual completo (antes do Gate Plataforma só a API), multi-idioma, app mobile próprio,
integração com PDV, segundo provedor de pagamento, receita por insumo, rede de franquia. Canais novos entram como conector, pelo contrato (ADR-07).
