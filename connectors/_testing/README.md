# Kit de testes de contrato

`connectors._testing` só deve ser importado por testes de conectores e packs. Produção não usa o
kit.

## Casos do interpretador de eventos

O executor `verificar_contrato` também aceita diretamente os casos publicados por
`contracts.fakes.interpretacao`, sem adapter de tipos nem um segundo monitor de pureza:

```python
from connectors._testing import verificar_contrato
from contracts.fakes.interpretacao import (
    InterpretadorFalso,
    amostras_ficticias,
    casos_de_contrato,
)

verificar_contrato(InterpretadorFalso, casos_de_contrato(amostras_ficticias()))
```

O teste do conector fornece sua própria `AmostrasDoProvedor`: pares de corpo sintético e
`MensagemRecebida` esperada, eventos que devolvem `None`, inválidos com o marcador e corpos
válidos próximos do limite do contrato. As mensagens esperadas são um oráculo escrito pelo
teste; não são calculadas com o mesmo parser que está sendo verificado. Cada caso recebe uma
implementação nova da factory. Os tipos, monitor e limites continuam definidos em `contracts/`.

`tests/test_interpretacao.py` demonstra esse consumo com o fake publicado e outro formato
inteiramente fictício. Também comprova a reprovação, pelo executor compartilhado, de campo
alterado, erro encadeado, tentativa de efeito e tempo persistentemente acima do teto. Os efeitos
são simulados por eventos de auditoria, sem abrir arquivo, socket ou subprocesso; o teste de
lentidão usa relógio determinístico, sem espera real.

Essa suíte demonstra a integração do kit e as amostras exercitadas. Ela não comprova pureza
absoluta, não interrompe parser travado nem libera X0.4, R3, o `bootstrap/` ou a sandbox. As
brechas e a política de medição do monitor estão documentadas em
`contracts/fakes/interpretacao.py`; o conector real ainda precisa fornecer e passar suas amostras.

## Fixtures HTTP sem rede

CasseteHTTP.registrar(...) captura a resposta recebida em sandbox e sanitiza credenciais, chaves de
PII e URLs antes de manter os dados. E-mails e telefones são redigidos em qualquer string,
inclusive nos valores dos campos de replay preservados. Chaves
compactas, compostas ou plurais de PII (por exemplo `fullname`, `phonenumber`, `emailaddress`,
`cookies` e `authorizations`) também são redigidas, inclusive em JSON, cabeçalhos e query. As únicas
exceções de replay são `id`, `from`, `to`, `wa_id`, `idempotency_key`, `customer_id`,
`recipient_type`, `token_type`, `error.code` inteiro, `template.name` e `language.code`. Assim,
`profile.name` é redigido mesmo quando `from` é mantido; preservar a chave não preserva e-mail ou
telefone no valor string. Campos `number` e `identification` falham
fechado se contiverem PAN. Use valores sintéticos em toda fixture. `abrir(...)` aceita fixtures v1/v2
limpas e rejeita sem eco qualquer fixture antiga que precise de sanitização. Em campos preservados
para replay, um WAMID com prefixo e pelo menos 24 caracteres Base64 falha fechado com erro genérico,
tanto em `registrar(...)` quanto em `abrir(...)`; o valor não é redigido porque isso quebraria a
correlação do replay. WAMIDs sintéticos curtos, como `wamid.ficticio-0001`, continuam aceitos.
E-mails URL-encoded são redigidos. IDs opacos que
parecem UUIDs e segmentos de caminho dinâmicos são redigidos em URLs. O kit preserva slugs públicos conhecidos
(incluindo os usados nos testes) e versões `v<dígitos>`; slug estático novo precisa entrar na lista
com teste. Segmentos de ID diferentes no mesmo ponto viram o mesmo marcador e podem fazer fixtures
distintas compartilharem a mesma URL de replay; use contexto/corpo diferentes quando essa distinção
for necessária.
PANs com 13 a 19 dígitos são redigidos em texto livre quando passam pelo checksum Luhn, inclusive
em strings com espaços repetidos, NBSP, tabulações, quebras de linha, hífen ou ponto e conteúdo em
que venham precedidos de `PAN`. O kit usa `contracts.privacidade.redigir_cartoes` (ADR-95), que une
candidatos sobrepostos sem deixar parte do cartão visível. Campos estruturados preservados para
replay não são varridos por Luhn: identificadores podem passar no checksum e precisam continuar
válidos para o replay. E-mails e telefones ainda são redigidos nesses valores string. Nunca use
dados reais nesses campos; identificadores curtos ou formatos desconhecidos em texto livre ainda
podem exigir anonimização manual.

