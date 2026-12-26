# Inventário do projeto base (C0.1a)

Mapa do que o projeto base tem e de onde cada parte vai nos módulos do core (ADR-78). Nada de
código foi trazido: este documento só decide **o quê, para onde e quando** (C0.1b traz o que a
primeira fatia usa). O projeto base é um agente de atendimento por WhatsApp em Python (FastAPI, SQL
puro, busca vetorial, Redis opcional) com cerca de 17 mil linhas em `app/` e uma suíte de testes
própria. Conteúdo de cliente, marca e dado real nunca entra (ver "Nunca trazer").

Regra de entrada: o que vem já nasce no módulo certo, com chave `(tenant_id, id)`, RLS forçada,
classe de dado em cada coluna e sem `if` de segmento ou de cliente (ADR-36, ADR-61, ADR-78). O
projeto base é de uma conta só, então toda tabela trazida é reescrita para a chave composta.

## Mapa de módulos

| Origem no projeto base | Módulo do core | Decisão | Observação |
| --- | --- | --- | --- |
| Conversas: repositório, serviço, estado de sessão, resumo, arquivo | `conversas` | Trazer agora | Estado em Redis vira estado no banco; sem Redis na F0 |
| Casos de suporte: vínculo com WhatsApp, transcrição, contexto, transições | `conversas` (e `contatos`) | Trazer agora o núcleo | SLA, métricas e autenticação de equipe ficam para depois |
| Identidade do cliente e vínculo de histórico | `contatos` | Trazer agora | Uma identidade por canal; dado pessoal cifrado (ADR-07, ADR-11) |
| Migrations de identidade, contato, consentimento e vínculos | `contatos` | Trazer agora, reescritas | Prefixo `contatos_`, chave composta, classe por coluna |
| Recuperação: stores lexical e vetorial, embeddings | `conhecimento` | Trazer agora | Busca vetorial exata por conta; nunca preço nem disponibilidade |
| Ingestão: divisão em trechos, pipeline, escritor vetorial | `conhecimento` | Trazer agora | Sem os carregadores específicos de cliente |
| Ingress de webhook, validação e normalização do payload Meta, deduplicação | `entrada` | Trazer agora | Deve seguir ADR-02, ADR-55, ADR-71: autenticar, limitar, gravar, responder depois do commit |
| Outbox, estado operacional, contrato de schema, notificações | `efeitos` | Trazer agora, reescrito | Reescrever para ADR-50, ADR-68, ADR-79 (sequência por destinatário); contrato de schema vira o teste de classes |
| Observabilidade do chat, logs estruturados, id de requisição, health | `observabilidade` | Trazer agora o que couber | Troca por OpenTelemetry (C0.7a); logs sem dado pessoal (ADR-85) |
| Cliente e transporte Meta, entrega de OTP | `envio` / `connectors/` | Depois | Cliente de canal é da equipe Codex (conector); o core só admite e registra |
| Configuração, erros, texto, checksum de migration | `configuracao`, `base` | Depois | Configuração por conta no banco (ADR-12), não por variável global |
| Segurança, privacidade, saneamento de PII, limite de taxa, sessão web | `autorizacao`, `base` | Depois | Saneamento de PII pode acompanhar `conversas` |
| Autenticação web por OTP | `autorizacao` | Depois | Só com demanda de console |
| Orquestração do chat, montagem de prompt, roteamento por domínio | `agente` (decisão pura em `kernel`) | Depois | F1a; modelo só propõe (ADR-86, ADR-88) |
| Provedor de LLM (base, wrapper, simulado) | `agente` | Depois | Atrás de porta injetada pelo `bootstrap/` |
| Motor de domínios e perfis | `organizacao`, `configuracao` | Depois | Perfil de segmento vira pack, nunca `if` no core |
| Handoff para humano | `conversas` / `envio` | Depois | Reescrever com a versão de controle (ADR-54, ADR-58) |
| Feedback do usuário | `conversas` | Depois | |
| Runner de evals | `evals/core/` | Depois | Só o motor; os casos são de cliente e são escritos de novo |
| Rotas HTTP genéricas | `bootstrap/` | Depois | Só o que for genérico |

## Módulos do core sem origem

`catalogo`, `pagamentos`, `midia`, `kernel`, `organizacao`, `recursos`, `autorizacao` (matriz de
crachás) e `base` (sessão com `SET LOCAL`, UUIDv7, relógio UTC, cifra por conta) não têm código a
aproveitar e nascem do zero. O projeto base só serve de referência de comportamento.

## Nunca trazer

Por categoria, sem copiar conteúdo:

- Base de conhecimento, prompts, perfis e casos de eval por cliente ou domínio de negócio.
- Logos, mascotes, imagens de marca, frontend de marca e seus scripts de deploy.
- Dados de exemplo reais, carregadores com origem específica de cliente e integrações privadas.
- Runbooks, evidências e arquivos de operação de staging de cliente; pastas de arquivo morto.
- Qualquer outro projeto da mesma máquina (produtos de outro domínio ou de desafio técnico): servem
  no máximo de inspiração conceitual.

## Ordem sugerida para C0.1b

1. `entrada` e `efeitos` (porém só depois da C0.4a, que cria o schema), depois `conversas`,
   `contatos` e consentimento.
