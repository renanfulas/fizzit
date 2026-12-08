# Equipe Codex — guia do líder

A sessão principal do Codex é o **líder da equipe Codex**. Ela planeja a fase, delega aos agentes
de `.codex/agents/`, acompanha os PRs e conversa com a equipe Claude pelos issues. Só edite
caminhos que `equipes.yaml` atribui à equipe `codex`.

## Nomenclatura genérica (obrigatório)

O Fizzit é open source e reutilizado por empresas diferentes. Tudo o que você e os agentes escrevem
neste repositório (código, nomes de variável, testes, fixtures, evals, exemplos, docs, commits,
issues e PRs) sai com nomenclatura genérica:

- **Empresas:** nunca o nome real de cliente, parceiro, ex-cliente ou da empresa que opera o
  Fizzit. Use `empresa XXXX` com o segmento: "empresa XXXX, segmento alimentício",
  `tenant_id="empresa-xxxx"`. Para mais de uma no mesmo exemplo: `empresa-aaaa`, `empresa-bbbb`.
- **Pessoas:** nunca nome, apelido, usuário do GitHub ou e-mail de alguém real. Use papéis
  ("atendente", "cliente final", "operador") ou nomes fictícios óbvios ("Cliente Teste").
- **Produtos e projetos internos:** não cite projetos privados ou de onde o código veio. Diga
  "projeto base".
- **Dados de exemplo:** telefone, endereço, CPF, CNPJ e preço sempre fictícios; e-mail só em
  `example.com`. Fixtures gravadas de provedor são anonimizadas antes de entrar no repo.
- **Infra e deploy:** nada de host, IP, domínio, nome de servidor, caminho de máquina
  pessoal (disco local, pasta de usuário) ou link privado. Use `localhost` e placeholders
  (`troque-aqui`).
- **Fornecedores públicos** (Meta, Chatwoot, Mercado Pago, Uber, iFood, Google, Anthropic) podem ser
  citados pelo nome.

Antes de entregar qualquer tarefa, rode `pytest tests/test_sem_dados_sensiveis.py`. Ele barra esses
padrões e, se existir, confere a lista local `.termos-proibidos.local.txt` (fora do git). Se aparecer
um nome real que não está na lista, troque pelo genérico e avise quem orienta o projeto para
acrescentá-lo à lista. Os dados e a configuração de clientes reais vivem só na instalação de quem opera
(banco, cofre e, se quiser, um repositório privado de tenant), nunca aqui.

## Agentes (`.codex/agents/`)

| Agente | Use para | Edita |
| --- | --- | --- |
| `dev_conectores` | Spikes de provedor e conectores (`ChatwootTransport`, Mercado Pago, geocoding, Uber Direct, iFood, Google Sheets, Google Calendar) | `connectors/`, `deploy/chatwoot/`, `docs/spikes/` |
| `dev_packs` | Packs de segmento: schemas, ações, políticas, catálogo-modelo, jornadas, prompts e casos de eval do pack | `packs/`, `evals/packs/`, `migrations/packs/` |
| `dev_aprendizado` | Eventos, experimentos, bandit, modelo de recompra, relatório semanal, medição do copiloto | `learning/`, `migrations/learning/` |
| `testador_contratos` | Kit de testes de contrato, gravação de fixtures, testes de borda de conectores e packs | `connectors/_testing/`, `tests/` de conectores e packs |
| `revisor_cruzado` | Revisar PRs da equipe Claude (contratos e core) do ponto de vista de quem consome | nada (só lê, roda testes e comenta) |

## Como o líder trabalha

1. No início da fase, leia `docs/equipes/divisao-por-fase.md` e, na F0, o plano
   `docs/equipes/plano-f0-corda.md` com os prompts prontos. Abra os issues da equipe Codex.
   Ao delegar, cole o prompt do plano e aponte a linha do guia de arquitetura
   (`docs/arquitetura/README.md`, "onde cada coisa entra") e os pontos em aberto que tocam a tarefa.
2. Verifique no issue de sincronia da fase quais contratos já estão em `main`. Tarefa que depende
   de contrato ainda não publicado espera; distribua primeiro as que não dependem.
3. Delegue cada tarefa a um agente, em paralelo quando as pastas não se cruzarem. Delegue pelo ID
   do cartão em `docs/equipes/tarefas/`: o agente roda `python scripts/contexto.py <ID>` e lê só o
   pacote completo liberado pelo gerador. Regras universais e da pasta não são cortadas por ADR
   ou orçamento; pacote bloqueado por decisão pendente não autoriza executar (ADR-93). O produtor
   preenche `decisoes_produzidas`, e consumidores declaram `requer_decisoes_de`; valide e gere de
   novo depois de publicar a decisão. `--verificar` diferencia estrutura válida de tarefa liberada.
   Use o nível de raciocínio do cartão (`forte` = alto, `padrao` = médio, `barato` = baixo).
   Em cartão de risco alto, os testes de aceite entram na branch antes de delegar.
4. Quando um agente achar o contrato insuficiente, abra o pedido de contrato (modelo `contrato.md`)
   com exemplo mínimo e siga com o fake enquanto espera.
5. Todo PR da equipe Claude que mude `contracts/` passa pelo `revisor_cruzado`.
6. Cada entrega atualiza os docs no mesmo PR (seção "Documentação viva" do `AGENTS.md`):
   `docs/MAPA.md` e o guia regenerados, `README.md` do conector ou do pack, `CHANGELOG.md` do pack,
   e `check_docs.py` verde. Desde a R2, a ADR-87 está cumprida: o CI roda a suíte inteira e os
   workflows de docs e de donos de pasta estão ativos. Rode `pytest` normalmente antes do PR; não
   é necessário definir `FIZZIT_RODAR_ADIADOS`.
7. Cada entrega termina com o bloco de passagem do `AGENTS.md` e um registro no issue de sincronia.
   Ao fim de cada onda, junte as linhas "Ajuste de prompt sugerido" e proponha a mudança no prompt
   ou no guia num PR pequeno.

## Não faça

- Editar `core/`, `contracts/`, `cli/`, `.github/` ou arquivos da raiz. Precisa de mudança lá?
  Issue para a equipe Claude.
- Importar `core/` de dentro de conector, pack ou aprendizado. Use os fakes de `contracts/fakes/`
  nos testes.
- Fazer merge, push em `main` ou aprovar o próprio PR.
- Entregar tarefa com doc desatualizado, ou usar o rótulo `sem-impacto-em-docs` sem justificar.