Nomes de chaves de objetos, parâmetros de query e cabeçalhos também passam pela redação textual.
Em texto livre, `Authorization` e `Proxy-Authorization` preservam esquemas conhecidos e redigem o restante da linha, incluindo caudas malformadas e continuações dobradas. A forma sem `:` ou `=` também reconhece um esquema seguido de credencial e valores isolados, inclusive Negotiate, NTLM, Hawk e esquemas personalizados; prosa comum como `Authorization was approved.` continua intacta, e só frases públicas explícitas preservadas por teste ficam em claro. Cabeçalhos Digest redigem o valor inteiro quando há credencial ou valor opaco; obs-fold entre `=` e o valor também falha fechado. Se um texto começa como JSON mas é malformado e contém um cabeçalho `Authorization`/`Proxy-Authorization`, `Digest` e um atributo com valor, o campo inteiro é redigido, inclusive quando aspas soltas fecham antes do cabeçalho ou quebras de linha separam o atributo, `=` e o valor. Frases públicas Digest explícitas, como `Digest is described in the documentation.`, permanecem intactas. A única prosa mantida após uma credencial é o marcador público final `recusado` após um Bearer com forma de JWT de três segmentos, exigido pelo vetor compartilhado. A próxima linha sem indentação permanece como contexto. `Authentication-Info` e `Proxy-Authentication-Info` redigem o valor inteiro, incluindo continuações dobradas. Campos estruturados com esses nomes também são redigidos. `WWW-Authenticate: Digest` continua intacto, pois é desafio do servidor, não credencial do cliente. Se duas chaves resultarem no mesmo marcador, o registro falha fechado para não descartar um valor silenciosamente; ao abrir uma fixture, a mensagem não ecoa o conteúdo. URLs com esquemas `nome://` têm userinfo removido, incluindo URLs de conexão de banco.
Marcadores temporários de JSON, autorização e IPv6 não substituem trechos literais da entrada nem colidem entre si; a restauração mantém o texto público e a sanitização permanece idempotente.
Representações Python de pares ou coleções com `Authorization`/`Proxy-Authorization` também têm
o valor inteiro redigido. O kit reconhece o literal com `ast.literal_eval`, preserva listas,
tuplas, conjuntos e dicionários e não executa código.
Valores `bytes` continuam bytes; números mantêm o tipo com um valor substituto fixo. Formas como
`frozenset(...)`, que não são aceitas por `ast.literal_eval`, falham fechado. Reprs aninhados em strings são reprocessados; chaves `Authorization` e `Proxy-Authorization` com escape hexadecimal, Unicode ou continuação de linha em qualquer posição são avaliadas antes da redação. Forma malformada com chave de cabeçalho entre aspas ou valor não suportado falha fechado, inclusive quando aparece ao lado de um par já redigido ou usa uma chave de cabeçalho escapada ou truncada. Escapes hexadecimais e Unicode truncados em qualquer posição da chave também falham fechado. A sondagem combina padding longo com escapes completos, continuações reais LF/CRLF/CR e sequências escapadas `\\n`/`\\r` no rótulo e redige as credenciais mesmo quando a repr fica aberta. Frases de documentação como `Authorization: Digest is described...` e `Proxy-Authorization: Digest is described...` permanecem intactas. A sondagem parte do início da chave para preservar prosa longa que apenas menciona Authorization mais adiante. A sanitização é idempotente, menção comum em prosa permanece intacta e o scanner limita o parse de rótulos a uma janela curta para manter custo linear quando há muitas aspas escapadas. Essa regra vale em texto livre e no cassete salvo/reproduzido.
O sanitizador processa todos os blocos JSON
sequenciais encontrados após texto, com até 256 tentativas; entradas que excedem os limites falham
fechado.

