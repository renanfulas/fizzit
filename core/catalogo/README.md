# core/catalogo

Camada 5 do core (ADR-78): o catálogo publicado de uma loja vendendo por uma marca, com preço e
disponibilidade na mesma versão (ADR-64, ADR-80, ADR-120). Regras gerais em
[`core/AGENTS.md`](../AGENTS.md); garantias das portas em
[`contracts/catalogo.py`](../../contracts/catalogo.py).

O módulo não lê planilha: o conector entrega a `CargaDeCatalogo` inteira ou a `CargaRecusada`, e só
a primeira pode ser publicada. Quantidade e reserva são de `recursos` (ADR-20).

## Api (`core.catalogo.api`)

| Função | Porta do contrato | O que faz |
| --- | --- | --- |
| `publicar(tx, carga, *, esperada, autor)` | `PublicacaoDeCatalogo` | Troca o catálogo inteiro se `esperada` é a vigente |
| `voltar(tx, escopo, *, para, esperada, autor)` | `PublicacaoDeCatalogo` | Republica a versão `para` como versão nova |
| `publicar_se_mudou(tx, carga, *, esperada, autor, forcar=False)` | fora do contrato | Publica a carga da origem só quando ela muda |
| `obter(tx, escopo, ids)` | `ConsultaDeCatalogo` | Itens pelos ids, da versão vigente |
| `buscar(tx, escopo, filtro, cursor=None)` | `ConsultaDeCatalogo` | Página por termo, grupo e categoria |
| `propor_alteracao(tx, pedido, *, agora, configuracao)` | `ComandosDeDisponibilidade` | Grava a lista de pausa ou volta a confirmar |
| `confirmar_alteracao(tx, comando, *, agora)` | `ComandosDeDisponibilidade` | Aplica a lista, uma vez |
| `registrar_envio_da_lista(tx, escopo, revisao, operacao, *, agora)` | fora do contrato | Marca a lista como vista, para o "sim" valer |
| `pausas_da_loja`, `listas_pendentes`, `ultima_alteracao_aplicada` | `ConsultaDeDisponibilidade` | Leitura das pausas e listas |

- Toda função recebe a transação do ponto de entrada e nunca confirma nem desfaz (ADR-82). O
  adaptador que cumpre a porta fica no `bootstrap/`, abre uma transação curta por chamada e, na
  consulta, usa `somente_leitura=True`. Ele ainda não existe; `tests/apoio.py` mostra a forma.
- Na transação de venda, `obter(..., travar=True)` protege a leitura contra troca concorrente de
  versão até o fim da transação. A consulta do agente segue sem essa trava.
- Transação de uma conta com escopo de outra levanta `ContaDivergente`.
- Autorizar quem publica é de quem chama, antes. `AutorDaPublicacao` só entra na trilha.
- Marca e loja são os UUIDs do cadastro, na forma canônica. Outra forma do mesmo id é
  desconhecida: `EscopoDesconhecido` ao publicar, `SemCatalogo` ao consultar.

## Tabelas (`migrations/core/202612241500_claude_catalogo.sql`)

| Tabela | Uma linha por | Observação |
| --- | --- | --- |
| `core.catalogo_publicacao` | versão publicada | Trilha: autor, hora, quantidade de itens e versão restaurada |
| `core.catalogo_vigente` | escopo (marca e loja) | Ponteiro da versão vigente e trava entre publicações |
| `core.catalogo_item` | item de uma versão | Preço, disponibilidade, textos e as chaves de comparação |

- **Atômico.** Ponteiro, trilha e itens entram na mesma transação. Quem lê vê a versão anterior
  inteira ou a nova inteira.
- **Uma publicação por vez no escopo.** A segunda espera na linha do ponteiro e recebe
  `VersaoObsoleta`.
- **Versão imutável.** Um gatilho recusa `UPDATE` em versão e item. Apagar versão antiga é possível,
  para retenção e exclusão de conta; a linha da publicação vigente é protegida por chave estrangeira,
  mas os itens dela não: apagar versão antiga precisa filtrar pela versão.
