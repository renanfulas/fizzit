-- Grupo de comparação do copiloto por conversa (C1.10; ADR-76).
--
-- Sorteado uma vez, no primeiro turno em que caberia uma sugestão, e nunca mais: a linha não se
-- altera, nem com fração nova, repetição ou recuperação.

CREATE TABLE core.conversas_grupo (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$' AND NOT starts_with(tenant_id, 'quarentena-')),
    conversa_id uuid NOT NULL,
    grupo text NOT NULL CHECK (grupo IN ('com_sugestao', 'sem_sugestao')),
    atribuida_em timestamptz NOT NULL,
    CONSTRAINT conversas_grupo_formato_do_id
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    PRIMARY KEY (tenant_id, conversa_id),
    CONSTRAINT conversas_grupo_conversa_fk FOREIGN KEY (tenant_id, conversa_id)
        REFERENCES core.conversas_conversa (tenant_id, id)
);

CREATE FUNCTION core.conversas_grupo_imutavel() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'grupo da conversa não se altera';
END;
$$;
CREATE TRIGGER conversas_grupo_imutavel
    BEFORE UPDATE ON core.conversas_grupo
    FOR EACH ROW EXECUTE FUNCTION core.conversas_grupo_imutavel();

COMMENT ON COLUMN core.conversas_grupo.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.conversas_grupo.conversa_id IS 'classe:interna';
COMMENT ON COLUMN core.conversas_grupo.grupo IS 'classe:interna';
COMMENT ON COLUMN core.conversas_grupo.atribuida_em IS 'classe:interna';

ALTER TABLE core.conversas_grupo ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.conversas_grupo FORCE ROW LEVEL SECURITY;
CREATE POLICY conversas_grupo_conta ON core.conversas_grupo
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
