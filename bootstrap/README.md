# bootstrap

Ponto de montagem: liga o core aos conectores de cada conta. É o único lugar que abre e confirma
transação (ADR-82) e o único que importa core e conectores juntos.

| Peça | O que é |
| --- | --- |
| `demonstracao.py` | Conta de demonstração com dados fictícios (`fizzit demo`) |
| `catalogo.py` | Lê a origem do catálogo e publica o que mudou (ADR-132) |
| `observabilidade.py` | SDK do OpenTelemetry e saneamento dos spans |
| `restauracao.py` | Passos da restauração depois de um restore do banco |
| `escalados.py` | O gerente lista, reenvia ou descarta o envio que escalou (ADR-131) |
| `atendimento/` | Conversa do Chatwoot ligada à entrada e à outbox, com resposta fixa (C0.9) |
| `pagina/` | Página pública de pagamento, em processo próprio (C2.11) |

`fizzit demo` usa o banco de `--url` ou de `FIZZIT_DATABASE_URL` e a conta `conta-000000000000dem03` (ou
`--conta`). Repetir não duplica nada. Não cria conversas.

## Página pública de pagamento (C2.11; ADR-136)

O cliente abre o link, confere o pedido, toca em `Confirmar pedido` e, depois do aceite da loja, paga
com Pix ali mesmo. Só roda com `APP_ENV=development` (ADR-119), e ninguém manda o link ainda: falta a
ligação no atendimento (C2.8).

```text
GET  /p/<link> ──> core.kernel_pagina ──> tela             só lê, também na prévia do aplicativo
POST /p/<link> ──> core.kernel_confirmacao, com o e-mail selado ──> 303 para o mesmo endereço
```

| Arquivo | O que faz |
| --- | --- |
| `pagina/rota.py` | As duas rotas, os cabeçalhos de segurança e os limites |
| `pagina/tela.py` | Todos os textos e o HTML; texto só entra escapado |
| `pagina/preparo.py` | O que o papel do banco recebe, e a conferência de que não alcança mais nada |
| `pagina/limites.py` | Contagens em memória e o IP do visitante |

**O que o processo tem.** O segredo do link, a parte pública do selo e um papel do Postgres que lê
`core.kernel_pagina` e só insere o toque em `core.kernel_confirmacao`, sem ler o e-mail selado. Ele
não sobe se o papel alcançar outra tabela, nem com a chave mestra, o cofre ou outro banco no ambiente.

### Rodar

1. Crie o papel, com quem administra o Postgres. Ele é só da página:

   ```sql
   CREATE ROLE fizzit_pagina LOGIN PASSWORD 'troque-aqui' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
   ```
2. Gere os segredos. A chave privada do selo e o segredo do link vão ao atendimento; à página, só o
   segredo do link e a parte pública:

   ```sh
   python -c "import secrets; print(secrets.token_hex(32))"
   python -c "import sys; from core.base.api import ChaveDoSelo; print(bytes(ChaveDoSelo(bytes.fromhex(sys.stdin.read().strip())).publico).hex())" < chave-do-selo.txt
   ```
3. Copie [`pagina.exemplo.json`](pagina/pagina.exemplo.json) para fora do repositório. Todo campo é
   obrigatório, e os números do exemplo não são recomendação.
4. Depois do `preparar` do atendimento, `python -m bootstrap.pagina preparar`, com
   `DATABASE_MIGRATIONS_URL` e `FIZZIT_PAGINA_DATABASE_URL`. Repetir não muda nada.
5. `python -m bootstrap.pagina servir`, num ambiente **só** com estas variáveis:

| Variável | O que é |
| --- | --- |
| `APP_ENV` | `development` |
| `FIZZIT_PAGINA_CONFIG` | O arquivo JSON |
| `FIZZIT_PAGINA_DATABASE_URL` | O banco do core, com o papel da página |
| `FIZZIT_LINK_SEGREDO` | O nome que `segredo_do_link_ref` usar; também aceita `file:` |
| `FIZZIT_ALERTA_DESTINO` | `log` ou um endereço `https` |

