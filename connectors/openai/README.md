# Conector da OpenAI: transcrição

Implementa `contracts.transcricao.Transcritor` sobre `POST /v1/audio/transcriptions`. Decisão: ADR-136.

| Item | Comportamento |
| --- | --- |
| Modelo | `gpt-transcribe`, sem valor padrão. O provedor não publica versão datada |
| Idioma | `languages[]`, padrão `pt` |
| Palavras esperadas | `keywords[]`, até 100 de 80 caracteres, sem `<`, `>` nem quebra de linha |
| Arquivo | Até 10 MiB (teto do contrato), nos formatos de `FormatoDeAudio` |
| Prazo | Vale para a chamada inteira; sem nova tentativa |
| Registro | `medir` recebe tempo, tamanho e segundos cobrados, nunca o conteúdo |

## Falhas

| Resposta do provedor | Código |
| --- | --- |
| 401, 402, 403 ou 429 com `insufficient_quota` | `credencial_recusada` |
| Outro 429, 408, 409 ou 5xx, rede | `indisponivel` |
| Outro 4xx | `pedido_recusado` |
| Sem resposta no prazo | `prazo_esgotado` |
| Texto vazio | `sem_fala` |
| Corpo que não se entende ou texto longo demais | `resposta_ilegivel` |

## O que sai daqui

O áudio vai ao provedor como o cliente gravou, sem redação: um cartão falado sai junto (risco aceito
na ADR-136). O texto volta cru; quem chama redige antes de gravar ou mandar ao modelo.

Os testes usam respostas sintéticas, sem rede (ADR-112). Ainda não houve chamada de verdade: o
ensaio precisa confirmar o português, os formatos do WhatsApp e o tempo de resposta.
