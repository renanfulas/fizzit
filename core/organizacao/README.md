# core/organizacao

Camada 10 do core (ADR-78): empresa, marca, loja e local de estoque da conta, ligados por relações
e não por uma árvore rígida (ADR-19). Regras gerais em [`core/AGENTS.md`](../AGENTS.md).

A conta não é tabela aqui: o diretório de contas é do plano de controle (ADR-81); o core usa o
`tenant_id` da sessão.

## Tabelas (`migrations/core/202612081010_claude_organizacao.sql`)

| Tabela | Colunas | Observação |
| --- | --- | --- |
| `core.organizacao_empresa` | `tenant_id`, `id`, `nome`, `nome_cadastral_cifrado` | O nome cadastral é o de quem recebe (C2.10), só cifrado. O CNPJ ainda não existe; entra em coluna própria, cifrada e com índice cego |
| `core.organizacao_marca` | `tenant_id`, `id`, `nome` | O que o consumidor vê |
| `core.organizacao_loja` | `tenant_id`, `id`, `empresa_id`, `nome`, `fuso` | Fuso IANA; horário e fuso vêm da loja |
| `core.organizacao_local_estoque` | `tenant_id`, `id`, `nome` | |
| `core.organizacao_loja_marca` | `tenant_id`, `loja_id`, `marca_id` | Relação N:N |
| `core.organizacao_local_estoque_loja` | `tenant_id`, `local_estoque_id`, `loja_id` | Relação N:N |
| `core.organizacao_credencial` | `tenant_id`, `id`, `tipo`, `empresa_id`, `marca_id`, `loja_id`, `segredo_cifrado`, `atualizada_em` | Migration `202612091000_claude_organizacao_credencial.sql`. Exatamente um dono (`CHECK num_nonnulls(...) = 1`), FKs compostas para empresa, marca e loja, uma vigente por `(tenant_id, tipo, dono)` (índices únicos parciais), segredo só cifrado (`bytea`, classe `sensivel`) |

Chave `(tenant_id, id)` com UUIDv7, FKs compostas por `tenant_id` (uma linha não aponta para outra
conta), índices começando por `tenant_id`, RLS forçada com a política de `core/base` e classe de
dado por coluna. `tenant_id` tem `CHECK` de formato (id da ADR-105; o `CHECK` antigo, mais largo, continua, na migration
`202612081020_claude_organizacao_formato_conta.sql`), o mesmo que a sessão de `core/base` confere
antes do banco. Detalhes da política em [`core/base/README.md`](../base/README.md).

`nome` (empresa, marca, loja, local de estoque) é um rótulo interno escolhido pela loja, não dado
cadastral. O nome cadastral da empresa fica cifrado em coluna própria: `gravar_nome_cadastral` e
`ler_nome_cadastral` recebem a chave da conta. Ele aparece na página de pagamento e na conversa
(ADR-136), por isso nome com 11 dígitos ou mais, com qualquer separador, é recusado. O CNPJ entra em tarefa futura (ADR-37,
ADR-95).

## Api (`core.organizacao.api`)

`criar_empresa`, `criar_marca`, `criar_loja`, `criar_local_estoque`, `ligar_marca_a_loja`,
`ligar_local_estoque_a_loja`, `fuso_da_loja`, `nome_da_loja`, `empresa_da_loja` (`None` fora da conta), `lojas_da_conta` (pares loja e empresa), `marcas_da_loja` e `locais_estoque_da_loja`. Toda
função recebe a transação aberta pelo ponto de entrada (`core.base.api.transacao`) e nunca
confirma nem desfaz (ADR-82). A conta é a da transação; não há parâmetro de conta. Fuso inválido
levanta `FusoInvalido` antes do banco.

## Credenciais no escopo dono (ADR-45, ADR-72, ADR-11)

Credenciais de pagamento, canal e entrega (`TipoDeCredencial`) pertencem à empresa, à marca ou à
loja, nunca à conta inteira. Escopos aceitos por tipo (`escopos_aceitos`, na ordem de procura):

| Tipo | Escopos | Por quê |
| --- | --- | --- |
| `pagamento` | loja, empresa | O recebedor do Pix vem da empresa da loja que vendeu (ADR-45). A marca não tem empresa e se liga a lojas de empresas diferentes (N:N, ADR-19): pagamento na marca mandaria o Pix de uma loja para o recebedor de outra empresa. Recusado na `api` (`EscopoInvalido`) e no banco (`CHECK organizacao_credencial_pagamento_sem_marca`, migration `202612091020_claude_organizacao_credencial_pagamento.sql`). |
| `canal` | loja, marca, empresa | O número do consumidor é um por marca, ou por loja com número próprio (ADR-72). |
| `entrega` | loja, marca, empresa | |

- `guardar_credencial(tx, chave, *, tipo, segredo, empresa_id=None, marca_id=None, loja_id=None)`:
  exatamente um dono entre os escopos aceitos para o tipo; nenhum, mais de um ou escopo não aceito
  (pagamento na marca) levanta `EscopoInvalido` antes do banco, segredo vazio
  levanta `ValueError`. O segredo é cifrado na aplicação com a chave da conta
  (`core.base.api.cifrar`), com tipo, escopo e dono no dado associado: o cifrado copiado para outro
  dono não abre. Nenhum parâmetro de SQL leva o segredo em claro. Guardar de novo no mesmo
  `(tipo, dono)` substitui o cifrado e devolve o mesmo id.
- `resolver_credencial(tx, chave, *, tipo, loja_id, marca_id=None) -> CredencialResolvida`: procura
  na loja que vende, depois na marca (só se informada e ligada à loja; marca solta é ignorada) e
  depois na empresa da loja. Pagamento ignora a marca: só loja e empresa da loja. Não cai para outro tipo, outra
  empresa nem a conta. Sem credencial, ou loja fora da conta da transação, levanta
  `CredencialAusente`.
- `CredencialResolvida` é imutável (`tipo`, `escopo`, `dono_id`, `segredo`); `repr` e `str` não
  mostram o segredo.
- Chave de outra conta levanta `core.base.api.ChaveDeOutraConta` antes de ler qualquer tabela.
  Nada aqui loga.