**O proxy da frente** termina o HTTPS. Ele precisa manter o `Host`, acrescentar quem visita ao
`X-Forwarded-For`, escrever `X-Forwarded-Proto` e estar em `proxies`; sem isso, toda visita recebe
404. **Desligue nele o log do caminho**: a página não escreve o link em lugar nenhum, mas o log de acesso
do proxy escreveria. É dele também o limite bruto de pedidos e de conexões lentas.

### Limites e alertas

- Por link e por IP, somando todas as lojas. Não barram nem contam quem já confirmou.
- `toques_por_link` vale para todos: cada toque respondido deixa gravar outro.
- Acima do limite, link sem assinatura nossa é recusado antes do corpo e do banco. Com assinatura,
  a leitura e o toque ainda consultam o banco, porque quem já confirmou precisa ver o Pix e trocar o
  e-mail recusado: um por link e dois no processo por vez. Os outros recebem 429 na hora, numa
  página que se recarrega sozinha.
- A fila do banco é finita: 32 pedidos no processo e 8 por IP, na fila ou em curso. O resto recebe
  429. Quatro IPs enchem a fila: o limite de conexões do proxy é requisito para publicar.
- Ficam em memória: reiniciar zera, e dois processos contam em separado. Rode um só.

| Alerta | Quando |
| --- | --- |
| `pagina/bloqueio_em_serie` | `bloqueios_ate_alertar` visitas barradas na mesma janela |
| `pagina/pagina_falhando` | A página respondeu com erro; em geral, o banco caiu |

Saem uma vez por janela, com `?` no lugar da conta. Processo morto não alerta: vigie-o por fora.

**O que ela não protege.** Quem invade o processo lê a página de qualquer conta cujo id conheça e
pode mostrar o Pix de outra pessoa. As defesas são o nome de quem recebe, na conversa e no banco, e o
endereço fixo (`docs/equipes/criterios-piloto.md`). Nada no código confere que esse nome já passou por
um pagamento de teste.

## Atendimento (C0.9; ADR-96, ADR-110)

```text
aviso do Chatwoot ──> rota HTTP ──> fila em memória ─┐
                                                     ├─> leitura ──> fila do turno ──> resposta fixa
varredura, uma por minuto e por canal ───────────────┘                                na outbox
outbox ──> conferir a conversa ──> POST no Chatwoot ──> releitura do status
```

O aviso só diz qual conversa ler. A resposta é um texto fixo montado pelo servidor: nada vem de
modelo. Turno em que o cliente mandou número de cartão recebe, no lugar dela, o aviso de não enviar
e apagar (`core.conversas.api.aviso_de_cartao`, ADR-103). Envio sem resposta do provedor vira resultado desconhecido e só é lido, nunca reenviado
sozinho; sem o marcador verificado na instalação, ele escala para uma pessoa em dez minutos.

Envio aceito não encerra o assunto: o WhatsApp pode recusar a mensagem depois. O status de cada
resposta é relido por até dez minutos, e a recusa vira alerta, sem reenvio (ADR-116;
`core/efeitos/README.md`).

O processo mantém **um só `Despachante`**, para todas as contas: é nele que vivem as vagas e o
registro das chamadas abandonadas, e recriá-lo perde a proteção contra reenvio. Há um worker de
envio por conta, também com copiloto, que envia em série, longe do teto `VAGAS_POR_CONTA` (valor ainda sem carga medida,
ADR-70); a releitura do status usa as mesmas vagas, uma chamada por vez. A proteção vale dentro de um processo: o tempo-limite de rede do provedor precisa ser menor
que o `em_voo` da outbox.

### Copiloto (C1.7, C1.9)

`Atendimento` aceita `copiloto` (canal → `LigacaoDoCopiloto`), `notas_paradas` e `medicao`. No canal
com copiloto **não há resposta automática**:

| Turno | O que acontece |
| --- | --- |
| Sugestão ou pedido de escolha | Nota privada na conversa, para o atendente (ADR-125) |
| Áudio, em canal com transcrição | Vira texto e segue como mensagem escrita (ADR-138) |
| Caso para uma pessoa, falha do modelo, imagem, áudio sem transcrição ou que não virou texto | Nota privada que chama o atendente, com o motivo (ADR-133), e alerta |
| Algo que só o operador resolve (crachá, publicação, deploy) antes do modelo | Alerta; nada sai |
| Número de cartão, escrito ou falado | Só o aviso de não enviar e apagar vai ao cliente (ADR-103) |
| Conversa do grupo sem sugestão, sorteado uma vez por conversa | Sem modelo nem sugestão (ADR-76); só o chamado de áudio ou imagem (ADR-133) |
| Atendente no controle, antes ou durante o turno | Nada |

