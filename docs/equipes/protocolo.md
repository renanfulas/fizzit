# Protocolo de coordenação entre a equipe Claude e a equipe Codex

As duas equipes trabalham em paralelo sem editar as mesmas pastas. Elas se encontram em três
lugares: **contratos**, **issues** e **PRs com revisão cruzada**. Nenhum agente faz merge: quem
aprova é a pessoa que orienta o projeto.

## 1. Contratos primeiro

- Contrato = `Protocol` ou modelo Pydantic em `contracts/`, com pelo menos um exemplo em
  `contracts/examples/` e um fake em `contracts/fakes/` que passa nos testes de contrato.
- A equipe Claude publica os contratos da fase **antes** de a equipe Codex começar o trabalho que
  depende deles (datas em `divisao-por-fase.md`). Até lá, a equipe Codex trabalha no que não
  depende deles: spikes, fixtures, schemas de pack.
- Contrato publicado tem versão (`v1`, `v2`) no docstring e no `CHANGELOG` de `contracts/`.
- Mudança que quebra consumidor = versão nova, convivendo com a anterior até a outra equipe migrar.

### Pedido de contrato (da equipe Codex para a equipe Claude)

Abra um issue com o modelo `contrato.md`:

```text
Contrato: PaymentProvider v1
Falta: um jeito de cancelar cobrança pendente antes de emitir a da revisão nova
Exemplo mínimo: create_charge(...) → id "c1"; cancel_charge("c1") → status "cancelled"
Consumidores afetados: connectors/mercadopago, packs/restaurante
Bloqueia: codex/f2-mercadopago (pode seguir com stub até a resposta)
```

O `arquiteto-contratos` responde no próprio issue com a mudança em PR separado. O trabalho
dependente só espera esse PR; o resto segue.

## 2. Issues e quadro

- Uma tarefa = um issue, com o modelo `tarefa.md`. Rótulos: `equipe:claude` ou `equipe:codex`,
  `fase:F0` … `fase:F6`, e quando for o caso `contrato`, `bloqueado`, `seguranca`.
- Cada fase tem um issue de sincronia (`Sincronia F1`) onde cada equipe registra: contratos
  publicados, entregas prontas para integrar e bloqueios. É o único lugar de status entre equipes.
- Bloqueio entre equipes vira issue com rótulo `bloqueado` e o exemplo mínimo; nunca fica só num
  comentário de PR.

## 3. Branches e PRs

- Branch com prefixo da equipe e fase: `claude/f2-kernel-rascunho`, `codex/f2-mercadopago`.
- O primeiro commit do repositório é o bootstrap na `main`, aprovado pela pessoa que orienta o
  projeto, com identidade de commit sem nome ou e-mail pessoal (ADR-77). Depois dele, nenhuma
  mudança entra sem branch e PR, nem mesmo de docs.
- PRs pequenos, um cenário por PR. O CI roda `scripts/check_ownership.py`, que falha se o PR
  tocar pasta da outra equipe.
- Antes de abrir o PR: testes da pasta, `ruff` (check e format), `mypy`, lint de importação, `scripts/check_docs.py`
  com os docs atualizados (seção "Documentação viva" do `AGENTS.md`) e o bloco de passagem na descrição.

## 4. Revisão cruzada

| PR de | Revisado por | Olha principalmente |
| --- | --- | --- |
| equipe Codex | `revisor-cruzado` da equipe Claude | Uso correto do contrato, fronteiras de importação, idempotência, tenant, testes de contrato com fixtures |
| equipe Claude | `revisor-cruzado` da equipe Codex | Se o contrato atende os consumidores, exemplos e fakes, mensagens de erro, se nada quebra pack ou conector |
| qualquer um que toque dinheiro, tenant, webhook ou dado pessoal | também o `revisor-seguranca` (Claude) | Os seis critérios que bloqueiam entrega |

A revisão termina com um de três veredictos no PR: `aprovado`, `aprovado com pendências (issues
#…)` ou `bloqueado: <critério>`. Merge só com `aprovado` (ou pendências registradas) nas revisões
exigidas, CI verde e aprovação humana.

### Aprovação de segurança presa ao commit

Em PR com o rótulo `seguranca`, o `revisor-seguranca` registra a aprovação num comentário do PR,
uma linha, exatamente neste formato (sha de 7 a 40 caracteres hexadecimais minúsculos):

