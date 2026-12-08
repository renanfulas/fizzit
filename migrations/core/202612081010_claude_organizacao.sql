-- Organização da conta: empresa, marca, loja, local de estoque e as relações (ADR-19).
--
-- A conta não é tabela no core: o diretório de contas é do plano de controle (ADR-81); aqui só
-- `tenant_id`. Chave (tenant_id, id) com UUIDv7 gerado pela aplicação, FKs compostas e índices
-- começando por tenant_id (ADR-18, ADR-49). RLS forçada com política por conta (ADR-42, ADR-94).
-- Só colunas públicas e internas; CNPJ e dado pessoal entram na C0.4b, com cifra (ADR-37).

CREATE TABLE core.organizacao_empresa (
    tenant_id text NOT NULL,
    id uuid NOT NULL,
    nome text NOT NULL CHECK (btrim(nome) <> ''),
    PRIMARY KEY (tenant_id, id)
);

CREATE TABLE core.organizacao_marca (
    tenant_id text NOT NULL,
    id uuid NOT NULL,
    nome text NOT NULL CHECK (btrim(nome) <> ''),
    PRIMARY KEY (tenant_id, id)
);

CREATE TABLE core.organizacao_loja (
    tenant_id text NOT NULL,
    id uuid NOT NULL,
    empresa_id uuid NOT NULL,
    nome text NOT NULL CHECK (btrim(nome) <> ''),
    -- Nome IANA; a aplicação confere com zoneinfo antes de gravar.
    fuso text NOT NULL CHECK (fuso ~ '^[A-Za-z_]+(/[A-Za-z0-9_+-]+)*$'),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, empresa_id) REFERENCES core.organizacao_empresa (tenant_id, id)
);
CREATE INDEX organizacao_loja_empresa_idx ON core.organizacao_loja (tenant_id, empresa_id);

CREATE TABLE core.organizacao_local_estoque (
    tenant_id text NOT NULL,
    id uuid NOT NULL,
    nome text NOT NULL CHECK (btrim(nome) <> ''),
    PRIMARY KEY (tenant_id, id)
);

-- Relação loja-marca: uma loja opera várias marcas e uma marca pode estar em várias lojas.
CREATE TABLE core.organizacao_loja_marca (
    tenant_id text NOT NULL,
    loja_id uuid NOT NULL,
    marca_id uuid NOT NULL,
    PRIMARY KEY (tenant_id, loja_id, marca_id),
    FOREIGN KEY (tenant_id, loja_id) REFERENCES core.organizacao_loja (tenant_id, id),
    FOREIGN KEY (tenant_id, marca_id) REFERENCES core.organizacao_marca (tenant_id, id)
);
CREATE INDEX organizacao_loja_marca_marca_idx ON core.organizacao_loja_marca (tenant_id, marca_id);

-- Relação local de estoque-loja: um local pode abastecer várias lojas e uma loja usar vários locais.
CREATE TABLE core.organizacao_local_estoque_loja (
    tenant_id text NOT NULL,
    local_estoque_id uuid NOT NULL,
    loja_id uuid NOT NULL,
    PRIMARY KEY (tenant_id, local_estoque_id, loja_id),
    FOREIGN KEY (tenant_id, local_estoque_id)
        REFERENCES core.organizacao_local_estoque (tenant_id, id),
    FOREIGN KEY (tenant_id, loja_id) REFERENCES core.organizacao_loja (tenant_id, id)
);
CREATE INDEX organizacao_local_estoque_loja_loja_idx
    ON core.organizacao_local_estoque_loja (tenant_id, loja_id);

-- Classe de dado por coluna (ADR-37, ADR-94).
COMMENT ON COLUMN core.organizacao_empresa.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_empresa.id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_empresa.nome IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_marca.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_marca.id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_marca.nome IS 'classe:publica';
COMMENT ON COLUMN core.organizacao_loja.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_loja.id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_loja.empresa_id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_loja.nome IS 'classe:publica';
COMMENT ON COLUMN core.organizacao_loja.fuso IS 'classe:publica';
COMMENT ON COLUMN core.organizacao_local_estoque.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_local_estoque.id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_local_estoque.nome IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_loja_marca.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_loja_marca.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_loja_marca.marca_id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_local_estoque_loja.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_local_estoque_loja.local_estoque_id IS 'classe:interna';
COMMENT ON COLUMN core.organizacao_local_estoque_loja.loja_id IS 'classe:interna';

-- RLS forçada e uma política por conta em cada tabela (ADR-18, ADR-42). A mesma expressão vale
-- para leitura (USING) e escrita (WITH CHECK): linha de outra conta não aparece nem entra.
ALTER TABLE core.organizacao_empresa ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.organizacao_empresa FORCE ROW LEVEL SECURITY;
CREATE POLICY organizacao_empresa_conta ON core.organizacao_empresa
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.organizacao_marca ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.organizacao_marca FORCE ROW LEVEL SECURITY;
CREATE POLICY organizacao_marca_conta ON core.organizacao_marca
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.organizacao_loja ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.organizacao_loja FORCE ROW LEVEL SECURITY;
CREATE POLICY organizacao_loja_conta ON core.organizacao_loja
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.organizacao_local_estoque ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.organizacao_local_estoque FORCE ROW LEVEL SECURITY;
CREATE POLICY organizacao_local_estoque_conta ON core.organizacao_local_estoque
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.organizacao_loja_marca ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.organizacao_loja_marca FORCE ROW LEVEL SECURITY;
CREATE POLICY organizacao_loja_marca_conta ON core.organizacao_loja_marca
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.organizacao_local_estoque_loja ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.organizacao_local_estoque_loja FORCE ROW LEVEL SECURITY;
CREATE POLICY organizacao_local_estoque_loja_conta ON core.organizacao_local_estoque_loja
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
