-- Link de pagamento, tabela da página e pedido de confirmação (C2.10, ADR-136).
-- A página pública só alcança `kernel_pagina`, que lê, e `kernel_confirmacao`, onde deixa o pedido.

CREATE TABLE core.kernel_link (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    id uuid NOT NULL,
    pedido_id text NOT NULL,
    -- SHA-256 do link inteiro, que tem 184 bits aleatórios: não se volta dele ao link.
    resumo text NOT NULL CHECK (resumo ~ '^[0-9a-f]{64}$'),
    -- Só para mandar o mesmo link de novo. Sai quando o link acaba.
    link_cifrado bytea,
    valido_ate timestamptz NOT NULL,
    -- A última restauração que o banco conhecia. Mudou: a revogação pode ter sido esquecida.
    geracao uuid,
    criado_em timestamptz NOT NULL,
    encerrado_em timestamptz,
    motivo_do_fim text CHECK (motivo_do_fim IN ('revogado', 'vencido', 'restauracao')),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, resumo),
    FOREIGN KEY (tenant_id, pedido_id) REFERENCES core.kernel_pedido (tenant_id, pedido_id),
    CONSTRAINT kernel_link_vivo_ou_encerrado CHECK (
        (link_cifrado IS NULL) = (encerrado_em IS NOT NULL)
        AND (motivo_do_fim IS NULL) = (encerrado_em IS NULL)
    )
);

CREATE UNIQUE INDEX kernel_link_um_vivo_idx ON core.kernel_link (tenant_id, pedido_id)
    WHERE encerrado_em IS NULL;
CREATE INDEX kernel_link_validade_idx ON core.kernel_link (tenant_id, valido_ate)
    WHERE encerrado_em IS NULL;

CREATE TABLE core.kernel_pagina (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    resumo text NOT NULL CHECK (resumo ~ '^[0-9a-f]{64}$'),
    valido_ate timestamptz NOT NULL,
    -- O que a página mostra, pronto. Nada do cliente.
    conteudo jsonb NOT NULL CHECK (jsonb_typeof(conteudo) = 'object'),
    atualizada_em timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, resumo)
);

-- Sem chave estrangeira para o link: o pedido forjado também entra, para ser recusado com alerta.
CREATE TABLE core.kernel_confirmacao (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    id uuid NOT NULL,
    resumo text NOT NULL CHECK (resumo ~ '^[0-9a-f]{64}$'),
    revisao integer NOT NULL CHECK (revisao >= 1),
    versao bigint NOT NULL CHECK (versao >= 1),
    -- O segredo do link e o e-mail, selados para o atendimento. Toda resposta os apaga.
    selado bytea CHECK (octet_length(selado) <= 4096),
    criada_em timestamptz NOT NULL,
    resposta text NOT NULL DEFAULT 'esperando'
        CHECK (resposta IN ('esperando', 'feito', 'negado', 'vencido')),
    -- Nula quando o pedido não provou ter o link.
    acao text CHECK (acao IN ('confirmar', 'corrigir_email')),
    motivo text CHECK (motivo ~ '^[a-z_]{1,64}$'),
    respondida_em timestamptz,
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT kernel_confirmacao_selado_so_esperando CHECK (
        (resposta = 'esperando') = (selado IS NOT NULL)
        AND (resposta = 'esperando') = (respondida_em IS NULL)
    )
);

-- Dois toques no mesmo botão são um pedido só enquanto ele espera.
CREATE UNIQUE INDEX kernel_confirmacao_uma_esperando_idx
    ON core.kernel_confirmacao (tenant_id, resumo, revisao, versao) WHERE resposta = 'esperando';
CREATE INDEX kernel_confirmacao_fila_idx ON core.kernel_confirmacao (tenant_id, criada_em, id)
    WHERE resposta = 'esperando';
CREATE INDEX kernel_confirmacao_resposta_idx
    ON core.kernel_confirmacao (tenant_id, resumo, respondida_em) WHERE resposta <> 'esperando';

COMMENT ON COLUMN core.kernel_link.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_link.id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_link.pedido_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_link.resumo IS 'classe:interna';
COMMENT ON COLUMN core.kernel_link.link_cifrado IS 'classe:sensivel';
COMMENT ON COLUMN core.kernel_link.valido_ate IS 'classe:interna';
COMMENT ON COLUMN core.kernel_link.geracao IS 'classe:interna';
COMMENT ON COLUMN core.kernel_link.criado_em IS 'classe:interna';
COMMENT ON COLUMN core.kernel_link.encerrado_em IS 'classe:interna';
COMMENT ON COLUMN core.kernel_link.motivo_do_fim IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pagina.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pagina.resumo IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pagina.valido_ate IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pagina.conteudo IS 'classe:financeira_fiscal';
COMMENT ON COLUMN core.kernel_pagina.atualizada_em IS 'classe:interna';
COMMENT ON COLUMN core.kernel_confirmacao.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_confirmacao.id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_confirmacao.resumo IS 'classe:interna';
COMMENT ON COLUMN core.kernel_confirmacao.revisao IS 'classe:interna';
COMMENT ON COLUMN core.kernel_confirmacao.versao IS 'classe:interna';
COMMENT ON COLUMN core.kernel_confirmacao.selado IS 'classe:pessoal';
COMMENT ON COLUMN core.kernel_confirmacao.criada_em IS 'classe:interna';
COMMENT ON COLUMN core.kernel_confirmacao.resposta IS 'classe:interna';
COMMENT ON COLUMN core.kernel_confirmacao.acao IS 'classe:interna';
COMMENT ON COLUMN core.kernel_confirmacao.motivo IS 'classe:interna';
COMMENT ON COLUMN core.kernel_confirmacao.respondida_em IS 'classe:interna';

ALTER TABLE core.kernel_link ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.kernel_link FORCE ROW LEVEL SECURITY;
CREATE POLICY kernel_link_conta ON core.kernel_link
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.kernel_pagina ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.kernel_pagina FORCE ROW LEVEL SECURITY;
CREATE POLICY kernel_pagina_conta ON core.kernel_pagina
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.kernel_confirmacao ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.kernel_confirmacao FORCE ROW LEVEL SECURITY;
CREATE POLICY kernel_confirmacao_conta ON core.kernel_confirmacao
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
