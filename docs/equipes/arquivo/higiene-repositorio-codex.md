# Higiene e qualidade do repositório · equipe Codex

> **Arquivado em 2026-12-15.** Registro histórico: não é fonte de regra, plano nem estado. O que vale hoje está nos docs mestres ([`MAPA`](../../MAPA.md), [`decisoes`](../../decisoes.md), [`arquitetura`](../../arquitetura/README.md)).

## Escopo e resultado

Checagem adicional solicitada após a correção de arquitetura: testar se arquivos ou conteúdo
desnecessário conseguem entrar no repositório ou na distribuição. A autorização e a exceção de
ownership desta entrega estão em [`correcao-arquitetura-codex.md`](correcao-arquitetura-codex.md).

O repositório ainda não tem commit inicial: o inventário examinado inclui arquivos do índice e
fontes novas não ignoradas. Não foi encontrado arquivo proibido no inventário atual. Os diretórios
locais de ferramentas ficam ignorados; `.gitkeep`, modelos de artefatos e configurações compartilhadas
dos agentes têm finalidade no projeto.

## Brechas demonstradas e corrigidas

| Verificação | Brecha demonstrada | Correção e prova |
| --- | --- | --- |
| Inventário Git | Algumas classes de artefato não eram ignoradas; ignorar não impede inclusão forçada | `.gitignore` ampliado e guarda de caminhos; repositórios temporários forçam arquivos no índice e comprovam reprovação |
| Conteúdo pendente | Arquivos comuns podiam carregar marcadores de merge | Guarda detecta os marcadores e informa caminho/linha, sem imprimir conteúdo |
| Dados sensíveis | Extensões não listadas e o próprio scanner tinham cobertura incompleta; chave privada em texto comum não tinha padrão | Texto UTF-8 examinado sem depender de extensão e sem isenção do scanner; cabeçalhos de chave privada têm regressões |
| Distribuição | Configuração anterior incluía suítes futuras e pacotes com prefixo parecido; README ausente dos metadados | Wheel adversarial reproduziu o vazamento; descoberta restrita, exclusão de testes, descrição e status Pre-Alpha |
| Neutralidade | Acentos e formatos de identificador escapavam do detector de segmentos | Normalização Unicode, acentos e identificadores, com testes de variações |
| Instruções públicas | Guia mandava agente fazer merge; template tinha labels incompletas; configuração citava relatos sem fonte | Merge humano explicitado, rótulos reais orientados e referências oficiais no guia multiagente |

## Política e limites

- Cache, ambiente virtual, log, temporário, backup, banco local/dump, configuração privada, fixture
  bruta e conflito pendente são rejeitados. Arquivos locais ignorados não são lidos para essa checagem.
- Planilha, PDF, imagem, schema, `.gitkeep` e instrução compartilhada não são lixo por tipo. Conteúdo
  pessoal e metadados de binários exigem revisão específica; uma varredura de texto não prova ausência
  de todos os segredos possíveis.
- O wheel é construído em cópia temporária, sem publicação ou rede durante o teste. Preserva código,
  arquivos de tipagem, exemplos/fakes dos contratos e o kit de contrato. Os recursos futuros dos packs
  precisam declarar e testar seus próprios dados de distribuição quando forem implementados.
- Os testes não usam credenciais reais, não adicionam arquivos ao índice do projeto e não modificam
  conteúdo privado. O cenário com `git add -f` ocorre somente em repositórios temporários.

## Validação e passagem

Validação integrada:

- `.venv/Scripts/python -m pytest -q`: **145 passed**, em 32,71 segundos.
- Higiene de arquivos: 64 cenários, incluindo 49 caminhos forçados no Git, arquivo novo não ignorado,
  conflito de merge, arquivos locais e artefatos legítimos.
- Dados sensíveis: 18 testes; neutralidade: 9 testes; distribuição: 3 testes de wheel real.
- `.venv/Scripts/ruff check .`: passou.
- `.venv/Scripts/mypy`: passou, 20 arquivos de código verificados.
- `.venv/Scripts/lint-imports --no-cache`: 10 regras mantidas, nenhuma quebrada.
- `.venv/Scripts/python scripts/check_docs.py`: passou; mapa regenerado antes da suíte.
- Wheel atual inspecionado: 17 arquivos, descrição e licença presentes, nenhum arquivo inesperado.
- Revisão independente por leitura: sem bloqueador adicional e sem contaminação do repositório pelos
  testes. O teste de conteúdo não substitui revisão específica de binários.

```text
Fase e tarefa: F0 · testa higiene de arquivos, conteúdo e distribuição
Branch e commit: codex/f0-corrige-arquitetura; sem commit inicial ou commit desta entrega
Arquivos: .gitignore, pyproject.toml, tests/, CLAUDE.md, template de tarefa e docs
Cenário demonstrado: lixo forçado no Git reprova; wheel de prova não inclui testes nem pacote indevido
Comandos e resultado: pytest → 145 passed; ruff ok; mypy ok; lint-imports → 10 kept; check_docs ok
Contratos usados: nenhum publicado
Docs: mapa, regras, memória, guia multiagente e este relatório atualizados
Pendências: revisão específica de futuros binários e recursos de distribuição dos packs
Precisa da outra equipe: revisão Claude da exceção de ownership antes do merge
```
