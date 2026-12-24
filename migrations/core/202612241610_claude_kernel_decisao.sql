-- Registro de decisão do copiloto (C1.6; ADR-34, ADR-39).
--
-- Uma linha por turno. O que o cliente disse e o que o modelo propôs ficam só em `conteudo`, cifrado
-- com a chave da conta. A linha aponta para a versão publicada da configuração, que diz modelo,
-- prompt, pack e política. `expira_em` vem da retenção dessa versão e não tem valor padrão.

CREATE TABLE core.kernel_decisao (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    turno_id uuid NOT NULL,
    conversa_id uuid NOT NULL,
    marca_id uuid NOT NULL,
    loja_id uuid NOT NULL,
    configuracao_versao bigint NOT NULL,
    conteudo bytea NOT NULL,
    registrada_em timestamptz NOT NULL,
    expira_em timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, turno_id),
    CONSTRAINT kernel_decisao_prazo CHECK (expira_em > registrada_em),
    -- Sem versão publicada não há decisão a registrar.
    FOREIGN KEY (tenant_id, marca_id, loja_id, configuracao_versao)
        REFERENCES core.configuracao_publicacao (tenant_id, marca_id, loja_id, versao)
);
CREATE INDEX kernel_decisao_expira_idx ON core.kernel_decisao (tenant_id, expira_em);

CREATE FUNCTION core.kernel_decisao_imutavel() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'registro de decisão não se altera';
END;
$$;
CREATE TRIGGER kernel_decisao_imutavel
    BEFORE UPDATE ON core.kernel_decisao
    FOR EACH ROW EXECUTE FUNCTION core.kernel_decisao_imutavel();

COMMENT ON COLUMN core.kernel_decisao.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_decisao.turno_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_decisao.conversa_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_decisao.marca_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_decisao.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_decisao.configuracao_versao IS 'classe:interna';
COMMENT ON COLUMN core.kernel_decisao.conteudo IS 'classe:pessoal';
COMMENT ON COLUMN core.kernel_decisao.registrada_em IS 'classe:interna';
COMMENT ON COLUMN core.kernel_decisao.expira_em IS 'classe:interna';

ALTER TABLE core.kernel_decisao ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.kernel_decisao FORCE ROW LEVEL SECURITY;
CREATE POLICY kernel_decisao_conta ON core.kernel_decisao
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
