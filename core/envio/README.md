# core/envio

Camada 5 do core (ADR-78): controle bot/humano e sua versão, admissão de envio, status de entrega,
templates e canal da equipe. Regras gerais em [`core/AGENTS.md`](../AGENTS.md). Hoje há o controle
bot/humano, a admissão da resposta do bot (C0.6) e a carga que a leva ao canal (C0.21).

## Controle bot/humano (C0.6; ADR-54, ADR-58, ADR-66, ADR-96, ADR-115)

O estado bot/humano é a versão de controle do core; só `assumir`, `devolver_ao_bot` e
`encerrar_atendimento` a mudam. Quem os chama é a gravação da leitura, por
`core.conversas.api.ControlePeloCanal`: o atendente assume ao escrever e devolve ao encerrar o
atendimento (C0.24; ADR-115). O status da conversa no Chatwoot não
conta (ADR-96, condição 4). Resposta que já estava na outbox cai na admissão, com o alerta
`precondicao_invalida` da outbox.

| Nome | Uso |
| --- | --- |
| `Controle` | `BOT` ou `HUMANO`. |
| `EstadoDoControle(conversa_id, controle, versao)` | Imutável. |
| `estado_do_controle(tx, conversa_id)` | Só lê, sem trava; conversa sem registro está com o bot, versão 0. |
| `assumir(tx, conversa_id)` | O humano toma a conversa: trava a linha, sobe a versão e passa a `HUMANO`; já com o humano, devolve o estado sem mudar a versão. |
| `devolver_ao_bot(tx, conversa_id)` | Volta ao `BOT` com versão nova; já com o bot, nada muda. |
| `encerrar_atendimento(tx, conversa_id)` | Uma pessoa encerrou o atendimento: `BOT`, sempre com versão nova. A resposta de antes do encerramento não sai, mesmo que o bot já estivesse no controle. |
| `PedidoDeResposta(conversa_id, origem, destinatario, versao_controle, carga, confere=False)` | Resposta do bot montada pelo servidor; use `montar_resposta`. `origem` é a chave da origem na outbox, só com ids opacos; `versao_controle` é a lida na etapa 1 do turno; `repr` sem `carga`. |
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

## A mensagem na carga da outbox (C0.21; ADR-108, ADR-110)

A carga guarda o `Envio` inteiro, cifrado, menos a chave de idempotência. Cada tentativa o refaz só
dela; por isso a última mensagem vista não muda entre as tentativas.

| Nome | Uso |
| --- | --- |
| `montar_resposta(..., capacidades, para, conteudo, ultima_entrada_em, conversa, ultima_vista)` | O `PedidoDeResposta` do bot. Canal que declara `confere_antes_de_enviar` leva a `ultima_vista` e exige que ela exista (`ValueError`); canal que não declara vai sem ela e funciona como antes. |
| `carga_do_envio(para, conteudo, ...)` | A carga de quem não é resposta do bot: o aviso transacional vai sem `ultima_vista` e não é conferido (ADR-58). |
| `montar_envio(carga, chave_idempotencia)` | No provedor ligado pelo `bootstrap/`, o `Envio` da tentativa. Carga que não é de envio levanta `CargaInvalida`, sem mostrar o conteúdo. |
| `resposta_em_aberto(tx, conversa_id)`, `conversas_com_resposta_em_aberto(tx)` | Se há resposta conferida ainda não terminada. O turno seguinte espera por ela. |

Template que substitui um texto porque a janela fechou leva a mesma `ultima_vista` do texto.

Fica para depois: aguardando humano (ADR-66: confirmação, horário e prazo do banco, alerta de prazo
vencido), aviso ao atendente dos transacionais enviados durante o atendimento humano, status de
entrega, templates e canal da equipe.

## Mensagem escalada (ADR-131, #137)

A mensagem que o sistema desistiu de enviar sozinho espera a decisão do gerente, e não segura a
conversa: o turno seguinte sai sem esperar por ela.

| Nome | Uso |
| --- | --- |
| `listar_escalados(tx, pessoa)` | O que espera decisão na conta, sem texto nem dado do cliente. `PermissionError` para quem não decide. |
| `reenviar_escalado(tx, pessoa, operacao, desde=)` | Devolve a mensagem à fila e grava na auditoria quem decidiu. Ela ainda passa pelo `ConferenteDoControle` e pela conferência do canal: com uma pessoa na conversa, não sai. |
| `descartar_escalado(tx, pessoa, operacao, desde=)` | Encerra a mensagem sem enviar, com o mesmo registro. |

As duas últimas devolvem a `Decisao` de `core/autorizacao`: na recusa, quem chama confirma a transação
antes de responder, senão a auditoria se perde. A mensagem não diz de que loja é: com uma loja na conta,
decide o gerente dela; com mais de uma, só o gerente da conta inteira. Só entra operação de
`acao="enviar_mensagem"`; cobrança e estorno têm regra própria.
## Nota privada do copiloto (C1.10; ADR-58, ADR-79, ADR-125)

