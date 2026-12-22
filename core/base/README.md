# core/base

Camada 12 do core (ADR-78): sessão de banco com `SET LOCAL`, UUIDv7, executor de migrations, cifra
por conta, varredura da classe de dado das colunas e saneador de texto livre (ADR-106).
Não instrumenta: fica abaixo de `observabilidade` (ADR-85). Regras gerais em
[`core/AGENTS.md`](../AGENTS.md).

## Api (`core.base.api`)

| Nome | Uso |
| --- | --- |
| `criar_engine(url, **opcoes)` | Único jeito de criar o engine do core. Ao devolver a conexão ao pool, desfaz a transação pendente e roda `RESET ALL` e `RESET ROLE`: um `SET app.tenant_id` sem `LOCAL` não vaza para a próxima conexão. Se a limpeza falhar, o pool descarta a conexão. Fixa `hide_parameters=True` (parâmetros fora do log do SQLAlchemy e da mensagem de `IntegrityError`/`DBAPIError`); não aceita `pool_reset_on_return` nem `hide_parameters`. O `DETAIL` do Postgres ("Failing row contains") ainda traz a linha, mas coluna pessoal só tem cifrado ou índice. |
| `transacao(engine, conta, *, somente_leitura=False)` | Só o ponto de entrada no `bootstrap/` chama. Abre a transação, aplica `set_config('app.tenant_id', conta, true)` (equivale a `SET LOCAL`), confirma ao sair e desfaz se houver exceção. Conta fora do formato `^[a-z0-9-]{1,64}$` (vazia, ausente, com espaço, maiúscula) levanta `SemConta` antes de tocar no banco; engine que não saiu de `criar_engine` levanta `EngineSemLimpeza`. `somente_leitura=True` abre `READ ONLY`, para contexto e tools (ADR-89). |
| `conta_da_transacao(conexao)` | Conta aplicada na transação recebida; a `api` dos módulos grava `tenant_id` com ela, nunca com parâmetro de quem chama. |
| `ponto_de_salvamento(conexao)` | `SAVEPOINT` dentro da transação recebida, para isolar um passo que pode falhar (por exemplo o conferente de precondições de `core/efeitos`). Exceção no bloco desfaz só o bloco (`ROLLBACK TO SAVEPOINT`) e é repropagada; sucesso libera o ponto. Nunca confirma nem desfaz a transação de quem chama, que segue aberta, com o mesmo `SET LOCAL`. Fora de transação aberta levanta `SemTransacaoAberta`. Fica aqui porque o controle de transação do core só existe em `core/base` (ADR-82); a ADR-99 precisa a ADR-82 sobre `SAVEPOINT`, e `tests/test_core_modulos.py` barra `begin_nested` fora de `core/base`. |
| `EXPRESSAO_DA_POLITICA` | Texto exato de `USING` e `WITH CHECK` que o catálogo devolve para toda política de conta; os testes de catálogo comparam com ele. |
| `aplicar_migracoes(conexao, diretorio)` | Executor de SQL puro (ADR-94), com o papel dono e conexão em `AUTOCOMMIT` sem transação aberta (senão levanta `MigracaoInvalida`). |
| `novo_id()` | UUIDv7, crescente dentro do processo. |
| `exigir_chave_da_transacao(conexao, chave)` | Devolve a conta da transação; levanta `ChaveDeOutraConta` se a chave é de outra conta ou não é exatamente `ChaveDaConta` (subclasse e imitação recusadas). Só lê `current_setting`: a `api` de quem cifra chama antes de tocar nas próprias tabelas. |
| `sanear_texto(texto)` | Saneador de texto livre (ADR-106): devolve `TextoSaneado` com marcas e contagem por `TipoDado`; função pura. Seção "Saneador de texto livre" abaixo. Acompanham `TipoDado`, `cpf_valido`, `cnpj_valido` e `cnpj_alfanumerico_valido`. |
| `classes_das_colunas(conexao)` | `(tabela, coluna) -> ClasseDeDado` de toda coluna do schema `core` (tabela, particionada, view, view materializada, externa) com comentário `classe:<classe>` válido. |
| `colunas_sem_classe(conexao)` | `core.<tabela>.<coluna>` de cada coluna sem comentário, fora do formato ou com classe fora das cinco da ADR-37, em ordem. Só lê o catálogo; serve ao papel da aplicação e ao dono, dentro ou fora de transação. |

Commit e rollback do core só existem aqui (ADR-82). A conexão devolvida por `transacao` é a
transação da etapa: quem a recebe não confirma, não desfaz e não abre outra. Modelo e rede nunca
esperam com ela aberta (ADR-89).

## Cifra por conta (`dominio/cifra.py`, ADR-11, ADR-37, ADR-95)

Regra pura, sem banco nem log; biblioteca `cryptography`.

