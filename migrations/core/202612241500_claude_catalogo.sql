-- Catálogo publicado por loja e marca, com versão, autor e volta (ADR-19, ADR-64, ADR-120).
--
-- Cada publicação grava uma versão inteira, imutável, e avança o ponteiro da vigente, tudo na
-- transação do ponto de entrada (ADR-80, ADR-82). Preço e disponibilidade ficam na mesma linha.
-- Quantidade e reserva são de `recursos`, não daqui. Só dado público e interno: sem cifra.
-- Chaves e índices começam por tenant_id; RLS forçada com política por conta (ADR-42, ADR-49).

-- Uma linha por versão publicada: é também a trilha de auditoria.
CREATE TABLE core.catalogo_publicacao (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    marca_id uuid NOT NULL,
    loja_id uuid NOT NULL,
    versao bigint NOT NULL CHECK (versao >= 1),
    itens integer NOT NULL CHECK (itens BETWEEN 1 AND 5000),
    autor_tipo text NOT NULL CHECK (autor_tipo IN ('pessoa', 'rotina')),
    autor_id text NOT NULL CHECK (autor_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    -- Hora da gravação, depois da trava: segue a ordem das versões.
    publicado_em timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- Versão cujo conteúdo voltou a valer; nula numa carga nova.
    restaura bigint CHECK (restaura >= 1 AND restaura < versao),
    PRIMARY KEY (tenant_id, marca_id, loja_id, versao),
    FOREIGN KEY (tenant_id, loja_id, marca_id)
        REFERENCES core.organizacao_loja_marca (tenant_id, loja_id, marca_id)
);

-- Ponteiro da versão vigente. A linha é a trava: publicações do mesmo escopo se enfileiram nela.
CREATE TABLE core.catalogo_vigente (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    marca_id uuid NOT NULL,
    loja_id uuid NOT NULL,
    versao bigint NOT NULL,
    PRIMARY KEY (tenant_id, marca_id, loja_id),
    -- Conferida na confirmação: o ponteiro avança antes de a versão ser gravada.
    FOREIGN KEY (tenant_id, marca_id, loja_id, versao)
        REFERENCES core.catalogo_publicacao (tenant_id, marca_id, loja_id, versao)
        DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE core.catalogo_item (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    marca_id uuid NOT NULL,
    loja_id uuid NOT NULL,
    versao bigint NOT NULL,
    -- Código do item na origem: único na versão, não na conta.
    item_id text NOT NULL CHECK (item_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    -- Posição na listagem, calculada na publicação; o cursor da página aponta para ela.
    ordem integer NOT NULL CHECK (ordem >= 1),
    nome text NOT NULL CHECK (char_length(nome) BETWEEN 1 AND 120),
    centavos bigint NOT NULL CHECK (centavos > 0),
    moeda text NOT NULL CHECK (moeda ~ '^[A-Z]{3}$'),
    disponibilidade text NOT NULL CHECK (disponibilidade IN ('disponivel', 'esgotado')),
    grupo text CHECK (char_length(grupo) BETWEEN 1 AND 120),
    variacao text CHECK (char_length(variacao) BETWEEN 1 AND 120),
    categoria text CHECK (char_length(categoria) BETWEEN 1 AND 120),
    descricao text CHECK (char_length(descricao) BETWEEN 1 AND 500),
    -- Formas de comparação (`contracts.catalogo.chave_de_texto`), calculadas na aplicação.
    busca_chave text NOT NULL,
    grupo_chave text,
    categoria_chave text,
    PRIMARY KEY (tenant_id, marca_id, loja_id, versao, item_id),
    CONSTRAINT catalogo_item_ordem_uq UNIQUE (tenant_id, marca_id, loja_id, versao, ordem),
    CONSTRAINT catalogo_item_grupo_par CHECK ((grupo IS NULL) = (variacao IS NULL)),
    CONSTRAINT catalogo_item_grupo_chave_par CHECK ((grupo IS NULL) = (grupo_chave IS NULL)),
    CONSTRAINT catalogo_item_categoria_chave_par
        CHECK ((categoria IS NULL) = (categoria_chave IS NULL)),
    FOREIGN KEY (tenant_id, marca_id, loja_id, versao)
        REFERENCES core.catalogo_publicacao (tenant_id, marca_id, loja_id, versao)
);

-- Versão publicada não se altera: a volta republica o conteúdo antigo como versão nova. Apagar
-- continua possível para retenção e exclusão de conta, menos a versão vigente (chave estrangeira).
CREATE FUNCTION core.catalogo_versao_imutavel() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'versão publicada do catálogo não se altera';
END;
$$;
CREATE TRIGGER catalogo_publicacao_imutavel
    BEFORE UPDATE ON core.catalogo_publicacao
    FOR EACH ROW EXECUTE FUNCTION core.catalogo_versao_imutavel();
CREATE TRIGGER catalogo_item_imutavel
    BEFORE UPDATE ON core.catalogo_item
    FOR EACH ROW EXECUTE FUNCTION core.catalogo_versao_imutavel();

COMMENT ON COLUMN core.catalogo_publicacao.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_publicacao.marca_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_publicacao.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_publicacao.versao IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_publicacao.itens IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_publicacao.autor_tipo IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_publicacao.autor_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_publicacao.publicado_em IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_publicacao.restaura IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_vigente.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_vigente.marca_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_vigente.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_vigente.versao IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_item.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_item.marca_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_item.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_item.versao IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_item.item_id IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_item.ordem IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_item.nome IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_item.centavos IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_item.moeda IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_item.disponibilidade IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_item.grupo IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_item.variacao IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_item.categoria IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_item.descricao IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_item.busca_chave IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_item.grupo_chave IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_item.categoria_chave IS 'classe:publica';

ALTER TABLE core.catalogo_publicacao ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.catalogo_publicacao FORCE ROW LEVEL SECURITY;
CREATE POLICY catalogo_publicacao_conta ON core.catalogo_publicacao
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.catalogo_vigente ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.catalogo_vigente FORCE ROW LEVEL SECURITY;
CREATE POLICY catalogo_vigente_conta ON core.catalogo_vigente
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.catalogo_item ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.catalogo_item FORCE ROW LEVEL SECURITY;
CREATE POLICY catalogo_item_conta ON core.catalogo_item
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
