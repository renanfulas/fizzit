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

**F0 · Fundação.** O repositório tem a estrutura, as regras das duas equipes e as verificações de
fronteira, de dados sensíveis e de documentação. A primeira fatia do core já inclui organização,
persistência com RLS e observabilidade; os contratos `ChannelTransport` e de domínio (C0.2 e C0.10)
e a decisão de dados (C0.13) foram concluídos. A fatia C0.1b do projeto base está em revisão no PR
#18. O estado das ondas está em [`equipes/divisao-por-fase.md`](equipes/divisao-por-fase.md).

A revisão de arquitetura corrigiu o desenho de efeitos externos, reserva/pagamento, roteamento,
restauração, concorrência, captura de mídia e revogação remota. As verificações executáveis cobrem
coleta de testes, independência entre plugins e arquivos de ambiente versionados. Implementar e
ensaiar os fluxos do produto continua pendente nas tarefas da fase. O registro e as evidências da
correção estão em [`equipes/correcao-arquitetura-codex.md`](equipes/correcao-arquitetura-codex.md).
A checagem adicional de arquivos, conteúdo público e pacote Python está em
[`equipes/higiene-repositorio-codex.md`](equipes/higiene-repositorio-codex.md).

A correção do plano separa construção e observação do copiloto, define aceite antes do Pix no piloto
e exige precondições por operação, snapshot comercial e limites antes do tenant. As metas propostas,
os campos de medição ainda pendentes e os gates de avanço ficam em
[`equipes/criterios-piloto.md`](equipes/criterios-piloto.md). Metas documentadas não são medições feitas.

A sexta revisão separou o número do Fizzit (canal da equipe) do número da marca (consumidor), definiu
a entrada do número do piloto antes do Gate Plataforma e congelou ADRs novas até o fim da F0
(ADR-72 a ADR-77). O levantamento de canais X0.5, a decisão C0.13 e os contratos C0.2/C0.10 estão
concluídos. Neste trabalho, o spike X0.1 e o ambiente local X0.2 do Chatwoot foram ensaiados; a
repetição de mensagem duplicou e a ADR-96 agora escolhe Chatwoot como transporte, sem espelhamento
paralelo pela Meta. O escopo de X0.4 está decidido; o PR #40 já alinhou a seção 7 em `main`. Os
cartões X0.4 e X0.6 declaram R3 como dependência e o semáforo bloqueia enquanto o integrador não
registrar sua conclusão com evidência; X0.6 também depende de P0.2. O prompt Codex reforça a consulta
ao issue #16 e a reconciliação segura após timeout. A conclusão original de X0.3 é registrada
separadamente de X0.3b.
A inbox WhatsApp/Meta aguarda acesso de teste. C0.1b segue em revisão no PR #18.

O core tem os 17 módulos da ADR-78 e a primeira fatia já inclui persistência de organização e
observabilidade. A ordem das camadas está no contrato do `import-linter` e `tests/test_core_modulos.py`
barra pasta não declarada, importação fora da `api`, domínio com dependência de infraestrutura e
tabela sem dono. A C0.6 (em revisão) acrescenta o envelope durável em `core/entrada`, o worker do
turno em `core/conversas` e o controle bot/humano em `core/envio`, ainda sem ligação no
`bootstrap/`.

O guia de arquitetura ([`arquitetura/README.md`](arquitetura/README.md)) reúne o system design e os
pontos em aberto. A revisão de 2026-12-08 virou as ADR-79 a ADR-84 (ordem de envio, camadas,
`controle/`, transação, Postgres no CI e número em espera), e a ADR-85 fixou OpenTelemetry e
Langfuse. O plano dos primeiros passos, com os prompts das duas equipes, está em
[`equipes/plano-f0-corda.md`](equipes/plano-f0-corda.md); a onda 3 (primeira conversa ponta a
ponta) está em [`equipes/plano-f0-onda3.md`](equipes/plano-f0-onda3.md).

As seis correções selecionadas pelo usuário estão nas ADR-88 a ADR-93: portas de consulta do
agente, transações curtas em torno do modelo, início do preparo autenticado/idempotente com estado
e versão atuais, resolução de conta no canal compartilhado, links autenticados e contexto
obrigatório com decisões das dependências. O gerador de contexto e o lint têm regressões próprias;
os comandos do produto continuam como aceites futuros, sem implementação de preparo declarada.

