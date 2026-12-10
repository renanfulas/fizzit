-- Conversa, reivindicação do turno e turnos registrados (C0.6; ADR-02, ADR-82, ADR-89).
--
-- `conversas_conversa` dá à conversa do transporte (canal e id da conversa no provedor) um id
-- estável no core e guarda a reivindicação lógica do turno: geração que cresce a cada
-- reivindicação e prazo (`reivindicada_ate`). Um worker só pega a conversa livre ou de prazo
-- vencido, com `FOR UPDATE SKIP LOCKED`; a conclusão revalida geração e prazo sob trava da linha.
-- `conversas_turno` registra um turno por reivindicação (`UNIQUE (tenant_id, conversa_id,
-- geracao)`), e `conversas_turno_envelope` põe cada envelope em um só turno (chave primária
-- `(tenant_id, envelope_id)`). Nenhuma tabela daqui guarda texto do cliente: só ids.
--
-- Chave (tenant_id, id) com UUIDv7, índices e FKs começando por tenant_id, RLS forçada com a
-- política de `core/base` (ADR-18, ADR-42, ADR-49, ADR-94).

CREATE TABLE core.conversas_conversa (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    id uuid NOT NULL,
    canal_id text COLLATE "C" NOT NULL CHECK (canal_id ~ '^[!-~]+$' AND length(canal_id) <= 256),
    conversa text COLLATE "C" NOT NULL CHECK (conversa ~ '^[!-~]+$' AND length(conversa) <= 256),
    geracao bigint NOT NULL DEFAULT 0 CHECK (geracao >= 0),
    reivindicada_ate timestamptz,
    criada_em timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT conversas_conversa_ref_uq UNIQUE (tenant_id, canal_id, conversa)
);

CREATE TABLE core.conversas_turno (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    id uuid NOT NULL,
    conversa_id uuid NOT NULL,
    geracao bigint NOT NULL CHECK (geracao >= 1),
    registrado_em timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT conversas_turno_geracao_uq UNIQUE (tenant_id, conversa_id, geracao),
    CONSTRAINT conversas_turno_conversa_fk FOREIGN KEY (tenant_id, conversa_id)
        REFERENCES core.conversas_conversa (tenant_id, id)
);

CREATE TABLE core.conversas_turno_envelope (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    envelope_id uuid NOT NULL,
    turno_id uuid NOT NULL,
    posicao integer NOT NULL CHECK (posicao >= 0),
    PRIMARY KEY (tenant_id, envelope_id),
    CONSTRAINT conversas_turno_envelope_posicao_uq UNIQUE (tenant_id, turno_id, posicao),
    CONSTRAINT conversas_turno_envelope_turno_fk FOREIGN KEY (tenant_id, turno_id)
        REFERENCES core.conversas_turno (tenant_id, id)
);

-- Classe de dado por coluna (ADR-37, ADR-94).
COMMENT ON COLUMN core.conversas_conversa.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.conversas_conversa.id IS 'classe:interna';
COMMENT ON COLUMN core.conversas_conversa.canal_id IS 'classe:interna';
COMMENT ON COLUMN core.conversas_conversa.conversa IS 'classe:interna';
COMMENT ON COLUMN core.conversas_conversa.geracao IS 'classe:interna';
COMMENT ON COLUMN core.conversas_conversa.reivindicada_ate IS 'classe:interna';
COMMENT ON COLUMN core.conversas_conversa.criada_em IS 'classe:interna';
COMMENT ON COLUMN core.conversas_turno.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.conversas_turno.id IS 'classe:interna';
COMMENT ON COLUMN core.conversas_turno.conversa_id IS 'classe:interna';
COMMENT ON COLUMN core.conversas_turno.geracao IS 'classe:interna';
COMMENT ON COLUMN core.conversas_turno.registrado_em IS 'classe:interna';
COMMENT ON COLUMN core.conversas_turno_envelope.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.conversas_turno_envelope.envelope_id IS 'classe:interna';
COMMENT ON COLUMN core.conversas_turno_envelope.turno_id IS 'classe:interna';
COMMENT ON COLUMN core.conversas_turno_envelope.posicao IS 'classe:interna';

ALTER TABLE core.conversas_conversa ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.conversas_conversa FORCE ROW LEVEL SECURITY;
CREATE POLICY conversas_conversa_conta ON core.conversas_conversa
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.conversas_turno ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.conversas_turno FORCE ROW LEVEL SECURITY;
CREATE POLICY conversas_turno_conta ON core.conversas_turno
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.conversas_turno_envelope ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.conversas_turno_envelope FORCE ROW LEVEL SECURITY;
CREATE POLICY conversas_turno_envelope_conta ON core.conversas_turno_envelope
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
