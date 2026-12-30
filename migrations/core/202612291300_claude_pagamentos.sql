-- Cobrança, estorno, exceções e conferência com o provedor (C2.5, ADR-51, ADR-63, ADR-68, ADR-123).
--
-- A cobrança e o estorno são a outbox deste módulo: a intenção entra na transação do pedido, e
-- a chamada ao provedor só sai depois do commit. A outbox geral não guarda o código Pix e descarta
-- id numérico longo. Provedor e recebedor ficam gravados onde a cobrança nasceu.
-- Chaves e índices começam por tenant_id; RLS forçada com política por conta (ADR-42, ADR-49).

CREATE TABLE core.pagamentos_cobranca (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    provedor text NOT NULL CHECK (provedor ~ '^[a-z0-9_]{1,64}$'),
    recebedor text NOT NULL CHECK (recebedor ~ '^[A-Za-z0-9._:-]{1,128}$'),
    empresa_id uuid NOT NULL,
    id uuid NOT NULL,
    -- A que vai ao provedor e identifica a cobrança na reserva e no pedido.
    chave text NOT NULL CHECK (chave ~ '^[A-Za-z0-9._:-]{1,128}$'),
    pedido_id text NOT NULL CHECK (pedido_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    revisao integer NOT NULL CHECK (revisao >= 1),
    tentativa integer NOT NULL CHECK (tentativa >= 1),
    loja_id uuid NOT NULL,
    valor_centavos bigint NOT NULL CHECK (valor_centavos > 0),
    moeda text NOT NULL CHECK (moeda ~ '^[A-Z]{3}$'),
    expira_em timestamptz NOT NULL,
    criada_em timestamptz NOT NULL,
    situacao text NOT NULL DEFAULT 'pendente' CHECK (situacao IN (
        'pendente', 'incerta', 'emitida', 'recusada', 'fechada', 'sem_desfecho', 'paga',
        'devolvida'
    )),
    -- Texto, inteiro e sem filtro de telefone: id numérico longo é id.
    id_externo text CHECK (length(id_externo) BETWEEN 1 AND 512),
    -- O id que a lista do provedor mostrou para a nossa chave, antes de qualquer leitura.
    id_na_lista text CHECK (length(id_na_lista) BETWEEN 1 AND 512),
    -- `contracts.pagamento.Cobranca` cifrada, com o código Pix.
    leitura bytea,
    -- Limites certos da criação no provedor, para cobrar a presença dela na lista do período.
    enviada_em timestamptz,
    nascida_em timestamptz,
    -- Uma chamada ao provedor por vez.
    admissao_id uuid,
    admissao_modo text CHECK (admissao_modo IN ('cobrar', 'buscar', 'consultar', 'cancelar')),
    admissao_ate timestamptz,
    cancelamentos integer NOT NULL DEFAULT 0 CHECK (cancelamentos >= 0),
    -- A varredura só larga a cobrança depois de uma leitura que cobre a janela inteira.
    acompanhar boolean NOT NULL DEFAULT true,
    proxima_em timestamptz NOT NULL,
    -- Sobe a cada pedido de releitura. Se subiu com uma chamada em voo, a leitura dela é velha.
    releituras bigint NOT NULL DEFAULT 0,
    fechada_em timestamptz,
    sem_solucao_desde timestamptz,
    divergencias integer NOT NULL DEFAULT 0 CHECK (divergencias >= 0),
    contestada boolean NOT NULL DEFAULT false,
    devolvida_em_parte boolean NOT NULL DEFAULT false,
    da_restauracao boolean NOT NULL DEFAULT false,
    -- O que o kernel já decidiu do pedido, gravado na transação dele.
    pedido_encerrado boolean NOT NULL DEFAULT false,
    quitou_em timestamptz,
    preparo_em timestamptz,
    -- Motivos já alertados: a varredura repete, o alerta não.
    alertas text[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, chave),
    UNIQUE (tenant_id, pedido_id, revisao, tentativa),
    UNIQUE (tenant_id, provedor, recebedor, id_externo),
    -- O estorno aponta a cobrança junto de onde ela nasceu.
    UNIQUE (tenant_id, id, provedor, recebedor, empresa_id),
    FOREIGN KEY (tenant_id, empresa_id) REFERENCES core.organizacao_empresa (tenant_id, id),
    FOREIGN KEY (tenant_id, loja_id) REFERENCES core.organizacao_loja (tenant_id, id),
    CONSTRAINT pagamentos_cobranca_leitura_com_id CHECK ((leitura IS NULL) = (id_externo IS NULL)),
    CONSTRAINT pagamentos_cobranca_conhecida
        CHECK (situacao NOT IN ('emitida', 'paga', 'devolvida') OR leitura IS NOT NULL),
    CONSTRAINT pagamentos_cobranca_quitou_paga
        CHECK (quitou_em IS NULL OR situacao IN ('paga', 'devolvida')),
    CONSTRAINT pagamentos_cobranca_admissao CHECK (
        (admissao_id IS NULL) = (admissao_modo IS NULL)
        AND (admissao_id IS NULL) = (admissao_ate IS NULL)
    )
);

-- Um pedido tem no máximo uma cobrança que ainda pode sair daqui.
CREATE UNIQUE INDEX pagamentos_cobranca_a_emitir_uq
    ON core.pagamentos_cobranca (tenant_id, pedido_id) WHERE situacao IN ('pendente', 'incerta');
-- E no máximo uma o quita.
CREATE UNIQUE INDEX pagamentos_cobranca_quitou_uq
    ON core.pagamentos_cobranca (tenant_id, pedido_id) WHERE quitou_em IS NOT NULL;
CREATE INDEX pagamentos_cobranca_acompanhar_idx
    ON core.pagamentos_cobranca (tenant_id, id) WHERE acompanhar;

-- Provedor, recebedor, chave e valor são de onde a cobrança nasceu: não mudam.
CREATE FUNCTION core.pagamentos_origem_imutavel() RETURNS trigger
    LANGUAGE plpgsql AS $imutavel$
BEGIN
    IF (NEW.provedor, NEW.recebedor, NEW.empresa_id, NEW.chave, NEW.valor_centavos, NEW.moeda)
        IS DISTINCT FROM
        (OLD.provedor, OLD.recebedor, OLD.empresa_id, OLD.chave, OLD.valor_centavos, OLD.moeda)
    THEN
        RAISE EXCEPTION 'origem de cobrança e estorno não se altera';
    END IF;
    RETURN NEW;
END;
$imutavel$;
CREATE TRIGGER pagamentos_cobranca_origem BEFORE UPDATE ON core.pagamentos_cobranca
    FOR EACH ROW EXECUTE FUNCTION core.pagamentos_origem_imutavel();

CREATE TABLE core.pagamentos_estorno (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    provedor text NOT NULL CHECK (provedor ~ '^[a-z0-9_]{1,64}$'),
    recebedor text NOT NULL CHECK (recebedor ~ '^[A-Za-z0-9._:-]{1,128}$'),
    empresa_id uuid NOT NULL,
    id uuid NOT NULL,
    cobranca_id uuid NOT NULL,
    motivo text NOT NULL
        CHECK (motivo IN ('pagamento_tardio_sem_recurso', 'cobranca_duplicada')),
    chave text NOT NULL CHECK (chave ~ '^[A-Za-z0-9._:-]{1,128}$'),
    -- Só em duplicada: a outra cobrança, que quitou o pedido.
    outra_id uuid,
    valor_centavos bigint NOT NULL CHECK (valor_centavos > 0),
    moeda text NOT NULL CHECK (moeda ~ '^[A-Z]{3}$'),
    situacao text NOT NULL DEFAULT 'pendente' CHECK (situacao IN (
        'pendente', 'incerta', 'solicitada', 'efetivada', 'com_pessoa'
    )),
    leitura bytea,
    pedida_em timestamptz NOT NULL,
    enviada_em timestamptz,
    admissao_id uuid,
    admissao_modo text CHECK (admissao_modo IN ('estornar', 'consultar')),
    admissao_ate timestamptz,
    da_restauracao boolean NOT NULL DEFAULT false,
    alertas text[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (tenant_id, id),
    -- Uma cobrança se devolve uma vez.
    UNIQUE (tenant_id, cobranca_id),
    UNIQUE (tenant_id, chave),
    FOREIGN KEY (tenant_id, cobranca_id, provedor, recebedor, empresa_id)
        REFERENCES core.pagamentos_cobranca (tenant_id, id, provedor, recebedor, empresa_id),
    FOREIGN KEY (tenant_id, outra_id) REFERENCES core.pagamentos_cobranca (tenant_id, id),
    CONSTRAINT pagamentos_estorno_duplicada
        CHECK ((motivo = 'cobranca_duplicada') = (outra_id IS NOT NULL)),
    CONSTRAINT pagamentos_estorno_admissao CHECK (
        (admissao_id IS NULL) = (admissao_modo IS NULL)
        AND (admissao_id IS NULL) = (admissao_ate IS NULL)
    )
);

CREATE INDEX pagamentos_estorno_aberto_idx ON core.pagamentos_estorno (tenant_id, id)
    WHERE situacao IN ('pendente', 'incerta', 'solicitada');
CREATE TRIGGER pagamentos_estorno_origem BEFORE UPDATE ON core.pagamentos_estorno
    FOR EACH ROW EXECUTE FUNCTION core.pagamentos_origem_imutavel();

-- O que só uma pessoa resolve: devolução fora da ADR-63, diferença com o provedor, cobrança sem par.
CREATE TABLE core.pagamentos_excecao (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    id uuid NOT NULL,
    motivo text NOT NULL CHECK (motivo ~ '^[a-z_]{1,64}$'),
    -- O que ela cobre, sem repetir: id da cobrança, id do provedor ou chave.
    objeto text NOT NULL CHECK (length(objeto) BETWEEN 1 AND 512),
    cobranca_id uuid,
    provedor text NOT NULL CHECK (provedor ~ '^[a-z0-9_]{1,64}$'),
    recebedor text NOT NULL CHECK (recebedor ~ '^[A-Za-z0-9._:-]{1,128}$'),
    id_externo text CHECK (length(id_externo) BETWEEN 1 AND 512),
    -- O fato que a pessoa vê ao resolver. Outro fato reabre o caso.
    visto text CHECK (length(visto) BETWEEN 1 AND 128),
    aberta_em timestamptz NOT NULL,
    -- Nulo: a empresa não publicou o prazo. Nesse caso o atraso alerta na varredura seguinte.
    prazo timestamptz,
    atraso_alertado boolean NOT NULL DEFAULT false,
    restauracao_id uuid,
    responsavel text CHECK (responsavel ~ '^[A-Za-z0-9._:-]{1,128}$'),
    resolvida_em timestamptz,
    resolvida_por text CHECK (resolvida_por ~ '^[A-Za-z0-9._:-]{1,128}$'),
    decisao text CHECK (decisao ~ '^[a-z_]{1,64}$'),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, cobranca_id) REFERENCES core.pagamentos_cobranca (tenant_id, id),
    CONSTRAINT pagamentos_excecao_resolvida CHECK (
        (resolvida_em IS NULL) = (resolvida_por IS NULL)
        AND (resolvida_em IS NULL) = (decisao IS NULL)
    )
);

CREATE UNIQUE INDEX pagamentos_excecao_aberta_uq
    ON core.pagamentos_excecao (tenant_id, motivo, provedor, recebedor, objeto)
    WHERE resolvida_em IS NULL;
CREATE INDEX pagamentos_excecao_cobranca_idx
    ON core.pagamentos_excecao (tenant_id, cobranca_id) WHERE resolvida_em IS NULL;

-- Cobrança que só o provedor conhece. Segue sendo lida, mesmo depois de uma pessoa resolver o caso.
CREATE TABLE core.pagamentos_esquecida (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    provedor text NOT NULL CHECK (provedor ~ '^[a-z0-9_]{1,64}$'),
    recebedor text NOT NULL CHECK (recebedor ~ '^[A-Za-z0-9._:-]{1,128}$'),
    empresa_id uuid NOT NULL,
    id uuid NOT NULL,
    id_externo text NOT NULL CHECK (length(id_externo) BETWEEN 1 AND 512),
    -- Como o provedor a mostrou: a nossa chave nunca é usada de novo sem ler esta cobrança.
    chave text CHECK (length(chave) BETWEEN 1 AND 512),
    motivo text NOT NULL CHECK (motivo ~ '^[a-z_]{1,64}$'),
    -- Pode receber, guarda dinheiro ou não se sabe ler: impede outra cobrança do mesmo pedido.
    vale boolean NOT NULL,
    vista_em timestamptz NOT NULL,
    expira_em timestamptz,
    acompanhar boolean NOT NULL DEFAULT true,
    proxima_em timestamptz NOT NULL,
    sem_leitura_desde timestamptz,
    -- Sobe a cada leitura iniciada, aviso ou nova vista: a leitura que ficou velha não grava nada.
    versao bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, provedor, recebedor, id_externo),
    FOREIGN KEY (tenant_id, empresa_id) REFERENCES core.organizacao_empresa (tenant_id, id)
);
CREATE INDEX pagamentos_esquecida_chave_idx
    ON core.pagamentos_esquecida (tenant_id, chave) WHERE chave IS NOT NULL;
