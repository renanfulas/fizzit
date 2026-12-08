# core/organizacao

Camada 10 do core (ADR-78): empresa, marca, loja e local de estoque da conta, ligados por relações
e não por uma árvore rígida (ADR-19). Regras gerais em [`core/AGENTS.md`](../AGENTS.md).

A conta não é tabela aqui: o diretório de contas é do plano de controle (ADR-81); o core usa o
`tenant_id` da sessão.

## Tabelas (`migrations/core/202612081010_claude_organizacao.sql`)

| Tabela | Colunas | Observação |
| --- | --- | --- |
| `core.organizacao_empresa` | `tenant_id`, `id`, `nome` | CNPJ e dado pessoal entram na C0.4b, com cifra |
| `core.organizacao_marca` | `tenant_id`, `id`, `nome` | O que o consumidor vê |
| `core.organizacao_loja` | `tenant_id`, `id`, `empresa_id`, `nome`, `fuso` | Fuso IANA; horário e fuso vêm da loja |
| `core.organizacao_local_estoque` | `tenant_id`, `id`, `nome` | |
| `core.organizacao_loja_marca` | `tenant_id`, `loja_id`, `marca_id` | Relação N:N |
| `core.organizacao_local_estoque_loja` | `tenant_id`, `local_estoque_id`, `loja_id` | Relação N:N |

Chave `(tenant_id, id)` com UUIDv7, FKs compostas por `tenant_id` (uma linha não aponta para outra
conta), índices começando por `tenant_id`, RLS forçada com a política de `core/base` e classe de
dado por coluna. `tenant_id` tem `CHECK` de formato (`^[a-z0-9-]{1,64}$`, migration
`202612081020_claude_organizacao_formato_conta.sql`), o mesmo que a sessão de `core/base` confere
antes do banco. Detalhes da política em [`core/base/README.md`](../base/README.md).

`nome` (empresa, marca, loja, local de estoque) é um rótulo interno escolhido pela loja, não dado
cadastral. A razão social da empresa entra na C0.4b como coluna própria, cifrada (ADR-37).

## Api (`core.organizacao.api`)

`criar_empresa`, `criar_marca`, `criar_loja`, `criar_local_estoque`, `ligar_marca_a_loja`,
`ligar_local_estoque_a_loja`, `fuso_da_loja`, `marcas_da_loja` e `locais_estoque_da_loja`. Toda
função recebe a transação aberta pelo ponto de entrada (`core.base.api.transacao`) e nunca
confirma nem desfaz (ADR-82). A conta é a da transação; não há parâmetro de conta. Fuso inválido
levanta `FusoInvalido` antes do banco.
