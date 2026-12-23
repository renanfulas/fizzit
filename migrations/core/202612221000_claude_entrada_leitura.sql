-- Entrada por leitura: varredura, marca durável e estado de cada conversa lida (C0.20; ADR-110,
-- ADR-49, ADR-89, ADR-98).
--
-- O aviso do canal só acorda a leitura; a mensagem lida pela porta `contracts.leitura` é que vira
-- `core.entrada_envelope`, com a deduplicação de `core.entrada_evento` que já existe.
--
-- `core.entrada_varredura`: uma linha por canal. `partida` é o ponto a partir do qual a conta é
-- atendida (mensagem escrita antes dela é histórico e não vira envelope); `marca` é até onde a
-- varredura leu e só avança na transação que grava as mensagens da rodada; `rodada` conta as
-- rodadas gravadas e faz perder a concorrente que terminou depois; `completa_em` é a última rodada
-- sem falha nas listagens.
--
-- `core.entrada_leitura`: uma linha por conversa. `devida_em` diz desde quando a conversa espera ser
-- lida (a leitura falhou ou não coube na rodada): por isso a marca pode avançar sem perder nada.
-- `ultima_vista_cifrada` é o id da mensagem mais nova da última leitura, de qualquer autor
-- (`Envio.ultima_vista`): tudo o que o provedor registrou até ela já foi tratado, e a leitura
-- seguinte volta até ela. É dado pessoal (ADR-98), só cifrado. `espera_alertada` (o
-- `esperando_desde` já alertado) e `colisao_em` evitam repetir o mesmo alerta.
--
-- `contato_cifrado` no envelope: id do contato no provedor, usado para responder.

ALTER TABLE core.entrada_envelope
    ADD COLUMN contato_cifrado bytea CHECK (octet_length(contato_cifrado) > 0);
COMMENT ON COLUMN core.entrada_envelope.contato_cifrado IS 'classe:pessoal';

CREATE TABLE core.entrada_varredura (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$' AND NOT starts_with(tenant_id, 'quarentena-')),
    id uuid NOT NULL,
    canal_id text COLLATE "C" NOT NULL CHECK (canal_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    partida timestamptz NOT NULL,
    marca timestamptz NOT NULL,
    rodada bigint NOT NULL DEFAULT 0 CHECK (rodada >= 0),
    completa_em timestamptz,
    parada_alertada_em timestamptz,
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT entrada_varredura_canal_uq UNIQUE (tenant_id, canal_id),
    CONSTRAINT entrada_varredura_marca_ck CHECK (marca >= partida)
);

CREATE TABLE core.entrada_leitura (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$' AND NOT starts_with(tenant_id, 'quarentena-')),
    id uuid NOT NULL,
    canal_id text COLLATE "C" NOT NULL CHECK (canal_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    conversa text COLLATE "C" NOT NULL CHECK (conversa ~ '^[!-~]+$' AND length(conversa) <= 256),
    devida_em timestamptz,
    tentada_em timestamptz,
    falhas integer NOT NULL DEFAULT 0 CHECK (falhas >= 0),
    espera_alertada timestamptz,
    colisao_em timestamptz,
    ultima_vista_cifrada bytea CHECK (octet_length(ultima_vista_cifrada) > 0),
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT entrada_leitura_conversa_uq UNIQUE (tenant_id, canal_id, conversa),
    CONSTRAINT entrada_leitura_falhas_ck CHECK (falhas = 0 OR devida_em IS NOT NULL)
);
-- Conversas que ainda precisam ser lidas.
CREATE INDEX entrada_leitura_devida_idx
    ON core.entrada_leitura (tenant_id, canal_id, devida_em, id)
    WHERE devida_em IS NOT NULL;

-- Classe de dado por coluna (ADR-37, ADR-94).
COMMENT ON COLUMN core.entrada_varredura.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_varredura.id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_varredura.canal_id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_varredura.partida IS 'classe:interna';
COMMENT ON COLUMN core.entrada_varredura.marca IS 'classe:interna';
COMMENT ON COLUMN core.entrada_varredura.rodada IS 'classe:interna';
COMMENT ON COLUMN core.entrada_varredura.completa_em IS 'classe:interna';
COMMENT ON COLUMN core.entrada_varredura.parada_alertada_em IS 'classe:interna';
COMMENT ON COLUMN core.entrada_leitura.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_leitura.id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_leitura.canal_id IS 'classe:interna';
COMMENT ON COLUMN core.entrada_leitura.conversa IS 'classe:interna';
COMMENT ON COLUMN core.entrada_leitura.devida_em IS 'classe:interna';
COMMENT ON COLUMN core.entrada_leitura.tentada_em IS 'classe:interna';
COMMENT ON COLUMN core.entrada_leitura.falhas IS 'classe:interna';
COMMENT ON COLUMN core.entrada_leitura.espera_alertada IS 'classe:interna';
COMMENT ON COLUMN core.entrada_leitura.colisao_em IS 'classe:interna';
COMMENT ON COLUMN core.entrada_leitura.ultima_vista_cifrada IS 'classe:pessoal';

ALTER TABLE core.entrada_varredura ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.entrada_varredura FORCE ROW LEVEL SECURITY;
CREATE POLICY entrada_varredura_conta ON core.entrada_varredura
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.entrada_leitura ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.entrada_leitura FORCE ROW LEVEL SECURITY;
CREATE POLICY entrada_leitura_conta ON core.entrada_leitura
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