CREATE INDEX pagamentos_esquecida_acompanhar_idx
    ON core.pagamentos_esquecida (tenant_id, id) WHERE acompanhar;

-- Cada período lido, ou por ler, na lista do provedor.
CREATE TABLE core.pagamentos_conferencia (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    provedor text NOT NULL CHECK (provedor ~ '^[a-z0-9_]{1,64}$'),
    recebedor text NOT NULL CHECK (recebedor ~ '^[A-Za-z0-9._:-]{1,128}$'),
    empresa_id uuid NOT NULL,
    id uuid NOT NULL,
    -- Nula na conferência diária.
    restauracao_id uuid,
    desde timestamptz NOT NULL,
    ate timestamptz NOT NULL,
    concluida_em timestamptz,
    -- A lista veio inteira, e todo item trouxe id e chave.
    provada boolean NOT NULL DEFAULT false,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, empresa_id) REFERENCES core.organizacao_empresa (tenant_id, id),
    CHECK (ate > desde)
);

CREATE INDEX pagamentos_conferencia_destino_idx
    ON core.pagamentos_conferencia (tenant_id, provedor, recebedor, ate);
CREATE UNIQUE INDEX pagamentos_conferencia_restauracao_uq
    ON core.pagamentos_conferencia (tenant_id, restauracao_id, provedor, recebedor)
    WHERE restauracao_id IS NOT NULL;