`atendimento/copiloto.py` roda o turno em três etapas: uma transação curta prepara, o modelo, as
tools e o pack rodam sem transação, e outra revalida, grava e põe a nota na outbox. Cada consulta do
agente é uma transação só de leitura, com prazo e com o crachá do bot conferido nela. A espera pelo
modelo é de dois terços do prazo da reivindicação.

**Áudio (C1.8, ADR-138).** `LigacaoDoCopiloto.transcricao` recebe um `TranscricaoDoCanal(baixador,
transcritor)`, as portas de `contracts/transcricao.py`. O áudio é baixado e transcrito entre as duas
transações, com teto de 20 s somando os anexos do turno, e o modelo fica com o resto da espera. Nada é
baixado com atendente no controle, grupo sem sugestão, configuração divergente, canal com notas
paradas ou conta sem verba. O arquivo não é guardado. O áudio que não virou texto deixa uma linha no
log, `áudio sem sugestão: conta=<id> motivo=<motivo:código>`, sem nada da conversa. Falhas seguidas do
provedor de transcrição param o download por uma pausa, como no modelo (ADR-06), e com o modelo em
pausa nada é baixado.

**Vários clientes ao mesmo tempo (ADR-134).** Na conta com copiloto, os turnos saem do worker e rodam
em threads próprias, um por thread: quatro por conta, ou o que
`turnos_do_copiloto_por_conta` disser no arquivo de contas (de 1 a 16, vale para todas as contas).
O worker só lê avisos e envia, sem esperar o modelo. Quem termina um turno procura logo o próximo e
acorda o envio; a pausa de um segundo só vale com a fila vazia ou depois de falha.

- Uma conversa nunca tem dois turnos ao mesmo tempo: a reivindicação no banco a dá a uma thread só.
- Cada thread usa uma conexão, já contada no pool do processo. Ao aumentar o valor, confira o
  `max_connections` do Postgres e o limite de chamadas do provedor.
- O disjuntor é um por canal: com o provedor fora, os turnos que já estavam nele terminam, e nenhum
  outro o chama. Três falhas simultâneas bastam para abri-lo.
- O número é por processo: dois processos `servir` na mesma conta somam os turnos.
- Com o disjuntor aberto, o turno termina na hora e a fila anda sem sugestão: o atendente é chamado
  em cada conversa (ADR-133), e ela não ganha sugestão depois que o provedor volta.

**Nota que sai pública** vira o alerta `atendimento/nota_exposta` e para as notas daquele canal: o
modelo não é mais chamado, e as notas que já estavam na fila são recusadas, também depois de
reiniciar. Quem religa é uma pessoa: confere a conversa no Chatwoot e apaga o arquivo do canal na
pasta de `NotasParadasEmArquivo`, que fica fora do banco para o restore não religar, e
reinicia o processo, que também guarda a parada em memória. A pasta precisa
existir na partida; se sumir com o processo no ar, nenhuma nota sai. Se a parada não se gravar em
disco, sai `atendimento/parada_de_notas_nao_gravada`: ela vale só até o processo reiniciar.

**Medição** (`contracts/medicao.py`): os fatos são gravados depois de a transação confirmar (a
atribuição da conversa, logo depois da etapa que sorteou o grupo), e falha ali só é registrada no log. A sugestão exibida só conta com a nota confirmada como privada; o que
liga a nota ao turno vive em memória, e processo reiniciado entre os dois não a conta.

**Tempo e custo do modelo:** cada chamada à API deixa uma linha no log do processo, também a que
falhou, sem nada da conversa. Um turno faz uma chamada ou mais, e cada consulta de tool pede outra.

```text
chamada ao modelo: conta=<id> modelo=claude-sonnet-5-6 resultado=ok ms=1234 entrada=100 cache_gravado=0 cache_lido=2500 saida=20
```

