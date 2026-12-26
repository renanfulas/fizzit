-- Estoque por local e reserva atômica ligada à revisão do pedido (ADR-20, ADR-51).
--
-- A reserva soma em `reservado` por atualização condicional, com a linha do recurso travada, e
-- guarda de que local cada item saiu. A situação da cobrança é registrada por quem a conduz: este
-- módulo não lê tabela de pagamento, e reserva com cobrança aberta não é liberada nem por SQL.
-- Chaves e índices começam por tenant_id; RLS forçada com política por conta (ADR-42, ADR-49).

CREATE TABLE core.recursos_item (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$')
        CONSTRAINT recursos_item_formato_do_id
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    local_id uuid NOT NULL,
    item_id text NOT NULL CHECK (item_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    modo text NOT NULL CHECK (modo IN ('quantidade', 'disponibilidade', 'sem_controle')),
    saldo bigint CHECK (saldo >= 0),
    seguranca bigint CHECK (seguranca >= 0),
    esgotado boolean,
    -- Unidades prometidas em reservas ativas, em todo modo. Pode passar do saldo: uma contagem nova
    -- pode achar menos do que já foi prometido.
    reservado bigint NOT NULL DEFAULT 0 CHECK (reservado >= 0),
    versao bigint NOT NULL DEFAULT 1 CHECK (versao >= 1),
    PRIMARY KEY (tenant_id, local_id, item_id),
    CONSTRAINT recursos_item_controle CHECK (
        (modo = 'quantidade') = (saldo IS NOT NULL)
        AND (modo = 'quantidade') = (seguranca IS NOT NULL)
        AND (modo = 'disponibilidade') = (esgotado IS NOT NULL)
    ),
    FOREIGN KEY (tenant_id, local_id) REFERENCES core.organizacao_local_estoque (tenant_id, id)
);

-- Trilha de cada cadastro e ajuste feito por pessoa ou rotina (ADR-22). As saídas por pedido ficam
-- nas reservas consumidas, que também avançam a versão: por isso ela pode pular aqui.
CREATE TABLE core.recursos_ajuste (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$')
        CONSTRAINT recursos_ajuste_formato_do_id
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    local_id uuid NOT NULL,
    item_id text NOT NULL,
    versao bigint NOT NULL CHECK (versao >= 1),
    modo text NOT NULL CHECK (modo IN ('quantidade', 'disponibilidade', 'sem_controle')),
    saldo bigint CHECK (saldo >= 0),
    seguranca bigint CHECK (seguranca >= 0),
    esgotado boolean,
    autor_tipo text NOT NULL CHECK (autor_tipo IN ('pessoa', 'rotina')),
    autor_id text NOT NULL CHECK (autor_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    ajustado_em timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, local_id, item_id, versao),
    CONSTRAINT recursos_ajuste_controle CHECK (
        (modo = 'quantidade') = (saldo IS NOT NULL)
        AND (modo = 'quantidade') = (seguranca IS NOT NULL)
        AND (modo = 'disponibilidade') = (esgotado IS NOT NULL)
    ),
    FOREIGN KEY (tenant_id, local_id, item_id)
        REFERENCES core.recursos_item (tenant_id, local_id, item_id)
);

CREATE TABLE core.recursos_reserva (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$')
        CONSTRAINT recursos_reserva_formato_do_id
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    id uuid NOT NULL,
    pedido_id text NOT NULL CHECK (pedido_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    revisao integer NOT NULL CHECK (revisao >= 1),
    loja_id uuid NOT NULL,
    estado text NOT NULL DEFAULT 'ativa' CHECK (estado IN ('ativa', 'liberada', 'consumida')),
    cobranca text NOT NULL DEFAULT 'nenhuma'
        CHECK (cobranca IN ('nenhuma', 'aberta', 'fechada', 'paga')),
    cobranca_id text CHECK (cobranca_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    -- Cobranças já fechadas e trocadas por outra nesta reserva: não reabrem.
    cobrancas_anteriores text[] NOT NULL DEFAULT '{}',
    motivo text CHECK (motivo IN ('vencimento', 'recusa', 'cancelamento', 'revisao')),
    criada_em timestamptz NOT NULL,
    expira_em timestamptz NOT NULL CHECK (expira_em > criada_em),
    encerrada_em timestamptz,
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT recursos_reserva_cobranca_par CHECK ((cobranca = 'nenhuma') = (cobranca_id IS NULL)),
    -- Segunda barreira da ADR-51: a cobrança aberta impede qualquer fim da reserva.
    CONSTRAINT recursos_reserva_cobranca_aberta CHECK (cobranca <> 'aberta' OR estado = 'ativa'),
    CONSTRAINT recursos_reserva_motivo_par CHECK ((estado = 'liberada') = (motivo IS NOT NULL)),
    CONSTRAINT recursos_reserva_fim_par CHECK ((estado = 'ativa') = (encerrada_em IS NULL)),
    FOREIGN KEY (tenant_id, loja_id) REFERENCES core.organizacao_loja (tenant_id, id)
);
-- Um pedido tem no máximo uma reserva ativa ou consumida, de qualquer revisão: depois de consumida,
-- nenhuma outra nasce, e o saldo não baixa duas vezes.
CREATE UNIQUE INDEX recursos_reserva_vigente_uq
    ON core.recursos_reserva (tenant_id, pedido_id) WHERE estado <> 'liberada';
CREATE INDEX recursos_reserva_pedido_idx
    ON core.recursos_reserva (tenant_id, pedido_id, revisao);
CREATE INDEX recursos_reserva_prazo_idx
    ON core.recursos_reserva (tenant_id, expira_em, id) WHERE estado = 'ativa';

CREATE TABLE core.recursos_reserva_linha (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$')
        CONSTRAINT recursos_reserva_linha_formato_do_id
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    reserva_id uuid NOT NULL,
    item_id text NOT NULL,
    local_id uuid NOT NULL,
    quantidade integer NOT NULL CHECK (quantidade >= 1),
    PRIMARY KEY (tenant_id, reserva_id, item_id),
    FOREIGN KEY (tenant_id, reserva_id) REFERENCES core.recursos_reserva (tenant_id, id),
    FOREIGN KEY (tenant_id, local_id, item_id)
        REFERENCES core.recursos_item (tenant_id, local_id, item_id)
);

COMMENT ON COLUMN core.recursos_item.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.recursos_item.local_id IS 'classe:interna';
COMMENT ON COLUMN core.recursos_item.item_id IS 'classe:interna';
COMMENT ON COLUMN core.recursos_item.modo IS 'classe:interna';
COMMENT ON COLUMN core.recursos_item.saldo IS 'classe:interna';
COMMENT ON COLUMN core.recursos_item.seguranca IS 'classe:interna';
COMMENT ON COLUMN core.recursos_item.esgotado IS 'classe:interna';
COMMENT ON COLUMN core.recursos_item.reservado IS 'classe:interna';
COMMENT ON COLUMN core.recursos_item.versao IS 'classe:interna';
COMMENT ON COLUMN core.recursos_ajuste.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.recursos_ajuste.local_id IS 'classe:interna';
COMMENT ON COLUMN core.recursos_ajuste.item_id IS 'classe:interna';
COMMENT ON COLUMN core.recursos_ajuste.versao IS 'classe:interna';
COMMENT ON COLUMN core.recursos_ajuste.modo IS 'classe:interna';
COMMENT ON COLUMN core.recursos_ajuste.saldo IS 'classe:interna';
COMMENT ON COLUMN core.recursos_ajuste.seguranca IS 'classe:interna';
COMMENT ON COLUMN core.recursos_ajuste.esgotado IS 'classe:interna';
COMMENT ON COLUMN core.recursos_ajuste.autor_tipo IS 'classe:interna';
COMMENT ON COLUMN core.recursos_ajuste.autor_id IS 'classe:interna';
COMMENT ON COLUMN core.recursos_ajuste.ajustado_em IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva.id IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva.pedido_id IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva.revisao IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva.estado IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva.cobranca IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva.cobranca_id IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva.cobrancas_anteriores IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva.motivo IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva.criada_em IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva.expira_em IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva.encerrada_em IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva_linha.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva_linha.reserva_id IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva_linha.item_id IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva_linha.local_id IS 'classe:interna';
COMMENT ON COLUMN core.recursos_reserva_linha.quantidade IS 'classe:interna';

ALTER TABLE core.recursos_item ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.recursos_item FORCE ROW LEVEL SECURITY;
CREATE POLICY recursos_item_conta ON core.recursos_item
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.recursos_ajuste ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.recursos_ajuste FORCE ROW LEVEL SECURITY;
CREATE POLICY recursos_ajuste_conta ON core.recursos_ajuste
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.recursos_reserva ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.recursos_reserva FORCE ROW LEVEL SECURITY;
CREATE POLICY recursos_reserva_conta ON core.recursos_reserva
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

ALTER TABLE core.recursos_reserva_linha ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.recursos_reserva_linha FORCE ROW LEVEL SECURITY;
CREATE POLICY recursos_reserva_linha_conta ON core.recursos_reserva_linha
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
