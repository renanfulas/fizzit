# contracts/ — dono: equipe Claude (`arquiteto-contratos`)

Aqui ficam os acordos entre o core e o que se pluga nele. A equipe Codex lê, testa contra e pede
mudanças; não edita.

- Cada contrato é um `Protocol` ou modelo Pydantic com versão no docstring (`v1`), um exemplo em
  `contracts/examples/` e um fake em `contracts/fakes/`.
- Só biblioteca padrão e `pydantic`. Nada de banco, rede, modelo ou import de outra pasta do repo.
- Valores em centavos (`int`), datas `datetime` com fuso, ids como `str` opacas.
- Toda mudança entra em PR separado, com nota no `CHANGELOG.md` desta pasta e a lista de
  consumidores afetados. Mudança que quebra consumidor cria `v2` ao lado de `v1`.
- Os fakes são a referência de comportamento: os testes de contrato da equipe Codex rodam contra
  eles e contra a implementação real.
- Portas de consulta e comando têm contratos separados (ADR-88): a tool recebe só leitura, com
  entradas/saídas tipadas e escopo dado pelo servidor. Protocol de consulta não expõe sessão,
  conexão, commit ou método com efeito. O bootstrap liga os adaptadores concretos.
- Comandos autenticados declaram ação, conta, escopo, pedido, revisão, versão esperada e validade
  da referência (ADR-90, ADR-91). Resultado idempotente distingue recibo histórico de estado atual;
  repetição não se torna nova autorização. Os contratos concretos entram na fase correspondente.

## Privacidade (`contracts.privacidade`, ADR-95, ADR-97)

- Cartão é Luhn válido com comprimento da bandeira do prefixo (tabela IIN); `wa_id` brasileiro não
  é mais redigido. `redigir_cartoes` só vale para campo de texto livre; nunca para id, telefone,
  `wa_id` ou campo estruturado de payload.
- Motivo: telefone estrangeiro de 13 dígitos começando por 4, `50`, `56`-`59` ou 6 (Visa ou
  Maestro) e id numérico de 16 com prefixo de bandeira ainda passam cerca de 1 em 10 vezes, e
  redigir o payload inteiro perderia o `from` desse cliente sem alerta (critério 6 do `AGENTS.md`).
- Busca por telefone, e-mail ou documento usa `indice_cego` com chave por conta, nunca valor em
  claro nem `LIKE`. O WAMID da Meta embute o telefone: inteiro só no banco (idempotência); em log,
  trace e aprendizado entra só o índice cego, e fixture usa id sintético.

## Interpretação do evento de canal (`contracts.interpretacao`)

- O conector implementa `InterpretadorDeEvento` e roda o kit `contracts.fakes.interpretacao`
  (`casos_de_contrato(AmostrasDoProvedor)`) com amostras sintéticas do provedor.
- `interpretar` é pura (sem rede, disco, thread, subprocesso nem espera) e cabe em
  `TEMPO_LIMITE_DO_INTERPRETADOR`; o único erro é `MensagemInvalida`, sem cadeia que carregue o
  corpo (use `blindar`). `conversa` e `midias` são ids opacos, nunca telefone nem URL; campo
  estruturado nunca passa por `redigir_cartoes`.
- No Chatwoot, `conversa` é o id da conversa, **nunca** `contact_inbox.source_id` (numa inbox do
  WhatsApp ele é o `wa_id` do cliente).
- O `tamanho_maximo` da entrada ligado no `bootstrap/` é no máximo `TAMANHO_DE_REFERENCIA`
  (256 KiB); acima disso o tempo-limite não vale.
- Nada de import preguiçoso em `interpretar`: `datetime.strptime` (importa `_strptime`),
  `zoneinfo` (lê a base de fusos) e `codecs`/`bytes.decode` com codificação não embutida
  (importa `encodings.<nome>`) leem disco na primeira chamada; carregue no import do conector.
- Do erro do interpretador, loga-se só `resumo_para_log(erro)` (tipo e campo), nunca `str(erro)`.

## Reconciliação de envio (`contracts.reconciliacao`, ADR-96, ADR-108)

- No Chatwoot a leitura é pela conversa (`ConversaNoCanal`), nunca por busca global, telefone,
  `wa_id` ou conteúdo. A conversa vem de `MensagemRecebida.conversa`, vai no `Envio` e a consulta
  usa a do envio registrado; sem ela a resposta é `indeterminado`.
- Conversa de outro canal ou conta: `ValidationError` na construção. Conversa de outra inbox ou
  inexistente, falha, truncamento, marcador repetido ou sobrescrito: `indeterminado`. Conversa
  errada da mesma inbox o conector não detecta: é garantia de quem monta a consulta.
  `nao_efetivado` só com leitura completa, e a outbox só o aceita depois da carência.
- O transporte confere, antes do POST, que a conversa é do contato e da inbox do canal
  (`RecusadoPeloProvedor` definitivo; falha na conferência, não definitivo).
- O conector roda os casos de reconciliação com `conversa`, `provocar_duplicata`,
  `provocar_marcador_sobrescrito`, `provocar_nova_conversa` e `conversas_de_outra_inbox`, e os de
  canal com `conversa`, `outra_conversa` e `conversas_alheias` (uma inexistente e uma de outro
  contato). É regra do kit: com `conversa`, faltar qualquer um dos outros cinco
  (reconciliação) ou `outra_conversa` e `conversas_alheias` (canal) levanta `ValueError`. No
  canal, `provocar_recusa_transitoria` segue com aviso, não erro. Com `conversa`, todo envio dos
  casos comuns do canal vai nessa conversa (o transporte que a exige roda a lista inteira); sem
  ela, nenhum envio leva conversa.
- Recusa da conversa antes do POST, as duas definitivas e só com a credencial da conta:
  `conversa-inexistente` (inclui a invisível à conta) e `conversa-de-outro-contato` (visível,
  de outro contato ou inbox; alerta próprio). Cache: negativa pode; positiva só por minutos,
  esvaziado ao reiniciar e depois de restore do Chatwoot.

## Leitura de conversas e conferência antes do envio (`contracts.leitura`, ADR-110)

- O conector implementa `LeitorDeConversas` (só consulta) e roda
  `contracts.fakes.leitura.casos_de_contrato(CenarioDeLeitura, provocar_falha)` com dados
  sintéticos no provedor de teste, em mais de uma página, uma vez por tipo de falha.
- Erro, página truncada ou acima do limite é `FalhaDeLeitura`, nunca página vazia nem mais curta.
- `MensagemLida.id` reconhece a mensagem já lida e vai em `Envio.ultima_vista`; `escrita_em` é
  quando foi escrita. Id de mensagem, `contato` e cursor de mensagens são dado pessoal: nunca em
  log nem trace. Saída sem prova de ser do bot nem automática é `humano`.
- A marca de quem varre nunca passa do maior `alterada_em` da primeira página da listagem: a
  conversa que muda no meio pode faltar no resto e só assim volta na seguinte.
- `Envio.ultima_vista` só vale em canal que declara `confere_antes_de_enviar`; nos outros é
  `ConteudoNaoSuportado`. Conversa que mudou é recusa definitiva `conversa-mudou`, com nada
  enviado, e a resposta nova usa chave nova. Falha ao conferir é recusa não definitiva.
- Quem declara a capacidade passa `chegar_mensagem` aos casos do canal com `conversa`; sem o
  gancho, `CASO_CONFERE_ANTES_DE_ENVIAR` reprova.
- `MensagemRecebida.contato` é o id para responder (`IdentidadeNoCanal.id_no_canal`); a identidade
  do cliente continua em `remetente`.
