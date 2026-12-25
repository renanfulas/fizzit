-- Formato do id de conta (ADR-105) nas tabelas de conta do learning, o mesmo `CHECK` que o core
-- recebeu em 202612242000. O `CHECK` antigo, mais largo, fica: os dois valem. Falha se já houver
-- linha com id no formato anterior. Tabela nova do learning traz o mesmo `CHECK`.

ALTER TABLE learning.medicao_conversas
    ADD CONSTRAINT medicao_conversas_formato_do_id
    CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$');

ALTER TABLE learning.medicao_fatos
    ADD CONSTRAINT medicao_fatos_formato_do_id
    CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$');
