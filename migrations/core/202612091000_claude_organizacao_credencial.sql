-- Credenciais no escopo dono: empresa, marca ou loja, nunca a conta inteira (ADR-45, ADR-72).
--
-- Credencial de pagamento, canal ou entrega pertence a exatamente um dono (CHECK com
-- num_nonnulls). O segredo só entra cifrado com a chave da conta (`bytea`, classe `sensivel`,
-- ADR-11, ADR-37): a aplicação cifra antes de mandar ao banco, ligando o cifrado a tipo, escopo e
-- dono pelo dado associado; nenhum parâmetro de SQL leva o segredo em claro. Uma credencial vigente
-- por (conta, tipo, dono): guardar de novo substitui o cifrado. Chave (tenant_id, id) com UUIDv7,
-- FKs compostas e índices começando por tenant_id (ADR-18, ADR-49); RLS forçada (ADR-42, ADR-94).

CREATE TABLE core.organizacao_credencial (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    id uuid NOT NULL,
    tipo text NOT NULL CHECK (tipo IN ('pagamento', 'canal', 'entrega')),
    empresa_id uuid,
    marca_id uuid,
    loja_id uuid,
    -- versão (1) + nonce (12) + etiqueta (16): menos que isso não é cifrado de `core/base`.
    segredo_cifrado bytea NOT NULL CHECK (octet_length(segredo_cifrado) >= 29),
    atualizada_em timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT organizacao_credencial_um_dono CHECK (num_nonnulls(empresa_id, marca_id, loja_id) = 1),
    FOREIGN KEY (tenant_id, empresa_id) REFERENCES core.organizacao_empresa (tenant_id, id),
    FOREIGN KEY (tenant_id, marca_id) REFERENCES core.organizacao_marca (tenant_id, id),
    FOREIGN KEY (tenant_id, loja_id) REFERENCES core.organizacao_loja (tenant_id, id)
);

-- Uma vigente por (conta, tipo, dono); os índices também servem às FKs e à resolução.
CREATE UNIQUE INDEX organizacao_credencial_empresa_uq
    ON core.organizacao_credencial (tenant_id, tipo, empresa_id) WHERE empresa_id IS NOT NULL;
CREATE UNIQUE INDEX organizacao_credencial_marca_uq
    ON core.organizacao_credencial (tenant_id, tipo, marca_id) WHERE marca_id IS NOT NULL;
CREATE UNIQUE INDEX organizacao_credencial_loja_uq
    ON core.organizacao_credencial (tenant_id, tipo, loja_id) WHERE loja_id IS NOT NULL;
CREATE INDEX organizacao_credencial_empresa_idx
    ON core.organizacao_credencial (tenant_id, empresa_id) WHERE empresa_id IS NOT NULL;
CREATE INDEX organizacao_credencial_marca_idx
    ON core.organizacao_credencial (tenant_id, marca_id) WHERE marca_id IS NOT NULL;
CREATE INDEX organizacao_credencial_loja_idx
    ON core.organizacao_credencial (tenant_id, loja_id) WHERE loja_id IS NOT NULL;

-- Classe de dado por coluna (ADR-37, ADR-94).
COMMENT ON COLUMN core.organizacao_credencial.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_credencial.id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_credencial.tipo IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_credencial.empresa_id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_credencial.marca_id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_credencial.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_credencial.segredo_cifrado IS 'classe:sensivel';
COMMENT ON COLUMN core.organizacao_credencial.atualizada_em IS 'classe:interna';

ALTER TABLE core.organizacao_credencial ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.organizacao_credencial FORCE ROW LEVEL SECURITY;
CREATE POLICY organizacao_credencial_conta ON core.organizacao_credencial
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