- **Segunda barreira.** Os `CHECK` recusam preço zero, nome vazio e grupo sem variação mesmo que a
  carga tenha escapado da validação do contrato, e a transação inteira cai.
- **Cartão.** Número de cartão em nome, grupo, variação, categoria ou descrição é trocado pelo
  marcador de `contracts.privacidade` antes de gravar, inclusive nas chaves de busca (ADR-95,
  ADR-111). O contrato não tem resultado para recusar a carga por isso, e o recibo não avisa. O `id`
  não passa pela redação. Duas variações que só diferiam pelo cartão ficam com o mesmo texto.
- **Busca.** `busca_chave`, `grupo_chave` e `categoria_chave` guardam `chave_de_texto`, calculada na
  publicação. Se `chave_de_texto` mudar, as versões já gravadas precisam ser publicadas de novo. O
  termo é comparado como texto literal, nunca como curinga.
- **Cursor.** Aponta para a posição na versão e não é assinado: adulterado, no máximo muda a posição
  dentro do mesmo escopo.

## Sincronia e retenção (ADR-132)

- **Só quando a origem muda.** `publicar_se_mudou` compara o resumo (`resumo_da_carga`) com o da
  última carga que ela mesma publicou, não com a versão vigente: a volta feita por uma pessoa segue
  valendo até a origem mudar. A ordem das linhas não conta. `forcar=True` publica mesmo assim, e é o
  que se usa para desfazer a volta ou quando `chave_de_texto` muda.
- **Leitura velha não vale.** `esperada` é a vigente de antes de ler a origem (`versao_vigente`);
  se ela mudou no meio, nada é publicado e a leitura seguinte resolve.
- **Trinta versões.** Só as `VERSOES_COM_ITENS` últimas, contando a vigente, guardam os itens; voltar
  para uma mais antiga dá `VersaoInexistente`. A trilha em `core.catalogo_publicacao` guarda todas.
  A limpeza roda na própria publicação.

## Pausa pela equipe (ADR-143, ADR-145)

Garantias em [`contracts/disponibilidade.py`](../../contracts/disponibilidade.py).
Tabelas em `migrations/core/202701020000_claude_catalogo_pausa.sql`:

| Tabela | Uma linha por | Observação |
| --- | --- | --- |
| `core.catalogo_pausa_escopo` | escopo | Versão das pausas e numeração das listas |
| `core.catalogo_pausa` | item pausado | Quem pausou, quando e os textos daquela hora |
| `core.catalogo_pausa_lista` | lista mostrada | Imutável, menos o registro do envio |
| `core.catalogo_pausa_recibo` | lista aplicada | A chave primária impede aplicar duas vezes |

- **A pausa entra só na leitura.** `obter` e `buscar` respondem esgotado para item pausado; os itens
  gravados não mudam, então publicar e voltar versão não a desfazem.
- **Uma fila por escopo.** Propor, confirmar, registrar o envio, publicar e a venda com
  `travar=True` esperam na mesma linha de `core.catalogo_vigente`.
- **Quem pode.** `autorizacao.acessar` com `alterar_disponibilidade` sobre a loja, conferido depois
  da trava e auditado, inclusive a recusa. Crachá de uma só marca vale só para as listas dela, mesmo
  na loja que vende outra (`na_marca`, ADR-146). Confirme a transação também na recusa.
- **Configuração.** A validade da lista e os apps chegam pela porta
  `LeituraDaConfiguracaoDePausa`; sem ela nada se propõe. Quem a implementa fica na montagem.
- **"Sim".** Só vale se `registrar_envio_da_lista` marcou a lista antes da mensagem da pessoa, e se o
  envio continua efetivado. A operação tem de ser a daquela lista (`agregado_da_lista` e o número);
  o destinatário é conferido por quem chama. Que a pendente é uma só, quem chama confere na mesma
  transação da confirmação.

## Testes


`python -m pytest core/catalogo -q`, com Postgres. `tests/test_contrato.py` roda os casos de
`contracts/fakes/catalogo.py`; `tests/test_publicacao.py` tem os aceites da C1.5 e
`tests/test_pausa.py` os da C2.14, com os casos de `contracts/fakes/disponibilidade.py`.
