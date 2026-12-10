# core/envio

Camada 5 do core (ADR-78): controle bot/humano e sua versão, admissão de envio, status de entrega,
templates e canal da equipe. Regras gerais em [`core/AGENTS.md`](../AGENTS.md); outbox em
[`core/efeitos/README.md`](../efeitos/README.md).

## Controle bot/humano (C0.6; ADR-54, ADR-58, ADR-66, ADR-96)

O estado bot/humano é a **versão de controle do core**. O status da conversa no Chatwoot é só
sinal até o ensaio da pergunta 5 do spike (ADR-96, condição 4): nada aqui o lê, recebe ou simula;
só `assumir` e `devolver_ao_bot` mudam o controle.

| Nome (`core.envio.api`) | Uso |
| --- | --- |
| `estado_do_controle(tx, conversa_id)` | Só lê. Conversa sem registro está com o bot, versão 0. |
| `assumir(tx, conversa_id)` | O humano toma a conversa: sobe a versão e passa a `HUMANO`, com trava na linha do controle. Já com o humano, devolve o estado sem mudar a versão. |
| `devolver_ao_bot(tx, conversa_id)` | Sobe a versão e volta a `BOT`; já com o bot, nada muda. |
| `responder(tx, chave, PedidoDeResposta(...))` | Etapa 3 do turno, sob a mesma trava: versão atual diferente da do pedido dá `RespostaRecusada("controle_mudou")`; humano no controle dá `RespostaRecusada("humano_no_controle")`; nos dois casos nada vai para a outbox. Senão registra em `core.efeitos` uma operação `CONVERSACIONAL` (`acao` `enviar_mensagem`) do agregado `RefAgregado(AGREGADO_CONVERSA, conversa_id)`, com a versão de controle do pedido, o destinatário e a carga, e devolve `RespostaRegistrada(operacao_id)`. |
| `ConferenteDoControle()` | `ConferenteDePrecondicoes` de `core.efeitos` para `AGREGADO_CONVERSA`. Na admissão do despachante, sob a mesma trava: `None` só se o controle está com o bot na versão da operação; `"controle_mudou"` em qualquer outro caso (humano, versão outra, sem versão de controle, outro tipo de agregado, outra conta). O `bootstrap/` o registra para esse tipo; os outros tipos seguem com o conferente do dono. |

`conversa_id` é o id da conversa no core (`core.conversas.api.Reivindicacao.conversa_id`).

Por que funciona: tomada, devolução, registro da resposta e admissão de envio travam a mesma linha
(`SELECT ... FOR UPDATE`) e comparam a mesma versão (ADR-54). Quem precisa da trava cria a linha
`(bot, 0)` antes, para que uma tomada concorrente numa conversa sem registro não passe por baixo.
Tomada por humano faz a resposta conversacional antiga cair como `bloqueada` (`controle_mudou`) na
admissão e nunca ser reenviada; o aviso transacional (pedido confirmado, pagamento recebido) não
carrega versão de controle e segue (ADR-58). Resposta já admitida e em trânsito quando o humano
assume é tratada pela outbox (`core/efeitos`), sem atomicidade entre banco e rede.

Tabela (`migrations/core/202612101120_claude_envio_controle.sql`, RLS forçada):
`core.envio_controle` com chave `(tenant_id, conversa_id)`, `controle` (`bot` ou `humano`),
`versao` e `atualizado_em`, todas `interna`.

Ainda não existe: aguardando humano (ADR-66), status de entrega, templates e canal da equipe.
