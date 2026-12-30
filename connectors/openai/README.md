# Conector da OpenAI: transcrição

Implementa `contracts.transcricao.Transcritor` sobre `POST /v1/audio/transcriptions`. Decisão: ADR-138.

| Item | Comportamento |
| --- | --- |
| Modelo | `gpt-transcribe`, sem valor padrão. O provedor não publica versão datada |
| Idioma | `languages[]`, padrão `pt` |
| Palavras esperadas | `keywords[]`, até 100 de 80 caracteres, sem `<`, `>` nem quebra de linha |
| Arquivo | Até 10 MiB (teto do contrato), nos formatos de `FormatoDeAudio` |
| Prazo | Vale para a chamada inteira; sem nova tentativa |
| Região | Só `global`: o endereço é um só |
| Registro | `medir` recebe tempo, tamanho e, se o provedor informar, os segundos cobrados; nunca o conteúdo |

## Falhas

| Resposta do provedor | Código |
| --- | --- |
| 401, 402, 403, ou 429 de conta sem crédito ou no teto de gasto (`insufficient_quota` em `type`, ou um `code` de saldo ou teto) | `credencial_recusada` |
| Outro 429, 408, 409 ou 5xx, rede | `indisponivel` |
| 400 com `error.param` `file` e `error.code` `invalid_value` | `arquivo_invalido`, sem alerta ao operador |
| Outro 4xx, inclusive sem causa no corpo | `pedido_recusado` |
| Sem resposta no prazo | `prazo_esgotado` |
| Texto vazio | `sem_fala` |
| Corpo que não se entende ou texto longo demais | `resposta_ilegivel` |

## O que sai daqui

O áudio vai ao provedor como o cliente gravou, sem redação: um cartão falado sai junto (risco aceito
na ADR-138). O texto volta cru; quem chama redige antes de gravar ou mandar ao modelo.

Os testes usam respostas sintéticas e um servidor local (ADR-112). Ainda não houve chamada de
verdade: o ensaio precisa confirmar o português, os formatos do WhatsApp, o tempo de resposta, o
corpo dos erros e se `usage` traz segundos ou só tokens.

## O que este conector não faz

| Item | Onde está |
| --- | --- |
| Disjuntor | No `bootstrap/`, por canal |
| Desligar por conta | Tirar o bloco `copiloto.transcricao` do arquivo de contas |
| Sandbox do provedor | Não usada: não há ensaio sem custo |
