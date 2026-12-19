# Conector Chatwoot

Este pacote implementa `ChannelTransport` e `ReconciliadorDeEnvio` para uma inbox Chatwoot configurada por conta. A instalação fornece base URL, account ID, token de API, inbox ID e uma chave aleatória estável `chave_marcador` de pelo menos 32 bytes pelo cofre do tenant. A chave de marcador precisa permanecer estável para reconstruir a mesma HMAC após reinício; sua rotação exige encerrar tentativas pendentes antes de trocar a configuração. A base URL deve usar HTTPS; HTTP só é aceito para IP literal de loopback (`127.0.0.0/8` ou `::1`) em testes locais. O token e a chave são recebidos em memória e nunca aparecem em logs ou mensagens de erro.

O cliente HTTP não segue redirecionamentos. Qualquer resposta 3xx é devolvida como erro, sem encaminhar o token a outra origem nem repetir o POST. O prazo total configurado cobre conexão, envio e leitura da resposta, usando o [timeout total do `aiohttp`](https://docs.aiohttp.org/en/v3.12.9/client_quickstart.html#timeouts) e DNS assíncrono. A conexão é direta: variáveis de proxy do ambiente não são usadas; HTTP só é aceito para IP literal de loopback (IPv4 `127.0.0.0/8` ou IPv6 `::1`), nunca para `localhost` resolvido por DNS. Um 3xx, timeout ou resposta ilegível no POST deixa o resultado desconhecido: não há retry interno, e a outbox só pode chamar `enviar` novamente depois de provar `nao_efetivado` por leitura e cumprir a carência. Com `marcador_verificado` desligado ou sem limite medido para aplicação assíncrona, a reconciliação não produz essa prova.

O corpo de cada resposta 2xx é limitado a 1 MiB e lido em blocos; uma resposta maior é fechada sem parse e vira erro, sem guardar ou registrar o corpo. Respostas não 2xx são classificadas pelo status sem ler o corpo.

### Respostas do POST

| Resposta | Tratamento | Evidência |
| --- | --- | --- |
| 200 com `id` decimal ASCII opaco de até 8 dígitos | `Recibo` | [Create New Message do Chatwoot](https://developers.chatwoot.com/api-reference/messages/create-new-message) |
| 403, 404, 429, 503, outros 4xx/5xx, 3xx, timeout ou corpo ilegível | `ResultadoDesconhecido` | A referência lista 403 e 404, mas não garante não admissão em cada caminho de resposta; os demais estados também não têm essa prova. Não há base para repetir o POST. |
| 200 sem `id` confiável | `ResultadoDesconhecido` | A criação pode ter ocorrido mesmo quando o recibo não é aproveitável. |

A X0.4 exige que ids numéricos de nove dígitos falhem fechado, sem memorizar recibo. Valores acima de oito dígitos ou fora do formato opaco aceito resultam em estado desconhecido/indeterminado.

Uma falha na conferência da conversa, antes de iniciar o POST, é recusa transitória sem admissão: a mesma chave pode ser tentada novamente. O cliente não guarda uma chave após resultado desconhecido; quem impede a repetição cega é a outbox.

Depois de um POST bem-sucedido, a mesma chave com o mesmo envio devolve o recibo já conhecido antes de conferir a janela de resposta. Uma chave reutilizada com outro envio é recusada. Essa memória é apenas do processo: a outbox mantém a idempotência durável, e a reconciliação não grava recibo nem reserva chave.

Chamadas concorrentes com a mesma chave são serializadas pelo transporte, mesmo se divergirem no destinatário; no máximo uma delas chega ao POST. A serialização por destinatário protege envios com chaves distintas dentro deste processo, e os locks são removidos quando não há chamada ativa para aquele destinatário. A serialização durável e entre processos continua sendo responsabilidade da outbox.

O envio exige `Envio.conversa`; o conector consulta essa conversa antes do POST, compara a identidade/inbox e envia somente nela. O ID da conversa é tratado como opaco, nunca derivado do destinatário ou exibido em logs. A reconciliação também confere a inbox da conversa antes e depois de paginar; conversa de outra inbox resulta em `indeterminado`.

`Envio.destinatario.id_no_canal` deve conter o ID do contato Chatwoot (`meta.sender.id` da conversa conferida), não telefone nem `wa_id`; `Envio.conversa.id` é o ID separado da conversa.

O conector declara somente texto como capacidade. Botões, listas, mídia, templates e status posteriores não foram comprovados na sandbox e ficam sem suporte. A política de janela de envio deve vir da descrição configurada do canal e ser coerente com o canal WhatsApp; não se infere a partir de nome de inbox.

O `source_id` carrega o HMAC-SHA256 inteiro da chave de idempotência em base64url sem preenchimento, com prefixo `fz-` (46 caracteres), usando `chave_marcador` aleatória de pelo menos 32 bytes fornecida pelo cofre da instalação. O digest não é truncado e a chave não pode ser derivada de IDs públicos. O spike observou que o Chatwoot devolveu o `source_id` em consulta local, mas ainda não comprovou que ele sobrevive ao envio pelo canal WhatsApp. A flag `marcador_verificado` permanece desligada por padrão; sem ensaio aprovado, a reconciliação sempre retorna `indeterminado`, sem autorizar retry. A API retorna até 20 mensagens por leitura; o conector usa `before` como ID inteiro da mensagem mais antiga da página, rejeita IDs/páginas inválidos e relê as mesmas páginas para detectar mudanças observáveis. A API não documenta um snapshot de paginação: leituras repetidas iguais não provam que a coleção ficou imutável entre chamadas. Qualquer diferença observada resulta em `indeterminado`; `nao_efetivado` não é emitido por esta implementação. A consulta não altera a memória de recibos nem reserva a chave para um envio futuro; a outbox usa o resultado `efetivado` diretamente.

A paginação segue a referência oficial [Get messages do Chatwoot](https://developers.chatwoot.com/api-reference/messages/get-messages): `before` recebe o ID inteiro de uma mensagem e cada resposta contém no máximo 20 mensagens. O ensaio funcional com 21 mensagens e o uso de `before` estão registrados em `docs/spikes/chatwoot.md` (pergunta 7d).

## Limites ainda não verificados

- O ensaio da sandbox Meta sobre persistência do marcador depende da P0.2.
- O fake comum de `contracts.fakes.canal` propaga `Envio.conversa` desde o PR #145. A suíte Chatwoot executa os casos aplicáveis de `ChannelTransport` e `ReconciliadorDeEnvio` para `marcador_verificado` ligado e desligado. O caso opcional de timeout seguido de `nao_efetivado` permanece sem gancho e gera aviso enquanto não houver limite medido para a aplicação assíncrona do Chatwoot; não converta ausência de marcador em autorização de retry antes desse gate.
- O dispatcher da outbox serializa efeitos por destinatário no PostgreSQL, conforme ADR-79; essa garantia é da outbox, não do conector isolado. Fora desse caminho, o lock do conector é apenas local ao processo e não serializa instâncias. Após resultado ambíguo, não há retry interno; quem chama deve reconciliar antes de qualquer nova tentativa.
- Após um restore do Chatwoot, o operador da instalação chama `TransporteChatwoot.invalidar_cache()` antes de reabrir o dispatcher. A ação integra o runbook operacional de restore C0.8: recarregar a instância/conexão, invalidar as conferências positivas e negativas em cache e só então retomar a outbox. O TTL usa relógio monotônico para não se estender por ajustes do relógio civil; ele não substitui a invalidação explícita após restore.
- Não há limite máximo público para o efeito de um POST já aceito. A [referência de criação de mensagem](https://developers.chatwoot.com/api-reference/messages/create-new-message) descreve a criação do registro, sem prazo de entrega ao canal. No código Chatwoot v4.17.1, [`Message#send_reply`](https://github.com/chatwoot/chatwoot/blob/v4.17.1/app/models/message.rb#L1736-L1743) enfileira `SendReplyJob` (ou aguarda 2 s para anexos) e o [job](https://github.com/chatwoot/chatwoot/blob/v4.17.1/app/jobs/send_reply_job.rb#L271-L311) delega ao serviço do canal; esses 2 s não são limite superior do processamento.
  Até uma sandbox autorizada medir um limite ponta a ponta na versão implantada, nenhuma ausência de marcador prova `nao_efetivado`: mantenha `marcador_verificado` desligado e não faça retry cego.
- Botões, listas, mídia, templates e status de entrega ficam declarados sem suporte até ensaio.

Testes locais usam respostas sintéticas e não acessam rede. Credenciais reais e IDs de instalação ficam fora deste repositório.

