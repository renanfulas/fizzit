-- Autorização mínima: crachás e auditoria de acesso sensível (ADR-21, ADR-47, ADR-74).
--
-- Crachá é papel mais escopo (conta, empresa, marca, loja), herdado para baixo. Só os quatro
-- papéis da matriz mínima são gravados: crachás da agência e participação no canal da equipe são
-- derivados em tempo de consulta e não têm coluna nem valor aceito aqui (ADR-47). A auditoria
-- guarda só ids e categorias, nunca o dado acessado (ADR-21).

CREATE TABLE core.autorizacao_cracha (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    id uuid NOT NULL,
    pessoa_id uuid NOT NULL,
    papel text NOT NULL CHECK (papel IN ('titular', 'gerente', 'atendente', 'bot')),
    escopo_tipo text NOT NULL CHECK (escopo_tipo IN ('conta', 'empresa', 'marca', 'loja')),
    empresa_id uuid,
    marca_id uuid,
    loja_id uuid,
    concedido_em timestamptz NOT NULL DEFAULT now(),
    revogado_em timestamptz,
    PRIMARY KEY (tenant_id, id),
    -- O escopo aponta para o dono do tipo e para mais nada.
    CHECK (
        (escopo_tipo = 'conta' AND num_nonnulls(empresa_id, marca_id, loja_id) = 0)
        OR (escopo_tipo = 'empresa' AND empresa_id IS NOT NULL
            AND num_nonnulls(marca_id, loja_id) = 0)
        OR (escopo_tipo = 'marca' AND marca_id IS NOT NULL
            AND num_nonnulls(empresa_id, loja_id) = 0)
        OR (escopo_tipo = 'loja' AND loja_id IS NOT NULL
            AND num_nonnulls(empresa_id, marca_id) = 0)
    ),
    -- Titular vale para a conta inteira (ações não delegáveis); o bot é sempre de uma loja.
    CHECK (papel <> 'titular' OR escopo_tipo = 'conta'),
    CHECK (papel <> 'bot' OR escopo_tipo = 'loja'),
    FOREIGN KEY (tenant_id, empresa_id) REFERENCES core.organizacao_empresa (tenant_id, id),
    FOREIGN KEY (tenant_id, marca_id) REFERENCES core.organizacao_marca (tenant_id, id),
    FOREIGN KEY (tenant_id, loja_id) REFERENCES core.organizacao_loja (tenant_id, id)
);
CREATE INDEX autorizacao_cracha_pessoa_idx ON core.autorizacao_cracha (tenant_id, pessoa_id);

CREATE TABLE core.autorizacao_auditoria (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    id uuid NOT NULL,
    em timestamptz NOT NULL DEFAULT now(),
    pessoa_id uuid NOT NULL,
    acao text NOT NULL,
    escopo_tipo text NOT NULL CHECK (escopo_tipo IN ('conta', 'empresa', 'marca', 'loja')),
    escopo_id uuid,
    -- Id interno do objeto acessado (conversa, pedido); nunca o conteúdo.
    objeto_id uuid,
    permitido boolean NOT NULL,
    PRIMARY KEY (tenant_id, id)
);
CREATE INDEX autorizacao_auditoria_pessoa_idx
    ON core.autorizacao_auditoria (tenant_id, pessoa_id, em);

-- Só acrescenta: a política por conta é única (ADR-42), então a imutabilidade vem do gatilho.
CREATE FUNCTION core.autorizacao_auditoria_imutavel() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'auditoria de acesso não se altera nem se apaga';
END;
$$;
CREATE TRIGGER autorizacao_auditoria_imutavel
    BEFORE UPDATE OR DELETE ON core.autorizacao_auditoria
    FOR EACH ROW EXECUTE FUNCTION core.autorizacao_auditoria_imutavel();

COMMENT ON COLUMN core.autorizacao_cracha.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_cracha.id IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_cracha.pessoa_id IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_cracha.papel IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_cracha.escopo_tipo IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_cracha.empresa_id IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_cracha.marca_id IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_cracha.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_cracha.concedido_em IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_cracha.revogado_em IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_auditoria.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_auditoria.id IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_auditoria.em IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_auditoria.pessoa_id IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_auditoria.acao IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_auditoria.escopo_tipo IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_auditoria.escopo_id IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_auditoria.objeto_id IS 'classe:interna';
COMMENT ON COLUMN core.autorizacao_auditoria.permitido IS 'classe:interna';

ALTER TABLE core.autorizacao_cracha ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.autorizacao_cracha FORCE ROW LEVEL SECURITY;
CREATE POLICY autorizacao_cracha_conta ON core.autorizacao_cracha
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.autorizacao_auditoria ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.autorizacao_auditoria FORCE ROW LEVEL SECURITY;
CREATE POLICY autorizacao_auditoria_conta ON core.autorizacao_auditoria
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