O saneador decodifica até três camadas externas de strings JSON antes de procurar um par de
autorização. Se o conteúdo mudar, recompõe cada camada com as aspas escapadas. Listas e objetos
JSON continuam em JSON. O excesso de camadas ou de profundidade resulta em redação.

O mesmo limite vale quando uma string JSON aparece dentro de prosa, com texto antes ou depois.
O conteúdo interno é saneado e recomposto; uma cauda incompleta após uma autorização já redigida
não restaura a credencial nem no texto, nem no cassete nem no replay. Strings públicas contam entre
os 256 candidatos; acima desse teto, o valor inteiro é redigido. Prosa pública dentro do limite fica intacta.

Se a leitura de literais parar por abertura incompleta, fechamento incompatível ou excesso de
candidatos após um par de autorização, o campo inteiro vira `<redigido>`. Isso evita que uma
cauda malformada faça reaparecer no arquivo ou no replay uma credencial já removida.

O cassete sanitizado tem limite de 1 MB em JSON compacto e 2 MB no arquivo formatado. Os limites
são aplicados à entrada e ao resultado sanitizado antes de manter a resposta, para que substituições
de marcadores não causem crescimento sem controle. URLs com mais de 512 segmentos de caminho são
redigidas por inteiro. Telefones internacionais com `+` e separadores são recortados conforme o
comprimento reconhecido do DDI para não consumir dígitos vizinhos; o padrão aceita até dez
caracteres separadores entre dígitos, inclusive um parêntese de fechamento normal, até oito
excedentes e o espaço seguinte. Parênteses desbalanceados não impedem a redação quando o restante
corresponde a um número internacional; dígitos excedentes após o comprimento permitido pelo DDI
permanecem intactos, mesmo quando estão imediatamente adjacentes. Telefone nacional sem DDI e sem
DDD só é reconhecido no contexto explícito `ligue`. O sufixo volta à varredura de PAN antes de sair,
portanto um PAN válido nele continua redigido. Letras Unicode e `_` imediatamente após o trecho
numérico impedem essa classificação.
salvar(Path(...)) grava um cassete JSON v2; abrir(...) continua aceitando cassetes v1, que recebem
o contexto legado default. abrir(...) e reproduzir(...) resolvem as chamadas de teste sem rede.
Cada resposta só pode ser consumida uma vez.

Passe contexto a registrar(...) e reproduzir(...) como um rótulo público e estável, por exemplo
chatwoot-publico ou mp-sandbox-publico. Esse valor participa do casamento do replay para impedir que
respostas de cenários/escopos diferentes colidam. Não use token, identificador de tenant, e-mail,
telefone ou qualquer dado privado nesse rótulo; a API recusa formatos óbvios de PII e termos de
credenciais, mas a pessoa que escreve o teste ainda precisa escolher um rótulo público.

Quando a gravação e o replay ocorrem na mesma instância de `CasseteHTTP`, uma impressão HMAC com
chave aleatória da sessão impede que campos redigidos pelo mesmo marcador façam requisições
diferentes coincidirem. A impressão e a chave ficam apenas em memória e nunca entram no JSON. Uma
fixture salva e aberta compara a representação já sanitizada; para esse replay persistente, use
valores sintéticos e campos públicos de controle que distingam as chamadas.

