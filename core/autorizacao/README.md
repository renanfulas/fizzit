# core/autorizacao

Camada 9 do core (ADR-78): crachás, `pode()`, `escopos_visiveis()` e o contexto do bot, num ponto
único de decisão (ADR-21). Regras gerais em [`core/AGENTS.md`](../AGENTS.md).

## Modelo

Crachá é papel mais escopo (conta, empresa, marca, loja), herdado para baixo: conta cobre tudo,
empresa cobre as suas lojas, marca cobre as lojas em que está ligada, loja cobre só a si. Papéis
gravados: `titular` (só na conta, não delegável), `gerente`, `atendente` e `bot` (só numa loja).
Sem crachá vigente que cubra o alvo, a resposta é recusa. Loja que não existe na conta é recusada.

Níveis (`Nivel`): `NENHUM < AGREGADO < SEM_PESSOAIS < COMPLETO`. A matriz mínima
(`dominio/matriz.py`, teste parametrizado em `tests/test_matriz.py`, uma linha por papel e ação):

| Ação | titular | gerente | atendente | bot |
| --- | --- | --- | --- | --- |
| `ler_conversas` | completo | completo | completo | completo |
| `ler_pedidos` | completo | completo | completo | sem pessoais |
| `ler_estoque` | completo | completo | agregado | completo |
| `ler_catalogo` | completo | completo | completo | completo |
| `ler_financeiro` | completo | agregado | nenhum | nenhum |
| `ler_configuracao` | completo | nenhum | nenhum | nenhum |
| `ler_relatorios` | completo | completo | nenhum | nenhum |
| `exportar`, `gerir_crachas` | sim | não | não | não |

Vários crachás da mesma pessoa: vale o maior nível entre os que cobrem o alvo.

## Api (`core.autorizacao.api`)

Toda função recebe a transação aberta pelo ponto de entrada e nunca confirma nem desfaz (ADR-82).

| Nome | Uso |
| --- | --- |
| `pode(tx, pessoa, acao, alvo, *, nivel, relacoes)` | Decisão pura, só lê. `nivel` é o mínimo pedido. |
| `escopos_visiveis(tx, pessoa, acao, *, nivel, relacoes)` | Ids das lojas da conta em que a pessoa pode. |
| `acessar(tx, pessoa, acao, alvo, *, objeto_id, nivel, relacoes)` | Decide como `pode` e grava auditoria do acesso sensível (conversas, financeiro, exportação, pedido completo), inclusive a recusa. Devolve `bool`: levantar desfaria a auditoria. Precisa de transação de escrita. |
| `contexto_do_bot(tx, bot, loja, candidatos)` | Filtra os campos candidatos do modelo pelo crachá do bot: área sem nível some, `AGREGADO` não leva campo, `SEM_PESSOAIS` tira classe pessoal e sensível. |
| `conceder_cracha`, `revogar_cracha`, `criar_titular_da_conta` | Só quem gere crachás concede ou revoga; titular não se concede. A remoção em destino remoto (ADR-56) é da Plataforma. |
| `participa_do_canal_da_equipe(tx, pessoa, loja, *, relacoes)` | Derivada dos crachás; bot não participa. |
| `validar_template_da_equipe`, `validar_modelo_da_equipe` | Reprovam campo pessoal, sensível ou sem classe no template do canal da equipe (ADR-74). |

## Derivados, nunca gravados (ADR-47)

Crachá da agência vem como `RelacaoDaAgencia` (vigente, do plano de controle) e é calculado na
consulta; revogada ou vencida não gera crachá, e titular nunca é derivado. A tabela não tem papel
`agencia` (CHECK) nem coluna de participação no canal.

## Tabelas (`migrations/core/202612131000_claude_autorizacao.sql`)

| Tabela | Observação |
| --- | --- |
| `core.autorizacao_cracha` | `pessoa_id`, `papel`, `escopo_tipo` e exatamente o dono do escopo, com FKs compostas para empresa, marca e loja; `revogado_em` tira o acesso na hora. |
| `core.autorizacao_auditoria` | Só ids e categorias (`pessoa_id`, `acao`, escopo, `objeto_id`, `permitido`), nunca o dado. Gatilho recusa `UPDATE` e `DELETE`. |

Todas as colunas são classe `interna`; RLS forçada com a política por conta.

## Limites desta tarefa

Sem API de agência, heranças administrativas completas nem revogação remota (Plataforma). A
`api` de `organizacao` ainda não expõe empresa da loja nem a lista de lojas; o repositório lê só
esses ids de `core.organizacao_loja` até haver essas funções.
