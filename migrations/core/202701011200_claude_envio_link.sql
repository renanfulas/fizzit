-- Link de uso único para o detalhe do pedido no canal da equipe (ADR-74, ADR-92).
--
-- Guarda para quem o link foi emitido, o que ele abre, até quando vale e o resumo do segredo. O
-- link em si não é gravado. Chaves e índices começam por tenant_id; RLS forçada (ADR-42, ADR-49).

CREATE TABLE core.envio_link (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$')
        CONSTRAINT envio_link_formato_do_id
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    id uuid NOT NULL,
    pessoa_id uuid NOT NULL,
    loja_id uuid NOT NULL,
    pedido_id text NOT NULL CHECK (pedido_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    resumo bytea NOT NULL CHECK (octet_length(resumo) = 32),
    criado_em timestamptz NOT NULL,
    expira_em timestamptz NOT NULL CHECK (expira_em > criado_em),
    consumido_em timestamptz,
    revogado_em timestamptz,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, loja_id) REFERENCES core.organizacao_loja (tenant_id, id)
);
CREATE INDEX envio_link_pedido_idx ON core.envio_link (tenant_id, pedido_id);

COMMENT ON COLUMN core.envio_link.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.envio_link.id IS 'classe:interna';
COMMENT ON COLUMN core.envio_link.pessoa_id IS 'classe:interna';
COMMENT ON COLUMN core.envio_link.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.envio_link.pedido_id IS 'classe:interna';
COMMENT ON COLUMN core.envio_link.resumo IS 'classe:interna';
COMMENT ON COLUMN core.envio_link.criado_em IS 'classe:interna';
COMMENT ON COLUMN core.envio_link.expira_em IS 'classe:interna';
COMMENT ON COLUMN core.envio_link.consumido_em IS 'classe:interna';
COMMENT ON COLUMN core.envio_link.revogado_em IS 'classe:interna';

ALTER TABLE core.envio_link ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.envio_link FORCE ROW LEVEL SECURITY;
CREATE POLICY envio_link_conta ON core.envio_link
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
