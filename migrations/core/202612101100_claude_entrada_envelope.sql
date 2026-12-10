-- Envelope durável da entrada e tarefa de captura de mídia (C0.6; ADR-02, ADR-55, ADR-71).
--
-- O envelope nasce na mesma transação curta da deduplicação (`core.entrada_evento`), sem rede nem
-- download, e fica pendente de turno até `marcar_consumidos` preencher `consumido_em`. Um envelope
-- por evento admitido: `(tenant_id, namespace, id_evento)` é único, então entregar de novo o mesmo
-- evento não cria outro. A deduplicação continua sendo a do evento autenticado (C0.4c); o id da
-- mensagem do canal (WAMID) não deduplica, porque a chegada dele pelo transporte é pergunta não
-- ensaiada do spike (ADR-96, condição 2).
--
-- Dado pessoal só cifrado com a chave da conta, calculado na aplicação (ADR-11, ADR-37, ADR-95):
-- remetente (`wa_id`, telefone), id da mensagem no canal (o WAMID embute o telefone, ADR-98) e o
-- texto, que já chega aqui redigido por `redigir_cartoes`. Ainda não há busca por igualdade por
-- nenhum deles; o índice cego entra com a primeira busca (e com a finalidade no contrato de
-- privacidade). `conversa` é o id da conversa no transporte (a conversa do Chatwoot, ADR-96) e
-- `midias`, os ids de mídia do provedor: ids estruturados, inteiros e de classe interna.
--
-- Chave (tenant_id, id) com UUIDv7, índices começando por tenant_id, RLS forçada com a política de
-- `core/base` (ADR-18, ADR-42, ADR-49, ADR-94). Ids com `COLLATE "C"`, igualdade byte a byte.

CREATE TABLE core.entrada_envelope (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$' AND NOT starts_with(tenant_id, 'quarentena-')),
    id uuid NOT NULL,
    namespace text COLLATE "C" NOT NULL CHECK (namespace ~ '^[A-Za-z0-9._:-]{1,128}$'),
    id_evento text COLLATE "C" NOT NULL
        CHECK (id_evento ~ '^[!-~]+$' AND length(id_evento) <= 256),
    canal_id text COLLATE "C" NOT NULL CHECK (canal_id ~ '^[!-~]+$' AND length(canal_id) <= 256),
    conversa text COLLATE "C" NOT NULL CHECK (conversa ~ '^[!-~]+$' AND length(conversa) <= 256),
    remetente_cifrado bytea NOT NULL CHECK (octet_length(remetente_cifrado) > 0),
    id_mensagem_cifrado bytea NOT NULL CHECK (octet_length(id_mensagem_cifrado) > 0),
    texto_cifrado bytea CHECK (octet_length(texto_cifrado) > 0),
    midias text[] NOT NULL DEFAULT '{}' CHECK (cardinality(midias) <= 32),
    recebido_em timestamptz NOT NULL,
    atrasado boolean NOT NULL,
    admitido_em timestamptz NOT NULL DEFAULT now(),
    consumido_em timestamptz,
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT entrada_envelope_evento_uq UNIQUE (tenant_id, namespace, id_evento)
);
-- Fila do turno: pendentes por conversa, na ordem de chegada.
CREATE INDEX entrada_envelope_pendente_idx
    ON core.entrada_envelope (tenant_id, canal_id, conversa, recebido_em, id)
    WHERE consumido_em IS NULL;
CREATE INDEX entrada_envelope_fila_idx
    ON core.entrada_envelope (tenant_id, recebido_em, id)
    WHERE consumido_em IS NULL;

-- Tarefa de captura de mídia, na mesma transação do envelope; o download é etapa posterior,
-- fora de transação (ADR-55, ADR-89).
CREATE TABLE core.entrada_captura (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$' AND NOT starts_with(tenant_id, 'quarentena-')),
    id uuid NOT NULL,
    envelope_id uuid NOT NULL,
    posicao integer NOT NULL CHECK (posicao >= 0 AND posicao < 32),
    midia text COLLATE "C" NOT NULL CHECK (midia ~ '^[!-~]+$' AND length(midia) <= 256),
    estado text COLLATE "C" NOT NULL CHECK (estado IN ('pendente')),
    registrada_em timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT entrada_captura_posicao_uq UNIQUE (tenant_id, envelope_id, posicao),
    CONSTRAINT entrada_captura_envelope_fk FOREIGN KEY (tenant_id, envelope_id)
        REFERENCES core.entrada_envelope (tenant_id, id)
);
CREATE INDEX entrada_captura_pendente_idx
    ON core.entrada_captura (tenant_id, envelope_id, posicao)
    WHERE estado = 'pendente';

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
COMMENT ON COLUMN core.entrada_captura.registrada_em IS 'classe:interna';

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