`entrada` não inclui o cache: os quatro números de tokens têm preços diferentes no provedor.
`resultado` é `ok` ou o código da falha. `-` quer dizer que não houve uso para ler: erro, prazo
esgotado ou resposta ilegível. O provedor pode ter cobrado mesmo assim, então a soma do log é o custo
mínimo.

A nota não conta como resposta: cliente esperando há mais de 5 minutos segue gerando
`entrada/espera_vencida`.

**Ligar num canal:** acrescente `copiloto` à conta no arquivo de contas. Sem ele, o canal segue com a
resposta fixa; tirar o bloco e reiniciar desliga.

```json
"copiloto": {
  "marca": "<id da marca>", "loja": "<id da loja>", "bot": "<id do bot>",
  "pack": "restaurante", "provedor": "anthropic", "regiao": "global", "retencao_em_dias": 30,
  "chave_ref": "env:ANTHROPIC_API_KEY", "esforco": "low", "fracao_sem_sugestao": 0
}
```

**Áudio do cliente (ADR-138).** Sem o bloco abaixo, dentro de `copiloto`, o áudio vai ao atendente.
Com ele, o áudio do cliente é baixado da caixa e mandado ao provedor de transcrição, sem guardar o
arquivo; o texto, já sem número de cartão, segue para o modelo como fala do cliente.

```json
"transcricao": {
  "provedor": "openai", "modelo": "gpt-transcribe", "regiao": "global", "retencao_em_dias": 0,
  "chave_ref": "env:OPENAI_API_KEY", "palavras": ["torta de morango"]
}
```

`idioma` é `pt` se não vier; `palavras` são até 100 nomes que o cliente costuma falar. `regiao` só
aceita `global`: o conector fala com um endereço só. `retencao_em_dias` registra o contratado, e não
há configuração publicada para conferir com ele.
Cada áudio gera uma linha com tempo e tamanho, sem o texto:

```text
transcrição: conta=<id> modelo=gpt-transcribe resultado=ok ms=900 bytes=24576 segundos_de_audio=6.0
```

Fora de `contas`, `"turnos_do_copiloto_por_conta": 4` é opcional.

- `regiao` e `retencao_em_dias` são o contratado com o provedor e precisam ser iguais aos da
  configuração publicada; senão o turno para antes de a fala do cliente sair (ADR-34).
- Modelo, instruções e informações da loja não ficam aqui: só valem publicados (ADR-64). Sem catálogo
  ou configuração publicados, ou sem crachá do bot na loja, nada é sugerido e sai alerta.
  Publica-se com o `publicar-copiloto`, abaixo.
- `preparar` cria o schema da medição e a pasta `<FIZZIT_COFRE_DEV>.notas-paradas`. Rode-o antes de
  ligar: sem a pasta, `servir` não sobe com copiloto.

**Falta:** o comando que cria o crachá do bot e o teto de gasto por conta (ADR-04). Até lá, o
limite é o do painel do provedor. O teto será conferido no começo de cada turno: com quatro
threads, até três turnos podem passar dele.

### Publicar a configuração do copiloto (ADR-22, ADR-64, ADR-139)

Depois do bloco `copiloto` no arquivo de contas e do catálogo publicado, num terminal interativo:

```sh
python -m bootstrap.atendimento publicar-copiloto --conta <id> \
  --configuracao copiloto.json --roteiro roteiro.txt --autor <id de quem aprova>
```

| Arquivo | O que leva |
| --- | --- |
| `--configuracao` | Modelo com versão fixa, teto de tokens, prazo, chamadas de tool, retenção do registro de decisão, `instrucoes_adicionais` (depois das do pack; pode ser vazio) e os textos aprovados da loja. Todos obrigatórios. Modelo: [`copiloto.exemplo.json`](atendimento/copiloto.exemplo.json) |
| `--roteiro` | Uma fala de cliente por linha, inventada por quem opera, cada uma respondida em separado. Modelo: [`roteiro.exemplo.txt`](atendimento/roteiro.exemplo.txt) |

