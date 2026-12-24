-- Formato do id de conta (ADR-105) em toda tabela de conta do core: `conta-` com 17 caracteres
-- em base32 de Crockford, ou a pseudo-conta `quarentena-<celula>` (ADR-57). O verificador é
-- conferido na aplicação (`contracts.conta`), não aqui. O `CHECK` antigo, mais largo, fica: os
-- dois valem, e as regras de quarentena de cada tabela seguem como estavam. Falha se já houver
-- linha com id no formato anterior. Tabela nova traz o mesmo `CHECK` (teste em `core/base`).

DO $formato$
DECLARE
    tabela text;
BEGIN
    FOR tabela IN
        SELECT c.relname
        FROM pg_class c
        JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'tenant_id' AND NOT a.attisdropped
        WHERE c.relnamespace = 'core'::regnamespace AND c.relkind IN ('r', 'p')
          AND NOT c.relispartition
        ORDER BY c.relname
    LOOP
        EXECUTE format(
            'ALTER TABLE core.%I ADD CONSTRAINT %I CHECK (tenant_id ~ %L)',
            tabela, tabela || '_formato_do_id',
            '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'
        );
    END LOOP;
END
$formato$;
