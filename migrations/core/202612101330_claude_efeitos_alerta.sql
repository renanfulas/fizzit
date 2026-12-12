-- Alerta durável de efeitos (issue #63, achado M1 da revisão da C0.4d).
--
-- O alerta nasce na mesma transação da transição que o motiva (ADR-50, ADR-68): se a transição é
-- desfeita, o alerta some junto; se é confirmada, o alerta fica gravado mesmo com o coletor fora
-- do ar. A entrega ao coletor é um passo separado, depois do commit, sem transação nem trava
-- abertas durante a chamada (ADR-89): reserva curta, coletor sem conexão, confirmação curta.
-- A entrega é pelo menos uma vez: o `id` (UUIDv7) é a chave de idempotência que o coletor usa
-- para não duplicar um alerta reentregue.
--
-- Sem dado pessoal: só módulo, motivo, uma referência opaca (UUID da operação ou da conversa),
-- ação e classe. Nunca carga, id externo (WAMID, ADR-97/ADR-98), telefone nem mensagem de erro.
-- A tabela serve a outros módulos do core pela `api` de `efeitos` (o turno de `conversas` e a
-- entrada), por isso `modulo` faz parte da linha.

CREATE TABLE core.efeitos_alerta (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    id uuid NOT NULL,
    modulo text COLLATE "C" NOT NULL CHECK (modulo ~ '^[a-z_]{1,32}$'),
    motivo text COLLATE "C" NOT NULL CHECK (motivo ~ '^[a-z_]{1,64}$'),
    referencia uuid,
    acao text COLLATE "C" CHECK (acao ~ '^[a-z_]{1,64}$'),
    classe text COLLATE "C" CHECK (classe IN ('conversacional', 'transacional')),
    criado_em timestamptz NOT NULL DEFAULT now(),
    -- Reserva da entrega: outro entregador só pega o alerta depois disto.
    entrega_ate timestamptz,
    tentativas_de_entrega integer NOT NULL DEFAULT 0 CHECK (tentativas_de_entrega >= 0),
    entregue_em timestamptz,
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT efeitos_alerta_entregue_ck CHECK (entregue_em IS NULL OR entrega_ate IS NULL)
);
-- Alertas ainda não entregues, na ordem em que nasceram.
CREATE INDEX efeitos_alerta_pendente_idx
    ON core.efeitos_alerta (tenant_id, id)
    WHERE entregue_em IS NULL;
-- Pendências por operação, para `situacao`, `listar_pendencias` e `listar_falhas`.
CREATE INDEX efeitos_alerta_referencia_idx
    ON core.efeitos_alerta (tenant_id, referencia)
    WHERE entregue_em IS NULL AND referencia IS NOT NULL;
-- Alerta da conta inteira (sem referência, ex.: `chave_indisponivel`) não se repete enquanto o
-- anterior com o mesmo motivo não for entregue: a volta seguinte não enche a fila.
CREATE UNIQUE INDEX efeitos_alerta_conta_uq
    ON core.efeitos_alerta (tenant_id, modulo, motivo)
    WHERE referencia IS NULL AND entregue_em IS NULL;

-- Classe de dado por coluna (ADR-37, ADR-94).
COMMENT ON COLUMN core.efeitos_alerta.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_alerta.id IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_alerta.modulo IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_alerta.motivo IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_alerta.referencia IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_alerta.acao IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_alerta.classe IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_alerta.criado_em IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_alerta.entrega_ate IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_alerta.tentativas_de_entrega IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_alerta.entregue_em IS 'classe:interna';

ALTER TABLE core.efeitos_alerta ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.efeitos_alerta FORCE ROW LEVEL SECURITY;
CREATE POLICY efeitos_alerta_conta ON core.efeitos_alerta
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
