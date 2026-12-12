-- Resumo do corpo com chave (issue #46, item 10; ADR-11, ADR-95, ADR-97).
--
-- `resumo` de `core.entrada_evento` e de `core.entrada_quarentena` deixa de ser o SHA-256 do
-- corpo, sem chave (`202612091100_claude_entrada_quarentena.sql`), e passa a ser HMAC-SHA256 com
-- uma chave derivada da chave da conta do escopo da linha: a da conta da rota no evento e no item
-- `interpretacao`, a da pseudo-conta `quarentena-<celula>` no item `sem_rota`. O cálculo é da
-- aplicação (`core/entrada/infra/resumo.py`); nada do corpo vai ao SQL. Coluna, tipo, tamanho (32
-- bytes) e classe (`pessoal`) não mudam; muda o formato do valor.
--
-- Linhas antigas: o SQL não tem a chave da conta para recalcular, e um resumo SHA-256 antigo
-- continuaria confirmável por tentativa. A deduplicação não depende do resumo (é pelo índice cego
-- do id do evento), mas a migração falha fechada: com qualquer linha nas duas tabelas, o `CHECK
-- (false)` não valida e a migração inteira é desfeita, sem perder nada. As tabelas nunca foram
-- ligadas a rota no `bootstrap/` e estão vazias; instalação com dado precisaria recalcular pela
-- aplicação (com a chave de cada conta) antes de aplicar esta migração. A validação do `CHECK`
-- lê a tabela inteira sem passar pela RLS.

ALTER TABLE core.entrada_evento
    ADD CONSTRAINT entrada_evento_sem_resumo_sem_chave_ck CHECK (false);
ALTER TABLE core.entrada_evento DROP CONSTRAINT entrada_evento_sem_resumo_sem_chave_ck;

ALTER TABLE core.entrada_quarentena
    ADD CONSTRAINT entrada_quarentena_sem_resumo_sem_chave_ck CHECK (false);
ALTER TABLE core.entrada_quarentena DROP CONSTRAINT entrada_quarentena_sem_resumo_sem_chave_ck;

-- Classe de dado (ADR-37): o HMAC com chave da conta segue pseudônimo do conteúdo, `pessoal`.
COMMENT ON COLUMN core.entrada_evento.resumo IS 'classe:pessoal';
COMMENT ON COLUMN core.entrada_quarentena.resumo IS 'classe:pessoal';