Revise o arquivo gerado antes de adicioná-lo ao repositório. Conteúdo livre também redige atribuições
como `token=...`, `client_secret=...`, `refresh_token=...`, `pwd=...` e `passwd=...`, valores JSON
de qualquer tipo sob chaves sensíveis, credenciais Bearer/Basic prováveis e partes multipart cujo `name` identifica
um segredo. Prefixos conhecidos incluem Stripe, GitHub, Slack, GitLab, AWS (`AKIA` e `ASIA`), Meta
(`EAA`), Mercado Pago (`APP_USR-` e `TEST-`), Google (`AIza`), Shopify (`shpat_`), npm (`npm_`) e
PyPI (`pypi-`); JWTs com ou sem assinatura também são redigidos. Números brasileiros compactos
exigem DDD alocado pela Anatel; o exemplo de teste com DDD 20 é preservado. A lista de códigos em
uso segue a tabela de [Códigos Nacionais da Anatel](https://www.anatel.gov.br/Portal/verificaDocumentos/documento.asp?documentoPath=318198.pdf&filtro=1&numeroPublicacao=318198&pub=principal#page=5). Chaves OAuth como
`verificationCode` e `oauthCode` são reconhecidas em camelCase, snake_case e kebab-case; campos de
negócio como `errorCode` permanecem intactos. A chave genérica `code` só é redigida em query de URL;
em JSON e texto, códigos de erro permanecem com tipo e valor, enquanto chaves OAuth compostas são
redigidas. Um Bearer alfabético curto fora de um campo de autenticação só é redigido quando vem após o contexto explícito `Authorization failed:`; expressões como `Basic information` e `bearer bond` fora de um campo de autenticação são preservadas. Dentro de Authorization, todo o valor que segue o esquema é redigido, exceto o marcador final `recusado` após um JWT de três segmentos, conforme o vetor de contexto compartilhado. Números soltos, UUIDs e sequências ambíguas como `1234-5678` ficam intactos;
telefones com `+` e separadores comuns (7 a 15 dígitos) e números formatados com DDD ou celulares
brasileiros compactos são redigidos. Um telefone sem `+` em texto livre só pode ser reconhecido se
vier rotulado explicitamente como telefone; números internacionais compactos sem rótulo são
ambíguos e ficam intactos. Segredos arbitrários fora desses formatos ainda podem exigir
anonimização manual; substitua-os por marcadores sintéticos.
Se um PAN Luhn/IIN começar dentro do prefixo reconhecido de um telefone e avançar sobre os dígitos
adjacentes, a união completa é redigida; PANs inteiramente adjacentes continuam sob a varredura geral.
Uma sequência de 20 ou mais dígitos ainda pode ser ambígua: se uma janela PAN válida por IIN,
comprimento e Luhn começa dentro do telefone e cruza para a continuação, a proteção do cartão
prevalece e a união é redigida. Sem PAN sobreposto válido, o telefone é redigido e a continuação
permanece intacta como identificador.

Chaves `pass`, `passphrase`, `pwd`, `passwd`, `cvv`, `cvc` e `security_code` (inclusive `securityCode`)
redigem seus valores em qualquer estrutura. O kit reconhece e decodifica somente o formato Base64 de
credenciais Basic quando o conteúdo corresponde a esse padrão; strings Base64 arbitrárias não são
decodificadas nem inspecionadas e precisam ser substituídas por valores sintéticos antes de gravar.

Chaves compactas de PII também são reconhecidas por fragmento, inclusive nomes juntos ou no plural.
Somente as exceções de replay listadas acima são preservadas; outros campos estruturados podem ser
redigidos por nome. Os padrões de e-mail URL-encoded têm limites de comprimento e fronteira de
início; o JWT só pode começar fora de outro identificador. Em linhas com Digest, atributos de
credencial como `username`, `nonce` e `response` são redigidos quando têm valor, inclusive após
pontuação e padding longo; exemplos que apenas explicam `username= is the field name` permanecem
intactos. Continuações de linha dobrada LF/CRLF/CR pertencem ao mesmo cabeçalho Digest; o próximo
cabeçalho sem recuo fica separado. Multipart limita a busca do campo `name` ao cabeçalho de 256
caracteres e nomes a 128.
Cabeçalhos multipart `form-data` malformados ou grandes demais redigem a
parte inteira. JSON embutido com mais de 1.000.000 de caracteres, texto com 200.000 caracteres ou
mais, ou estrutura acima de 64 níveis, vira `<redigido>` sem derrubar o gravador. Valores escalares
preservados para replay passam pela sanitização textual de credenciais, e-mails e telefones, mas
PAN não é redigido nem alterado em escalares preservados para replay. Por decisão aceita no issue
#25, qualquer PAN detectado nesses campos faz a gravação falhar fechado com erro genérico, inclusive
`from`, `to`, `customer_id`, `template.name` e os demais escalares da allowlist; a mensagem não
contém o valor. O detector segue `contem_cartao` e os critérios Luhn da ADR-95. Campos limpos,
telefones e IDs que não são classificados como PAN mantêm o comportamento de replay existente.
Cabeçalhos são sanitizados sem aplicar a allowlist dos campos do corpo.
Uma exceção de replay preserva somente
`str`, `int` (sem `bool`) ou `None`; containers descem pela sanitização e `float`/`bool` em posição
preservada falham sem eco. `csrftoken` em texto livre também é redigido.

## Suíte reutilizável

Os testes `test_cassette_saneamento_compartilhado.py` usam diretamente `CASOS` e `INTACTOS` de
`contracts/examples/saneamento.py`, a mesma fonte exercitada pelos testes do saneador em
`core/base/tests/test_saneamento_novo_escopo.py`. Cada caso de texto livre é embrulhado no campo
JSON `text`; o teste verifica que nenhum trecho sensível sobrevive e que todo contexto preservado
continua presente. Os textos `INTACTOS` continuam byte a byte iguais no cassete. O teste da equipe
Codex importa apenas `contracts/` e `connectors/_testing/`; a comparação com o saneador do core
ocorre na suíte própria do core, sem cruzar a fronteira de importação.

O contrato de cada integração fornece seus `VerificacaoContrato` (operação + asserção). Um teste
passa a mesma lista a `verificar_contrato(factory, casos)` para o fake e para cada implementação.
Assim, a implementação quebrada falha pelo mesmo critério. O contrato ChannelTransport v1 já está
publicado em contracts/canal.py; contracts/fakes/canal.py fornece TransporteFalso e
casos_de_contrato(). O teste test_channel_contract.py passa o gancho
`provocar_recusa_transitoria` para exercitar `CASO_DEPOIS_DA_RECUSA` sem rede, além de provar que
uma implementação que ignora a janela de envio falha na mesma suíte. A pasta contracts não
importa o kit: conectores podem passar casos_de_contrato() ao mesmo verificador em seus próprios
testes, usando uma factory da implementação e sem rede.

O contrato `ReconciliadorDeEnvio` v1 também publica `contracts.fakes.reconciliacao.casos_de_contrato`.
O consumidor passa `provocar_falha_de_leitura` ao construir os casos e fornece uma callback que
arma a falha no adaptador sob teste. No fake, use `impl.programar_falha_de_leitura(erro)`; em um
conector, a callback deve selecionar o cassete de erro de leitura da consulta seguinte. A suíte
exige que a leitura falha resulte em `indeterminado`, sem propagar exceção. O teste
`test_channel_contract.py` exercita essa configuração contra `TransporteReconciliavelFalso`, sem
rede. O conector pode passar os mesmos casos ao `verificar_contrato` com sua própria factory e
cassete, garantindo o mesmo aceite para fake e implementação.
