# core/conhecimento

Camada 5 do core (ADR-78): base de conhecimento para dúvidas abertas; nunca responde preço nem
disponibilidade. Regras gerais em [`core/AGENTS.md`](../AGENTS.md).

## Hoje (C0.1b)

Só o divisor de texto da ingestão, regra pura trazida do projeto base e reescrita:
`core.conhecimento.api.dividir_em_trechos(texto, tamanho=1000, sobreposicao=150)` devolve
`Trecho(indice, texto, estimativa_tokens)`. Quebra por parágrafo, linha, palavra e, por último,
caractere; cada trecho tem no máximo `tamanho` caracteres e repete até `sobreposicao` da cauda do
anterior, limitada a `tamanho // 2` (assim o número de trechos fica proporcional ao tamanho do
texto). Trecho que só acrescentaria espaço em branco ao anterior é descartado. Não depende de
biblioteca de divisão de texto, banco, rede nem embeddings.

Fica para a onda 3: tabelas e migration, embeddings, busca vetorial exata por conta e pipeline de
ingestão. Carregadores de fonte específica de cliente nunca entram.
