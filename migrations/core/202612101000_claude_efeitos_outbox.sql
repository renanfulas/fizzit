-- Operações externas duráveis, outbox por classe, uso e trava de efeitos (C0.4d).
--
-- ADR-50 e ADR-68: estado, intenção e chave de idempotência nascem na transação de quem muda o
-- estado; cada operação guarda agregado, revisão, versão e precondições, conferidos a cada
-- tentativa. ADR-58: a classe (conversacional ou transacional) decide se a operação carrega a
-- versão de controle. ADR-79: sequência por destinatário, gravada na mesma transação, com no
-- máximo uma tentativa em voo. ADR-15: uso deduplicado pela origem. ADR-53: trava por conta.
--
-- Chave (tenant_id, id) com UUIDv7, índices começando por tenant_id e RLS forçada com a política de
-- `core/base` (ADR-18, ADR-42, ADR-49, ADR-94). A carga vai ao provedor e é dado pessoal: só
-- cifrada com a chave da conta. `id_externo` é o id que o provedor devolve; pode embutir o
-- telefone (WAMID), então fica inteiro aqui para reconciliação e idempotência, com classe
-- pessoal, e nunca vai a log, trace nem alerta (ADR-97).

CREATE TABLE core.efeitos_operacao (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    id uuid NOT NULL,
    origem text COLLATE "C" NOT NULL CHECK (origem ~ '^[a-z0-9:._-]+$' AND length(origem) <= 256),
    acao text COLLATE "C" NOT NULL CHECK (acao ~ '^[a-z_]{1,64}$'),
    classe text COLLATE "C" NOT NULL CHECK (classe IN ('conversacional', 'transacional')),
    agregado_tipo text COLLATE "C" NOT NULL CHECK (agregado_tipo ~ '^[a-z_]{1,64}$'),
    agregado_id uuid NOT NULL,
    revisao bigint NOT NULL CHECK (revisao >= 0),
    versao bigint NOT NULL CHECK (versao >= 0),
    precondicoes jsonb NOT NULL CHECK (jsonb_typeof(precondicoes) = 'object'),
    versao_controle bigint CHECK (versao_controle >= 0),
    destinatario uuid,
    sequencia bigint CHECK (sequencia >= 1),
    chave_idempotencia text COLLATE "C" NOT NULL
        CHECK (chave_idempotencia ~ '^[a-z0-9-]{1,128}$'),
    carga_cifrada bytea NOT NULL CHECK (octet_length(carga_cifrada) > 0),
    correlacao text COLLATE "C" CHECK (correlacao ~ '^[0-9a-f]{32}$'),
    estado text COLLATE "C" NOT NULL CHECK (
        estado IN (
            'pendente', 'em_voo', 'aceita', 'desconhecida', 'escalada', 'falhou', 'bloqueada'
        )
    ),
    tentativa_id uuid,
    tentativa_modo text COLLATE "C" CHECK (tentativa_modo IN ('enviar', 'reconciliar')),
    em_voo_ate timestamptz,
    proxima_em timestamptz,
    prazo_de_reconciliacao timestamptz,
    -- Recusas transitórias seguidas: limitadas em número e em tempo, depois escalam.
    recusas integer NOT NULL DEFAULT 0 CHECK (recusas >= 0),
    primeira_recusa_em timestamptz,
    -- Envio em voo vencido: leitura `nao_efetivado` antes disto vale como indeterminada.
    carencia_ate timestamptz,
    id_externo text COLLATE "C" CHECK (length(id_externo) BETWEEN 1 AND 512),
    motivo text COLLATE "C" CHECK (motivo ~ '^[a-z_]{1,64}$'),
    registrada_em timestamptz NOT NULL DEFAULT now(),
    atualizada_em timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT efeitos_operacao_origem_uq UNIQUE (tenant_id, origem),
    CONSTRAINT efeitos_operacao_chave_uq UNIQUE (tenant_id, chave_idempotencia),
    CONSTRAINT efeitos_operacao_sequencia_uq UNIQUE (tenant_id, destinatario, sequencia),
    -- Só o conversacional carrega a versão de controle (ADR-58).
    CONSTRAINT efeitos_operacao_classe_ck
        CHECK ((classe = 'conversacional') = (versao_controle IS NOT NULL)),
    CONSTRAINT efeitos_operacao_sequencia_ck CHECK ((destinatario IS NULL) = (sequencia IS NULL)),
    CONSTRAINT efeitos_operacao_tentativa_ck CHECK (
        (tentativa_id IS NULL) = (tentativa_modo IS NULL)
        AND (tentativa_id IS NULL) = (em_voo_ate IS NULL)
    ),
    -- Em voo é sempre um envio vigente; a leitura de reconciliação não muda o estado.
    CONSTRAINT efeitos_operacao_em_voo_ck
        CHECK ((estado = 'em_voo') = (tentativa_modo IS NOT DISTINCT FROM 'enviar')),
    CONSTRAINT efeitos_operacao_prazo_ck CHECK (
        (estado IN ('desconhecida', 'escalada')) = (prazo_de_reconciliacao IS NOT NULL)
    )
);
-- Cabeça da fila de cada destinatário: operações ainda não terminadas, por sequência.
CREATE INDEX efeitos_operacao_fila_idx
    ON core.efeitos_operacao (tenant_id, destinatario, sequencia)
    WHERE estado IN ('pendente', 'em_voo', 'desconhecida');
