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
  repetição não se torna nova autorização.
- Modelo com campo `pessoal` ou `sensivel` herda de `SemEntradaNoErro`.

## Privacidade (`contracts.privacidade`, ADR-95, ADR-97)

- Cartão é Luhn válido com comprimento da bandeira do prefixo (tabela IIN); `wa_id` brasileiro não
  é mais redigido. `redigir_cartoes` só vale para campo de texto livre; nunca para id, telefone,
  `wa_id` ou campo estruturado de payload.
- Também é cartão o número colado ao CVV ou à validade (ADR-103) e a forma impressa com separador
  repetido (ADR-111): lista de quatro ou mais números de 4 dígitos pode sair redigida. Limites
  aceitos, que não viram issue: docstring do módulo.
- CPF, telefone e CEP pontuados não são cartão (ADR-114).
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
  contato). É regra do kit: com `conversa`, faltar qualquer um dos outros quatro
  (reconciliação) ou `outra_conversa` e `conversas_alheias` (canal) levanta `ValueError`. Com
  `conversa`, todo envio dos casos comuns do canal vai nessa conversa (o transporte que a exige
  roda a lista inteira); sem ela, nenhum envio leva conversa.
- Ganchos de falha: `provocar_recusa_transitoria` (canal) e `provocar_falha_de_leitura`
  (reconciliação) são parâmetros sem valor padrão. `provocar_tempo_esgotado` é obrigatório para
  quem responde `nao_efetivado`: sem ele, essa resposta reprova; quem nunca a dá (Chatwoot) não
  o passa.
- Recusa da conversa antes do POST, as duas definitivas e só com a credencial da conta:
  `conversa-inexistente` (inclui a invisível à conta) e `conversa-de-outro-contato` (visível,
  de outro contato ou inbox; alerta próprio). Cache: negativa pode; positiva só por minutos,
  esvaziado ao reiniciar e depois de restore do Chatwoot.

## Leitura de conversas e conferência antes do envio (`contracts.leitura`, ADR-110)

- O conector implementa `LeitorDeConversas` (só consulta) e roda os casos de
  `contracts.fakes.leitura`, uma vez por tipo de falha; o docstring de `CenarioDeLeitura` diz o
  que o provedor de teste precisa ter.
- Erro, página truncada ou acima do limite é `FalhaDeLeitura`, nunca página vazia nem mais curta,
  levantada fora do `except`. Loga-se só o tipo e o `codigo`. Conversa
  inexistente ou de outra caixa do provedor também é falha, e não é listada.
- `MensagemLida.id` reconhece a mensagem já lida e vai em `Envio.ultima_vista`. A ordem é a de
  registro no provedor, nunca a de `escrita_em`. Id de mensagem, `contato` e cursor de mensagens
  são dado pessoal.
- Na dúvida, saída é de `humano`. Mensagem de cliente sem conteúdo representável vem com `texto`
  `None`, nunca é omitida. Mensagem automática não encerra a espera.
- A marca de quem varre sai do maior `alterada_em` da primeira página, com folga para trás.
- `Envio.ultima_vista` só vale em canal que declara `confere_antes_de_enviar`. Conversa que mudou
  é recusa definitiva `conversa_mudou`, com nada enviado; a resposta nova usa chave nova. Falha ao
  conferir não é definitiva. Cada tentativa confere de novo, inclusive de template.
- Quem declara a capacidade passa os ganchos dos `CASOS_DA_CONFERENCIA`; sem um, o caso reprova.
- `MensagemRecebida.contato` é o id para responder; a identidade do cliente segue em `remetente`.

## Transcrição de áudio (`contracts.transcricao`, ADR-138)

- O conector do canal implementa `BaixadorDeAudio` e roda `casos_do_baixador`; o do provedor de
  transcrição implementa `Transcritor` e roda `casos_do_transcritor`. As respostas são sintéticas.
- O anexo só sai se for da conversa pedida, no canal da instância. `None` é só "não é áudio";
  falha nunca vira `None`.
- `Transcricao.texto` sai cru: o core passa `redigir_cartoes` antes de gravar ou mandar ao modelo.