2. `conhecimento` (recuperação e ingestão sem carregadores de cliente).
3. `observabilidade`, já como API do OpenTelemetry.
4. Depois da onda 2: `envio`, `autorizacao`, `agente` e `kernel`.

A C0.1b traz só o que a fatia da C0.4a usa; o resto espera a onda 3 (ADR-77).

## Resultado da C0.1b

A fatia da C0.4a usa só `organizacao` e `base`, que não têm origem no projeto base (nascem do zero). Por isso a primeira passada da C0.1b não trouxe código: trazer `entrada`, `efeitos`, `conversas`, `contatos` ou `conhecimento` por inteiro criaria módulo sem consumidor nem schema (ADR-77). A ordem sugerida acima vale para a onda 3, depois da C0.4b a C0.4d.

### Segunda passada: duas peças puras

Depois, a C0.1b trouxe duas peças de lógica pura, sem banco, rede nem schema, marcadas como "Trazer
agora" neste inventário e que o core usa na onda 3. Foram reescritas (não copiadas): tipagem
estrita, Pydantic na fronteira, nomes em português, sem biblioteca de divisão de texto e sem `if` de
segmento ou cliente.

| Peça | Módulo | O que veio | Testes |
| --- | --- | --- | --- |
| Divisão de texto em trechos da ingestão | `conhecimento` | `dividir_em_trechos` e `Trecho` (`dominio/trechos.py`) | `core/conhecimento/tests/test_trechos.py`: casos do projeto base e bordas (vazio, palavra gigante, sobreposição maior que o tamanho, parâmetro inválido) |
| Saneamento de dado pessoal em texto de conversa | `conversas` | `sanear_texto`, `TextoSaneado`, `TipoDado`, `cpf_valido`, `cnpj_valido`, `cnpj_alfanumerico_valido` (`dominio/saneamento.py`) | `core/conversas/tests/test_saneamento.py`: dados montados em tempo de execução; bordas (CPF sem pontuação só com dígito verificador válido, 11 dígitos de telefone, idempotência, entrada enorme) |

O saneamento de texto livre trazido do projeto base foi removido do core pela ADR-112 (C0.22): texto
livre não chega a log, trace nem erro, garantido por `tests/test_trava_de_log.py`. O que segue sobre
ele é o registro do que veio e das revisões que recebeu.

`observabilidade` já mascara atributo de span (`parece_pessoal`), mas não limpa texto livre; por
isso o saneamento de texto ficou em `conversas`, como o inventário prevê ("pode acompanhar
`conversas`"), sem duplicar aquele filtro. Do saneamento do projeto base **não** veio a remoção de
segredo, token, cartão, IP e URL (decidir na onda 3, em `observabilidade` ou `efeitos`, conforme o
consumidor), nem a higiene de entrada do usuário (tamanho e caracteres de controle), que é do
`entrada`.

A revisão de segurança do PR da C0.1b endureceu o saneamento (custo linear, telefone colado em
letra, separadores invisíveis, e-mail com acento, idempotência) e o divisor (sobreposição limitada a
`tamanho // 2`, sem trecho contido no anterior). O CNPJ alfanumérico do formato em vigor
(ex.: `12.ABC.345/01DE-35`) e o e-mail com parte local acima de 64 caracteres foram fechados depois
(issue #20, itens 1 e 3); a revisão de segurança do PR #26 restringiu o CNPJ alfanumérico pontuado
à máscara canônica com verificador certo (sem falso positivo em palavra com hífen e dígitos),
fez o e-mail absorver documento colado na parte local e fechou o CNPJ canônico colado a dígitos.
Depois (issues #20, item 6, e #28) a parte local passou a aceitar o `atext` da RFC 5322 (e-mail com
apóstrofo sai inteiro), o CNPJ que começa dentro do domínio estende o `[email]`, o sem pontuação
encostado em número ou depois de `/` e `_` é mascarado inteiro e o formato com espaços passou a
valer. A revisão de segurança do PR #35 fechou mais três pontos: a sobra de um número cortado antes
de um CNPJ continua mascarada mesmo com menos de oito dígitos; o CNPJ sem pontuação colado a palavra,
a número, a outro CNPJ ou a trecho misto de um lado só leva a sequência alfanumérica inteira para
`[cnpj]` (fail-closed, sem sobra parcial; basta um lado limpo, e só o misto dos dois lados, como no
meio de um hash, fica visível); e um `@dominio` colado depois de um e-mail entra na mesma marca. A
segunda revisão tirou o custo quadrático de sequência longa com números dentro (tabelas por
sequência, consulta por busca binária). Id técnico em texto
livre pode ser alterado (taxas no README de `conversas`) e deve ir em atributo estruturado (ADR-85).
Fica como
pendência da onda 3, em `conversas`, decidir se o saneamento
desce de camada caso `kernel`, `efeitos` ou `observabilidade` precisem dele.

Ficou para a onda 3: no `conhecimento`, carregadores, embeddings, lojas de busca e pipeline; em
`conversas`, repositório, estado de sessão, resumo sem Redis, transcrição e handoff; e `entrada`,
`efeitos` e `contatos` completos, que dependem do schema da C0.4b a C0.4d.