```text
revisao-seguranca: aprovado @ <sha>
```

Achado bloqueador encontrado depois da aprovação, inclusive no mesmo sha, se registra com outra
linha no mesmo formato, além da explicação em prosa:

```text
revisao-seguranca: bloqueado @ <sha>
```

O workflow `revisao-seguranca` (sem segredos) lê a última linha de estado, `aprovado` ou
`bloqueado`, na ordem dos comentários. A aprovação é estrita: só o formato exato, em minúsculas
(o que não casa deixa o check vermelho, que é o lado seguro). O bloqueio é tolerante: qualquer
linha com `revisao-seguranca: bloqueado`, com recuo, crases, marcador de lista, maiúsculas ou sem
sha, vale como bloqueio. Fim de linha CRLF (comentário escrito pela web ou `gh --body-file` no
Windows) é normalizado. Prosa que não cita `revisao-seguranca` não muda o estado. Com `bloqueado` por último, o
check reprova até uma aprovação posterior. Com `aprovado`, reprova se depois desse sha entrou commit
do PR que mude arquivo de `core/`, `contracts/`, `controle/` ou `migrations/`. Não contam merge de
main, commit que já está em main e mudança fora dessas pastas (como `docs/MAPA.md`). Só vale
comentário de quem tem associação OWNER, MEMBER ou COLLABORATOR com o repositório. Se o histórico
for reescrito (force push) e o sha aprovado sumir, o check reprova.

Comentário que cita `revisao-seguranca` (criado, editado, inclusive para tirar a linha, ou apagado)
reexecuta sozinho o check do head do PR (job `reexecuta-ao-comentar`, que roda com o código da
main). Se o check ainda estiver em andamento, o job espera ele terminar e então reexecuta; se não
conseguir reexecutar, o job fica vermelho e é preciso rodar "Re-run jobs". Um check verde não supera um bloqueio
posterior: confira a última linha de estado antes de integrar. Depois da correção e de nova revisão,
comente `revisao-seguranca: aprovado @ <sha do head revisado>`. Limites: o check ignora resolução de
conflito feita dentro de commit de merge e não protege contra autor que altere o próprio script; a
revisão humana do diff de `scripts/` e `.github/` cobre isso. Lógica em
`scripts/revisao_seguranca.py`, testada em `tests/test_revisao_seguranca.py`.

## 5. Integração

- Conflito de merge em `docs/MAPA.md` ou `docs/arquitetura/README.md` dentro de um bloco gerado
  (`<!-- gerado:... -->`): depois de trazer a main para a branch, rode
  `python scripts/check_docs.py --write`, adicione `docs/` ao índice e conclua o merge. O comando
  resolve sozinho os conflitos que estão só nos blocos e regenera tudo; conflito em texto escrito à
  mão ele recusa, e quem integra resolve esse trecho antes e roda de novo. O CI continua reprovando
  bloco desatualizado.

- A equipe Claude é a integradora: depois do merge de uma entrega da equipe Codex, ela liga a
  entrega ao core (configuração do tenant, roteamento, testes ponta a ponta).
- Ao fim de cada fase, o integrador roda o gate da fase em `main` e registra o resultado no issue
  de sincronia. A próxima fase começa a partir desse commit.

## 6. Conflitos e casos difíceis

- **Migrations:** nome com data e hora e schema próprio de cada equipe evitam colisão. Duas
  migrations que mexem na mesma tabela é erro de fronteira: abra issue.
- **Dependências:** a equipe Codex adiciona dependência no `pyproject.toml` num commit separado; o
  integrador resolve o lockfile.
- **ADR nova até o fim da F0 (ADR-77):** só para bloqueio no caminho do piloto ou com evidência de
  implementação ou de spike. Revisão de arquitetura feita só no papel espera a F0 terminar.
- **Discordância de desenho:** quem discorda escreve no issue o problema e um exemplo. A decisão
  fica com a pessoa que orienta o projeto e vira uma linha em `docs/decisoes.md`.
- **Algo urgente em pasta da outra equipe** (produção quebrada): a pessoa que orienta o projeto
  autoriza no issue, a correção entra com o rótulo `excecao-dono`, e a equipe dona revisa depois.

## 7. Higiene do repositório e subpacotes (movido do `AGENTS.md`)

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
