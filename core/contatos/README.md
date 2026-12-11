# core/contatos

Camada 6 do core (ADR-78): contato do consumidor, com dado pessoal cifrado pela chave da conta e
busca por igualdade via índice cego (ADR-11, ADR-37, ADR-95). Regras gerais em
[`core/AGENTS.md`](../AGENTS.md); cifra e chave do índice em [`core/base/README.md`](../base/README.md).

Identidade por canal, consentimento e opt-in de marketing ainda não existem aqui; entram em tarefas
futuras nas mesmas regras.

## Tabela (`migrations/core/202612091010_claude_contatos.sql`)

| Coluna | Tipo | Classe | Observação |
| --- | --- | --- | --- |
| `tenant_id` | `text` | `interna` | `CHECK` de formato da conta |
| `id` | `uuid` | `interna` | UUIDv7; chave `(tenant_id, id)` |
| `telefone_cifrado` | `bytea` | `pessoal` | Forma de `normalizar_telefone`, cifrada |
| `telefone_indice` | `text` | `pessoal` | `v<n>:<64 hex>`; único por `(tenant_id, telefone_indice)` |
| `email_cifrado` | `bytea` | `pessoal` | Forma de `normalizar_email`, cifrada; nulo junto com o índice |
| `email_indice` | `text` | `pessoal` | `v<n>:<64 hex>`; índice `(tenant_id, email_indice)` |
| `nome_cifrado` | `bytea` | `pessoal` | Só cifrado: não se busca por nome |
| `endereco_cifrado` | `bytea` | `pessoal` | Só cifrado |
| `criado_em` | `timestamptz` | `interna` | UTC |

RLS forçada com a política de `core/base`. Cada cifrado leva tabela, id do contato e campo no dado
associado: copiado para outra linha ou outro campo, não abre.

## Api (`core.contatos.api`)

- `registrar_contato(tx, chave, *, telefone, nome=None, email=None, endereco=None) -> UUID`:
  normaliza telefone e e-mail (formato inválido levanta `contracts.privacidade.IdentificadorInvalido`,
  sem o valor na mensagem, antes do banco), cifra na aplicação e calcula o índice cego com
  `chave_do_indice(chave)`. Só cifrado e índice vão ao SQL. O mesmo telefone em qualquer grafia
  devolve o id existente, sem mudar os dados dele.
- `buscar_por_telefone(tx, chave, telefone) -> UUID | None`: igualdade do índice cego com `tenant_id`
  primeiro; nunca `LIKE`, prefixo, expressão regular nem ordenação pelo índice.
- `ler_contato(tx, chave, contato_id) -> DadosDoContato | None`: decifra; `repr` e `str` de
  `DadosDoContato` não mostram nenhum campo.
- Toda função recebe a transação da etapa e nunca confirma nem desfaz (ADR-82). Chave de outra conta
  levanta `core.base.api.ChaveDeOutraConta` antes de tocar na tabela. Nada aqui loga; o teste
  `tests/test_log_sem_dado_pessoal.py` liga o log de SQL com parâmetros e confere que nenhum dado
  pessoal aparece.
- `nome` e `endereco` **não** são tratados como texto livre: são campos estruturados do cadastro e
  vão cifrados como chegam, sem `contracts.privacidade.redigir_cartoes` (ADR-95). Quem preenche
  esses campos a partir de texto do consumidor (por exemplo, extraído da conversa) redige número de
  cartão antes de chamar `registrar_contato`. Pendência registrada no issue #38 (item 11): a `api` de
  contatos passará a redigir `nome` e `endereco` com `contracts.privacidade.redigir_cartoes` antes
  de cifrar, para que a regra "cartão nunca é gravado" não dependa de quem chama; ainda não
  implementado, sem data.
- `VERSAO_DO_INDICE = 1`: a rotação grava o índice da versão nova (ADR-95).
