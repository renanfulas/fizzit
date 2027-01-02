-- Pausa e volta de item pela equipe (ADR-128, ADR-143, ADR-144).
--
-- A pausa fica à parte do catálogo publicado, que é imutável: publicar ou voltar versão não a
-- toca. A lista mostrada é gravada antes de qualquer efeito, e o recibo, uma vez por lista. Só
-- dado público e interno: pessoa é o id do cadastro e a chave é um id nosso, nunca telefone nem
-- WAMID (ADR-98). Chaves começam por tenant_id; RLS forçada com política por conta (ADR-42).

-- Versão das pausas e numeração das listas de cada escopo.
CREATE TABLE core.catalogo_pausa_escopo (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    marca_id uuid NOT NULL,
    loja_id uuid NOT NULL,
    versao bigint NOT NULL DEFAULT 0 CHECK (versao >= 0),
    ultima_lista bigint NOT NULL DEFAULT 0 CHECK (ultima_lista >= 0),
    PRIMARY KEY (tenant_id, marca_id, loja_id),
    FOREIGN KEY (tenant_id, loja_id, marca_id)
        REFERENCES core.organizacao_loja_marca (tenant_id, loja_id, marca_id)
);

-- O que está pausado agora, com os textos de quando foi pausado.
CREATE TABLE core.catalogo_pausa (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    marca_id uuid NOT NULL,
    loja_id uuid NOT NULL,
    item_id text NOT NULL CHECK (item_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    nome text NOT NULL CHECK (char_length(nome) BETWEEN 1 AND 120),
    grupo text CHECK (char_length(grupo) BETWEEN 1 AND 120),
    variacao text CHECK (char_length(variacao) BETWEEN 1 AND 120),
    pausado_por uuid NOT NULL,
    pausado_em timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, marca_id, loja_id, item_id),
    FOREIGN KEY (tenant_id, marca_id, loja_id)
        REFERENCES core.catalogo_pausa_escopo (tenant_id, marca_id, loja_id)
);

-- A lista que a pessoa vê e confirma. Só o registro do envio muda depois de gravada.
CREATE TABLE core.catalogo_pausa_lista (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    marca_id uuid NOT NULL,
    loja_id uuid NOT NULL,
    revisao bigint NOT NULL CHECK (revisao >= 1),
    chave text NOT NULL CHECK (chave ~ '^[A-Za-z0-9._:-]{1,128}$'),
    pessoa_id uuid NOT NULL,
    acao text NOT NULL CHECK (acao IN ('pausar', 'voltar')),
    itens jsonb NOT NULL CHECK (jsonb_typeof(itens) = 'array'),
    apps jsonb NOT NULL CHECK (jsonb_typeof(apps) = 'array'),
    versao_esperada bigint NOT NULL CHECK (versao_esperada >= 0),
    criada_em timestamptz NOT NULL,
    valida_ate timestamptz NOT NULL CHECK (valida_ate > criada_em),
    -- Operação da outbox que levou a lista à pessoa, e quando o core a soube efetivada.
    envio_operacao uuid,
    enviada_em timestamptz,
    PRIMARY KEY (tenant_id, marca_id, loja_id, revisao),
    CONSTRAINT catalogo_pausa_lista_chave_uq UNIQUE (tenant_id, chave),
    CONSTRAINT catalogo_pausa_lista_envio_par
        CHECK ((envio_operacao IS NULL) = (enviada_em IS NULL)),
    FOREIGN KEY (tenant_id, marca_id, loja_id)
        REFERENCES core.catalogo_pausa_escopo (tenant_id, marca_id, loja_id)
);
CREATE INDEX catalogo_pausa_lista_pessoa_idx
    ON core.catalogo_pausa_lista (tenant_id, pessoa_id, marca_id, loja_id, revisao);

-- O que uma confirmação fez. A chave primária é o que impede aplicar a lista duas vezes.
CREATE TABLE core.catalogo_pausa_recibo (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    marca_id uuid NOT NULL,
    loja_id uuid NOT NULL,
    revisao bigint NOT NULL,
    via text NOT NULL CHECK (via IN ('botao', 'sim')),
    versao bigint NOT NULL CHECK (versao >= 1),
    aplicado_em timestamptz NOT NULL,
    -- Desempata recibos da mesma hora: o último é o de maior ordem.
    ordem bigint GENERATED ALWAYS AS IDENTITY,
    PRIMARY KEY (tenant_id, marca_id, loja_id, revisao),
    FOREIGN KEY (tenant_id, marca_id, loja_id, revisao)
        REFERENCES core.catalogo_pausa_lista (tenant_id, marca_id, loja_id, revisao)
);

-- Apagar continua possível, para retenção e exclusão de conta.
CREATE FUNCTION core.catalogo_pausa_imutavel() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'lista e recibo de pausa não se alteram';
END;
$$;
CREATE TRIGGER catalogo_pausa_lista_imutavel
    BEFORE UPDATE OF tenant_id, marca_id, loja_id, revisao, chave, pessoa_id, acao, itens, apps,
        versao_esperada, criada_em, valida_ate ON core.catalogo_pausa_lista
    FOR EACH ROW EXECUTE FUNCTION core.catalogo_pausa_imutavel();
CREATE TRIGGER catalogo_pausa_recibo_imutavel
    BEFORE UPDATE ON core.catalogo_pausa_recibo
    FOR EACH ROW EXECUTE FUNCTION core.catalogo_pausa_imutavel();

COMMENT ON COLUMN core.catalogo_pausa_escopo.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_escopo.marca_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_escopo.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_escopo.versao IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_escopo.ultima_lista IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa.marca_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa.item_id IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_pausa.nome IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_pausa.grupo IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_pausa.variacao IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_pausa.pausado_por IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa.pausado_em IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_lista.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_lista.marca_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_lista.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_lista.revisao IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_lista.chave IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_lista.pessoa_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_lista.acao IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_lista.itens IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_pausa_lista.apps IS 'classe:publica';
COMMENT ON COLUMN core.catalogo_pausa_lista.versao_esperada IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_lista.criada_em IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_lista.valida_ate IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_lista.envio_operacao IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_lista.enviada_em IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_recibo.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_recibo.marca_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_recibo.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_recibo.revisao IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_recibo.via IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_recibo.versao IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_recibo.aplicado_em IS 'classe:interna';
COMMENT ON COLUMN core.catalogo_pausa_recibo.ordem IS 'classe:interna';

ALTER TABLE core.catalogo_pausa_escopo ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.catalogo_pausa_escopo FORCE ROW LEVEL SECURITY;
CREATE POLICY catalogo_pausa_escopo_conta ON core.catalogo_pausa_escopo
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.catalogo_pausa ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.catalogo_pausa FORCE ROW LEVEL SECURITY;
CREATE POLICY catalogo_pausa_conta ON core.catalogo_pausa
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.catalogo_pausa_lista ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.catalogo_pausa_lista FORCE ROW LEVEL SECURITY;
CREATE POLICY catalogo_pausa_lista_conta ON core.catalogo_pausa_lista
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.catalogo_pausa_recibo ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.catalogo_pausa_recibo FORCE ROW LEVEL SECURITY;
CREATE POLICY catalogo_pausa_recibo_conta ON core.catalogo_pausa_recibo
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