-- Restauração da conta: sem ela concluída, nenhuma cobrança nem devolução sai.
CREATE TABLE core.pagamentos_restauracao (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$'),
    restauracao_id uuid NOT NULL,
    desde timestamptz NOT NULL,
    iniciada_em timestamptz NOT NULL,
    concluida_em timestamptz,
    -- Começou outra antes de esta acabar, e a outra herdou o período e os destinos dela.
    substituida_por uuid,
    -- Uma pessoa conferiu que os destinos da restauração são todos os do período. Sem isso,
    -- nenhuma cobrança nova sai: o banco restaurado não sabe o recebedor que esqueceu.
    recebedores_confirmados_em timestamptz,
    recebedores_confirmados_por text
        CHECK (recebedores_confirmados_por ~ '^[A-Za-z0-9._:-]{1,128}$'),
    PRIMARY KEY (tenant_id, restauracao_id),
    CONSTRAINT pagamentos_restauracao_recebedores
        CHECK ((recebedores_confirmados_em IS NULL) = (recebedores_confirmados_por IS NULL)),
    FOREIGN KEY (tenant_id, substituida_por)
        REFERENCES core.pagamentos_restauracao (tenant_id, restauracao_id),
    CONSTRAINT pagamentos_restauracao_um_fim
        CHECK (concluida_em IS NULL OR substituida_por IS NULL)
);