| Nome | Uso |
| --- | --- |
| `CofreDeChaves` | `Protocol` com `ler(conta) -> bytes \| None`, `gravar_se_ausente(conta, embrulhada) -> bool` e `apagar(conta)`. Guarda a chave da conta já embrulhada pela chave mestra. `gravar_se_ausente` é compare-and-set: grava só se a conta não tem chave e devolve `False` sem sobrescrever se já tinha. O adaptador real (cofre de segredos) fica no `bootstrap/`, numa tarefa futura, e implementa a gravação condicional com a operação atômica do cofre (ou `INSERT ... ON CONFLICT DO NOTHING`, se for tabela); ler e depois gravar não basta. A chave mestra nunca fica no código nem no repositório: `.env.example` traz só a referência (`MASTER_KEY_REF`). |
| `criar_chave_da_conta(cofre, mestra, conta)` | Sorteia 256 bits (`os.urandom`, nunca derivados de mestra e conta), embrulha com AES-GCM pela mestra com a conta no dado associado e grava por `gravar_se_ausente`. Conta com chave, inclusive gravada por outro processo entre a leitura e a gravação, levanta `ChaveJaExiste` sem sobrescrever. Mestra sem 32 bytes: `ChaveMestraInvalida`; conta fora do formato: `SemConta`. |
| `chave_da_conta(cofre, mestra, conta)` | Desembrulha. Sem chave no cofre: `ChaveDaContaAusente`. Mestra errada, embrulho de outra conta, adulterado ou truncado: `CifraIlegivel`. |
| `ChaveDaConta` | Opaca, com `conta`; `repr`/`str` mostram só a conta, não se serializa (pickle levanta `TypeError`), não aceita subclasse e só sai de `chave_da_conta` (construtor direto levanta `TypeError`). Imutável: atribuir ou apagar qualquer atributo depois do `__init__` (`_conta`, `_material`, `_dado` ou novo) levanta `AttributeError`; `__slots__` sozinho não bastava. |
| `cifrar(chave, dado, *, associado=b"")` | Código de produção sempre passa `associado`; o padrão vazio existe porque o contrato dos testes de aceite chama `cifrar(chave, dado)`. AES-256-GCM com nonce aleatório de 96 bits por cifragem; conta e `associado` (por exemplo tabela, linha e campo) no dado associado. Formato `versão (1) + nonce (12) + cifrado com etiqueta (16)`, gravado em coluna `bytea`. |
| `decifrar(chave, cifrado, *, associado=b"")` | Só abre com a chave da conta e o mesmo `associado`; qualquer falha (outra conta, outro contexto, byte alterado, truncado, vazio, versão desconhecida) levanta `CifraIlegivel`, sem texto parcial. |
| `chave_do_indice(chave, *, versao=1)` | Chave do índice cego da conta (32 bytes), por HKDF-SHA256 com finalidade, versão e conta; vai para `contracts.privacidade.indice_cego` com a mesma `versao`. Versão de 1 a 65535. |

A chave da conta nunca é usada direto: a chave do dado e a do índice saem dela por HKDF com
finalidades diferentes, e as duas levam a conta no `info` do HKDF (além da conta no dado associado
de cada cifrado). Uma chave com a conta trocada deriva outras chaves: o que ela cifra não abre nem
com a chave real da conta de origem nem com a do destino, e o índice cego sai diferente dos dois. Apagar a chave do cofre (`apagar`) torna ilegível tudo o que foi cifrado
com ela, inclusive nos backups do banco; criar outra chave para a mesma conta não abre o dado
antigo (ADR-11). Mensagens de exceção nunca trazem dado, chave nem cifrado.

Chave crua nunca fica em variável local de quadro que pode levantar exceção: a mestra vira um
objeto AES-GCM e é apagada da função logo na entrada, o material da conta fica num `_Segredo`
opaco (`__slots__`, `repr` sem material, sem pickle nem subclasse) e as chaves de dado ficam em
objetos AES-GCM. O teste `tests/test_cifra_revisao.py` confere com `capture_locals=True`. Mesmo
assim, o `bootstrap/` **não pode** ligar captura de variáveis locais em traceback (Sentry,
`capture_locals`, depurador remoto, `faulthandler` com locais, log com `stack_info` e locais): a
chave da conta derivada e o dado decifrado passam por variáveis locais de quem chama.

Fora do modelo de ameaça: a imutabilidade de `ChaveDaConta` e do `_Segredo` interno barra o engano
comum (`chave._conta = ...`), não código que burla Python de propósito. Não impedem:

- `object.__setattr__(chave, "_conta" | "_dado" | "_material", ...)`;
- a leitura de `chave._material` (e de `_valor`, os bytes do segredo);
- o descritor do slot: `ChaveDaConta._conta.__set__(chave, ...)` e `cifra._Segredo._valor.__set__(...)`;
- a reinicialização, por `ChaveDaConta.__init__(chave, conta, material, _fabrica=cifra._FABRICA)` ou
  por `cifra._nova_chave(conta, material)`;
