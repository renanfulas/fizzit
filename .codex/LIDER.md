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
  `tenant_id="conta-aaaaaaaaaaaaaaaag"` (formato da ADR-105). Para mais de uma no mesmo exemplo:
  `conta-bbbbbbbbbbbbbbbbr`.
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

### Antes de distribuir trabalho

Confira o checkout e o histórico antes de concluir que falta plano, cartão ou implementação:

```bash
git status --short --branch
git worktree list
git log --all -20 --oneline
git log -1 --oneline origin/main
```

Atualize as referências remotas quando houver acesso. Procure o plano e o ID nas outras branches
com `git log --all -- <caminho>` e leia com `git show <ref>:<caminho>`; `rg` pesquisa apenas o
checkout atual. Use o worktree existente da tarefa depois de conferir seu estado. Com alterações
locais de outra tarefa, prepare um worktree separado. Registre o commit da base na passagem.

Código integrado, conclusão no `estado-tarefas.yaml` e gate operacional são verificações distintas.
Confira o corpo vigente do issue de sincronia e os gates que o semáforo ainda não representa;
comentário histórico e PR fechado não liberam uma tarefa. Sem acesso ao issue, registre a falta
de verificação e avance apenas na preparação que não dependa dele.

### Execução por dependências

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
   e `check_docs.py` verde. Desde a R2, a ADR-87 está cumprida e a lista de testes adiados está
   vazia: o CI roda a suíte inteira, com os workflows de docs e de donos de pasta ativos. Rode
   `pytest` normalmente antes do PR; testes com marcador `banco` precisam de Postgres real.
7. Cada entrega termina com o bloco de passagem do `AGENTS.md` e um registro no issue de sincronia.
   Ao fim de cada onda, reúna as linhas "Ajuste de prompt sugerido" e classifique rodadas de correção e trabalho repetido registrados na sincronia por causa observável (estado divergente, instrução ou aceite ambíguo, donos sobrepostos, dependência ou nova descoberta). Separe descoberta e revisão necessárias de retrabalho evitável; proponha ajuste de prompt ou guia quando a causa se repetir ou causar impacto claro. Não infira taxa ou percentual sem período e denominador comparáveis; registre mudanças em PR pequeno.

### Reduzir espera e retrabalho

- Use o [plano F1](../docs/equipes/plano-f1-corda.md) e a
  [revisão do ritmo](../docs/equipes/revisao-ritmo-f1.md) na preparação da fase. As referências de
  tarefa propostas no plano ainda precisam virar cartões reconhecidos pelo gerador.
- Para uma avaliação futura da F2 sem abrir cartões nem liberar execução, use o
  [prompt de planejamento F2](PROMPT_PLANEJAMENTO_F2.md); confirme os gates no estado atual antes
  de usá-lo.
- Libere o consumidor assim que o contrato específico dele estiver publicado e os gates da fase
  estiverem satisfeitos. Reserve um agente para revisão enquanto houver PR pronto; quem aguarda
  dependência pode preparar casos fictícios e exemplos de consumo no escopo autorizado.
- Defina um dono por conjunto de arquivos, inclusive testes e docs escritos à mão. O testador
  cuida do kit comum; combinar antes de editar a suíte que outro agente está implementando.
- No PR de conclusão Codex, atualize o próprio quadro e o estado canônico com evidência verificável
  da entrega. Pendência bloqueadora continua explícita; não marque como concluída pela existência
  do PR. Os estados da equipe Claude são atualizados por ela.
- Durante a implementação, rode os testes da fatia alterada; antes do PR, rode a suíte e as
  verificações exigidas pelo projeto. `pytest -n auto` é opcional quando `pytest-xdist` estiver
  instalado; os testes `banco` continuam exigindo Postgres real. Use o recurso existente, sem
  reduzir o CI ou considerar teste pulado como prova de banco.
- Antes de solicitar revisão, reúna os casos de fronteira do cartão: outra conta com o mesmo ID,
  revisão obsoleta, efeito com resposta perdida, exceção sem conteúdo pessoal e alerta indisponível.
  Peça nova revisão do código alterado após aprovação de segurança, conforme o protocolo.
- Quando a tarefa tocar credenciais ou cassetes, planeje casos para `Authorization`/`Proxy-Authorization`, repr e texto livre, escapes, aspas, padding, pontuação e cabeçalhos dobrados em LF/CRLF/CR. Cubra credenciais e prosa legítima, combinando as dimensões de maior risco. Meça separadamente o saneador e o ciclo gravar → salvar → abrir → reproduzir; inclua tempestades de aspas e menções repetidas nos tamanhos e limites do cartão, como 200 mil e 400 mil caracteres quando aplicável. Confirme o SHA remoto antes e depois da auditoria; se mudar, reaudite o novo head. Se surgir um achado bloqueador após a aprovação, considere-a suspensa mesmo que o SHA não mude; depois de resolver, reaudite e publique nova aprovação vinculada ao SHA revalidado.

## Não faça

- Editar `core/`, `contracts/`, `cli/`, `.github/` ou arquivos da raiz. Precisa de mudança lá?
  Issue para a equipe Claude.
- Importar `core/` de dentro de conector, pack ou aprendizado. Use os fakes de `contracts/fakes/`
  nos testes.
- Fazer merge, push em `main` ou aprovar o próprio PR.
- Entregar tarefa com doc desatualizado, ou usar o rótulo `sem-impacto-em-docs` sem justificar.