COMMENT ON COLUMN core.pagamentos_cobranca.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.provedor IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.recebedor IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.empresa_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.chave IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.pedido_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.revisao IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.tentativa IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.loja_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.valor_centavos IS 'classe:financeira_fiscal';
COMMENT ON COLUMN core.pagamentos_cobranca.moeda IS 'classe:financeira_fiscal';
COMMENT ON COLUMN core.pagamentos_cobranca.expira_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.criada_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.situacao IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.id_externo IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.id_na_lista IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.leitura IS 'classe:financeira_fiscal';
COMMENT ON COLUMN core.pagamentos_cobranca.enviada_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.nascida_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.admissao_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.admissao_modo IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.admissao_ate IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.cancelamentos IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.acompanhar IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.proxima_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.releituras IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.fechada_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.sem_solucao_desde IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.divergencias IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.contestada IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.devolvida_em_parte IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.da_restauracao IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.pedido_encerrado IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.quitou_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.preparo_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_cobranca.alertas IS 'classe:interna';
ALTER TABLE core.pagamentos_cobranca ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.pagamentos_cobranca FORCE ROW LEVEL SECURITY;
CREATE POLICY pagamentos_cobranca_conta ON core.pagamentos_cobranca
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

COMMENT ON COLUMN core.pagamentos_estorno.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_estorno.provedor IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_estorno.recebedor IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_estorno.empresa_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_estorno.id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_estorno.cobranca_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_estorno.motivo IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_estorno.chave IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_estorno.outra_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_estorno.valor_centavos IS 'classe:financeira_fiscal';
COMMENT ON COLUMN core.pagamentos_estorno.moeda IS 'classe:financeira_fiscal';
COMMENT ON COLUMN core.pagamentos_estorno.situacao IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_estorno.leitura IS 'classe:financeira_fiscal';
COMMENT ON COLUMN core.pagamentos_estorno.pedida_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_estorno.enviada_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_estorno.admissao_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_estorno.admissao_modo IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_estorno.admissao_ate IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_estorno.da_restauracao IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_estorno.alertas IS 'classe:interna';
ALTER TABLE core.pagamentos_estorno ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.pagamentos_estorno FORCE ROW LEVEL SECURITY;
CREATE POLICY pagamentos_estorno_conta ON core.pagamentos_estorno
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

