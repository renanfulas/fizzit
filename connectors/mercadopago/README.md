# Conector Mercado Pago

Cobrança Pix pela Payments API, uma instância por empresa. `build_mercadopago(configuracao, segredos)`
devolve as três portas de `contracts/pagamento.py`: `provedor`, `consulta` e `avisos`. **Nada foi
conferido em sandbox** e nada está ligado no `bootstrap/`. A base é a documentação pública, resumida em
[`docs/spikes/mercadopago.md`](../../docs/spikes/mercadopago.md).

| Módulo | O que faz |
| --- | --- |
| `cliente.py` | HTTP com tempo-limite total, sem retry, desvio ou log |
| `leitura.py` | Traduz a resposta para o contrato e consulta |
| `provedor.py` | Cobra, cancela e estorna |
| `aviso.py` | Autentica o webhook |
| `montagem.py` | Configuração, segredos e fábrica |

## Configurar

- `tempo_limite`: segundos para a operação inteira, somadas as chamadas. Sem padrão.
- `token` e `segredos_do_aviso` vêm do cofre da empresa (ADR-45). Dois segredos valem só na troca.
- O modo de teste é o do token: com credencial de teste, o endereço é o mesmo. O endereço é fixo no
  código, para a credencial não ir a outro servidor.
- A rota do webhook entrega a query já decodificada, limita o tamanho e responde em até 22 s.

## Comportamento

- **Chave:** a original vai em `metadata.fizzit_chave`; `external_reference` leva uma derivada de 46
  caracteres (SHA-256 da empresa e da chave), usada na busca e como chave de idempotência.
- **Cobrar** busca pela chave antes de enviar. Achou: devolve a existente, ou
  `ChaveDeOperacaoReutilizada` se o valor ou o vencimento é outro. Não conseguiu ler: não envia.
- **Ausência nunca é conclusiva:** a documentação não diz quando a cobrança nova aparece na busca.
- **Recusa** só com código documentado de pedido inválido, 401 ou 403. O resto é desconhecido.
- **Vencimento** entre 30 minutos e 30 dias, contados do envio. Loja que promete exatos 30 minutos deve
  somar uma folga, porque o tempo entre o pedido e o envio já deixa o prazo abaixo do mínimo.
- **Cancelar** confirma o resultado com uma leitura; se o cliente pagou antes, devolve `paga`.
- **Estornar** sempre manda o valor. Estorno desconhecido só uma pessoa resolve: o provedor não guarda
  referência nossa. A repetição da chave é barrada na memória do processo; depois de reiniciar, o conector
  lista os estornos da cobrança e, achando um de mesmo valor que este processo não confirmou, devolve
  desconhecido em vez de enviar ou recusar. Por isso um segundo estorno legítimo de mesmo valor também
  vai a uma pessoa depois de reiniciar. O formato da lista e o atraso dela são para conferir em
  sandbox; a regra da outbox (ADR-123) continua sendo a barreira principal.
- **Estado** sem tradução certa (disputa, análise, contestação, pago a mais) é `ConsultaIndisponivel`.
- **Aviso:** a assinatura cobre o id da query, não o corpo; corpo e tipo são ignorados. A hora assinada
  não tem tolerância: aviso repetido só gera outra consulta.

Não há circuit breaker nem desligamento por empresa aqui: são de quem chama.

## Testes

`python -m pytest connectors/mercadopago -q` roda os casos do contrato contra `tests/simulado.py`, com
respostas sintéticas. Só o transporte abre conexão, com um servidor em loopback.

Ids de conta nos testes usam o formato da ADR-105 (`conta-` seguido de 17 caracteres, com verificador).
