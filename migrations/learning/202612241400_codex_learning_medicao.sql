-- Fatos de medição do copiloto (contracts/medicao.py; ADR-37, ADR-42, ADR-49, ADR-76).
--
-- Só ids do core, versões, enums, números e instantes: nenhum texto livre nem dado pessoal. A
-- chave (conta, tipo, origem) deduplica a repetição e o grupo é da conversa, fixado no primeiro
-- fato; a chave estrangeira com `grupo` impede fato no outro grupo. As duas tabelas não têm
-- partição temporal. O schema `learning` e os privilégios da aplicação (SELECT e INSERT) são do
-- provisionamento, como no core.

CREATE FUNCTION learning.conta_atual() RETURNS text
LANGUAGE plpgsql
STABLE
SECURITY INVOKER
PARALLEL SAFE
SET search_path = pg_catalog, pg_temp
AS $funcao$
DECLARE
    conta text := current_setting('app.tenant_id');
BEGIN
    IF conta IS NULL OR btrim(conta) = '' THEN
        RAISE EXCEPTION 'consulta sem conta: app.tenant_id não definido na transação'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN conta;
END
$funcao$;

COMMENT ON FUNCTION learning.conta_atual() IS
    'Conta da transação (SET LOCAL app.tenant_id); levanta erro sem conta. Usada pelas políticas.';

CREATE TABLE learning.medicao_conversas (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    conversa uuid NOT NULL,
    grupo text NOT NULL CHECK (grupo IN ('com_sugestao', 'sem_sugestao')),
    PRIMARY KEY (tenant_id, conversa),
    CONSTRAINT medicao_conversas_grupo_uq UNIQUE (tenant_id, conversa, grupo)
);

CREATE TABLE learning.medicao_fatos (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    tipo text NOT NULL CHECK (tipo IN (
        'conversa_atribuida', 'sugestao_elegivel', 'sugestao_exibida', 'sugestao_revisada',
        'intervencao_humana', 'conversa_encerrada'
    )),
    origem uuid NOT NULL,
    esquema smallint NOT NULL CHECK (esquema = 1),
    conversa uuid NOT NULL,
    grupo text NOT NULL,
    configuracao text NOT NULL CHECK (configuracao ~ '^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$'),
    modelo text NOT NULL CHECK (modelo ~ '^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$'),
    prompt text NOT NULL CHECK (prompt ~ '^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$'),
    pack text NOT NULL CHECK (pack ~ '^[a-z][a-z0-9_]{0,39}$'),
    versao_do_pack text NOT NULL CHECK (versao_do_pack ~ '^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$'),
    ocorrido_em timestamptz NOT NULL,
    sugestao uuid,
    uso text CHECK (uso IN ('usada', 'usada_com_mudanca', 'descartada')),
    segundos bigint CHECK (segundos >= 0),
    desfecho text CHECK (desfecho IN ('concluida', 'abandonada')),
    PRIMARY KEY (tenant_id, tipo, origem),
    CONSTRAINT medicao_fatos_grupo_fk FOREIGN KEY (tenant_id, conversa, grupo)
        REFERENCES learning.medicao_conversas (tenant_id, conversa, grupo),
    -- Cada tipo tem só os campos dele. `segundos` nulo na intervenção é tempo não medido.
    CONSTRAINT medicao_fatos_campos CHECK (
        (sugestao IS NOT NULL) = (tipo LIKE 'sugestao\_%')
        AND (uso IS NOT NULL) = (tipo = 'sugestao_revisada')
        AND (segundos IS NULL OR tipo = 'intervencao_humana')
        AND (desfecho IS NOT NULL) = (tipo = 'conversa_encerrada')
    ),
    CONSTRAINT medicao_fatos_vista CHECK (
        grupo = 'com_sugestao' OR tipo NOT IN ('sugestao_exibida', 'sugestao_revisada')
    )
);
CREATE INDEX medicao_fatos_conversa_idx ON learning.medicao_fatos (tenant_id, conversa);
CREATE INDEX medicao_fatos_periodo_idx ON learning.medicao_fatos (tenant_id, ocorrido_em);

-- Classe de dado por coluna (ADR-37), a mesma do contrato.
COMMENT ON COLUMN learning.medicao_conversas.tenant_id IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_conversas.conversa IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_conversas.grupo IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_fatos.tenant_id IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_fatos.tipo IS 'classe:publica';
COMMENT ON COLUMN learning.medicao_fatos.origem IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_fatos.esquema IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_fatos.conversa IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_fatos.grupo IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_fatos.configuracao IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_fatos.modelo IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_fatos.prompt IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_fatos.pack IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_fatos.versao_do_pack IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_fatos.ocorrido_em IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_fatos.sugestao IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_fatos.uso IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_fatos.segundos IS 'classe:interna';
COMMENT ON COLUMN learning.medicao_fatos.desfecho IS 'classe:interna';

ALTER TABLE learning.medicao_conversas ENABLE ROW LEVEL SECURITY;
ALTER TABLE learning.medicao_conversas FORCE ROW LEVEL SECURITY;
CREATE POLICY medicao_conversas_conta ON learning.medicao_conversas
    USING (tenant_id = learning.conta_atual())
    WITH CHECK (tenant_id = learning.conta_atual());

ALTER TABLE learning.medicao_fatos ENABLE ROW LEVEL SECURITY;
ALTER TABLE learning.medicao_fatos FORCE ROW LEVEL SECURITY;
CREATE POLICY medicao_fatos_conta ON learning.medicao_fatos
    USING (tenant_id = learning.conta_atual())
    WITH CHECK (tenant_id = learning.conta_atual());