COMMENT ON COLUMN core.pagamentos_excecao.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_excecao.id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_excecao.motivo IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_excecao.objeto IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_excecao.cobranca_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_excecao.provedor IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_excecao.recebedor IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_excecao.id_externo IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_excecao.visto IS 'classe:financeira_fiscal';
COMMENT ON COLUMN core.pagamentos_excecao.aberta_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_excecao.prazo IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_excecao.atraso_alertado IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_excecao.restauracao_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_excecao.responsavel IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_excecao.resolvida_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_excecao.resolvida_por IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_excecao.decisao IS 'classe:interna';
ALTER TABLE core.pagamentos_excecao ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.pagamentos_excecao FORCE ROW LEVEL SECURITY;
CREATE POLICY pagamentos_excecao_conta ON core.pagamentos_excecao
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

COMMENT ON COLUMN core.pagamentos_conferencia.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_conferencia.provedor IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_conferencia.recebedor IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_conferencia.empresa_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_conferencia.id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_conferencia.restauracao_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_conferencia.desde IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_conferencia.ate IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_conferencia.concluida_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_conferencia.provada IS 'classe:interna';
ALTER TABLE core.pagamentos_conferencia ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.pagamentos_conferencia FORCE ROW LEVEL SECURITY;
CREATE POLICY pagamentos_conferencia_conta ON core.pagamentos_conferencia
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

COMMENT ON COLUMN core.pagamentos_restauracao.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_restauracao.restauracao_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_restauracao.desde IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_restauracao.iniciada_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_restauracao.concluida_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_restauracao.substituida_por IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_restauracao.recebedores_confirmados_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_restauracao.recebedores_confirmados_por IS 'classe:interna';
ALTER TABLE core.pagamentos_restauracao ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.pagamentos_restauracao FORCE ROW LEVEL SECURITY;
CREATE POLICY pagamentos_restauracao_conta ON core.pagamentos_restauracao
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());

COMMENT ON COLUMN core.pagamentos_esquecida.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_esquecida.provedor IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_esquecida.recebedor IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_esquecida.empresa_id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_esquecida.id IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_esquecida.id_externo IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_esquecida.chave IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_esquecida.motivo IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_esquecida.vale IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_esquecida.vista_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_esquecida.expira_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_esquecida.acompanhar IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_esquecida.proxima_em IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_esquecida.sem_leitura_desde IS 'classe:interna';
COMMENT ON COLUMN core.pagamentos_esquecida.versao IS 'classe:interna';
ALTER TABLE core.pagamentos_esquecida ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.pagamentos_esquecida FORCE ROW LEVEL SECURITY;
CREATE POLICY pagamentos_esquecida_conta ON core.pagamentos_esquecida
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
