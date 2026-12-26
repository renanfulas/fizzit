-- Marca do banco (#137, B2): um contador por conta que cresce a cada volta que admite envio. O
-- worker grava o mesmo valor fora do banco antes de chamar o provedor; banco atrás da marca de fora
-- voltou no tempo (restore), e o envio para.

CREATE TABLE core.efeitos_marca (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    marca bigint NOT NULL CHECK (marca >= 0),
    PRIMARY KEY (tenant_id)
);

COMMENT ON COLUMN core.efeitos_marca.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_marca.marca IS 'classe:interna';

ALTER TABLE core.efeitos_marca ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.efeitos_marca FORCE ROW LEVEL SECURITY;
CREATE POLICY efeitos_marca_conta ON core.efeitos_marca
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