A preparação detalhada da F1, com recortes de cartões, prompts e dependências, está em
[`equipes/plano-f1-corda.md`](equipes/plano-f1-corda.md). O plano depende do gate F0 e
do registro no gerador pelo integrador. Os
[pedidos para Claude](equipes/pedidos-claude-fechamento-f0.md) e a
[revisão do ritmo](equipes/revisao-ritmo-f1.md) acompanham esta preparação.

## Pastas de código

<!-- gerado:inicio modulos -->
| Pasta | Equipe dona | Arquivos Python | Regras da pasta |
| --- | --- | --- | --- |
| `contracts/` | claude | 35 | `AGENTS.md` |
| `core/` | claude | 120 | `AGENTS.md` |
| `controle/` | claude | 6 | `AGENTS.md` |
| `bootstrap/` | claude | 2 | — |
| `cli/` | claude | 1 | — |
| `connectors/` | codex | 10 | `AGENTS.md` |
| `packs/` | codex | 0 | `AGENTS.md` |
| `learning/` | codex | 0 | `AGENTS.md` |
<!-- gerado:fim modulos -->

## Conectores e packs

<!-- gerado:inicio plugins -->
- Conectores: nenhum ainda
- Packs: nenhum ainda
<!-- gerado:fim plugins -->

## Contratos publicados

O histórico de cada contrato fica em [`contracts/CHANGELOG.md`](../contracts/CHANGELOG.md).

<!-- gerado:inicio contratos -->
- `contracts/canal.py`
- `contracts/classificacao.py`
- `contracts/conta.py`
- `contracts/dinheiro.py`
- `contracts/interpretacao.py`
- `contracts/midia.py`
- `contracts/modelo.py`
- `contracts/privacidade.py`
- `contracts/reconciliacao.py`
- `contracts/rotas.py`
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
<!-- gerado:fim migracoes -->

## Decisões

<!-- gerado:inicio decisoes -->
- Total: 100 decisões em [`docs/decisoes.md`](decisoes.md); a mais recente é a ADR-100.
- Ainda propostas: ADR-30.
<!-- gerado:fim decisoes -->

## Verificações que o CI roda

Desde a R2 (ADR-87 cumprida), todas as verificações abaixo rodam sempre: a lista de adiados em
`tests/conftest.py` está vazia e `pytest` sem variável roda tudo.

| Verificação | Onde | Estado |
| --- | --- | --- |
| Lint e tipos | `ruff` e `mypy` | Ativa |
| Nenhum dado sensível ou nome real | `tests/test_sem_dados_sensiveis.py` | Ativa |
| Artefatos locais, arquivos forçados no Git e marcadores de merge | `tests/test_repository_hygiene.py` | Ativa |
| Donos de pasta | `scripts/check_ownership.py` e `tests/test_ownership.py` | Ativa |
| Fronteiras de importação | `lint-imports` (configurado no `pyproject.toml`) | Ativa |
| Coleta de todas as áreas e independência entre plugins | `tests/test_architecture_guards.py` | Ativa |
| Módulos e camadas do core, `api` pública, domínio puro e dono de tabela | contrato de camadas no `pyproject.toml` e `tests/test_core_modulos.py` | Ativa |
| Conteúdo e metadados do wheel real, construído sem rede nos testes | `tests/test_distribution.py` | Ativa |
| Core sem nome de segmento | `tests/test_core_neutrality.py` | Ativa |
| Docs acompanham o código | `scripts/check_docs.py` e `tests/test_docs.py` | Ativa |
| Guia de arquitetura com seções, decisões, diagramas e módulos válidos | `tests/test_arquitetura.py` | Ativa |
| Cartões de tarefa válidos e pacotes de contexto dentro do orçamento | `scripts/contexto.py --verificar` e `tests/test_contexto.py` | Ativa |
| Título do PR cita a tarefa ou declara `sem-tarefa` | `scripts/check_pr_titulo.py` (workflow `pr-titulo`) e `tests/test_pr_titulo.py` | Ativa |
