-- O que outro módulo precisa resolver antes de a conta restaurada ser liberada (C2.5, ADR-53).
CREATE TABLE core.efeitos_pendencia_da_restauracao (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    modulo text NOT NULL CHECK (modulo ~ '^[a-z_]{1,32}$'),
    PRIMARY KEY (tenant_id, modulo)
);

COMMENT ON COLUMN core.efeitos_pendencia_da_restauracao.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_pendencia_da_restauracao.modulo IS 'classe:interna';
ALTER TABLE core.efeitos_pendencia_da_restauracao ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.efeitos_pendencia_da_restauracao FORCE ROW LEVEL SECURITY;
CREATE POLICY efeitos_pendencia_da_restauracao_conta ON core.efeitos_pendencia_da_restauracao
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
