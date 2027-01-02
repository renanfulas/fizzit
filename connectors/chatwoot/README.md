# Conector Chatwoot

Este pacote liga uma caixa (inbox) do Chatwoot ao Fizzit, uma por conta. `build_chatwoot(descricao, configuracao, segredos)` devolve as peças que o `bootstrap/` usa:

| Peça | Contrato | O que faz |
| --- | --- | --- |
| `avisos` (`webhook.py`) | sem contrato: devolve `ConversaNoCanal` | Autentica o aviso e diz qual conversa ler |
| `leitor` (`leitura.py`) | `LeitorDeConversas` | Lista conversas e lê mensagens; só consulta |
| `transporte` (`transport.py`) | `ChannelTransport`, `ReconciliadorDeEnvio` e `LeitorDeStatusDeEntrega` | Confere, envia, reconcilia e relê o status de um envio |
| `notas` (`nota.py`) | `PublicadorDeNota` e `ConsultaDeNota` | No canal com [copiloto](../../bootstrap/README.md#copiloto-c17-c19), publica a nota privada para o atendente e a consulta pela chave |
| `baixador` (`audio.py`) | `BaixadorDeAudio` | Baixa o áudio de uma mensagem da caixa; só consulta (ADR-138) |

`mensagens.py` guarda a ordem e a classificação de autor, usadas pela leitura e pela conferência do envio: as duas não podem discordar.

O que está escrito aqui sobre o Chatwoot vem do código público da v4.17.1 e da v4.20.3 e foi testado contra um servidor falso com as mesmas regras (`tests/simulado.py`). Nada disso foi visto ainda num WhatsApp de verdade: o ensaio é a P0.2.

## Configurar no Chatwoot

1. **Usuário do token:** um agente só para o Fizzit, membro da caixa e **sem papel personalizado** (recurso da edição Enterprise). Com papel personalizado o Chatwoot esconde conversas da lista sem dar erro, e o conector não tem como perceber. Sem acesso à caixa, a leitura falha como definitiva. Evite administrador: funciona, mas pode mais do que o conector precisa, e para ele o Chatwoot devolve também a configuração do canal no provedor.
2. **Webhook da conta:** só o evento `message_created`. Os outros são ignorados, e `message_updated` chegaria a cada mudança de status. O segredo aparece na tela do webhook; vai no cofre como `segredos_do_aviso`. Na troca, ponha o novo e o antigo até o Chatwoot usar o novo.
3. **Canal:** caixa do WhatsApp (`Channel::Whatsapp`, ou Twilio com WhatsApp). Na caixa do tipo API, o Chatwoot não lê o texto como markdown, e as barras de proteção apareceriam para o cliente. Se a caixa é do Twilio, configure `limite_do_texto=1600`; o padrão, 4096, é o da API de nuvem do WhatsApp.
4. **Nomes e robôs:** o bot só volta a uma conversa quando o registro de "resolvida" traz o nome de uma pessoa da conta. Quem atende usa o Chatwoot em `pt_BR`, `pt`, `en` ou `es`. Não use o Captain (o assistente de IA do Chatwoot), e não dê a um robô, ao usuário do Fizzit e a uma pessoa o mesmo nome.

## Aviso

`avisos.conversa_a_ler(cabecalhos, corpo)` recebe o corpo cru e confere, nesta ordem: cabeçalhos presentes e no formato, hora assinada com no máximo 5 minutos de diferença, tamanho (`MAX_AVISO_BYTES`, 1 MiB) e o HMAC-SHA256 de `<hora>.<corpo>` ([`Webhooks::Trigger`](https://github.com/chatwoot/chatwoot/blob/v4.20.3/lib/webhooks/trigger.rb)). O JSON só é interpretado depois disso. A resposta é a conversa a ler, ou `None` quando o aviso é autêntico mas de outro evento ou de outra caixa. Recusa é `AvisoRecusado`, com um código sem nada do aviso.

A [rota do atendimento](../../bootstrap/atendimento/rota.py) recebe o POST em
`/avisos/chatwoot/{instalacao}/{canal}`. Ela limita o corpo a `MAX_AVISO_BYTES` e pede a
leitura pela fila, sem consultar o Chatwoot na requisição. O código não garante a meta de
responder em 5 s. Só para receber o corpo, a rota espera até 10 s por padrão e devolve 408
se esse prazo vencer. Em caso de falha, o [webhook de conta do Chatwoot](https://github.com/chatwoot/chatwoot/blob/v4.20.3/lib/webhooks/trigger.rb#L18-L32)
não repete o aviso. A varredura busca as conversas alteradas na caixa configurada.

Para investigar um aviso perdido, procure `avisos desde a partida` no log do processo que
recebeu o POST. A vigia registra os totais de `RotaDoAviso.contagem` por motivo. Os números
acumulam os avisos de todos os canais do processo desde a última partida.

- **401, `fora-do-prazo`.** Se a hora assinada diferir da hora da conferência em mais de
  5 minutos, a rota recusa o aviso. Se todos falharem assim, confira os relógios dos dois
  servidores. A varredura ainda pode encontrar as conversas.
- **429, `cota`.** Os avisos autenticados atingiram a cota por minuto do canal. Os avisos
  sem assinatura válida não gastam essa cota.
- **200, `ignorado`.** A rota ignora eventos de outra caixa ou de outro tipo. Se todos os
  avisos de `message_created` da caixa esperada forem ignorados, confira o `inbox_id`.
  Se ele apontar para outra caixa acessível, a varredura também consulta a caixa errada.
  Essa troca por si só não gera alerta.
- Avisos aceitos da mesma conversa contam separadamente, mas ocupam uma só vaga enquanto
  a conversa estiver na fila.
- Se faltar vaga para outra conversa da conta, a rota conta `fila-cheia` e também responde 200.
  A varredura cobre a perda.

## Leitura

`CanalChatwoot.nome_da_caixa()` consulta o nome atual da caixa configurada. Cada chamada usa
o cliente e o prazo de leitura do canal e faz um único `GET /api/v1/accounts/<account_id>/inboxes/<inbox_id>`.
O método devolve só o [nome informado pelo Chatwoot](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/views/api/v1/models/_inbox.json.jbuilder#L1-L4),
com a grafia original. Cabe à aplicação compará-lo com o nome esperado. Duas caixas podem ter o mesmo nome.

ID diferente do configurado, nome ausente, em branco ou de tipo inválido geram
`FalhaDeLeitura` com código `resposta-ilegivel`. Nesse caso a conferência fica inconclusiva.

A consulta gera o span `chatwoot.nome_da_caixa`. O conector omite o nome e o corpo da
resposta tanto no trace quanto no erro. Em logs e alertas, registre o resultado da
conferência sem incluir o nome recebido.

| Consulta | Rota do Chatwoot | Fim da lista |
| --- | --- | --- |
| `listar_alteradas` | `conversations?status=all&sort_by=last_activity_at_desc` | a primeira conversa anterior a `desde` |
| `listar_em_espera` | `conversations?status=all&sort_by=waiting_since_asc` | a primeira em que ninguém espera |
| `ler_mensagens` | `conversations/<id>/messages?before=<id>` | página com menos de 20 mensagens |

- **Página curta de conversas não é o fim.** O tamanho (25) é configurável na instalação (`CONVERSATION_RESULTS_PER_PAGE`), então o fim é a página vazia, e ela ainda é conferida com o total que o Chatwoot informa.
- **Lista vazia é conferida.** O Chatwoot responde 200 com lista vazia a quem não tem acesso à caixa ([`ConversationFinder`](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/finders/conversation_finder.rb)). Antes de dizer "não há conversa", o leitor consulta a caixa.
- **Filtro por tempo do Chatwoot não é usado:** `updated_within` devolve tudo sem paginar.
- **Ordem das mensagens:** a do registro no Chatwoot. Ele ordena por hora de registro e corta por id ([`MessageFinder`](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/finders/message_finder.rb)); como duas gravações simultâneas podem trocar as duas ordens, cada página repete as três últimas da anterior e o leitor descarta as repetidas.
- **Resposta que não se entende é falha**, inclusive um tipo de mensagem novo, uma lista fora de ordem ou uma mensagem de cliente sem contato.

### Autor

| No Chatwoot | Autor |
| --- | --- |
| `incoming` | cliente |
| `outgoing` com o nosso marcador | bot |
| `template` sem remetente (saudação, fora do horário, pesquisa) | automática |
| `outgoing` sem remetente e com `automation_rule_id` | automática |
| qualquer outra saída: atendente, celular (sem remetente), outro robô, assistente do Chatwoot | humano |
| nota privada e atividade | não aparecem |

Na dúvida é humano, e o bot não fala por cima. Consequências conhecidas:

- mensagem do bot apagada no painel perde o marcador e passa a ser de humano;
- na v4.17.1, anexo enviado por regra de automação não traz a regra e conta como de humano;
- mensagem de campanha também conta como de humano: a API não mostra a campanha.

### Encerramento (ADR-115)

O registro é a atividade com `content_attributes.activity` igual a `conversation_status_changed` e `resolved` ([`ActivityMessageHandler`](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/models/concerns/activity_message_handler.rb), igual na v4.17.1). O Chatwoot grava o mesmo registro quando quem resolve é uma pessoa, o contato, uma regra, um robô ou o tempo; só o texto muda, no idioma de quem resolveu. Por isso ele só vira `Encerramento` quando o texto é a frase de "resolvida por" seguida do nome exato de alguém de `GET /agents`, e nada mais:

| Idioma | Frase (`conversations.activity.status.resolved`) |
| --- | --- |
| `pt_BR` e `pt` | `Conversa foi marcada como resolvida por <nome>` |
| `en` | `Conversation was marked resolved by <nome>` |
| `es` | `La conversación fue marcada por <nome>` |

Não contam os nomes do usuário do Fizzit (`GET /api/v1/profile`), dos robôs (`GET /agent_bots`) e das regras de automação.

- **Primeira leitura.** Se a conversa está com o atendente, o bot segue calado até haver prova
  de que uma pessoa da equipe encerrou o atendimento. Isso exclui resolução por tempo, regra,
  contato, robô ou usuário do Fizzit, nome ausente da conta ou idioma fora da tabela. Se a espera
  vencer, o core gera um alerta. Idioma novo entra na tabela com o texto do código público do Chatwoot.
- **Falha de consulta.** O leitor só consulta perfil, pessoas e robôs se a página tiver um registro
  de resolução. As três consultas usam o mesmo prazo. Se qualquer uma falhar, a leitura inteira
  falha. O core mantém a conversa pendente para reler na próxima rodada. Após falhas
  consecutivas, emite alerta e passa a relê-la em rodízio. Respostas 401 e 403 são falhas
  definitivas da consulta.
- **Releitura.** Se quem resolveu a conversa mudou de nome ou saiu da conta, o leitor pode deixar
  de reconhecer o encerramento. Se o core já o aplicou, reler a mensagem do atendente com o mesmo
  id e a mesma hora de escrita não devolve a conversa ao atendente (#244).
- **Limites conhecidos.** Integração que resolve com o token de uma pessoa conta como pessoa.
  Falta confirmar o registro na caixa de WhatsApp (P0.2).

### Conteúdo

- `contato` é o id do contato no Chatwoot, para quem se responde; `remetente` é o telefone, ou o identificador quando o contato não tem telefone. Um nunca substitui o outro.
- `id_mensagem` é o `source_id` (WAMID). Ausente ou fora do formato, vale o id da mensagem.
- Texto escrito pelo Chatwoot no lugar do cliente (mensagem não suportada, apagada, formulário, ligação) vem como `None`.
- `midias` traz `<mensagem>-<anexo>` só para imagem, áudio, vídeo e arquivo. Localização e contato não viram mídia; a mensagem aparece mesmo assim.

### Leitura de escolhas

`LeitorChatwoot` mantém como texto o que o cliente digita, mesmo que coincida com o rótulo
ou o ID de uma opção. Os [testes sintéticos](tests/test_leitura.py) simulam `opcao_id`,
`submitted_values` ou `button` em `content_attributes` e também `button` na raiz da mensagem.
Em cada caso, o leitor mantém “Confirmar” em `texto` quando esse rótulo vem em `content`
e devolve `texto=None` quando `content=None`. Em todos os casos, `opcao_id` permanece `None`.

O formato e o retorno de um clique real seguem [não verificados](../../docs/spikes/canais.md#botões-do-whatsapp-em-mensagens-individuais).
A leitura de escolhas continua desligada. Antes de preencher `opcao_id`, é preciso definir
no contrato como tratar opções que o Fizzit não emitiu (#333) e garantir que o core processe
a escolha ou gere um alerta, mesmo sem copiloto (#305).

### Falhas

| Resposta | Código | Definitiva |
| --- | --- | --- |
| 401, 403 | `http-401`, `http-403` | sim: credencial ou acesso, só o operador resolve |
| 404 ao listar conversas, ou na conferência da lista vazia | `http-404` | sim: conta ou caixa errada na configuração |
| 404 ao ler a conversa, com a caixa respondendo, ou conversa de outra caixa | `conversa-inexistente` | não |
| 404 ao ler a conversa, sem a caixa responder (um proxy na frente do Chatwoot, por exemplo) | o da consulta à caixa | só 401 e 403 |
| 3xx, 429, 5xx | `http-<status>` | não |
| tempo esgotado, conexão caída | `sem-resposta` | não |
| JSON truncado, acima de 64 MiB ou fora do esperado | `resposta-ilegivel` | não |

### Limites da leitura

- **Hora em que a mensagem foi escrita.** O leitor usa `external_created_at` quando a hora é
  válida e não passa de `created_at`. Caso contrário, usa `created_at`, a hora do registro no
  Chatwoot. Se o Chatwoot ficar fora do ar, uma mensagem entregue depois pode parecer recente.
- **Resposta pelo celular apagada no painel.** Nos [testes sintéticos](tests/test_leitura.py),
  o eco mantém o id, a posição e a autoria humana. Se `external_created_at` desaparecer e
  `created_at` indicar outro segundo, o [core](../../core/entrada/README.md) trata a mensagem
  como nova. Na releitura sem o encerramento, o atendente reassume a conversa. Por padrão,
  o core espera pelo menos uma hora entre alertas `colisao` da mesma conversa, mesmo que
  vários horários mudem nesse intervalo.
- **Ensaio do eco na P0.2 (#256).** O [código de criação do eco na v4.20.3](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/services/whatsapp/incoming_message_base_service.rb#L164-L195)
  define `external_echo` sem atribuir `external_created_at` nesse trecho. Na caixa de WhatsApp
  de teste, confira primeiro se o eco traz `external_created_at`. Compare `created_at` e a hora
  lida antes e depois de apagar a mensagem no painel. Se a hora externa vier, confira também
  se foi preservada.
- **Espera sem mensagem.** Toda conversa nova nasce em espera no Chatwoot, mesmo a aberta por campanha. Ela aparece em `listar_em_espera` sem mensagem de cliente.
- **Empate na ordem.** Conversas com a última atividade no mesmo microssegundo não têm desempate no Chatwoot e podem trocar de página. Se alguém espera nelas, `listar_em_espera` as traz.

## Áudio (ADR-138)

`baixador.baixar(conversa, midia, prazo_em_segundos=)` acha a mensagem de `<mensagem>-<anexo>` na própria conversa (`messages?before=<mensagem+1>`), confere a caixa e a conversa e baixa o arquivo. Anexo que não é áudio devolve `None`; nada é guardado.

- **O endereço é sempre o da instalação.** O Chatwoot escreve o link com o endereço público dele (`FRONTEND_URL`); só o caminho e a consulta são usados, sobre a `base_url` configurada. O token da API não vai nesse pedido: o link já é assinado.
- **Armazenamento local.** O link redireciona para o disco da própria instalação, e o redirecionamento é seguido até 3 vezes. Com `ACTIVE_STORAGE_SERVICE` em armazenamento externo (S3 e afins), o redirecionamento sai para outro endereço, não é seguido e todo áudio vai para o atendente; só o armazenamento local é suportado.
- **O formato sai dos primeiros bytes**, não do nome nem do tipo informados pelo cliente. AMR e AAC puro não são aceitos.
- A leitura para pouco depois de 10 MiB, sem confiar no tamanho declarado.

Visto no Chatwoot local v4.20.3, caixa do tipo API, com um arquivo sintético: o link, o redirecionamento e o download. Falta ver o áudio de um WhatsApp de verdade (P0.2).

## Envio

A instalação fornece base URL, account ID, token de API, inbox ID e uma chave aleatória estável `chave_marcador` de pelo menos 32 bytes pelo cofre do tenant. A chave de marcador precisa permanecer estável para reconstruir a mesma HMAC após reinício; sua rotação exige encerrar tentativas pendentes antes de trocar a configuração. A base URL deve usar HTTPS; HTTP só é aceito para IP literal de loopback (`127.0.0.0/8` ou `::1`) em testes locais. O token e a chave são recebidos em memória e nunca aparecem em logs ou mensagens de erro.

O cliente HTTP não segue redirecionamentos. Qualquer resposta 3xx é devolvida como erro, sem encaminhar o token a outra origem nem repetir o POST. O prazo total configurado cobre conexão, envio e leitura da resposta, usando o [timeout total do `aiohttp`](https://docs.aiohttp.org/en/v3.12.9/client_quickstart.html#timeouts) e DNS assíncrono. A conexão é direta: variáveis de proxy do ambiente não são usadas; HTTP só é aceito para IP literal de loopback (IPv4 `127.0.0.0/8` ou IPv6 `::1`), nunca para `localhost` resolvido por DNS. Um 3xx, timeout ou resposta ilegível no POST deixa o resultado desconhecido: não há retry interno, e a outbox só pode chamar `enviar` novamente depois de provar `nao_efetivado` por leitura e cumprir a carência. Com `marcador_verificado` desligado ou sem limite medido para aplicação assíncrona, a reconciliação não produz essa prova.

### Prazos

- `tempo_limite_do_envio` (padrão 5 s) vale para `enviar` inteiro: esperar a vez, conferir a conversa, ver se ela mudou e criar a mensagem. Espera e conferência usam no máximo a metade; o POST fica com o resto, sempre pelo menos a outra metade. O `timeout` do cliente continua sendo o teto de cada chamada.
- Prazo vencido antes do POST é recusa transitória, porque nada saiu. A exceção é a espera por outra chamada com a **mesma chave**, que pode ter enviado: resultado desconhecido.
- `tempo_limite_da_leitura` do transporte (padrão 15 s) vale para `reconciliar` inteiro. Vencido, a resposta é `indeterminado`.
- No leitor, `tempo_limite` (padrão 5 s; `tempo_limite_da_leitura` na configuração) vale para cada chamada inteira, inclusive a consulta extra que confere a lista vazia.
- `build_chatwoot` usa como `timeout` do cliente o maior dos dois limites da configuração.
- A outbox corta cada chamada em `min(tempo_limite, em_voo / 2)`. Quem monta o despacho deixa esse valor maior que os dois limites acima; menor que isso, chamada boa vira resultado desconhecido.

O corpo de cada resposta 2xx é limitado a 64 MiB (`MAX_RESPOSTA_BYTES`) e lido em blocos; uma resposta maior é fechada sem parse e vira erro, sem guardar ou registrar o corpo. O limite é alto de propósito: cada conversa listada repete quatro vezes o texto da última mensagem, e o Chatwoot aceita textos de 150 mil caracteres. Com 1 MiB, dezesseis clientes com mensagens longas deixariam a caixa inteira sem leitura. Se aumentar `CONVERSATION_RESULTS_PER_PAGE` no Chatwoot, essa conta muda. Respostas não 2xx são classificadas pelo status sem ler o corpo.

### Respostas do POST

| Resposta | Tratamento | Evidência |
| --- | --- | --- |
| 200 com `id` decimal ASCII opaco de até 8 dígitos | `Recibo` | [Create New Message do Chatwoot](https://developers.chatwoot.com/api-reference/messages/create-new-message) |
| 403, 404, 429, 503, outros 4xx/5xx, 3xx, timeout ou corpo ilegível | `ResultadoDesconhecido` | A referência lista 403 e 404, mas não garante não admissão em cada caminho de resposta; os demais estados também não têm essa prova. Não há base para repetir o POST. |
| 200 sem `id` confiável | `ResultadoDesconhecido` | A criação pode ter ocorrido mesmo quando o recibo não é aproveitável. |

A X0.4 exige que ids numéricos de nove dígitos falhem fechado, sem memorizar recibo. Valores acima de oito dígitos ou fora do formato opaco aceito resultam em estado desconhecido/indeterminado.

Uma falha na conferência da conversa, antes de iniciar o POST, é recusa transitória sem admissão: a mesma chave pode ser tentada novamente. Resposta sem `inbox_id` ou sem id do contato também, se o que veio bate: faltar um id não prova conversa trocada, que é o código que alerta sobre dado pessoal. O 401 fica nesse grupo, porque o Chatwoot responde o mesmo status para token inválido e para conversa que o usuário do token não pode ver ([código da v4.20.3](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/controllers/concerns/request_exception_handler.rb)); o 404 é conversa inexistente só se a caixa responder em seguida; senão, o 404 pode ser de um proxy, e a recusa é transitória. O cliente não guarda uma chave após resultado desconhecido; quem impede a repetição cega é a outbox.

Depois de um POST bem-sucedido, a mesma chave com o mesmo envio devolve o recibo já conhecido antes de conferir a janela de resposta. Uma chave reutilizada com outro envio é recusada. Essa memória é apenas do processo, guarda uma impressão com segredo em vez do texto e tem teto de 10 mil recibos: a outbox mantém a idempotência durável, e a reconciliação não grava recibo nem reserva chave.

Chamadas concorrentes com a mesma chave são serializadas pelo transporte, mesmo se divergirem no destinatário; quem espera e vê a outra terminar sem saber se enviou responde `ResultadoDesconhecido`, sem fazer outro POST. A serialização por destinatário protege envios com chaves distintas dentro deste processo, e os locks são removidos quando não há chamada ativa para aquele destinatário. A serialização durável e entre processos continua sendo responsabilidade da outbox.

O envio exige `Envio.conversa`; cada POST consulta novamente essa conversa e compara `meta.sender.id` e inbox com os valores esperados. O conector não reutiliza uma conferência positiva em cache, porque a conversa pode ser reassociada a outro contato. A API não oferece uma precondição atômica entre a leitura e o POST, então uma mudança concorrente nesse intervalo continua sendo uma limitação do provedor. O ID da conversa é tratado como opaco, nunca derivado do destinatário ou exibido em logs. A reconciliação também confere a inbox da conversa antes e depois de paginar; conversa de outra inbox resulta em `indeterminado`.

`Envio.destinatario.id_no_canal` deve conter o ID do contato Chatwoot (`meta.sender.id` da conversa conferida), não telefone nem `wa_id`; `Envio.conversa.id` é o ID separado da conversa.

### Conversa que mudou antes do envio

Com `Envio.ultima_vista`, o transporte lê as mensagens mais novas da conversa logo antes do POST e para na última vista (ADR-110):

- cliente ou humano escreveu depois dela, ou ela não está mais na conversa: recusa definitiva `conversa_mudou`, sem POST;
- só há mensagem automática, do bot, nota interna ou atividade: envia;
- não deu para ler: recusa transitória `conferencia-indisponivel`. Não saber não é "não mudou".

A página é lida sempre, sem o atalho da última mensagem que vem na consulta da conversa: assim a ordem e o autor saem do mesmo código da leitura, e a conferência é a última consulta antes do POST. O custo é uma consulta por resposta. O construtor declara `confere_antes_de_enviar` por conta própria; a configuração não desliga. Mensagem que chega entre a conferência e o POST não é vista, e a varredura a recupera.

O conector declara somente texto como capacidade e somente `falhou` como status posterior. Botões, listas, mídia, templates, entrega e leitura não foram comprovados na sandbox e ficam sem suporte. A política de janela de envio deve vir da descrição configurada do canal e ser coerente com o canal WhatsApp; não se infere a partir de nome de inbox.

O Chatwoot responde 200 a mensagens que o WhatsApp recusa depois (ver Status de entrega). O conector recusa antes do POST as que dá para prever:

- conversa que vem com `can_reply` falso, porque a janela de 24 horas fechou: `ForaDaJanela`;
- texto só com espaços: `ConteudoNaoSuportado`;
- texto maior que `limite_do_texto`: recusa definitiva `texto-acima-do-limite`. Conta o que chega ao cliente, sem as barras de proteção e com emoji valendo dois.

### Status de entrega (ADR-116)

`transporte.ler_status` relê uma mensagem pelo id do recibo, numa consulta (`messages?before=<id+1>`), e precisa da conversa do envio.

| Na mensagem do Chatwoot | Resposta |
| --- | --- |
| saída pública desta caixa com `status` `failed`, mesmo apagada depois | `falhou`, com o código se houver |
| `sent`, `delivered` ou `read` | `enviada` |
| apagada no painel, nota privada, mensagem de cliente, outra caixa ou conversa, não achada, `status` desconhecido, sem resposta | indeterminado |

Do `content_attributes.external_error` sai só o código, em um de dois formatos: `131047: Re-engagement message`, que o Chatwoot grava com o aviso de status do WhatsApp ([v4.20.3](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/services/whatsapp/incoming_message_base_service.rb)), e `(#131030) ...`, a mensagem da Meta na recusa do próprio envio. Outro texto vira `falhou` sem código. O texto nunca sai do conector.

O [acompanhamento no core](../../core/efeitos/README.md#status-de-entrega-depois-do-aceite-adr-116-204)
relê as respostas do Fizzit aceitas pelo canal, inclusive quando a reconciliação confirma o
envio (#204). A resposta que o atendente envia pelo painel fica fora desse acompanhamento.
O prazo padrão é de 10 minutos a partir do aceite, com uma última leitura ao fim do prazo.

| O que o atendimento observa | Resultado |
| --- | --- |
| Primeiro `falhou` | Gera `efeitos/falha_na_entrega` uma vez. O Fizzit não reenvia a resposta. |
| Última leitura indeterminada, mesmo após `enviada` | Gera `efeitos/entrega_sem_leitura`. |
| Acompanhamento vencido sem conclusão | A vigia espera 2 minutos a partir da primeira vez que observa o vencimento. Se o acompanhamento continuar pendente, gera `efeitos/entrega_sem_leitura`. |
| Última leitura ainda em `enviada` | Encerra sem alerta. A entrega ao cliente continua sem confirmação. |

Uma pessoa pode tentar de novo pelo painel e o status pode voltar a `sent`. Uma recusa que só
apareça depois da última leitura fica fora do acompanhamento. A P0.2 precisa rever esse limite
e o caso de `enviada` sem mudança antes do primeiro cliente real.

### Texto da resposta

O Chatwoot executa o texto de toda mensagem de saída como template Liquid, com acesso a dados do contato, do usuário do token e da conversa ([`Liquidable`](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/models/concerns/liquidable.rb), igual na v4.17.1). Sem proteção, a resposta que repetisse um `{{agent.email}}` digitado pelo cliente devolveria o dado real. O cliente HTTP põe o caractere invisível U+2060 no meio de `{{` e `{%`: nada é executado, e o texto aparece igual.

Depois disso, o Chatwoot lê o texto como markdown antes de mandá-lo ao WhatsApp ([`WhatsAppRenderer`](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/services/messages/markdown_renderers/whats_app_renderer.rb)). Sem proteção, `1.`, `3.`, `4.` chegariam como `1.`, `2.`, `3.`, um link com texto perderia o texto e `*negrito*` viraria itálico. O cliente HTTP põe a barra do CommonMark em cada sinal de marcação, e o WhatsApp recebe o texto como o servidor escreveu; só o espaço no fim da linha se perde. A formatação do próprio WhatsApp (`*negrito*`) continua valendo. No banco do Chatwoot o texto fica com as barras, e o painel o mostra sem elas.

### Marcador de reconciliação

O marcador vai em `content_attributes.fizzit_marcador`, **nunca em `source_id`**. No código público do Chatwoot (iguais na v4.17.1 e na v4.20.3):

- mensagem de saída criada com `source_id` é tratada como vinda do canal e não é entregue ([`Base::SendOnChannelService`](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/services/base/send_on_channel_service.rb#L35-L50)). A API responde 200 mesmo assim, então o recibo diria `enviada` sem o cliente receber nada (issue #194);
- depois de entregar, o Chatwoot grava no `source_id` o id do canal ([`Whatsapp::SendOnWhatsappService`](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/services/whatsapp/send_on_whatsapp_service.rb#L53-L56)). Por isso a leitura ignora esse campo: ele muda sozinho, e o valor é dado pessoal (ADR-98);
- `content_attributes` da requisição é gravado na mensagem ([`Messages::MessageBuilder`](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/builders/messages/message_builder.rb#L172)) e devolvido na leitura. Quem apaga a mensagem pelo painel perde o marcador, e a leitura responde `indeterminado`.

Na v4.17.1, tentar de novo uma mensagem que falhou também apaga o marcador.

O registro existir não prova entrega. A leitura só responde `efetivado` para mensagem de saída, não privada e com `status` `sent`, `delivered` ou `read`; `failed` ou campo ausente é `indeterminado`, e uma pessoa decide. O Chatwoot grava `sent` já na criação, antes de entregar: `efetivado` com `sent` prova que ele aceitou a mensagem; a recusa posterior do canal só aparece no status de entrega.

Isso é leitura de código e teste com servidor falso que segue as mesmas regras (`tests/test_entrega.py`). No ensaio com WhatsApp de teste (P0.2), confira nesta ordem: a resposta chega e o marcador continua lá; `{{agent.email}}` chega como texto; uma lista `1.`, `3.`, `4.` chega com os mesmos números; a resposta dada pelo celular é lida como de humano; a saudação é lida como automática.

O valor é o HMAC-SHA256 inteiro da chave de idempotência em base64url sem preenchimento, com prefixo `fz-` (46 caracteres), usando `chave_marcador` aleatória de pelo menos 32 bytes fornecida pelo cofre da instalação. O digest não é truncado e a chave não pode ser derivada de IDs públicos. A flag `marcador_verificado` permanece desligada por padrão; sem ensaio aprovado, a reconciliação sempre retorna `indeterminado`, sem autorizar retry. A API retorna até 20 mensagens por leitura; o conector usa `before` como ID inteiro da mensagem mais antiga da página, rejeita IDs/páginas inválidos e relê as mesmas páginas para detectar mudanças observáveis. A API não documenta um snapshot de paginação: leituras repetidas iguais não provam que a coleção ficou imutável entre chamadas. Qualquer diferença observada resulta em `indeterminado`; `nao_efetivado` não é emitido por esta implementação. A consulta não altera a memória de recibos nem reserva a chave para um envio futuro; a outbox usa o resultado `efetivado` diretamente.

A paginação segue a referência oficial [Get messages do Chatwoot](https://developers.chatwoot.com/api-reference/messages/get-messages): `before` recebe o ID inteiro de uma mensagem e cada resposta contém no máximo 20 mensagens. O ensaio funcional com 21 mensagens e o uso de `before` estão registrados em `docs/spikes/chatwoot.md` (pergunta 7d).

## Nota privada (X1.3, ADR-125)

`notas.publicar` cria uma nota interna na conversa, e `notas.consultar_por_chave` a procura depois de um resultado desconhecido. É uma peça separada do transporte: não envia ao cliente, e `private` é fixo no cliente HTTP (`criar_nota`).

**O que garante a privacidade.** O Chatwoot não entrega ao canal mensagem com `private` verdadeiro ([`Base::SendOnChannelService`](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/services/base/send_on_channel_service.rb)) e devolve esse campo ao criar e ao ler ([`_message.json.jbuilder`](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/views/api/v1/models/_message.json.jbuilder)), igual na v4.17.1. O recibo só sai com `private` igual a `true` lido do Chatwoot:

| O que o Chatwoot diz | Na publicação | Na consulta |
| --- | --- | --- |
| `private: true`, com o nosso marcador, desta conversa e caixa | `NotaPublicada` | `NotaPublicada` |
| `private: false` | `NotaExposta` | `NotaExposta` |
| campo ausente ou de outro tipo | `OperacaoDesconhecida` | `ConsultaIndisponivel` |
| erro HTTP de qualquer status, tempo esgotado ou resposta ilegível | `OperacaoDesconhecida` | `ConsultaIndisponivel` |
| mais de uma nota com a chave | `OperacaoDesconhecida` | `ConsultaIndisponivel` |
| nenhuma mensagem com a chave | cria a nota | `NaoLocalizado(conclusiva=False)`, sempre |

- **422 não é recusa.** O [`MessagesController`](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/controllers/api/v1/accounts/conversations/messages_controller.rb) devolve 422 a qualquer erro da criação, inclusive um que ocorra depois de a mensagem ser gravada. Recusa só existe antes do POST: conversa inexistente ou de outra caixa, texto em branco, leitura que falhou.
- **Não achar nunca prova que a nota não saiu.** Não há limite conhecido para um POST perdido ainda ser aplicado. Quem chama alerta e não repete.
- **Chave.** Vai em `content_attributes.fizzit_marcador`, com assinatura própria: não se confunde com o marcador de um envio de mesma chave. `fizzit_texto` guarda a impressão com segredo do texto, para recusar a chave reusada com outra nota.
- **Texto.** Leva a mesma proteção da resposta ao cliente (Liquid e markdown). `mention://` também é partido: numa nota, o Chatwoot notifica o atendente citado e o põe na conversa ([`MentionService`](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/services/messages/mention_service.rb)), e a nota pode repetir o que o cliente escreveu.
- **Prazo e conversa longa.** Antes de criar, o conector lê a conversa inteira, 20 mensagens por vez, em no máximo metade de `tempo_limite_do_envio`; a consulta usa `tempo_limite_da_leitura`. Conversa com mais de 2000 mensagens, ou que não se leia no prazo, fica sem nota: recusa não definitiva, e o atendente responde sem sugestão.
- **Mesma chave ao mesmo tempo.** Neste processo, a segunda chamada responde `OperacaoDesconhecida` sem criar. Entre processos, quem impede é a outbox.
- **Nota apagada no painel** perde o marcador e deixa de ser achada.
- **Efeitos no Chatwoot.** A nota não encerra a espera do cliente nem conta como primeira resposta, mas atualiza a última atividade: a conversa volta em `listar_alteradas`, e a leitura ignora a nota.

Falta conferir no ensaio: ver [`docs/spikes/chatwoot.md`](../../docs/spikes/chatwoot.md#x13--nota-privada).

## O que ainda não está aqui

| Falta | Onde entra |
| --- | --- |
| Traces das demais operações do conector (ADR-85) | Instrumentar as chamadas em `connectors/chatwoot/` com a API do OpenTelemetry e integrar os spans à configuração do SDK, do exportador OTLP e da amostragem em [`bootstrap/observabilidade.py`](../../bootstrap/observabilidade.py) |
| Circuit breaker por provedor e por conta (regra 2 do [`connectors/AGENTS.md`](../AGENTS.md)) | Equipe Codex, antes de produção |
| Id de correlação nas chamadas (regra 2) e desligamento por conta sem redeploy (regra 8) | C0.9, que liga o conector no `bootstrap/` |
| Captura de mídia: só o áudio é baixado, na hora de transcrever, e não fica guardado (ADR-138). Imagem e documento seguem sem download | Tarefa futura, com a porta de captura (ADR-55) |
| Modo sandbox (regra 3) | P0.2 e X0.6 |
| Conversa que muda de contato entre a conferência e o POST | Limite do Chatwoot. Antes de produção: procedimento que pare os envios da conta durante fusão de contatos ou restore |

Cada empresa usa a própria instalação do Chatwoot até o isolamento entre contas ser comprovado (ADR-96, condição 3).

## Limites ainda não verificados

- O ensaio com WhatsApp de teste, que prova a entrega e a permanência do marcador, depende da P0.2.
- O fake comum de `contracts.fakes.canal` propaga `Envio.conversa` desde o PR #145. A suíte Chatwoot executa os casos aplicáveis de `ChannelTransport` e `ReconciliadorDeEnvio` para `marcador_verificado` ligado e desligado. O caso de reenvio depois de `nao_efetivado` fica sem gancho, porque este conector nunca dá essa resposta: falta um limite medido para a aplicação assíncrona do Chatwoot. Não converta ausência de marcador em autorização de retry antes desse gate.
- O dispatcher da outbox serializa efeitos por destinatário no PostgreSQL, conforme ADR-79; essa garantia é da outbox, não do conector isolado. Fora desse caminho, o lock do conector é apenas local ao processo e não serializa instâncias. Após resultado ambíguo, não há retry interno; quem chama deve reconciliar antes de qualquer nova tentativa.
- Não há limite máximo público para o efeito de um POST já aceito. A [referência de criação de mensagem](https://developers.chatwoot.com/api-reference/messages/create-new-message) descreve a criação do registro, sem prazo de entrega ao canal. No código Chatwoot v4.17.1, [`Message#send_reply`](https://github.com/chatwoot/chatwoot/blob/v4.17.1/app/models/message.rb#L398-L402) enfileira `SendReplyJob` (ou aguarda 2 s para anexos) e o [job](https://github.com/chatwoot/chatwoot/blob/v4.17.1/app/jobs/send_reply_job.rb#L18-L28) delega ao serviço do canal; esses 2 s não são limite superior do processamento.
  Até uma sandbox autorizada medir um limite ponta a ponta na versão implantada, nenhuma ausência de marcador prova `nao_efetivado`: mantenha `marcador_verificado` desligado e não faça retry cego.
- Botões, listas, mídia, templates, entrega e leitura ficam declarados sem suporte até ensaio. O `failed` e o formato do `external_error` vêm do código público e também esperam a P0.2.

Testes locais usam respostas sintéticas e não acessam rede. Credenciais reais e IDs de instalação ficam fora deste repositório. Os ids de conta dos testes seguem o formato da ADR-105 (`conta-aaaaaaaaaaaaaaaag`).
