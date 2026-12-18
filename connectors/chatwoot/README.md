# Conector Chatwoot

Este pacote implementa `ChannelTransport` e `ReconciliadorDeEnvio` para uma inbox Chatwoot configurada por conta. A instalação fornece base URL, account ID, token de API, inbox ID e uma chave aleatória estável `chave_marcador` de pelo menos 32 bytes pelo cofre do tenant. A chave de marcador precisa permanecer estável para reconstruir a mesma HMAC após reinício; sua rotação exige encerrar tentativas pendentes antes de trocar a configuração. A base URL deve usar HTTPS; HTTP só é aceito em `localhost` para testes locais. O token e a chave são recebidos em memória e nunca aparecem em logs ou mensagens de erro.

O envio exige `Envio.conversa`; o conector consulta essa conversa antes do POST, compara a identidade/inbox e envia somente nela. O ID da conversa é tratado como opaco, nunca derivado do destinatário ou exibido em logs. A reconciliação também confere a inbox da conversa antes e depois de paginar; conversa de outra inbox resulta em `indeterminado`.

O conector declara somente texto como capacidade. Botões, listas, mídia, templates e status posteriores não foram comprovados na sandbox e ficam sem suporte. A política de janela de envio deve vir da descrição configurada do canal e ser coerente com o canal WhatsApp; não se infere a partir de nome de inbox.

O `source_id` é uma HMAC curta da chave de idempotência, usando `chave_marcador` aleatória de pelo menos 32 bytes fornecida pelo cofre da instalação. A chave não pode ser derivada de IDs públicos. O spike observou que o Chatwoot devolveu o `source_id` em consulta local, mas ainda não comprovou que ele sobrevive ao envio pelo canal WhatsApp. A flag `marcador_verificado` permanece desligada por padrão; sem ensaio aprovado, a reconciliação sempre retorna `indeterminado`, sem autorizar retry. A API retorna até 20 mensagens por leitura; o conector usa `before` como ID inteiro da mensagem mais antiga da página, rejeita IDs/páginas inválidos e relê as mesmas páginas para detectar mudanças observáveis. A API não documenta um snapshot de paginação: leituras repetidas iguais não provam que a coleção ficou imutável entre chamadas. Qualquer diferença observada resulta em `indeterminado`; `nao_efetivado` não é emitido por esta implementação.

A paginação segue a referência oficial [Get messages do Chatwoot](https://developers.chatwoot.com/api-reference/messages/get-messages): `before` recebe o ID inteiro de uma mensagem e cada resposta contém no máximo 20 mensagens. O ensaio funcional com 21 mensagens e o uso de `before` estão registrados em `docs/spikes/chatwoot.md` (pergunta 7d).

## Limites ainda não verificados

- O ensaio da sandbox Meta sobre persistência do marcador depende da P0.2.
- Os casos comuns do fake publicado em `contracts.fakes.canal` ainda enviam sem `Envio.conversa`; X0.4 rejeita isso por segurança. Até a equipe Claude alinhar o fake à ADR-108, o conector executa os casos compartilhados que exercitam explicitamente conversa e mantém testes próprios para os fluxos restantes.
- O dispatcher da outbox serializa efeitos por destinatário no PostgreSQL, conforme ADR-79; essa garantia é da outbox, não do conector isolado. Fora desse caminho, o lock do conector é apenas local ao processo e não serializa instâncias. Após resultado ambíguo, o conector nunca repete o POST; quem chama deve reconciliar antes de qualquer nova tentativa.
- Após um restore do Chatwoot, o operador da instalação chama `TransporteChatwoot.invalidar_cache()` antes de reabrir o dispatcher. A ação integra o runbook operacional de restore C0.8: recarregar a instância/conexão, invalidar as conferências positivas e negativas em cache e só então retomar a outbox. O cache tem TTL, mas o TTL não substitui a invalidação explícita após restore.
- Latência e atraso máximo para uma requisição já aceita pelo servidor dependem de medida autorizada; não há carência segura configurada por este conector.
- Botões, listas, mídia, templates e status de entrega ficam declarados sem suporte até ensaio.

Testes locais usam respostas sintéticas e não acessam rede. Credenciais reais e IDs de instalação ficam fora deste repositório.
