# core/envio

Camada 5 do core (ADR-78): controle bot/humano e sua versão, admissão de envio, status de entrega,
templates e canal da equipe. Regras gerais em [`core/AGENTS.md`](../AGENTS.md). Hoje (C0.6) só o
controle bot/humano e a admissão da resposta do bot.

## Controle bot/humano (C0.6; ADR-54, ADR-58, ADR-66, ADR-96)

O estado bot/humano é a versão de controle do core. O status da conversa no Chatwoot é só sinal
até o ensaio da pergunta 5 (ADR-96, condição 4): nada aqui lê, recebe ou simula esse status; só
`assumir` e `devolver_ao_bot` mudam o controle.

| Nome | Uso |
| --- | --- |
| `Controle` | `BOT` ou `HUMANO`. |
| `EstadoDoControle(conversa_id, controle, versao)` | Imutável. |
| `estado_do_controle(tx, conversa_id)` | Só lê, sem trava; conversa sem registro está com o bot, versão 0. |
| `assumir(tx, conversa_id)` | O humano toma a conversa: trava a linha, sobe a versão e passa a `HUMANO`; já com o humano, devolve o estado sem mudar a versão. |
| `devolver_ao_bot(tx, conversa_id)` | Volta ao `BOT` com versão nova; já com o bot, nada muda. |
| `PedidoDeResposta(conversa_id, origem, destinatario, versao_controle, carga)` | Resposta do bot montada pelo servidor (C0.9); `origem` é a chave da origem na outbox, só com ids opacos; `versao_controle` é a lida na etapa 1 do turno; `repr` sem `carga`. |
| `responder(tx, chave, pedido)` | Na transação de escrita do turno (etapa 3), com a trava da linha: versão diferente dá `RespostaRecusada("controle_mudou")`, humano no controle dá `RespostaRecusada("humano_no_controle")`, e nada vai para a outbox. Senão registra em `core.efeitos.api.registrar_operacao` uma operação `conversacional` (`acao="enviar_mensagem"`, agregado `RefAgregado("conversa", conversa_id)`, `versao_controle` do pedido) e devolve `RespostaRegistrada(operacao_id)`. |
| `ConferenteDoControle()` | `ConferenteDePrecondicoes` de `core/efeitos` para a operação conversacional: na transação de admissão do despachante, com a mesma trava, devolve `None` só se o bot está no controle na versão da conferência; qualquer outro caso (humano, versão nova, outro agregado, classe transacional, sem versão) dá `"controle_mudou"` e a operação termina `bloqueada`. O `bootstrap/` o registra roteando pela **classe** (`conferencia.classe is CONVERSACIONAL`) ou pelo agregado `"conversa"`, nunca só pelo tipo do agregado (achado A3 do #69; o composto de `tests/apoio.py` é o modelo). |

Barreira no registro (A3): `core.efeitos` recusa com `PedidoInvalido` toda operação conversacional
cujo agregado não seja `"conversa"` (`AGREGADO_CONVERSA`), na construção do pedido e de novo em
`registrar_operacao`. Assim uma oferta do kernel não pode virar conversacional de outro agregado e
escapar do conferente do controle (critério 5).

Serialização (ADR-54): tomada, devolução, `responder` e `ConferenteDoControle` fazem `INSERT ...
ON CONFLICT DO NOTHING` (bot, versão 0) e `SELECT ... FOR UPDATE` na mesma linha. A tomada que
chega durante o registro de uma resposta espera o commit dele e sobe a versão depois; a resposta
registrada com a versão antiga cai na admissão. Só a operação `conversacional` carrega a versão; o
aviso `transacional` (pedido confirmado, pagamento recebido) segue as ADR-50 e ADR-68, sai durante
o atendimento humano e a fila do destinatário continua (ADR-58, ADR-79).

Decisão desta tarefa: a conversa não tem revisão comercial, então a operação conversacional
registra `revisao=0` e `versao=versao_controle`; a validade de domínio que importa é a versão de
controle, conferida a cada tentativa.

Fica para depois: aguardando humano (ADR-66: confirmação, horário e prazo do banco, alerta de prazo
vencido), aviso ao atendente dos transacionais enviados durante o atendimento humano, status de
entrega, templates e canal da equipe.

## Tabela (`migrations/core/202612101220_claude_envio_controle.sql`)

| Tabela | Colunas | Observação |
| --- | --- | --- |
| `core.envio_controle` | `tenant_id`, `conversa_id`, `controle`, `versao`, `atualizado_em` | Chave `(tenant_id, conversa_id)`; `controle` em `bot`/`humano` |

RLS forçada pela política de `core/base` e classe `interna` em cada coluna.
