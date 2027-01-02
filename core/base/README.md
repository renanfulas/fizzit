# core/base

Camada 12 do core (ADR-78): sessão de banco com `SET LOCAL`, UUIDv7, executor de migrations, cifra
por conta e varredura da classe de dado das colunas.
Não instrumenta: fica abaixo de `observabilidade` (ADR-85). Regras gerais em
[`core/AGENTS.md`](../AGENTS.md).

## Api (`core.base.api`)

| Nome | Uso |
| --- | --- |
| `criar_engine(url, **opcoes)` | Único jeito de criar o engine do core. Ao devolver a conexão ao pool, desfaz a transação pendente e roda `RESET ALL` e `RESET ROLE`: um `SET app.tenant_id` sem `LOCAL` não vaza para a próxima conexão. Se a limpeza falhar, o pool descarta a conexão. Fixa `hide_parameters=True` (parâmetros fora do log do SQLAlchemy e da mensagem de `IntegrityError`/`DBAPIError`); não aceita `pool_reset_on_return` nem `hide_parameters`. O `DETAIL` do Postgres ("Failing row contains") ainda traz a linha, mas coluna pessoal só tem cifrado ou índice. |
| `transacao(engine, conta, *, somente_leitura=False)` | Só o ponto de entrada no `bootstrap/` chama. Abre a transação, aplica `set_config('app.tenant_id', conta, true)` (equivale a `SET LOCAL`), confirma ao sair e desfaz se houver exceção. Conta que não é um id da ADR-105 (`contracts.conta.id_de_conta_valido`: `conta-` + 16 caracteres e verificador, ou `quarentena-<celula>`) levanta `SemConta` antes de tocar no banco; engine que não saiu de `criar_engine` levanta `EngineSemLimpeza`. `somente_leitura=True` abre `READ ONLY`, para contexto e tools (ADR-89). |
| `conta_da_transacao(conexao)` | Conta aplicada na transação recebida; a `api` dos módulos grava `tenant_id` com ela, nunca com parâmetro de quem chama. |
| `ponto_de_salvamento(conexao)` | `SAVEPOINT` dentro da transação recebida, para isolar um passo que pode falhar (por exemplo o conferente de precondições de `core/efeitos`). Exceção no bloco desfaz só o bloco (`ROLLBACK TO SAVEPOINT`) e é repropagada; sucesso libera o ponto. Nunca confirma nem desfaz a transação de quem chama, que segue aberta, com o mesmo `SET LOCAL`. Fora de transação aberta levanta `SemTransacaoAberta`. Fica aqui porque o controle de transação do core só existe em `core/base` (ADR-82); a ADR-99 precisa a ADR-82 sobre `SAVEPOINT`, e `tests/test_core_modulos.py` barra `begin_nested` fora de `core/base`. |
| `EXPRESSAO_DA_POLITICA` | Texto exato de `USING` e `WITH CHECK` que o catálogo devolve para toda política de conta; os testes de catálogo comparam com ele. |
| `aplicar_migracoes(conexao, diretorio)` | Executor de SQL puro (ADR-94), com o papel dono e conexão em `AUTOCOMMIT` sem transação aberta (senão levanta `MigracaoInvalida`). |
| `novo_id()` | UUIDv7, crescente dentro do processo. |
| `exigir_chave_da_transacao(conexao, chave)` | Devolve a conta da transação; levanta `ChaveDeOutraConta` se a chave é de outra conta ou não é exatamente `ChaveDaConta` (subclasse e imitação recusadas). Só lê `current_setting`: a `api` de quem cifra chama antes de tocar nas próprias tabelas. |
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
| `cifrar(chave, dado, *, associado)` | `associado` é obrigatório: liga o cifrado a tabela, linha e campo. AES-256-GCM com nonce aleatório de 96 bits por cifragem; conta e `associado` (por exemplo tabela, linha e campo) no dado associado. Formato `versão (1) + nonce (12) + cifrado com etiqueta (16)`, gravado em coluna `bytea`. |
| `decifrar(chave, cifrado, *, associado)` | Só abre com a chave da conta e o mesmo `associado`; qualquer falha (outra conta, outro contexto, byte alterado, truncado, vazio, versão desconhecida) levanta `CifraIlegivel`, sem texto parcial. |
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

## Selo e link de pagamento (ADR-136)

- `ChaveDoSelo` e `SeloPublico` (`dominio/selo.py`): a página pública sela com a parte pública, e só o
  atendimento, que tem a privada, abre. X25519 com par efêmero, HKDF-SHA256 e AES-256-GCM; `associado`
  é obrigatório, como em `cifrar`.
- `redigir_links(texto)` (`dominio/link.py`): tira o link de pagamento do texto livre, inteiro, com o
  endereço em volta, quebrado em linhas, citado com `>`, com a marca partida ou sem o começo. Vem
  antes de `redigir_cartoes`, que partiria o link ao achar um número nele.
  Depois da marca, o texto é lido em trechos separados por espaço e pontuação: o que vier colado a
  um pedaço (`1.`, `>1.`, `-1.`, `1,`, `a:`) não o esconde. Trecho curto, número e rótulo como
  `linha12` não contam como palavra do cliente.
  **Ainda passa:** link partido em pedaços de 1 a 3 caracteres, sempre, e de 4 e 5, em parte das
  vezes; link partido em três ou mais mensagens; pedaço com cara de palavra ou de número; o resto do
  link que chega em outra mensagem, com menos de 64; rótulo ligado por hífen ou `_` (`parte-`, `a_`)
  ou com cara de pedaço do link (`abc123x:`), com que passa o fim do link; letra acentuada colada ao
  pedaço, com que ele pode passar inteiro; palavras do cliente entre os pedaços (`parte 1:`), com que
  passa mais do link, e o link todo se forem várias por pedaço; e, depois de uma palavra no meio, um
  pedaço de 12 ou mais que não misture maiúscula, minúscula e número. **Sai a mais:** depois de um
  link cortado, palavra de 12 letras ou mais e trecho como `300ml`, `18h30`, `iPhone` ou a parte de
  um e-mail ou endereço.

## Texto livre fora de log, trace e erro (ADR-112)

Texto livre não chega a log, trace nem mensagem de erro: registra-se o id, por
`core.observabilidade.api.iniciar_span`, com atributo por lista de permissão. Não há saneador de
texto: o de `dominio/` e as exportações dele saíram com a ADR-112. A trava é
`tests/test_trava_de_log.py`, que lê a árvore do código de produção; o que ela não vê está no
docstring dela. Cartão continua com `contracts.privacidade.redigir_cartoes` antes de gravar.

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
