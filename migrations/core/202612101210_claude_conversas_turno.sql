-- Conversa do core, reivindicação do turno e turnos registrados (C0.6; ADR-02, ADR-82, ADR-89).
--
-- `conversas_conversa` dá o id estável da conversa no core para cada (canal, conversa do
-- provedor) e guarda a reivindicação lógica do turno: prazo (`reivindicada_ate`) e geração, que
-- cresce a cada reivindicação; perder a geração ou o prazo impede concluir o turno. O worker pega
-- a conversa com `FOR UPDATE SKIP LOCKED`, então duas transações nunca reivindicam a mesma.
-- `conversas_turno` registra o turno uma vez por (conversa, geração), e
-- `conversas_turno_envelope` liga cada envelope a um turno só (chave primária pelo envelope).
-- Nenhuma tabela daqui guarda texto, remetente ou id de mensagem do cliente.
--
-- Chave com tenant_id primeiro, UUIDv7, índices começando por tenant_id e RLS forçada com a
-- política de `core/base` (ADR-18, ADR-42, ADR-49, ADR-94).

CREATE TABLE core.conversas_conversa (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$' AND NOT starts_with(tenant_id, 'quarentena-')),
    id uuid NOT NULL,
    canal_id text COLLATE "C" NOT NULL CHECK (canal_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    conversa text COLLATE "C" NOT NULL CHECK (conversa ~ '^[!-~]+$' AND length(conversa) <= 256),
    geracao bigint NOT NULL DEFAULT 0 CHECK (geracao >= 0),
    reivindicada_ate timestamptz,
    criada_em timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT conversas_conversa_externa_uq UNIQUE (tenant_id, canal_id, conversa)
);

CREATE TABLE core.conversas_turno (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$' AND NOT starts_with(tenant_id, 'quarentena-')),
    id uuid NOT NULL,
    conversa_id uuid NOT NULL,
    geracao bigint NOT NULL CHECK (geracao >= 1),
    registrado_em timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT conversas_turno_geracao_uq UNIQUE (tenant_id, conversa_id, geracao),
    CONSTRAINT conversas_turno_conversa_fk FOREIGN KEY (tenant_id, conversa_id)
        REFERENCES core.conversas_conversa (tenant_id, id)
);
CREATE INDEX conversas_turno_ordem_idx
    ON core.conversas_turno (tenant_id, conversa_id, registrado_em, id);

CREATE TABLE core.conversas_turno_envelope (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$' AND NOT starts_with(tenant_id, 'quarentena-')),
    envelope_id uuid NOT NULL,
    turno_id uuid NOT NULL,
    posicao integer NOT NULL CHECK (posicao >= 0),
    -- Um envelope entra em um turno só.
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
