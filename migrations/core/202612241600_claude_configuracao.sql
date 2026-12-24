-- Configuração do copiloto por loja e marca: candidata, verificações, publicação e volta (C1.6;
-- ADR-22, ADR-27, ADR-34, ADR-64).
--
-- Comportamento só vale publicado. A candidata é imutável; evals e simulação dão um veredito cada;
-- a publicação aponta para a candidata aprovada e avança o ponteiro da vigente, tudo na transação
-- do ponto de entrada (ADR-82). A volta publica de novo a candidata antiga, como versão nova.
-- Só dado interno e texto aprovado pela loja: sem cifra. Chaves começam por tenant_id (ADR-49).

CREATE TABLE core.configuracao_candidata (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    id uuid NOT NULL,
    marca_id uuid NOT NULL,
    loja_id uuid NOT NULL,
    -- Identificadores do que a candidata fixa, calculados na aplicação ao registrar.
    modelo text NOT NULL CHECK (modelo ~ '^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$'),
    prompt text NOT NULL CHECK (prompt ~ '^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$'),
    pack text NOT NULL CHECK (pack ~ '^[a-z][a-z0-9_]{0,39}$'),
    versao_do_pack text NOT NULL CHECK (versao_do_pack ~ '^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$'),
    politica text NOT NULL CHECK (politica ~ '^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$'),
    -- `ConfiguracaoDoCopiloto` inteira, validada na escrita e na leitura.
    conteudo jsonb NOT NULL CHECK (jsonb_typeof(conteudo) = 'object'),
    autor_tipo text NOT NULL CHECK (autor_tipo IN ('pessoa', 'rotina')),
    autor_id text NOT NULL CHECK (autor_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    registrada_em timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT configuracao_candidata_escopo_uq UNIQUE (tenant_id, marca_id, loja_id, id),
    FOREIGN KEY (tenant_id, loja_id, marca_id)
        REFERENCES core.organizacao_loja_marca (tenant_id, loja_id, marca_id)
);

-- Um veredito por tipo: reprovada não vira aprovada, registra-se outra candidata.
CREATE TABLE core.configuracao_verificacao (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    candidata_id uuid NOT NULL,
    tipo text NOT NULL CHECK (tipo IN ('evals', 'simulacao')),
    aprovada boolean NOT NULL,
    -- Referência opaca da execução ou da conversa de simulação, nunca o conteúdo.
    evidencia text NOT NULL CHECK (evidencia ~ '^[A-Za-z0-9._:-]{1,128}$'),
    autor_tipo text NOT NULL CHECK (autor_tipo IN ('pessoa', 'rotina')),
    autor_id text NOT NULL CHECK (autor_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    registrada_em timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, candidata_id, tipo),
    FOREIGN KEY (tenant_id, candidata_id)
        REFERENCES core.configuracao_candidata (tenant_id, id)
);

-- Uma linha por versão publicada: é também a trilha de auditoria.
CREATE TABLE core.configuracao_publicacao (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    marca_id uuid NOT NULL,
    loja_id uuid NOT NULL,
    versao bigint NOT NULL CHECK (versao >= 1),
    candidata_id uuid NOT NULL,
    autor_tipo text NOT NULL CHECK (autor_tipo IN ('pessoa', 'rotina')),
    autor_id text NOT NULL CHECK (autor_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    -- Hora da gravação, depois da trava: segue a ordem das versões.
    publicada_em timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- Versão cujo conteúdo voltou a valer; nula numa publicação nova.
    restaura bigint CHECK (restaura >= 1 AND restaura < versao),
    PRIMARY KEY (tenant_id, marca_id, loja_id, versao),
    FOREIGN KEY (tenant_id, marca_id, loja_id, candidata_id)
        REFERENCES core.configuracao_candidata (tenant_id, marca_id, loja_id, id)
);

-- Ponteiro da versão vigente. A linha é a trava: publicações do mesmo escopo se enfileiram nela.
CREATE TABLE core.configuracao_vigente (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    marca_id uuid NOT NULL,
    loja_id uuid NOT NULL,
    versao bigint NOT NULL,
    PRIMARY KEY (tenant_id, marca_id, loja_id),
    -- Conferida na confirmação: o ponteiro avança antes de a versão ser gravada.
    FOREIGN KEY (tenant_id, marca_id, loja_id, versao)
        REFERENCES core.configuracao_publicacao (tenant_id, marca_id, loja_id, versao)
        DEFERRABLE INITIALLY DEFERRED
);

CREATE FUNCTION core.configuracao_imutavel() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'configuração registrada não se altera nem se apaga';
END;
$$;
CREATE TRIGGER configuracao_candidata_imutavel
    BEFORE UPDATE OR DELETE ON core.configuracao_candidata
    FOR EACH ROW EXECUTE FUNCTION core.configuracao_imutavel();
CREATE TRIGGER configuracao_verificacao_imutavel
    BEFORE UPDATE OR DELETE ON core.configuracao_verificacao
    FOR EACH ROW EXECUTE FUNCTION core.configuracao_imutavel();
CREATE TRIGGER configuracao_publicacao_imutavel
    BEFORE UPDATE OR DELETE ON core.configuracao_publicacao
    FOR EACH ROW EXECUTE FUNCTION core.configuracao_imutavel();

-- O ponteiro só anda para a frente, uma versão por vez: voltar é publicar de novo, com trilha.
CREATE FUNCTION core.configuracao_ponteiro_avanca() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' OR NEW.versao <> OLD.versao + 1
        OR (NEW.tenant_id, NEW.marca_id, NEW.loja_id)
            IS DISTINCT FROM (OLD.tenant_id, OLD.marca_id, OLD.loja_id) THEN
        RAISE EXCEPTION 'o ponteiro da configuração vigente só avança uma versão';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER configuracao_vigente_avanca
    BEFORE UPDATE OR DELETE ON core.configuracao_vigente
    FOR EACH ROW EXECUTE FUNCTION core.configuracao_ponteiro_avanca();

-- Segunda barreira: nem SQL direto publica candidata sem evals e simulação aprovadas (ADR-22).
CREATE FUNCTION core.configuracao_exige_aprovacao() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    IF (SELECT count(*) FROM core.configuracao_verificacao v
        WHERE v.tenant_id = NEW.tenant_id AND v.candidata_id = NEW.candidata_id
          AND v.aprovada) <> 2 THEN
        RAISE EXCEPTION 'candidata sem evals e simulação aprovadas não se publica';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER configuracao_publicacao_aprovada
    BEFORE INSERT ON core.configuracao_publicacao
    FOR EACH ROW EXECUTE FUNCTION core.configuracao_exige_aprovacao();

COMMENT ON COLUMN core.configuracao_candidata.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_candidata.id IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_candidata.marca_id IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_candidata.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_candidata.modelo IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_candidata.prompt IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_candidata.pack IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_candidata.versao_do_pack IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_candidata.politica IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_candidata.conteudo IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_candidata.autor_tipo IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_candidata.autor_id IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_candidata.registrada_em IS 'classe:interna';

ALTER TABLE core.configuracao_candidata ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.configuracao_candidata FORCE ROW LEVEL SECURITY;
CREATE POLICY configuracao_candidata_conta ON core.configuracao_candidata
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

COMMENT ON COLUMN core.configuracao_verificacao.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_verificacao.candidata_id IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_verificacao.tipo IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_verificacao.aprovada IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_verificacao.evidencia IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_verificacao.autor_tipo IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_verificacao.autor_id IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_verificacao.registrada_em IS 'classe:interna';

ALTER TABLE core.configuracao_verificacao ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.configuracao_verificacao FORCE ROW LEVEL SECURITY;
CREATE POLICY configuracao_verificacao_conta ON core.configuracao_verificacao
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

COMMENT ON COLUMN core.configuracao_publicacao.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_publicacao.marca_id IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_publicacao.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_publicacao.versao IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_publicacao.candidata_id IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_publicacao.autor_tipo IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_publicacao.autor_id IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_publicacao.publicada_em IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_publicacao.restaura IS 'classe:interna';

ALTER TABLE core.configuracao_publicacao ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.configuracao_publicacao FORCE ROW LEVEL SECURITY;
CREATE POLICY configuracao_publicacao_conta ON core.configuracao_publicacao
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

COMMENT ON COLUMN core.configuracao_vigente.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_vigente.marca_id IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_vigente.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.configuracao_vigente.versao IS 'classe:interna';

ALTER TABLE core.configuracao_vigente ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.configuracao_vigente FORCE ROW LEVEL SECURITY;
CREATE POLICY configuracao_vigente_conta ON core.configuracao_vigente
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
