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
| `reenviar_envio`, `descartar_envio` | não | sim | não | não |

Vários crachás da mesma pessoa: vale o maior nível entre os que cobrem o alvo.

## Api (`core.autorizacao.api`)

Toda função recebe a transação aberta pelo ponto de entrada e nunca confirma nem desfaz (ADR-82).

| Nome | Uso |
| --- | --- |
| `pode(tx, pessoa, acao, alvo, *, nivel, relacoes)` | Decisão pura, só lê. `nivel` é o mínimo pedido. |
| `escopos_visiveis(tx, pessoa, acao, *, nivel, relacoes)` | Ids das lojas da conta em que a pessoa pode. |
| `acessar(tx, pessoa, acao, alvo, *, objeto_id, nivel, relacoes)` | Decide como `pode` e grava auditoria do acesso sensível (conversas, financeiro, exportação, pedido completo) e da decisão sobre o envio escalado (ADR-131), inclusive a recusa. Devolve `Decisao` (use `.permitido`; não vira booleano, para a recusa não passar em silêncio): levantar desfaria a auditoria. Na recusa, o ponto de entrada confirma a transação antes de responder 403, senão a auditoria da recusa se perde. Precisa de transação de escrita. |
| `registrar_recusa(tx, pessoa, acao, alvo, *, objeto_id)` | Audita a recusa que a matriz não vê: o crachá cobre o alvo, mas aquele acesso não vale, como o link de outra pessoa, vencido ou já usado (ADR-92). Confirme a transação. |
| `contexto_do_bot(tx, bot, loja, candidatos)` | Só crachás de papel `bot` que cobrem a loja contam; sem eles o contexto sai vazio. Filtra os campos candidatos do modelo pelo crachá do bot: área sem nível some, `AGREGADO` não leva campo, `SEM_PESSOAIS` tira classe pessoal e sensível e recusa (`TypeError`) valor que não seja escalar no que sobra. |
| `conceder_cracha`, `revogar_cracha`, `criar_titular_da_conta` | Só quem gere crachás concede ou revoga; titular não se concede. Conceder e revogar se serializam por conta (trava nas linhas dos titulares, antes de conferir a permissão). Ambas gravam auditoria (`gerir_crachas`, `objeto_id` = id do crachá); revogar o último titular vigente levanta `UltimoTitular`. A remoção em destino remoto (ADR-56) é da Plataforma. |
| `participa_do_canal_da_equipe(tx, pessoa, loja, *, relacoes)` | Derivada dos crachás; bot não participa. |
| `validar_template_da_equipe`, `validar_modelo_da_equipe` | Só passam os campos `numero_pedido`, `loja`, `itens`, `total` e `botoes`, com classe não pessoal (ADR-74). Campo novo entra em `CAMPOS_PERMITIDOS`, com revisão. Nos modelos de dentro, todo campo precisa de classe não pessoal; tipo aberto (`dict`, `Any`) não é inspecionado. |

## Derivados, nunca gravados (ADR-47)

Crachá da agência vem como `RelacaoDaAgencia` (com `pessoa_id`; relação de outra pessoa é ignorada; bot só em loja e titular só na conta, como o CHECK; vigente, do plano de controle) e é calculado na
consulta; revogada ou vencida não gera crachá, e titular nunca é derivado. A tabela não tem papel
`agencia` (CHECK) nem coluna de participação no canal.

## Tabelas (`migrations/core/202612131000_claude_autorizacao.sql`)

| Tabela | Observação |
| --- | --- |
| `core.autorizacao_cracha` | `pessoa_id`, `papel`, `escopo_tipo` e exatamente o dono do escopo, com FKs compostas para empresa, marca e loja; `revogado_em` tira o acesso na hora. |
| `core.autorizacao_auditoria` | Só ids e categorias (`pessoa_id`, `acao`, escopo, `objeto_id`, `permitido`), nunca o dado. Gatilho recusa `UPDATE` e `DELETE`; `acao` só aceita o que está na matriz (`202612252200_claude_autorizacao_envio_escalado.sql`; ação nova pede outra migration). |

Todas as colunas são classe `interna` (`pessoa_id` é um id opaco); RLS forçada com a política por
conta.

## Decisões que valem aqui (ADR-127)

- A matriz de níveis é decisão de produto. O bot lê a conversa completa, com o telefone; a
  restrição ao contato do turno fica na porta de consulta (ADR-86), não na matriz.
- O contexto do bot não gera auditoria própria: no turno aplicado, o registro de decisão (ADR-34)
  guarda, cifrado e com retenção, o que o modelo recebeu. Não fica registro da tentativa recusada na
  revalidação (controle assumido por pessoa, crachá, configuração ou catálogo mudados,
  reivindicação perdida), da interrompida antes de gravar nem do turno que citou id fora da loja.

## Limites desta tarefa

Sem API de agência, heranças administrativas completas nem revogação remota (Plataforma).

## Pendências registradas (revisão de segurança, sem implementar)

B9 (auditar concessão recusada) segue na issue #134: a recusa levanta e desfaz a transação, então
quem registra é a camada que expuser a gestão de crachás, em transação própria. A exclusão da conta
com a auditoria imutável (ADR-39, ADR-60) também é da #134. `AGREGADO` ainda devolve área vazia.
