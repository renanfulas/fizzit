# core/conversas

Camada 1 do core (ADR-78): worker do turno, histórico, handoff e aguardando humano. Regras gerais em
[`core/AGENTS.md`](../AGENTS.md).

## Hoje (C0.1b)

Só o saneamento de dado pessoal em texto de conversa, regra pura trazida do projeto base e
reescrita: `core.conversas.api.sanear_texto(texto)` troca e-mail, CNPJ, CPF e telefone por
`[email]`, `[cnpj]`, `[cpf]` e `[telefone]` (sequência de mais de quinze dígitos vira `[numero]`) e
devolve `TextoSaneado` com a contagem por tipo, nunca os valores. CPF e CNPJ sem pontuação só são
mascarados se os dígitos verificadores fecham; qualquer outra sequência de oito dígitos ou mais
vira telefone (inclui data completa, que pode ser nascimento). Nome e endereço não são detectados.
Detalhes e limites no docstring de `dominio/saneamento.py`. Complementa o filtro de atributo de
`observabilidade`, que não limpa texto livre.

Fica para a onda 3: tabelas, worker do turno, histórico, resumo e estado de conversa (sem Redis) e
handoff com a versão de controle.
