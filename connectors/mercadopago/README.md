# Conector Mercado Pago

Cobrança Pix pela Payments API, uma instância por empresa e processo.
`build_mercadopago(configuracao, segredos, ligada=...)` devolve as três portas de `contracts/pagamento.py`: `provedor`, `consulta` e `avisos`. **Nada foi
conferido em sandbox** e nada está ligado no `bootstrap/`. A base é a documentação pública, resumida em
[`docs/spikes/mercadopago.md`](../../docs/spikes/mercadopago.md).

| Módulo | O que faz |
| --- | --- |
| `cliente.py` | HTTP com tempo-limite total, disjuntor e trace, sem retry, desvio ou log |
| `leitura.py` | Traduz a resposta para o contrato e consulta |
| `provedor.py` | Cobra, cancela e estorna |
| `aviso.py` | Autentica o webhook |
| `montagem.py` | Configuração, segredos e fábrica |

## Configurar

- Nada tem valor padrão.
- `recebedor`: id do usuário do Mercado Pago que recebe (`collector_id`). `producao`: o `live_mode`
  esperado. Cobrança nossa lida em outra conta ou modo é `ConsultaIndisponivel`
  (`recebedor_divergente`, `modo_divergente`). Token trocado aparece já na primeira cobrança, como
  desconhecida e sem entregar o código Pix.
- `tempo_limite`: segundos para a operação comum inteira; também é o teto de cada chamada HTTP da
  conferência por período.
- `tempo_limite_listagem`: prazo independente para a conferência por período, somando as páginas e
  leituras de detalhe; aceita mais que 0 e até 300 segundos (padrão: 60).
- `falhas_seguidas` e `pausa`: ver "Disjuntor".
- `ligada`: função que diz se a empresa cobra agora. É lida a cada cobrança, então desligar não pede
  reinício.
- `token` e `segredos_do_aviso` vêm do cofre da empresa (ADR-45). Dois segredos valem só na troca.
- O modo é o do token: com credencial de teste, o endereço é o mesmo. O endereço é fixo no código, para
  a credencial não ir a outro servidor.
- A rota do webhook entrega a query já decodificada, limita o tamanho e responde em até 22 s.

## Comportamento

- **Chave:** a original vai em `metadata.fizzit_chave`; `external_reference` leva uma derivada de 46
  caracteres (SHA-256 da empresa e da chave), usada na busca e como chave de idempotência.
- **Cobrar** busca pela chave antes de enviar. Achou: devolve a existente, ou
  `ChaveDeOperacaoReutilizada` se o valor ou o vencimento é outro. Não conseguiu ler: não envia.
- **Ausência nunca é conclusiva:** a documentação não diz quando a cobrança nova aparece na busca.
- **Recusa** só com código documentado de pedido inválido, 401 ou 403. O resto é desconhecido.
- **E-mail inválido:** os códigos documentados 4050 e 4051 viram a recusa neutra do contrato só
  quando um deles aparece sozinho em `cause`. Se a resposta traz outra causa, não pede correção do
  e-mail. Corrigir o e-mail exige outra operação, com chave nova.
- **Conferência por período:** `listagem` declara `lista_cobrancas_por_periodo`, busca pela data de
  criação e percorre todas as páginas antes de devolver resultados. O provedor só permite consultar
  os últimos 12 meses e intervalos menores que 365 dias; fora do limite, com página ausente, total
  inconsistente, corte por offset ou falha de rede, levanta `ConsultaIndisponivel("lista_incompleta")`.
  Cada cobrança que pode ser nossa é relida pelo id para obter a forma completa (incluindo Pix nas
  abertas). Sem referência Fizzit nem chave na leitura completa, a venda por fora fica de fora; 404
  ou item ilegível que ainda pode ser nosso vira `CobrancaIlegivel`. O alerta só inclui id e chave
  quando a chave e a referência confirmam a empresa da consulta; nos demais casos, é genérico.
  As datas são consultadas com margem de um segundo e filtradas localmente como `[desde, ate)`.
- **Vencimento** entre 30 minutos e 30 dias, contados do envio. Loja que promete exatos 30 minutos deve
  somar uma folga, porque o tempo entre o pedido e o envio já deixa o prazo abaixo do mínimo.
- **Cancelar** confirma o resultado com uma leitura; se o cliente pagou antes, devolve `paga`.
- **Estornar** sempre manda o valor. Estorno desconhecido só uma pessoa resolve: o provedor não guarda
  referência nossa. A repetição da chave é barrada na memória do processo. Antes de todo envio, o
  conector lista os estornos da cobrança e devolve desconhecido, sem enviar, em dois casos: a soma dos
  não recusados é diferente do acumulado da cobrança, ou há um de mesmo valor que este processo não
  confirmou. Por isso um segundo estorno legítimo de mesmo valor vai a uma pessoa depois de reiniciar.
  O formato da lista, o atraso dela e se o acumulado conta o estorno em andamento são para conferir em
  sandbox; a regra da outbox (ADR-123) continua sendo a barreira principal.
- **Desligada**, a empresa não emite cobrança nova (`cobranca_desligada`, não definitiva). Consultar,
  cancelar, estornar e ler avisos continuam, para não perder pagamento já feito. Falha ao ler `ligada`
  também não emite, com `desligamento_ilegivel`. Depois de reiniciar, esta recusa e as de vencimento não
  provam que a chave nunca saiu, porque a busca pode atrasar: quem barra o reenvio de operação
  desconhecida é a outbox (ADR-123).
- **Disjuntor**, um para leitura e outro para escrita: depois de `falhas_seguidas` sem resposta, 429 ou
  5xx, nada sai à rede por `pausa` segundos; depois, uma chamada ensaia a volta. Aberto, a consulta é
  `ConsultaIndisponivel` e a operação é desconhecida, como numa queda.
- **Correlação (ADR-85):** cada chamada abre o span `mercadopago.http` e leva o `traceparent` dele, nunca
  o `tracestate`. O span tem operação, modelo da rota, status e `fizzit.resultado` (`ok` ou `erro`), e
  com o disjuntor aberto `fizzit.motivo=provedor_indisponivel`; nunca o id, o valor ou o endereço
  completo.
- **Hora da leitura** (`lida_em`, `lido_em`): a de antes da chamada. Consulta lenta, feita antes do
  pagamento, não parece mais nova que o aviso dele.
- **Estado** sem tradução certa (disputa, análise, contestação, pago a mais) é `ConsultaIndisponivel`.
- **Aviso:** a assinatura cobre o id da query, não o corpo; corpo e tipo são ignorados. A hora assinada
  não tem tolerância: aviso repetido só gera outra consulta.

## Testes

`python -m pytest connectors/mercadopago -q` roda os casos do contrato contra `tests/simulado.py`, com
respostas sintéticas. Só o transporte abre conexão, com um servidor em loopback.

Ids de conta nos testes usam o formato da ADR-105 (`conta-` seguido de 17 caracteres, com verificador).