- a troca da propriedade na classe: `ChaveDaConta.conta = property(...)` (vale para todas as chaves
  do processo).

Nenhum desses caminhos vaza dado. Uma chave com a conta trocada passa por
`exigir_chave_da_transacao` (que confia em `chave.conta`), mas nada abre: a chave de dado continua
derivada com a conta de origem (trocar `_conta` não recalcula o `_dado`; na reinicialização, o
material de origem derivado com a conta nova não é o material da conta nova), o dado associado usa
a conta nova e o índice cego também sai diferente (a chave do índice é derivada na hora, do material
de origem). Verificado por sonda nos cinco caminhos. Pior
caso: quem tem esse acesso grava, na própria conta da transação, cifrado que ninguém consegue abrir;
o RLS segue valendo e impede escrever em outra conta. Quem já executa código no processo já lê a
chave mestra e o material, e isso está fora do que esta cifra protege. Testes em
`tests/test_cifra_imutavel.py`.

Derivação v1 congelada: a chave de dado usa o rótulo `fizzit/hkdf/cifra-de-dado/v1` e `info` =
rótulo, `0x1f`, conta; a do índice cego usa o rótulo `fizzit/hkdf/indice-cego` e `info` = rótulo,
`0x1f`, versão em 2 bytes, `0x1f`, conta. O índice já levava a conta antes do commit `4ef6477`
(a mensagem dele exagerou ao dizer que o índice mudou); só a chave de dado passou a levá-la.
Cifrado gravado com a derivação anterior da chave de dado deixa de abrir, sem impacto hoje: não
existe adaptador real do cofre nem dado real. Qualquer mudança futura no `info` exige subir
`_VERSAO` (ou o rótulo) e manter a leitura da versão anterior.

Limites e pendências:

- **Cifragens por chave:** com nonce aleatório de 96 bits, no máximo 2^32 cifragens por chave de
  dado (NIST SP 800-38D, 8.3). A chave de dado é uma por conta; a rotação da chave da conta antes
  desse volume é tarefa futura.
- **Rotação da chave mestra:** ainda não existe. O embrulho não leva identificador da mestra, então
  trocar a mestra exige reembrulhar todas as chaves de uma vez; acrescentar o identificador e a
  rotação gradual fica como issue futura.
- **Chave de retenção legal (ADR-39):** separada da chave da conta, é tarefa futura.

## Saneador de texto livre (`dominio/saneamento.py`, ADR-11, ADR-85, ADR-106)

`core.base.api.sanear_texto(texto)` devolve `TextoSaneado(texto, achados)`: o texto com marcas e a
contagem por `TipoDado`, nunca os valores. Função pura (sem banco, rede, relógio nem chave; um teste
confere os imports), na camada 12 para `conversas`, `kernel`, `efeitos` e `observabilidade` a
importarem sem violar as camadas (ADR-78; provado em `tests/test_core_modulos.py` e
`tests/test_architecture_guards.py`). Serve a texto livre que vai a log, trace ou exibição; o
registro de decisão não passa por aqui, porque a ADR-34 manda guardá-lo cifrado, não saneado. Hoje
nenhum chamador de produção o usa: `kernel` não tem código, `efeitos` e `observabilidade` já não
põem texto livre em log nem em span (alerta e span sem carga, atributo só por lista de permissão),
e a ADR-106 não manda ligá-lo antes de haver um ponto assim.

| Tipo (`TipoDado`) | Marca | O que acha |
| --- | --- | --- |
| `EMAIL`, `CNPJ`, `CPF`, `TELEFONE`, `NUMERO_LONGO` | `[email]`, `[cnpj]`, `[cpf]`, `[telefone]`, `[numero]` | Regras abaixo (as mesmas do projeto base, sem mudança de comportamento) |
| `SEGREDO` | `[segredo]` | Chave privada PEM; token de fornecedor (`ghp_`, `AKIA`, `xox`, `sk-`, `EAA`, `APP_USR-`, `AIza`, `sk_live_`, JWT `eyJ`); `Bearer <token>`; valor de `senha`, `password`, `secret`, `token`, `api_key`, `authorization`, `credencial` com `:` ou `=` (só o valor, a chave fica; com aspas, até a aspa igual) |
| `IP` | `[ip]` | IP v4 (quatro octetos de 0 a 255, zero à esquerda aceito) e v6 (formas comprimida, completa e com IPv4 embutido), só entre fronteiras de palavra |
| `URL` | nenhuma | A URL (`esquema://...` ou `www....`) perde a credencial (`usuario:senha@`), a query e o fragmento; endereço e caminho ficam e o tipo só entra na contagem. Dado no endereço ou no caminho segue pelas outras regras |
| `CARTAO` | `[cartao]` | `achar_cartoes` do contrato (ADR-95) no que as regras numéricas não uniriam ou cortariam, por exemplo grupos separados por preenchimento hangul; cartão comum segue como `[numero]` ou `[telefone]` |

