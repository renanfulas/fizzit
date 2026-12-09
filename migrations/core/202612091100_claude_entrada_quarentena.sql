-- Admissão pré-conta e quarentena cifrada da célula (ADR-49, ADR-57, ADR-71, ADR-78).
--
-- A quarentena fica no schema `core`, sob a pseudo-conta reservada `quarentena-<celula>`, para
-- seguir a RLS por conta sem exceção: nenhuma rota leva a ela (o diretório recusa vincular conta
-- com o prefixo `quarentena-`) e as tabelas abaixo recusam o prefixo trocado nos dois sentidos.
-- O conteúdo só entra cifrado com a chave dedicada da quarentena (`conteudo_cifrado`); origem e id
-- do evento ficam em claro para backlog, deduplicação e reprocesso. O descarte deixa registro sem
-- conteúdo. Chave (tenant_id, id) com UUIDv7, índices começando por tenant_id e RLS forçada com a
-- política de `core/base` (ADR-18, ADR-42, ADR-94). Origem e id do evento com `COLLATE "C"`,
-- como no diretório de rotas: a igualdade já seria exata com qualquer colação determinística (a do
-- banco é); o "C" fixa ainda a ordem byte a byte nos índices, sem depender da colação do banco.
-- `resumo` é o SHA-256 do corpo como recebido: só para notar o mesmo (namespace, id_evento) com
-- conteúdo diferente (alerta `colisao`). Classe pessoal: resumo sem chave de um texto curto pode
-- ser confirmado por tentativa.

-- Deduplicação durável da admissão na conta: namespace autenticado e id do evento (ADR-71).
CREATE TABLE core.entrada_evento (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$' AND NOT starts_with(tenant_id, 'quarentena-')),
    id uuid NOT NULL,
    namespace text COLLATE "C" NOT NULL CHECK (namespace ~ '^[A-Za-z0-9._:-]{1,128}$'),
    conexao text COLLATE "C" NOT NULL CHECK (conexao ~ '^[!-~]+$' AND length(conexao) <= 256),
    id_evento text COLLATE "C" NOT NULL
        CHECK (id_evento ~ '^[!-~]+$' AND length(id_evento) <= 256),
    resumo bytea NOT NULL CHECK (octet_length(resumo) = 32),
    recebido_em timestamptz NOT NULL,
    admitido_em timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT entrada_evento_dedup_uq UNIQUE (tenant_id, namespace, id_evento)
);

-- Quarentena: só na pseudo-conta reservada, só cifrado, com prazo.
CREATE TABLE core.entrada_quarentena (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$' AND starts_with(tenant_id, 'quarentena-')),
    id uuid NOT NULL,
    namespace text COLLATE "C" NOT NULL CHECK (namespace ~ '^[A-Za-z0-9._:-]{1,128}$'),
    conexao text COLLATE "C" NOT NULL CHECK (conexao ~ '^[!-~]+$' AND length(conexao) <= 256),
    id_evento text COLLATE "C" NOT NULL
        CHECK (id_evento ~ '^[!-~]+$' AND length(id_evento) <= 256),
    conteudo_cifrado bytea NOT NULL CHECK (octet_length(conteudo_cifrado) > 0),
    resumo bytea NOT NULL CHECK (octet_length(resumo) = 32),
    recebido_em timestamptz NOT NULL,
    expira_em timestamptz NOT NULL CHECK (expira_em > recebido_em),
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT entrada_quarentena_dedup_uq UNIQUE (tenant_id, namespace, id_evento)
);
CREATE INDEX entrada_quarentena_origem_idx
    ON core.entrada_quarentena (tenant_id, namespace, conexao, recebido_em);
CREATE INDEX entrada_quarentena_expira_idx ON core.entrada_quarentena (tenant_id, expira_em);

-- Registro sem conteúdo do que venceu na quarentena (ADR-57).
CREATE TABLE core.entrada_quarentena_descarte (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$' AND starts_with(tenant_id, 'quarentena-')),
    id uuid NOT NULL,
    namespace text COLLATE "C" NOT NULL CHECK (namespace ~ '^[A-Za-z0-9._:-]{1,128}$'),
    conexao text COLLATE "C" NOT NULL CHECK (conexao ~ '^[!-~]+$' AND length(conexao) <= 256),
    id_evento text COLLATE "C" NOT NULL
        CHECK (id_evento ~ '^[!-~]+$' AND length(id_evento) <= 256),
    recebido_em timestamptz NOT NULL,
    descartado_em timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT entrada_quarentena_descarte_uq
        UNIQUE (tenant_id, namespace, id_evento, recebido_em)
);

-- Classe de dado por coluna (ADR-37, ADR-94). O cifrado pode trazer dado pessoal do cliente.
COMMENT ON COLUMN core.entrada_evento.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_evento.id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_evento.namespace IS 'classe:interna';
COMMENT ON COLUMN core.entrada_evento.conexao IS 'classe:interna';
COMMENT ON COLUMN core.entrada_evento.id_evento IS 'classe:interna';
COMMENT ON COLUMN core.entrada_evento.resumo IS 'classe:pessoal';
COMMENT ON COLUMN core.entrada_evento.recebido_em IS 'classe:interna';
COMMENT ON COLUMN core.entrada_evento.admitido_em IS 'classe:interna';
COMMENT ON COLUMN core.entrada_quarentena.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_quarentena.id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_quarentena.namespace IS 'classe:interna';
COMMENT ON COLUMN core.entrada_quarentena.conexao IS 'classe:interna';
COMMENT ON COLUMN core.entrada_quarentena.id_evento IS 'classe:interna';
COMMENT ON COLUMN core.entrada_quarentena.conteudo_cifrado IS 'classe:pessoal';
COMMENT ON COLUMN core.entrada_quarentena.resumo IS 'classe:pessoal';
COMMENT ON COLUMN core.entrada_quarentena.recebido_em IS 'classe:interna';
COMMENT ON COLUMN core.entrada_quarentena.expira_em IS 'classe:interna';
COMMENT ON COLUMN core.entrada_quarentena_descarte.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_quarentena_descarte.id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_quarentena_descarte.namespace IS 'classe:interna';
COMMENT ON COLUMN core.entrada_quarentena_descarte.conexao IS 'classe:interna';
COMMENT ON COLUMN core.entrada_quarentena_descarte.id_evento IS 'classe:interna';
COMMENT ON COLUMN core.entrada_quarentena_descarte.recebido_em IS 'classe:interna';
COMMENT ON COLUMN core.entrada_quarentena_descarte.descartado_em IS 'classe:interna';

ALTER TABLE core.entrada_evento ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.entrada_evento FORCE ROW LEVEL SECURITY;
CREATE POLICY entrada_evento_conta ON core.entrada_evento
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.entrada_quarentena ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.entrada_quarentena FORCE ROW LEVEL SECURITY;
CREATE POLICY entrada_quarentena_conta ON core.entrada_quarentena
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.entrada_quarentena_descarte ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.entrada_quarentena_descarte FORCE ROW LEVEL SECURITY;
CREATE POLICY entrada_quarentena_descarte_conta ON core.entrada_quarentena_descarte
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