| Nome | Uso |
| --- | --- |
| `NotaARegistrar(conversa_id, origem, versao_controle, conversa, texto)` | A nota de um turno. O texto é dado pessoal: só fica em `carga`, sem número de cartão e fora de `repr`; fora do contrato levanta `CargaInvalida`, sem mostrá-lo. |
| `registrar_nota(tx, chave, pedido)` | Na transação do `Copiloto.aplicar`: operação `conversacional` com `acao="publicar_nota"` (`ACAO_NOTA`), agregado conversa e a versão de controle. Mesmas recusas de `responder` e mesma conferência na admissão. Conversa de outra conta levanta `ContaDivergente`. |
| `montar_nota(carga, chave_idempotencia)` | No provedor ligado pelo `bootstrap/`, o `contracts.nota.PedidoDeNota` da tentativa. |

A nota não leva a precondição `confere_a_conversa` e tem fila própria (`destinatario` derivado do id
da conversa): pendente ou sem resultado, não segura o turno seguinte nem a resposta ao cliente; só as
notas seguintes da mesma conversa esperam por ela.

## Tabela (`migrations/core/202612101220_claude_envio_controle.sql`)

| Tabela | Colunas | Observação |
| --- | --- | --- |
| `core.envio_controle` | `tenant_id`, `conversa_id`, `controle`, `versao`, `atualizado_em` | Chave `(tenant_id, conversa_id)`; `controle` em `bot`/`humano` |

RLS forçada pela política de `core/base` e classe `interna` em cada coluna.

## Referência assinada de comando da equipe (ADR-91)

`ReferenciasDaEquipe` (`dominio/comando_da_equipe.py`) emite uma referência versionada com conta,
loja, pedido, revisão, ação, versão, destinatário e validade, assinada com um segredo dado pela
instalação. A resolução exige origem e identidade autenticadas e a ação esperada. Quem chama só
depois abre a sessão da conta, e quem aplicar o comando confere crachá e escopo atuais: a referência
sozinha não autoriza nada.

Ainda não há quem chame. Antes de um canal real: o corpo da referência é assinado, mas **legível**
(ids internos em base64), e a ADR-91 pede referência opaca; e o formato não é de botão de provedor.

## Link de detalhe de uso único (C2.6; ADR-74, ADR-92)

`LinksDaEquipe` (`servicos/links.py`) emite, abre e revoga o link que leva o atendente ou o gerente
ao detalhe de um pedido, que não vai na mensagem de WhatsApp. O link **complementa o login**: quem
chama `abrir` já autenticou a pessoa e passa o id dela. O texto leva só conta, id do registro e um
segredo aleatório, assinados com chave própria, diferente da chave dos comandos; loja, pedido,
destinatário e validade ficam em `core.envio_link`, que guarda apenas o resumo do segredo.

| Operação | Regra |
| --- | --- |
| `conta_do_link(token)` | Confere a assinatura, sem banco: serve à prévia (GET), que não consome nem mostra dados, e diz que conta abrir no POST. Não prova que o link vale. |
| `emitir(tx, destino, pessoa, agora=, expira_em=)` | Só para quem participa do canal da equipe da loja e pode ler pedidos; senão `None`. Sem validade padrão: ela vem da configuração de quem chama. |
| `abrir(tx, token, pessoa, agora=)` | POST autenticado. Confere conta, destinatário, validade, revogação e crachá atual, e consome numa atualização atômica. Devolve loja e pedido uma vez só. |
| `revogar(tx, pedido_id, agora=)` | Anula os links ainda não usados do pedido. Não confere quem pede. |

Toda recusa devolve `None` sem dizer o motivo, e não queima o link. A recusa que chega a um
registro é auditada: **confirme a transação também nesse caso**. Link de assinatura inválida, ou
aberto na sessão de outra conta, não toca o banco.

Restaurar o banco para um ponto anterior ao uso ou à revogação devolve o link como pendente até ele
vencer; login, destinatário e crachá continuam exigidos. O procedimento de restauração precisa anular
os links pendentes quando houver quem os emita.

Quem chama ainda não existe. A rota HTTP precisa de: autenticação do navegador; `GET` sem
transação; `POST` com proteção contra envio forjado de outro site; `Cache-Control: no-store`;
política de referência `no-referrer`; o link redigido de todo log de acesso e trace; e limite de
taxa, porque cada recusa grava uma linha de auditoria. Quem emite confere que o pedido é da loja;
quem mostra o pedido lê o pedido **da loja devolvida**.

| Tabela (`migrations/core/202701011200_claude_envio_link.sql`) | Colunas |
| --- | --- |
| `core.envio_link` | `tenant_id`, `id`, `pessoa_id`, `loja_id`, `pedido_id`, `resumo`, `criado_em`, `expira_em`, `consumido_em`, `revogado_em` |