Ordem de cada rodada: (1) normalização, uma vez; (2) cartão que as outras regras cortariam,
(3) segredo, URL e IP v4 (`dominio/saneamento_estruturado.py`, passadas lineares sem retrocesso, também com milhares de
`Authorization: Digest` na mesma linha: o fim da linha e o último `=` dela se medem uma vez),
(4) as regras numéricas e de e-mail, (5) IP v6.

- **Cartão primeiro (2):** `achar_cartoes` do contrato, só nos trechos com 13 dígitos ou mais. Cartão
  que as regras numéricas já esconderiam inteiro como um só número continua `[numero]`, `[telefone]`
  (e CPF ou CNPJ com forma de cartão continua `[cpf]`/`[cnpj]`), como no saneador anterior. Cartão
  com separador que elas não unem (preenchimento hangul, braille em branco, combinante, traço
  Unicode) ou que um IP, um segredo ou um número vizinho cortaria sai como `[cartao]`, junto da cadeia
  de dígitos colada a ele, antes de qualquer outra regra: sem isso um `::` no fim comia o último grupo
  e deixava doze dígitos legíveis (revisão de segurança do #115).
- **IP v6 por último (5):** `...0000::` é IPv6 válido e, antes das regras numéricas, cortaria um
  telefone deixando sete dígitos crus. O IP v4 dentro de um IP v6 (`::ffff:192.0.2.1`) só cede ao
  passe de v6 quando ele de fato o mascara (mesma fronteira de palavra); com letra colada antes
  (`addr::ffff:192.0.2.1`) o v4 sai `[ip]` e o prefixo fica.
- Como uma marca pode expor um IP ou um cartão, a rodada se repete enquanto o texto mudar (até
  quatro): o resultado é idempotente e a contagem soma as rodadas.

**Limites do escopo novo (de propósito, para não mascarar mais que o necessário):**

- Token opaco sem prefixo conhecido, fora de par `chave=valor`, e token no caminho da URL não são
  achados: nada de entropia. Senha dita em frase ("minha senha é X") também não. Quem emite link com
  token (ADR-92) põe o token em cabeçalho ou query (que a URL perde) ou usa prefixo conhecido.
- A chave do par só vale com `:` ou `=` logo depois, e sufixo só com `_` ou `-` (`token_type`,
  `access_token`); `tokens:` e `tokenizer=` ficam. `token_type=bearer` mascara `bearer`.
  Depois de `Authorization`, `Bearer`, `Basic` e `Digest` ficam e só a credencial sai; no `Digest` a
  credencial é a lista inteira de parâmetros (`username`, `nonce`, `uri`, `response`, `opaque`), com
  valor entre aspas (também escapadas, com quoted-pair: `\\X` consome dois caracteres) ou sem; o nome
  é o `token` completo do RFC 7230, sem teto de tamanho; a lista tolera `username*=UTF-8''...`,
  espaço em qualquer número, vírgula repetida e cabeçalho dobrado em várias linhas (também com
  espaço ou tab antes da dobra: `Digest \r\n username=...`, dobras seguidas e `\r` solto; duas
  quebras sem recuo encerram o cabeçalho). Depois de `Digest`, entre parâmetros e entre o nome do cabeçalho e o
  esquema, tab, quebra, VT, FF e NBSP, crus ou escritos como texto (`\t`, `\n`, `\r\n`, `\x0b`,
  `\u0009`, `\u00a0` de repr e `json.dumps`, também duplo), valem como espaço; o nome também aceita
  dobra de linha antes do esquema (`Authorization:\r\n Digest`) e, sem `:` nem `=`, só com tab,
  quebra ou o escrito (`Authorization\tDigest`), nunca só espaço comum (prosa). Limite: depois de
  vírgula, quebra sem recuo encerra o cabeçalho (`username="u",\nnonce="n"` deixa o `nonce`). Um scanner
  linear (`_ScannerDigest`) delimita a lista e falha fechado: item que não se delimita com
  certeza (nome fora de `token`, `;` ou letra colada ao fecho, aspa sem fecho) leva o resto do
  valor do cabeçalho, até a quebra de linha sem dobra ou a aspa de fora do repr, JSON ou curl;
  a aspa de fora só vale como fecho se vier logo depois fim do texto, espaço, tab, `}` `]` `)` `:`
  `;` `<` `>` `|` `&`, ou vírgula seguida de chave de repr/JSON (aspa, barras e aspa, fecho); aspa
  solta antes do nome (`"Authorization: Digest username="x", ...`) não prova delimitador, e a lista
  segue inteira. Parâmetros separados só por espaço (`username="u" nonce="n"`) seguem a lista se
  vier `nome` e `=`. Logo depois do `=`, a aspa sempre abre o valor, nunca é o fecho de fora; valor
  que não fecha bem leva o resto do valor do cabeçalho. A aspa de fora também só vale como fecho se
  nenhum `=` sobra depois dela no valor do cabeçalho (mascara a mais: `curl -H 'Authorization:
  Digest ...' -d 'a=b' http://localhost/x` perde o fecho e a cauda: limite conhecido, escolhido de
  propósito; um token `Digest` com `=` de preenchimento também).
  Limite: com aspa solta antes do cabeçalho, uma aspa dentro de nome de parâmetro seguida de
  estrutura e de texto sem `=` (`..."&Z"`), ou outra aspa de outro tipo, ainda pode ser lida como
  fecho e deixar a cauda (2 em 60 mil casos do fuzz da revisão, com perturbações ao acaso);
  qualquer outro
  esquema (`Token`, `Bot`, `ApiKey`) sai junto com a credencial (duas palavras). Valor entre aspas
  aceita aspa escapada (`senha="ab\"cd"`) e JSON escapado uma ou mais vezes; a senha de URL pode
  ter `#` e `?` crus (o `@` vale até a primeira `/`).
- Falsos negativos conhecidos, sem correção nesta tarefa (issues de acompanhamento): `Cookie` e
  `Set-Cookie` com `sessionid=`; palavra-chave em largura total (a normalização não aplica NFKC);
  `Basic` solto, fora de `Authorization`; IP colado a letras; valor sem aspas com espaço (só a
  primeira palavra sai); token no caminho da URL (ADR-92).
- IP: `v1.2.3.4`, `2001:db8::1zzz` e `std::fmt` ficam (fronteira de palavra). Falso positivo
  conhecido: versão de software com quatro números (`versão 1.2.3.4` vira `versão [ip]`), e hex
  com `::` solto (`fab::bad`). Zona de IPv6 (`%eth0`) fica.
- URL: só reconhece esquema com `://` e `www.`; `mailto:` segue pela regra de e-mail. Parêntese e
  colchete finais ficam fora da URL se ela não os abriu.
- Texto cheio de grupos de dígitos separados por preenchimento hangul custa cerca de 9
  microssegundos por grupo (custo do contrato de cartão, linear): 100 mil grupos levam pouco mais
  de 1 s.

**Falso positivo medido** (5 mil textos sintéticos por linha, semente fixa, em
`tests/test_saneamento_propriedades.py`; "alterado" é o texto que as regras novas mudam em relação ao
saneador anterior):

| Texto | Alterado pelas regras novas |
| --- | --- |
| Data `dd/mm/aaaa`, `dd.mm.aaaa`, ISO com hora, preço `R$ 1.234,56`, número de pedido, hora `hh:mm:ss`, versão de dois ou três números | 0% |
| Versão de software com quatro números de 0 a 99 | 100% (vira `[ip]`) |
| Número com milhar em quatro grupos (`1.000.000.000`), já mascarado como telefone antes | 0,5% (vira `[ip]` em vez de `[telefone]`, quando os quatro grupos fecham em 255) |

Custo: cada gatilho ou prefixo das regras novas, repetido sem o resto (`eyJ`, `sk-`, `senha="`,
`authorization: Token `, `://`, `::`, `1.`, `4111` com braille, e as variações com letra antes, depois,
espaço e `1`), em 200 mil caracteres, termina abaixo de 1 s (`tests/test_saneamento_revisao.py`). A
varredura da revisão mediu, por família, no máximo: token e JWT 0,55 s, `authorization` 0,66 s,
`chave=valor` 0,53 s, URL 0,63 s, IP v6 0,56 s, IP v4 cedido ao v6 0,79 s, cartão com número
comum ou vizinho 0,52 s e cartão com preenchimento hangul 0,85 s (`1` e U+3164 repetidos, custo do
contrato `achar_cartoes`, cerca de 9 microssegundos por grupo); a entrada de 200 mil letras sozinha
custa 0,3 s. O JWT sem `lookbehind` levava 2,6 s a 100 mil caracteres e 13 s a 200 mil, e foi
corrigido. O contrato de cartão só é consultado nos trechos que as regras numéricas não cobrem
inteiros.

Os casos de dado pessoal comuns a este saneador e ao do cassete HTTP da equipe Codex ficam em
`contracts/examples/saneamento.py` (`CASOS` e `INTACTOS`): para cada caso, o que não pode sobreviver
e o que precisa ficar; o marcador é de cada saneador. `core/base/tests/saneador_v1_congelado.py` é a
cópia do saneador anterior, só para o teste diferencial.

### Regras numéricas e de e-mail (herdadas)

CPF e CNPJ sem pontuação só são mascarados se os dígitos verificadores fecham; qualquer outra
sequência de oito dígitos ou mais vira telefone, mesmo colada em letra, `_` ou `+`. Antes das
regras somem os caracteres invisíveis de formato (Unicode `Cf`) e traços tipográficos viram `-`.
As regras rodam numa só varredura com repetições limitadas: custo linear, resultado idempotente.
Falsos positivos conhecidos (mascarar a mais é melhor que vazar): `R$ 12.345.678,90`, datas
completas, CEP, código EAN, números de pedido longos e listas de números separados por vírgula.
CNPJ alfanumérico (formato em vigor) também vira `[cnpj]`, sempre com letra e verificadores certos,
em três formas:

- máscara canônica `12.ABC.345/01DE-35` (separadores nas posições exatas, mesmo colada a dígitos ou
  letras antes ou depois);
- com um espaço entre os grupos (`12 ABC 345 01DE 35`), com dígito na raiz;
- sem pontuação, com dígito na raiz, dentro de uma sequência alfanumérica (letras e dígitos
  seguidos): a sequência inteira vira `[cnpj]`, sem sobra parcial (decisão fail-closed da revisão
  do PR #35), quando antes do CNPJ só há `letras + dígitos` ou depois dele só `dígitos + letras`
  (basta um lado). `cnpj<cnpj>`, `<cnpj>obrigado`, `oi<cnpj>`, `9<cnpj>`, `<telefone><cnpj>`,
  `<cnpj>1468857984010x`, `1x<cnpj>`, `<cnpj>z2w`, `cnpj:<cnpj>obrigado2` e dois CNPJs colados
  viram um só `[cnpj]`. Caractere invisível entre os dois some na normalização e eles ficam
  colados: o resultado é o mesmo `[cnpj]` inteiro.

Número, CPF ou CNPJ numérico que engoliria o começo de um CNPJ é cortado antes dele, e a sobra até o
último dígito continua mascarada com o tipo original, mesmo com menos de oito dígitos:
`(DD) NNNNN-NNNN<cnpj>` vira `[telefone]-[cnpj]`, e `<telefone>/<cnpj>` vira `[telefone]/[cnpj]`.
CNPJ que começa dentro do domínio de um e-mail (`<email>12.ABC.345/01DE-35`) estende o `[email]`
até o fim do CNPJ. Outra pontuação não é CNPJ: `ingredientes-12`, `CAMISETAAZUL-01` e
`NF-e 1234ABCD5678-12` passam intactos. `cnpj_alfanumerico_valido` aceita só `0-9A-Za-z` e a
pontuação `./-`, e reprova catorze caracteres iguais.

Ids técnicos (issue #28, item 3): id técnico (hash, UUID, txid, trace id) deve ir em atributo
estruturado com lista de permissão (ADR-85), não em texto livre saneado. Em texto livre ele pode ser
alterado: oito dígitos seguidos viram `[telefone]`, e um trecho que fecha como CNPJ junto da borda
do id vira `[cnpj]` com o id inteiro. Medição com fuzz (20 mil ids aleatórios cada, `id <id> fim`):
taxa de id alterado (qualquer alteração) e, entre parênteses, a parte com `[cnpj]`. A regra de hoje
("basta um lado", decisão da segunda revisão do PR #35) troca cerca de 3 pontos de id alterado por
nenhum vazamento com trecho misto de um lado só.

| Id | `main` antes do PR | Um lado e outro (revisão anterior) | Agora (basta um lado) |
| --- | --- | --- | --- |
| Hash hexadecimal de 40 caracteres | 29,1% (1,7%) | 27,8% (0,7%) | 29,8% (4,9%) |
| UUID sem hífen (32 hexadecimais) | 23,6% (1,3%) | 22,5% (0,6%) | 24,7% (4,1%) |
| Txid de 35 caracteres `[A-Za-z0-9]` | 0,3% (0,3%) | 0,01% (0,01%) | 0,3% (0,3%) |
| SKU isolado de 14 caracteres terminado em dois dígitos | 1,1% (1,1%) | 1,1% (1,1%) | 1,1% (1,1%) |

No fuzz de vazamento (2 mil CNPJs por caso), nenhum pedaço de CNPJ, telefone ou CPF ficou visível
nos casos do issue #28 e da revisão do PR #35: depois de domínio, `_` ou `@`; depois de telefone com
`/`, `_`, hífen, espaço, colado ou com espaço invisível (todos os formatos de telefone dos testes);
CPF formatado colado; `9` ou `7` colado; colado a palavra; com espaços; com três caracteres
aleatórios `[a-z0-9]` colados de um lado (antes 39% de vazamento).

Limites conhecidos: CNPJ sem pontuação entre trechos que misturam letras e dígitos dos dois lados
ao mesmo tempo (`x1y<cnpj>z2w`, como no meio de um hash) fica visível, de propósito, para não
apagar todo id técnico. O vazamento sobe com o contexto colado: com caracteres aleatórios `[a-z0-9]` de cada lado, 4% com 2, 16% com 3, 59% com 6 e 87% com 10 (`[A-Za-z0-9]`: 1,8%, 7,3%, 32% e 62%; hexadecimal: 6%, 25%, 77% e 94,5%); dois caracteres de cada lado já bastam (`1A<cnpj>A1`) e no meio de um hash de 10 a 20 caracteres de cada lado fica visível em 80% a 98%. Quem ligar `sanear_texto` a log, trace ou exibição deve citar este limite no cartão, mandar id técnico só em atributo estruturado (ADR-85), nunca colado a texto livre do cliente, e ter teste de aceite que prove isso. SKU isolado de 14 caracteres com verificador certo por acaso vira `[cnpj]`, porque não se
distingue de um CNPJ; separadores fora das formas acima (tabulação, dois espaços, mistura de `.` e
espaço) não são reconhecidos.

E-mail é mascarado inteiro mesmo com parte local acima de 64 caracteres ou com caracteres `atext`
da RFC 5322 (`!#$%&'*+/=?^_`{|}~-`, como o apóstrofo de `o'hara`; issue #20, item 6): o início
recua até o começo da sequência de caracteres de parte local e absorve telefone, CPF ou CNPJ colado
nela (`joao<telefone>xxx@dominio` vira só `[email]`; como `/` é desses caracteres, um CNPJ canônico
colado antes do e-mail também), em custo linear; número colado a um `@dominio` também vira só
`[email]`, e um `@dominio` colado logo depois de um e-mail entra na mesma marca. Ficam inteiros,
sem máscara, e-mails fora da forma comum: parte local entre aspas (`"a b"@dominio`), comentário
entre parênteses, literal de IP no domínio (`usuario@[192.0.2.1]` só perde o IP: `usuario@[[ip]]`), `@` e `.` de largura total e
domínio com mais de dez rótulos ou rótulo acima de 63 caracteres. Nome e endereço não são
detectados. Detalhes e limites no docstring de
`dominio/saneamento.py`. Complementa o filtro de atributo de `observabilidade`, que
não limpa texto livre.

## Migrations (`migrations/core/`)

- Nome exatamente `AAAAMMDDHHMM_claude_<descricao>.sql`; aplicadas em ordem de nome, cada
  arquivo numa transação explícita própria junto com o registro em `core.base_migracoes` (nome,
  soma SHA-256, data).
- O arquivo não traz controle de transação em nenhuma posição de comando (início do arquivo ou
  depois de `;`): `BEGIN`, `START`, `COMMIT`, `END`, `ROLLBACK`, `ABORT`, `SAVEPOINT`, `RELEASE`,
  `PREPARE TRANSACTION`. O filtro ignora literais, identificadores entre aspas, comentários e
  corpos `$tag$...$tag$`; literal ou corpo sem fim reprova. Corpo de função `BEGIN ATOMIC ... END`
  não é aceito: use corpo entre `$tag$`.
- Defesa em profundidade: antes de gravar o registro, o executor confere que a transação que abriu
  segue aberta e com o mesmo xid; se não, reprova sem registrar.
- Migration aplicada não muda: arquivo alterado, arquivo aplicado ausente do disco ou arquivo novo
  com nome anterior à última aplicada reprovam antes de aplicar qualquer coisa. A correção vira
  arquivo novo, com nome posterior.
- Uma trava consultiva impede dois executores ao mesmo tempo. A escrita em `core.base_migracoes` é
  revogada de `PUBLIC` e de todo papel que não seja o dono; a aplicação só lê.

## Política de RLS

Toda tabela de conta do schema `core` usa a função `core.base_conta_atual()` (STABLE,
SECURITY INVOKER) na política, em `USING` e `WITH CHECK`:

```sql
ALTER TABLE core.<modulo>_<tabela> ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.<modulo>_<tabela> FORCE ROW LEVEL SECURITY;
CREATE POLICY <modulo>_<tabela>_conta ON core.<modulo>_<tabela>
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
```

A função lê `current_setting('app.tenant_id')` sem `missing_ok` e levanta erro `42501` se a conta
estiver vazia: consulta sem conta falha, não devolve zero linhas. Não troque por
`(SELECT core.base_conta_atual())`: o subselect só é avaliado quando há linha e deixaria uma tabela
vazia responder sem erro.

Cada coluna leva `COMMENT ON COLUMN ... IS 'classe:<classe>'` com uma das cinco classes da ADR-37
(`publica`, `interna`, `pessoal`, `sensivel`, `financeira_fiscal`), sem espaço nem texto a mais.
`colunas_sem_classe` é a fonte única dessa leitura (ADR-37): cifra, redação de log, exportação e
exclusão leem dela. Os testes de `core/organizacao/tests/test_rls_catalogo.py` e
`core/organizacao/tests/test_classe_de_dado.py` varrem todo o schema `core`, inclusive views. Coluna
pessoal guarda só cifrado (`bytea`) ou índice cego (`v<n>:<64 hex>`, classe `pessoal`). Atenção:
a varredura lê cada partição como tabela (`relkind` `r`), então partição sem comentário em cada
coluna reprova; a migration que criar tabela particionada comenta as colunas de cada partição.

## Testes

Os testes `banco` usam `FIZZIT_TEST_DATABASE_URL` (papel `fizzit_app`) e
`FIZZIT_TEST_ADMIN_DATABASE_URL` (administrador); são a única configuração obrigatória. Os dois
precisam apontar para o mesmo banco, com nome terminado em `_test`: com outro nome, falha no CI e é
pulado localmente. Sem as duas variáveis os testes `banco` são pulados localmente (e falham no CI,
ADR-83).

**Banco isolado por execução.** O banco configurado só serve de porta de entrada: a fixture
`banco_isolado` (`conftest.py` da raiz, lógica em `scripts/banco_teste.py`) cria, do `template0`,
um banco próprio da execução, `<banco>_iso_<sufixo>_test`, e o apaga no fim da sessão, mesmo com
falha. O sufixo vem de `FIZZIT_TEST_ISOLAMENTO` (opcional, `[a-z0-9_]`) ou do PID com quatro
caracteres aleatórios; cada worker do `pytest-xdist` acrescenta o seu (`gw0`, `gw1`...). As fixtures
de `core/conftest.py`, de `controle/tests/conftest.py` e da prova mínima criam os schemas `core`,
`controle` e `fizzit_prova` dentro desse banco; o schema `core` do banco configurado nunca é tocado.
Schema por execução não serve porque migrations, políticas e consultas fixam o nome `core`.

Os papéis (`fizzit_owner`, `fizzit_app`, `fizzit_controle_dono`, `fizzit_controle`,
`fizzit_prova_dono`) são globais no servidor: `banco_isolado` os cria sob trava consultiva no banco
configurado, tolera `duplicate_object` e não escreve quando os atributos já estão certos, então
execuções simultâneas não se atropelam nem derrubam quem já está conectado. O administrador precisa
de `CREATEDB` (o `postgres` do CI e do Postgres local tem).

```bash
export FIZZIT_TEST_DATABASE_URL=postgresql://fizzit_app:troque-aqui@localhost:55432/fizzit_test
export FIZZIT_TEST_ADMIN_DATABASE_URL=postgresql://postgres:troque-aqui@localhost:55432/fizzit_test
pytest -m banco -rs          # só os testes de banco
pytest -q -rs                # suíte completa, em série (é o que o CI roda)
pytest -q -rs -n auto        # suíte completa em paralelo (opcional; um banco por worker)
python scripts/banco_teste.py --listar   # bancos isolados existentes
python scripts/banco_teste.py --varrer   # apaga os órfãos de execuções que morreram
```

O resultado esperado é nenhum teste pulado (`-rs` lista os pulados). Várias suítes podem rodar ao
mesmo tempo contra o mesmo servidor (várias worktrees e agentes). Cada execução segura uma conexão
de guarda no próprio banco; a varredura usa `DROP DATABASE` sem `FORCE`, que o Postgres recusa em
banco com conexão, então só apaga banco de execução morta (por exemplo, processo encerrado à força).

**Testes de relógio no paralelo.** Teste que mede tempo de parede contra um orçamento
(`perf_counter`, direto ou por ajudante do próprio módulo) recebe o marcador `relogio` no
`conftest.py` da raiz. Com `-n`, ele vai para o fim da fila do worker e roda sozinho: os outros
workers da mesma execução esperam (trava de leitores e escritor em `scripts/trava_relogio.py`).
Sem isso, em `-n 6` ou mais, entradas adversariais que levam 2,5 s em série passavam do limite de
3 s. O orçamento não é afrouxado e nenhum teste é pulado. Duas execuções separadas no mesmo
computador ainda dividem a CPU entre si; a trava vale dentro de uma execução.

Tempo da suíte completa (2.465 testes, Windows com 12 núcleos lógicos, Postgres 16 local em
contêiner), medido em 2026-12-10: antes desta mudança, só em série, cerca de 161 a 167 s, e uma
suíte por vez no servidor; depois, em série 160 s, `-n 4` 99 s e `-n auto` (12 workers) 95 s, com
os mesmos 2.465 testes aprovados nos três modos. Uma execução em série e outra com `-n 4` ao mesmo
tempo levaram 169 s e 105 s e passaram as duas. O paralelo ainda não é obrigatório no CI; entra lá
quando provar estabilidade.