Provedor, região e retenção no provedor vêm do bloco `copiloto`. Com mais de um canal com copiloto na
conta, diga `--canal`. O comando, nesta ordem:

1. Confere, sem gastar: terminal, arquivos, canal e catálogo da loja.
2. Roda os casos de `evals/core/casos_do_copiloto.json`, digitados e transcritos, com o modelo da
   candidata (22 ensaios, um ou mais chamadas cada, **pagas na chave da conta**). Só aprova sem
   falha crítica e com 100% de acerto.
3. Responde o roteiro com o cardápio publicado e os textos da candidata, mostra as respostas e
   espera `aprovo` ou `reprovo`. O que foi digitado antes da pergunta é descartado.
4. Publica. Se o bot não tem crachá na loja, publica e avisa: nada será sugerido até ter.

Qualquer recusa diz o motivo, e a versão anterior segue valendo. Reprovação fica gravada na
candidata; rodar de novo registra outra. O `servir` no ar passa a usar a versão nova no turno
seguinte.

Nas verificações o modelo tem, no máximo, o tempo do atendimento (40 s), mesmo com prazo maior no
arquivo. O `--autor` é declarado por quem roda o comando e não é conferido com identidade nem
crachá: quem tem o shell já tem a credencial do banco. A trilha não se apaga, então use um id
opaco; sequência de 8 dígitos ou mais, fora um UUID, é recusada.

### Atendente humano (C0.24; ADR-115)

- **Assume ao escrever.** A primeira mensagem dele na conversa, pelo Chatwoot ou pelo celular, cala o
  bot nela. Se ele escreve entre o turno e o envio, nada sai.
- **Devolve ao marcar como resolvida.** O que o cliente escreve depois disso é do bot. Resolução por
  tempo ou por regra de automação não conta, nem a que o conector não prova ser de uma pessoa da
  conta (`connectors/chatwoot/README.md`, "Encerramento").
- **Vale uma vez.** Depois de devolvida, a conversa não volta ao atendente por mensagem antiga, mesmo
  que quem resolveu seja removido ou renomeado no Chatwoot; uma mensagem nova dele a toma de novo.
