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

A fatia da C0.4a usa só `organizacao` e `base`, que não têm origem no projeto base (nascem do zero). Por isso a C0.1b não trouxe código nesta onda: trazer `entrada`, `efeitos`, `conversas`, `contatos` ou `conhecimento` agora criaria módulo sem consumidor nem schema (ADR-77). A ordem sugerida acima vale para a onda 3, depois da C0.4b a C0.4d.
