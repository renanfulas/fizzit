-- Pedido v1 (C2.4, ADR-54, ADR-67, ADR-69, ADR-90, ADR-122, ADR-136).
-- O estado corrente pode mudar. A revisão comercial e o recibo são históricos imutáveis.
-- O e-mail do pagador fica numa tabela à parte para sair inteiro, com a linha.

CREATE TABLE core.kernel_pedido (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    pedido_id text NOT NULL CHECK (pedido_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    loja_id uuid NOT NULL,
    -- Id opaco do contato (nunca telefone); não muda. Conta o limite de pedidos abertos.
    cliente_id text NOT NULL CHECK (cliente_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    revisao integer NOT NULL CHECK (revisao >= 1),
    versao bigint NOT NULL CHECK (versao >= revisao),
    estado text NOT NULL CHECK (estado IN (
        'rascunho', 'aguardando_aceite', 'aceito', 'pago', 'em_preparo',
        'recusado', 'expirado', 'cancelado'
    )),
    prazo timestamptz,
    atualizado_em timestamptz NOT NULL,
    -- Motivos já alertados nesta situação. A transição seguinte esvazia.
    alertas text[] NOT NULL DEFAULT '{}',
    -- O provedor recusou o e-mail vigente; a correção consome a recusa.
    email_recusado boolean NOT NULL DEFAULT false,
    correcoes_de_email integer NOT NULL DEFAULT 0 CHECK (correcoes_de_email >= 0),
    PRIMARY KEY (tenant_id, pedido_id),
    FOREIGN KEY (tenant_id, loja_id) REFERENCES core.organizacao_loja (tenant_id, id),
    CONSTRAINT kernel_pedido_prazo_presente CHECK (
        (prazo IS NOT NULL) = (estado IN ('rascunho', 'aguardando_aceite', 'aceito'))
    ),
    CONSTRAINT kernel_pedido_email_recusado_so_aceito CHECK (NOT email_recusado OR estado = 'aceito')
);

CREATE INDEX kernel_pedido_prazo_idx ON core.kernel_pedido (tenant_id, prazo, pedido_id)
    WHERE prazo IS NOT NULL;
-- Contagem dos pedidos abertos da loja e do cliente nela.
CREATE INDEX kernel_pedido_abertos_idx ON core.kernel_pedido (tenant_id, loja_id, cliente_id)
    WHERE estado IN ('aguardando_aceite', 'aceito');

CREATE TABLE core.kernel_pedido_revisao (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    pedido_id text NOT NULL,
    revisao integer NOT NULL CHECK (revisao >= 1),
    conteudo bytea NOT NULL,
    PRIMARY KEY (tenant_id, pedido_id, revisao),
    FOREIGN KEY (tenant_id, pedido_id) REFERENCES core.kernel_pedido (tenant_id, pedido_id)
);

-- A criação grava o estado antes do snapshot, na mesma transação.
ALTER TABLE core.kernel_pedido ADD CONSTRAINT kernel_pedido_revisao_vigente_fk
    FOREIGN KEY (tenant_id, pedido_id, revisao)
    REFERENCES core.kernel_pedido_revisao (tenant_id, pedido_id, revisao)
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE core.kernel_pedido_recibo (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    chave text NOT NULL CHECK (chave ~ '^[A-Za-z0-9._:-]{1,128}$'),
    pedido_id text NOT NULL,
    revisao integer NOT NULL,
    -- O que faz da repetição o mesmo comando; nunca o comando inteiro, que leva o e-mail.
    comparavel jsonb NOT NULL CHECK (
        jsonb_typeof(comparavel) = 'object' AND NOT comparavel ? 'pagador'
    ),
    -- Sem carga para novo rascunho: o número da revisão identifica o resultado histórico.
    transicao jsonb CHECK (
        transicao IS NULL OR (jsonb_typeof(transicao) = 'object'
            AND (transicao ->> 'chave') IS NOT DISTINCT FROM chave
            AND (transicao -> 'pedido' ->> 'id') IS NOT DISTINCT FROM pedido_id
            AND (transicao -> 'pedido' ->> 'tenant_id') IS NOT DISTINCT FROM tenant_id
            AND (transicao ->> 'revisao') IS NOT DISTINCT FROM CAST(revisao AS text))
    ),
    PRIMARY KEY (tenant_id, chave),
    FOREIGN KEY (tenant_id, pedido_id, revisao)
        REFERENCES core.kernel_pedido_revisao (tenant_id, pedido_id, revisao)
);

CREATE INDEX kernel_pedido_recibo_revisao_idx
    ON core.kernel_pedido_recibo (tenant_id, pedido_id, revisao);

-- E-mail de quem paga, só enquanto a cobrança não nasceu (ADR-136, item 6).
CREATE TABLE core.kernel_pedido_pagador (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    pedido_id text NOT NULL,
    email_cifrado bytea NOT NULL,
    PRIMARY KEY (tenant_id, pedido_id),
    FOREIGN KEY (tenant_id, pedido_id) REFERENCES core.kernel_pedido (tenant_id, pedido_id)
);

-- Cada envio, na outbox, da mensagem que leva o endereço de uma revisão ao cliente do pedido.
CREATE TABLE core.kernel_pedido_destino (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    operacao_id uuid NOT NULL,
    pedido_id text NOT NULL,
    revisao integer NOT NULL,
    PRIMARY KEY (tenant_id, operacao_id),
    FOREIGN KEY (tenant_id, pedido_id, revisao)
        REFERENCES core.kernel_pedido_revisao (tenant_id, pedido_id, revisao)
);

CREATE INDEX kernel_pedido_destino_revisao_idx
    ON core.kernel_pedido_destino (tenant_id, pedido_id, revisao);

CREATE FUNCTION core.kernel_pedido_historico_imutavel() RETURNS trigger
    LANGUAGE plpgsql AS $imutavel$
BEGIN
    RAISE EXCEPTION 'histórico de pedido não se altera';
END;
$imutavel$;

CREATE TRIGGER kernel_pedido_revisao_imutavel
    BEFORE UPDATE ON core.kernel_pedido_revisao
    FOR EACH ROW EXECUTE FUNCTION core.kernel_pedido_historico_imutavel();

CREATE TRIGGER kernel_pedido_recibo_imutavel
    BEFORE UPDATE ON core.kernel_pedido_recibo
    FOR EACH ROW EXECUTE FUNCTION core.kernel_pedido_historico_imutavel();

COMMENT ON COLUMN core.kernel_pedido.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido.pedido_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido.cliente_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido.revisao IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido.versao IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido.estado IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido.prazo IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido.atualizado_em IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido.alertas IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido.email_recusado IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido.correcoes_de_email IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido_revisao.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido_revisao.pedido_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido_revisao.revisao IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido_revisao.conteudo IS 'classe:financeira_fiscal';
COMMENT ON COLUMN core.kernel_pedido_recibo.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido_recibo.chave IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido_recibo.pedido_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido_recibo.revisao IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido_recibo.comparavel IS 'classe:financeira_fiscal';
COMMENT ON COLUMN core.kernel_pedido_recibo.transicao IS 'classe:interna';

COMMENT ON COLUMN core.kernel_pedido_pagador.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido_pagador.pedido_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido_pagador.email_cifrado IS 'classe:pessoal';
COMMENT ON COLUMN core.kernel_pedido_destino.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido_destino.operacao_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido_destino.pedido_id IS 'classe:interna';
COMMENT ON COLUMN core.kernel_pedido_destino.revisao IS 'classe:interna';

ALTER TABLE core.kernel_pedido ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.kernel_pedido FORCE ROW LEVEL SECURITY;
CREATE POLICY kernel_pedido_conta ON core.kernel_pedido
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.kernel_pedido_revisao ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.kernel_pedido_revisao FORCE ROW LEVEL SECURITY;
CREATE POLICY kernel_pedido_revisao_conta ON core.kernel_pedido_revisao
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.kernel_pedido_recibo ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.kernel_pedido_recibo FORCE ROW LEVEL SECURITY;
CREATE POLICY kernel_pedido_recibo_conta ON core.kernel_pedido_recibo
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.kernel_pedido_pagador ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.kernel_pedido_pagador FORCE ROW LEVEL SECURITY;
CREATE POLICY kernel_pedido_pagador_conta ON core.kernel_pedido_pagador
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.kernel_pedido_destino ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.kernel_pedido_destino FORCE ROW LEVEL SECURITY;
CREATE POLICY kernel_pedido_destino_conta ON core.kernel_pedido_destino
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