CREATE INDEX efeitos_operacao_pendencia_idx
    ON core.efeitos_operacao (tenant_id, estado, id)
    WHERE estado IN ('desconhecida', 'escalada');

-- Último número de sequência por destinatário (ADR-79). A linha fica travada até o fim da
-- transação do registro: registros do mesmo destinatário se enfileiram e um registro desfeito
-- devolve o número, sem buraco.
CREATE TABLE core.efeitos_sequencia (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    destinatario uuid NOT NULL,
    ultima bigint NOT NULL CHECK (ultima >= 1),
    PRIMARY KEY (tenant_id, destinatario)
);

-- Uso registrado junto da operação e deduplicado pela origem (ADR-15).
CREATE TABLE core.efeitos_uso (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    id uuid NOT NULL,
    operacao_id uuid NOT NULL,
    origem text COLLATE "C" NOT NULL CHECK (origem ~ '^[a-z0-9:._-]+$' AND length(origem) <= 256),
    posicao integer NOT NULL CHECK (posicao >= 0),
    medida text COLLATE "C" NOT NULL CHECK (medida ~ '^[a-z_]{1,64}$'),
    quantidade bigint NOT NULL CHECK (quantidade >= 0),
    registrado_em timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT efeitos_uso_origem_uq UNIQUE (tenant_id, origem, posicao),
    CONSTRAINT efeitos_uso_operacao_fk FOREIGN KEY (tenant_id, operacao_id)
        REFERENCES core.efeitos_operacao (tenant_id, id)
);
CREATE INDEX efeitos_uso_medida_idx ON core.efeitos_uso (tenant_id, medida);

-- Trava de efeitos da conta (restore e incidente, ADR-53): registra, reconcilia, não envia.
CREATE TABLE core.efeitos_trava (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    motivo text COLLATE "C" NOT NULL CHECK (motivo ~ '^[a-z_]{1,64}$'),
    travada_em timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id)
);

-- Classe de dado por coluna (ADR-37, ADR-94).
COMMENT ON COLUMN core.efeitos_operacao.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.id IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.origem IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.acao IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.classe IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.agregado_tipo IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.agregado_id IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.revisao IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.versao IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.precondicoes IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.versao_controle IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.destinatario IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.sequencia IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.chave_idempotencia IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.carga_cifrada IS 'classe:pessoal';
COMMENT ON COLUMN core.efeitos_operacao.correlacao IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.estado IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.tentativa_id IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.tentativa_modo IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.em_voo_ate IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.proxima_em IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.prazo_de_reconciliacao IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.recusas IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.primeira_recusa_em IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.carencia_ate IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.id_externo IS 'classe:pessoal';
COMMENT ON COLUMN core.efeitos_operacao.motivo IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.registrada_em IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.atualizada_em IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_sequencia.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_sequencia.destinatario IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_sequencia.ultima IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_uso.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_uso.id IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_uso.operacao_id IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_uso.origem IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_uso.posicao IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_uso.medida IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_uso.quantidade IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_uso.registrado_em IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_trava.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_trava.motivo IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_trava.travada_em IS 'classe:interna';

ALTER TABLE core.efeitos_operacao ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.efeitos_operacao FORCE ROW LEVEL SECURITY;
CREATE POLICY efeitos_operacao_conta ON core.efeitos_operacao
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.efeitos_sequencia ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.efeitos_sequencia FORCE ROW LEVEL SECURITY;
CREATE POLICY efeitos_sequencia_conta ON core.efeitos_sequencia
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.efeitos_uso ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.efeitos_uso FORCE ROW LEVEL SECURITY;
CREATE POLICY efeitos_uso_conta ON core.efeitos_uso
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.efeitos_trava ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.efeitos_trava FORCE ROW LEVEL SECURITY;
CREATE POLICY efeitos_trava_conta ON core.efeitos_trava
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
