# core/configuracao

Camada 8 do core (ADR-78): o comportamento do copiloto numa marca e loja, versionado (ADR-22,
ADR-64). Regras gerais em [`core/AGENTS.md`](../AGENTS.md). Dado operacional (preço, esgotado) é do
[`core/catalogo`](../catalogo/README.md).

**Nada vale sem publicação.** Sem versão publicada, `obter` devolve `None` e o copiloto não roda.

## Caminho de uma mudança

1. `registrar_candidata`: o conteúdo inteiro, validado por `ConfiguracaoDoCopiloto`, que não tem
   valor padrão. A candidata não muda mais.
2. `registrar_verificacao`: um veredito de `evals` e um de `simulacao`, com a referência da execução.
   Reprovada não vira aprovada: registre outra candidata.
3. `publicar`: só com os dois aprovados e se `esperada` é a versão vigente.
4. `voltar`: publica de novo uma versão antiga, como versão nova, sem repetir a aprovação.

## Api (`core.configuracao.api`)

| Função | O que faz |
| --- | --- |
| `registrar_candidata(tx, escopo, conteudo, *, autor)` | Grava a candidata e devolve o id |
| `registrar_verificacao(tx, escopo, candidata, tipo, *, aprovada, evidencia, autor)` | Grava o veredito; repetir o mesmo não muda nada |
| `publicar(tx, escopo, candidata, *, esperada, autor)` | Faz a candidata valer |
| `voltar(tx, escopo, *, para, esperada, autor)` | Volta ao conteúdo da versão `para` |
| `obter(tx, escopo, versao=None)` | A versão pedida, ou a vigente |
| `versao_vigente(tx, escopo)` | Só o número da vigente, mesmo que o validador atual a recuse |
| `listar_informacoes(tx, escopo)` | Textos aprovados, para o adaptador de `ConsultaDeInformacoes` |
| `fixar_pack(manifesto)`, `conferir_pack(configuracao, manifesto)` | Prende a configuração ao pack |
| `fixar_ferramentas(manifesto)`, `conferir_ferramentas(configuracao, manifesto)` | Prende a configuração às tools e ao schema da proposta |

Toda função recebe a transação do ponto de entrada (ADR-82). Erro de escrita é exceção, e nada foi
gravado. Versão gravada que o validador atual não aceita mais levanta `ConfiguracaoRecusada` na leitura:
o turno para com alerta até haver outra publicação. Autorizar quem registra, aprova e publica é de quem chama, antes.

## O que uma versão identifica

`ConfiguracaoPublicada.versoes` traz modelo, prompt, pack, versão do pack e política;
`identificador` nomeia a própria versão. Os nomes seguem os dos fatos de medição (C1.4).

- **Modelo:** id do provedor com data (`-AAAAMMDD` ou `-AAAA-MM-DD`) ou, só na Claude da geração
  4.6 em diante, sem data, porque o próprio id é a versão (`claude-sonnet-5-6`, `claude-haiku-5-5`;
  ADR-126) e com `provedor` `anthropic`. Apelido (`latest` em qualquer posição, `claude-haiku-4-5`) é
  recusado; outro id sem data também, mesmo que o provedor diga que ele é fixo (ADR-27).
- **Provedor:** o turno só vai ao modelo se o provedor ligado tem o nome, a região e a retenção
  publicados. Trocar um deles exige publicar de novo; até lá, o copiloto da loja para com alerta.
- **Prompt e política:** o identificador sai do resumo do texto; o do prompt inclui as tools. Texto novo é identificador novo, e
  ninguém o digita. Só tem letras, porque a medição recusa versão com dez dígitos seguidos.
- **Pack:** nome, versão e resumo do manifesto. Quem monta o turno chama `conferir_pack` antes do
  modelo; pack trocado no deploy levanta `PackDivergente` até haver publicação.
- **Tools:** o resumo das definições e do schema da proposta, que vêm do código. Mudá-los no deploy
  para o copiloto, com `FerramentasDivergentes`, até haver publicação.
- **`versao` recomeça em 1 a cada marca e loja.** Para comparar na conta, use `identificador`.

`instrucoes` é o texto inteiro que o modelo recebe como regra, do core e do pack. Compor o texto é de
quem registra a candidata; no turno ele é usado como está.

## Tabelas (`migrations/core/202612241600_claude_configuracao.sql`)

| Tabela | Uma linha por |
| --- | --- |
| `core.configuracao_candidata` | candidata, com o conteúdo em `JSONB` e os identificadores |
| `core.configuracao_verificacao` | candidata e tipo de verificação |
| `core.configuracao_publicacao` | versão publicada: a trilha, com autor, hora e versão restaurada |
| `core.configuracao_vigente` | marca e loja: o ponteiro e a trava entre publicações |

Gatilhos recusam `UPDATE` e `DELETE` nas três primeiras e publicação de candidata sem as duas
aprovações, e um `CHECK` exige que modelo, pack e versão do pack sejam os do conteúdo, mesmo por SQL
direto. Não há dado pessoal aqui; texto com número de cartão é recusado.

## O que falta

- A herança da ADR-22 (plataforma, pack, conta, marca, loja): hoje cada marca e loja tem a
  configuração inteira.
- Comando para `voltar` a uma versão antiga. Os evals e a simulação rodam no
  `publicar-copiloto` ([`bootstrap/README.md`](../../bootstrap/README.md)); o módulo só guarda o
  veredito.
- Desligar o copiloto de uma loja sem publicar outra versão.

## Testes

`python -m pytest core/configuracao -q`, com Postgres.
