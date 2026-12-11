-- Envelope da conta e tarefa de captura de mídia (C0.6; ADR-02, ADR-55, ADR-71, ADR-95, ADR-98).
--
-- O envelope nasce na mesma transação curta da deduplicação (`core.entrada_evento`) e fica
-- pendente de turno até o worker de `conversas` consumi-lo (`consumido_em`). Remetente, id da
-- mensagem no canal (o WAMID embute o telefone) e texto livre já redigido ficam só cifrados com
-- a chave da conta (dado associado: tabela, linha e campo). A conversa do provedor e os ids de
-- mídia ficam em claro: são ids opacos do provedor (a conversa agrupa a fila sem chave). Uma
-- tarefa de captura por mídia, sem download, na mesma transação (ADR-55).
--
-- Chave (tenant_id, id) com UUIDv7, índices começando por tenant_id e RLS forçada com a política
-- de `core/base` (ADR-18, ADR-42, ADR-49, ADR-94). Sem sequência: a ordem de admissão é
-- `admitido_em` (`clock_timestamp()` do banco, um relógio só para todos os processos) e o id.

CREATE TABLE core.entrada_envelope (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$' AND NOT starts_with(tenant_id, 'quarentena-')),
    id uuid NOT NULL,
    namespace text COLLATE "C" NOT NULL CHECK (namespace ~ '^[A-Za-z0-9._:-]{1,128}$'),
    id_evento text COLLATE "C" NOT NULL
        CHECK (id_evento ~ '^[!-~]+$' AND length(id_evento) <= 256),
    canal_id text COLLATE "C" NOT NULL CHECK (canal_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    conversa text COLLATE "C" NOT NULL CHECK (conversa ~ '^[!-~]+$' AND length(conversa) <= 256),
    remetente_cifrado bytea NOT NULL CHECK (octet_length(remetente_cifrado) > 0),
    id_mensagem_cifrado bytea NOT NULL CHECK (octet_length(id_mensagem_cifrado) > 0),
    texto_cifrado bytea CHECK (octet_length(texto_cifrado) > 0),
    midias text[] COLLATE "C" NOT NULL DEFAULT '{}' CHECK (cardinality(midias) <= 32),
    recebido_em timestamptz NOT NULL,
    atrasado boolean NOT NULL,
    admitido_em timestamptz NOT NULL DEFAULT clock_timestamp(),
    consumido_em timestamptz,
    PRIMARY KEY (tenant_id, id),
    -- Segunda barreira: um evento deduplicado nunca gera dois envelopes.
    CONSTRAINT entrada_envelope_evento_uq UNIQUE (tenant_id, namespace, id_evento)
);
-- Fila do turno: pendentes por conversa, na ordem de admissão.
CREATE INDEX entrada_envelope_pendente_idx
    ON core.entrada_envelope (tenant_id, canal_id, conversa, admitido_em, id)
    WHERE consumido_em IS NULL;
CREATE INDEX entrada_envelope_fila_idx
    ON core.entrada_envelope (tenant_id, admitido_em, id)
    WHERE consumido_em IS NULL;

CREATE TABLE core.entrada_captura (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$' AND NOT starts_with(tenant_id, 'quarentena-')),
    id uuid NOT NULL,
    envelope_id uuid NOT NULL,
    posicao integer NOT NULL CHECK (posicao >= 0 AND posicao < 32),
    midia text COLLATE "C" NOT NULL CHECK (midia ~ '^[!-~]+$' AND length(midia) <= 256),
    estado text COLLATE "C" NOT NULL DEFAULT 'pendente' CHECK (estado IN ('pendente')),
    criada_em timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT entrada_captura_posicao_uq UNIQUE (tenant_id, envelope_id, posicao),
    CONSTRAINT entrada_captura_envelope_fk FOREIGN KEY (tenant_id, envelope_id)
        REFERENCES core.entrada_envelope (tenant_id, id)
);
CREATE INDEX entrada_captura_pendente_idx
    ON core.entrada_captura (tenant_id, criada_em, id) WHERE estado = 'pendente';

-- Classe de dado por coluna (ADR-37, ADR-94).
COMMENT ON COLUMN core.entrada_envelope.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_envelope.id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_envelope.namespace IS 'classe:interna';
COMMENT ON COLUMN core.entrada_envelope.id_evento IS 'classe:interna';
COMMENT ON COLUMN core.entrada_envelope.canal_id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_envelope.conversa IS 'classe:interna';
COMMENT ON COLUMN core.entrada_envelope.remetente_cifrado IS 'classe:pessoal';
COMMENT ON COLUMN core.entrada_envelope.id_mensagem_cifrado IS 'classe:pessoal';
COMMENT ON COLUMN core.entrada_envelope.texto_cifrado IS 'classe:pessoal';
COMMENT ON COLUMN core.entrada_envelope.midias IS 'classe:interna';
COMMENT ON COLUMN core.entrada_envelope.recebido_em IS 'classe:interna';
COMMENT ON COLUMN core.entrada_envelope.atrasado IS 'classe:interna';
COMMENT ON COLUMN core.entrada_envelope.admitido_em IS 'classe:interna';
COMMENT ON COLUMN core.entrada_envelope.consumido_em IS 'classe:interna';
COMMENT ON COLUMN core.entrada_captura.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_captura.id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_captura.envelope_id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_captura.posicao IS 'classe:interna';
COMMENT ON COLUMN core.entrada_captura.midia IS 'classe:interna';
COMMENT ON COLUMN core.entrada_captura.estado IS 'classe:interna';
COMMENT ON COLUMN core.entrada_captura.criada_em IS 'classe:interna';

ALTER TABLE core.entrada_envelope ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.entrada_envelope FORCE ROW LEVEL SECURITY;
CREATE POLICY entrada_envelope_conta ON core.entrada_envelope
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.entrada_captura ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.entrada_captura FORCE ROW LEVEL SECURITY;
CREATE POLICY entrada_captura_conta ON core.entrada_captura
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