- **Cliente esperando.** Com o bot calado, quem espera mais de 5 minutos gera `entrada/espera_vencida`,
  inclusive quem perguntou antes de o Chatwoot registrar uma resposta do celular que não viu a
  pergunta. Sai mesmo que o bot já a tivesse respondido: a resposta dele não prova que a viu (#220).
- **Limite.** Resolver não gera aviso: a resposta do bot que sai antes da leitura seguinte ainda pode
  chegar à conversa recém-resolvida.

Antes de ligar um cliente real, confira que este servidor e o do Chatwoot acertam a hora por NTP. A
janela de resposta compara os dois relógios: com o do Chatwoot adiantado, a resposta à mensagem
recém-chegada pode ser recusada como fora da janela. A entrada gera `entrada/relogio_adiantado`
quando uma mensagem de cliente chega com hora mais de 5 s à frente, um por canal; o id opaco do
alerta é o da linha do canal (`core.entrada_varredura`).

Antes de ligar um canal que já tinha conversas, resolva as antigas no Chatwoot: a que tem mensagem de
atendente fica com ele, mesmo que seja de antes da ligação. A que tem mais de 200 registros sem
nenhum de atendente também fica com a equipe, com o alerta `entrada/leitura_falhou`.

### Envio escalado (ADR-131)

Quando o sistema desiste de enviar sozinho, ele alerta e a mensagem espera o gerente. Só o crachá de
gerente decide, e a auditoria guarda quem, o quê e quando:

```python
from bootstrap import escalados

for envio in escalados.listar(engine, conta, pessoa=gerente):
    # envio.conversa: onde olhar no Chatwoot; envio.pode_ter_saido: reenviar pode repetir a mensagem
    escalados.reenviar(engine, conta, envio, pessoa=gerente)  # ou escalados.descartar(...)
```

`pode_ter_saido` pede que alguém olhe a conversa antes: o Chatwoot não deduplica. O reenvio sai na volta
seguinte do worker, se ainda couber: com uma pessoa no controle, mensagem nova do cliente ou janela
fechada, ele não sai. Se a conversa já teve outra resposta depois dela, a reenviada cai com o alerta
`efeitos/recusado`. `EscaladaMudou` pede para listar de novo.

### Cardápio por planilha (ADR-132)

Cada marca e loja configurada tem uma planilha do Google, no formato de
[`connectors/google_sheets/README.md`](../connectors/google_sheets/README.md). O `servir` a lê a
cada dois minutos e publica uma versão nova quando o conteúdo muda; uma linha errada recusa a
planilha inteira e o catálogo anterior segue valendo. Por enquanto nada consulta esse catálogo: a
resposta ao cliente continua fixa até o copiloto ser ligado (C1.9).

Para ligar uma loja, depois do `preparar`:

1. Crie uma conta de serviço no Google Cloud com a API do Sheets ligada, baixe a chave JSON para
   fora do repositório e compartilhe a planilha com o e-mail dela, só como leitor. A localidade da
   planilha precisa ser Brasil.
2. `python -m bootstrap.atendimento cadastrar-loja --conta <id> --empresa "Empresa XXXX" --marca "Marca" --loja "Loja"`
   mostra os ids de marca e loja; `lojas --conta <id>` os mostra de novo.
3. Acrescente ao arquivo de configuração:

   ```json
   "catalogos": [
     {
       "conta": "conta-aaaaaaaaaaaaaaaag",
       "marca": "<id mostrado>",
       "loja": "<id mostrado>",
       "planilha": {"id_da_planilha": "<o trecho entre /d/ e /edit>", "aba": "Cardápio"},
       "credencial_ref": "file:/caminho/fora/do/repositorio/conta-de-servico.json"
     }
   ]
   ```
4. `python -m bootstrap.atendimento sincronizar-catalogo` lê uma vez e mostra o que entrou ou qual
   linha corrigir. Reinicie o `servir` para ele passar a ler sozinho.

A volta de versão (`core.catalogo.api.voltar`) ainda não tem comando: para desfazer um erro, corrija
a planilha. Depois de uma volta, `sincronizar-catalogo --forcar --conta <id> --loja <id>` publica a
planilha mesmo sem mudança; em loja com duas marcas, acrescente `--marca <id>`.

Credencial que falta ou loja sem cadastro não impedem o atendimento de subir: viram
`atendimento/catalogo_indisponivel` na primeira leitura. O alerta leva o id da loja; o log diz também
a marca.

### Rodar (só desenvolvimento)

Precisa de um Postgres com os papéis e os bancos já criados (o dono do banco do core é o papel de
`DATABASE_MIGRATIONS_URL`; o do plano de controle, o de `CONTROL_PLANE_DATABASE_URL`) e de uma
instalação do Chatwoot (`deploy/chatwoot/README.md`).

No Chatwoot, por conta: um usuário só do Fizzit, o token de API dele, a caixa atendida e um webhook
de conta para o evento `message_created`, apontado para
`/avisos/chatwoot/<instalacao>/<canal>` deste processo, com o segredo do webhook. O endereço do
Chatwoot sem HTTPS precisa ser um IP de loopback (`http://127.0.0.1:3000`, não `localhost`).

O Chatwoot não entrega webhook para rede privada: com este processo na mesma máquina ou rede, ligue
`SAFE_FETCH_ALLOW_PRIVATE_NETWORK=true` na instalação dele. Sem isso nada quebra em silêncio para o
cliente, mas cada resposta espera a varredura, até um minuto.

1. Copie `atendimento/atendimento.exemplo.json` para fora do repositório e ajuste conta, caixa e
   endereço. O id da conta vem de `python -m bootstrap.atendimento novo-id` (ADR-105); ninguém o
   escolhe, e ele não muda depois. O arquivo não leva segredo, só a referência (`env:NOME` ou `file:caminho`).
   `nome_da_caixa` é o nome da caixa como aparece no Chatwoot; escreva o da caixa que quer atender,
   sem copiá-lo de onde tirou o `inbox_id` ([conferência da caixa](#conferência-da-caixa)).
2. Preencha as variáveis da seção de atendimento do `.env.example`.
3. `python -m bootstrap.atendimento preparar` cria schema, permissões, migrations, chave de cada
   conta e vínculo das rotas. Repetir não muda o que já existe.
4. `python -m bootstrap.atendimento servir` sobe a rota e, por conta, o worker, a varredura, a
   vigia, a releitura de status, a limpeza do que passou do prazo (de hora em hora) e a entrega de
   alertas; na conta com copiloto, também as threads dos turnos. Os dois comandos recusam um `DATABASE_URL` que ignore ou possa
   desligar a RLS.

Mensagem escrita antes da primeira varredura é histórico e nunca é respondida: suba o processo
antes de anunciar o canal.

### Conferência da caixa

Um `inbox_id` de outra caixa a que o usuário do token também tem acesso não falha em lugar nenhum:
os avisos da caixa certa recebem 200 como `ignorado`, a varredura lê a errada e os clientes ficam sem
resposta. Por isso cada conta declara `nome_da_caixa`, e a vigia, na partida e a cada minuto, lê a
caixa do `inbox_id` (`caixa.py`) e compara os nomes. Maiúscula conta; espaço nas pontas, não.

Nome diferente gera `atendimento/caixa_divergente`, de hora em hora enquanto durar, e uma linha no
log com o canal a conferir. Corrija o `inbox_id` ou o `nome_da_caixa`, rode `preparar` (a rota do
aviso leva o `inbox_id`) e reinicie o `servir`. Depois, confira na caixa certa quem ficou sem
resposta: o que foi escrito durante a troca pode não ser respondido pelo bot. Renomear a caixa no
Chatwoot também alerta: atualize a configuração junto.

Conferência que não completa por 5 minutos (o Chatwoot recusa a consulta, não responde ou responde
sem o nome ou com ele em branco) gera `atendimento/caixa_nao_conferida`: não se sabe se a caixa está
certa. A linha no log traz o código da falha (`http-403`, `sem-resposta`, `resposta-ilegivel`). A
varredura não cobre esse caso, porque com conversa na lista ela não consulta a caixa.

Limites:

- O alerta não para o atendimento: até a correção, o canal segue atendendo a caixa do `inbox_id`.
- O Chatwoot aceita duas caixas com o mesmo nome, e a troca entre elas passa. Dê a cada uma um nome.
- Há um alerta de cada tipo por conta, não por canal: com dois canais na mesma conta, o log diz
  qual conferir.
- O prazo de 5 minutos é contado em memória: processo que reinicia antes disso, toda vez, não gera
  `caixa_nao_conferida`.
- O vínculo entre a caixa e o canal é fixo nesta fase. O `preparar` para com
  `ReatribuicaoDesabilitada` se o `inbox_id` corrigido já ficou gravado para outro canal (dois
  `inbox_id` trocados entre si, por exemplo), e ainda não há comando que desfaça o vínculo.

### Alertas

Saem para `FIZZIT_ALERTA_DESTINO`: `log` ou um endereço `https` que recebe um POST por alerta, com
`Idempotency-Key`. Levam só conta, módulo, motivo e id opaco. Sem destino escolhido o processo não
sobe.

| Situação | Alerta |
| --- | --- |
| Credencial recusada ou Chatwoot fora por mais de 5 min | `entrada/varredura_parada` |
| `inbox_id` de uma caixa com outro nome que o declarado | `atendimento/caixa_divergente` |
| Nome da caixa que não se consegue ler há mais de 5 min | `atendimento/caixa_nao_conferida` |
| Cliente esperando há mais de 5 min | `entrada/espera_vencida` |
| Conversa que não se deixa ler, ou longa demais para saber quem a atende | `entrada/leitura_falhou` |
| Relógio do Chatwoot adiantado em relação a este servidor | `entrada/relogio_adiantado` |
| Mensagem sem turno há mais de 5 min | `conversas/sem_resposta` |
| Copiloto: o cliente precisa de uma pessoa, o modelo falhou, ou só o operador resolve | `conversas/copiloto_pessoa`, `conversas/copiloto_sem_modelo`, `conversas/copiloto_parado` |
| Copiloto: nota que saiu pública | `atendimento/nota_exposta` |
| Copiloto: canal parado que não se gravou em disco | `atendimento/parada_de_notas_nao_gravada` |
| Envio com resultado desconhecido | `efeitos/resultado_desconhecido` e, no prazo, `efeitos/prazo_de_reconciliacao` |
| Conversa de outro contato ou de outra caixa | `efeitos/conversa_de_outro_contato` |
| Envio que passou 10 min sem vaga no pool de chamadas | `efeitos/sem_vaga_esgotada` |
| Banco atrás da marca guardada fora dele: nada é enviado (ADR-118) | `efeitos/marca_do_banco_divergente` |
| Registro da marca que não se lê ou não se grava: nada é enviado | `atendimento/marca_indisponivel` |
| Mensagem aceita pelo Chatwoot e recusada depois | `efeitos/falha_na_entrega` |
| Status que não se consegue ler até o prazo, inclusive com a releitura parada | `efeitos/entrega_sem_leitura` |
| Dado que passou do prazo de retenção há mais de um dia e continua no banco | `atendimento/retencao_atrasada`, uma vez por dia |
| Vigia ou entrega de alertas sem completar por 2 min seguidos (em geral, banco fora) | `atendimento/etapas_falhando`, direto ao destino, sem passar pelo banco |
| Planilha com erro há mais de 5 min; vale o catálogo anterior | `atendimento/catalogo_recusado` |
| Planilha sem leitura há mais de 15 min, ou na hora se o acesso foi negado ou ela foi apagada | `atendimento/catalogo_indisponivel` |

Processo que reinicia antes de 2 min, toda vez, não encerra releitura parada pela vigia: ela conta
o prazo de espera em memória.

Processo morto não alerta, e banco congelado com conexão já aberta também não: a etapa fica presa
esperando. Quem opera precisa vigiar o processo e o banco por fora.

### O que ainda falta

- **Tela, botão ou comando para o envio escalado** (ADR-131): hoje é função chamada por código, e quem
  chama responde por autenticar a pessoa. Entra com o canal autenticado da equipe (ADR-91, ADR-92).
- **Recusa do WhatsApp depois do prazo** (ADR-116): a releitura dura dez minutos, o Chatwoot só
  informa `falhou`, e `enviada` parada não alerta. Os dois limites são revistos no ensaio com
  WhatsApp (P0.2), **antes do primeiro cliente real**.
- Cofre de chaves de produção: hoje é um arquivo local, e o processo só sobe com
  `APP_ENV=development`.
- Planilha do cardápio: nunca foi lida uma de verdade. Os alertas vão a quem opera, não à loja, e
  a credencial fica em arquivo, como os demais segredos de desenvolvimento (ADR-45).
- Calibrar `VAGAS_POR_CONTA` com carga medida (ADR-70): o valor de hoje é um padrão, e a medição
  pedida no #159 não foi feita.
- Exclusão e exportação de conta (#134), antes do primeiro cliente real.
- Os prazos da retenção são o padrão para todas as contas (`LimitesDaRetencao`; ADR-129), e o texto
  da resposta segue o da mensagem do cliente (ADR-130). Quando a política publicada da conta os
  trouxer, troque a função `limites` da montagem.
- Cota de avisos e de turnos entre processos, e teto de memória das leituras: as duas cotas são por
  processo, a de avisos conta só os assinados (o limite bruto é do proxy) e cada leitura do
  Chatwoot aceita até 64 MiB.
- Cartão dividido em mensagens: só é visto quando as partes caem no mesmo turno, e o worker pega a
  fila a cada segundo, sem esperar o cliente terminar de digitar (ADR-103).
- Permissões do banco: só as duas trilhas da entrada são restritas (sem reescrita, e sem apagar antes de
  90 dias); nas demais tabelas a aplicação ainda pode apagar (#46).
- Dois nomes de DNS para o mesmo servidor passam pela trava de "uma instalação por empresa".
- Depois de restaurar o banco, rode `restauracao.py` antes de `servir`. Ele suspende todas as contas
  do diretório restaurado, e o `servir` recusa subir com conta fora dele.
- A marca do banco (ADR-118) fica em `<cofre>.marcas/`, ao lado de `FIZZIT_COFRE_DEV`. **Não** a
  restaure nem a apague: é ela que percebe o banco que voltou no tempo.
