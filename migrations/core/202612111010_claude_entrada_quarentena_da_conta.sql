-- Item de quarentena na própria conta para a mensagem que a interpretação recusa (ADR-100, item
-- 1(a); amplia a ADR-97, item 1, e a ADR-57; issue #69, A1).
--
-- A mensagem autenticada, dentro dos limites e com rota conhecida, que o interpretador do
-- conector não lê ("venenosa") deixa de ser recusada com 422 sem nada gravado: vira item de
-- `core.entrada_quarentena` com `tenant_id` da conta da rota, corpo e id do evento cifrados com a
-- chave da conta (ADR-11, ADR-98) e o índice cego com a chave de índice da conta. Assim a
-- exclusão, a exportação e o apagamento da chave da conta (ADR-39, ADR-60) cobrem o item, e a
-- chave da pseudo-conta segue restrita à entrada sem conta (ADR-57).
--
-- `motivo` diz de onde o item veio: `sem_rota` (entrada sem conta conhecida, sob a pseudo-conta
-- `quarentena-<celula>`, ADR-57 e ADR-97) ou `interpretacao` (conta real, ADR-100). O `CHECK` de
-- `tenant_id` das duas tabelas, que exigia o prefixo `quarentena-`
-- (`202612091100_claude_entrada_quarentena.sql`), passa a amarrar a conta ao motivo: pseudo-conta
-- só com `sem_rota`, conta real só com `interpretacao`. `core.entrada_evento` continua recusando a
-- pseudo-conta. O registro de descarte leva o mesmo motivo. A RLS forçada e a política por conta
-- não mudam; o item `interpretacao` não existe para outra conta.
--
-- Sem mudança de dados: as linhas que existem são da pseudo-conta e recebem o padrão `sem_rota`.

ALTER TABLE core.entrada_quarentena
    ADD COLUMN motivo text COLLATE "C" NOT NULL DEFAULT 'sem_rota'
        CHECK (motivo IN ('sem_rota', 'interpretacao'));
ALTER TABLE core.entrada_quarentena DROP CONSTRAINT entrada_quarentena_tenant_id_check;
ALTER TABLE core.entrada_quarentena
    ADD CONSTRAINT entrada_quarentena_conta_do_motivo_ck CHECK (
        tenant_id ~ '^[a-z0-9-]{1,64}$'
        AND (
            (motivo = 'sem_rota' AND starts_with(tenant_id, 'quarentena-'))
            OR (motivo = 'interpretacao' AND NOT starts_with(tenant_id, 'quarentena-'))
        )
    );

ALTER TABLE core.entrada_quarentena_descarte
    ADD COLUMN motivo text COLLATE "C" NOT NULL DEFAULT 'sem_rota'
        CHECK (motivo IN ('sem_rota', 'interpretacao'));
ALTER TABLE core.entrada_quarentena_descarte
    DROP CONSTRAINT entrada_quarentena_descarte_tenant_id_check;
ALTER TABLE core.entrada_quarentena_descarte
    ADD CONSTRAINT entrada_quarentena_descarte_conta_do_motivo_ck CHECK (
        tenant_id ~ '^[a-z0-9-]{1,64}$'
        AND (
            (motivo = 'sem_rota' AND starts_with(tenant_id, 'quarentena-'))
            OR (motivo = 'interpretacao' AND NOT starts_with(tenant_id, 'quarentena-'))
        )
    );

-- Classe de dado (ADR-37): o motivo é código interno, sem dado do cliente.
COMMENT ON COLUMN core.entrada_quarentena.motivo IS 'classe:interna';
COMMENT ON COLUMN core.entrada_quarentena_descarte.motivo IS 'classe:interna';
