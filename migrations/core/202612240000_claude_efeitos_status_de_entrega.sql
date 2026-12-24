-- Status de entrega depois do envio aceito (issue #204; ADR-116).
--
-- O provedor pode aceitar a mensagem e recusá-la depois. A operação aceita cuja ação é uma
-- mensagem de canal fica em acompanhamento na própria linha, agendado na transação que a encerra:
-- `status_proxima_em` diz quando reler e é nulo quando não há mais o que reler; `status_vence_em` é
-- o prazo, com uma leitura no fim dele. Do provedor só ficam o status e o código de falha, que são
-- dígitos: nunca o texto do erro. RLS é a da tabela.

ALTER TABLE core.efeitos_operacao
    ADD COLUMN status_proxima_em timestamptz,
    ADD COLUMN status_vence_em timestamptz,
    ADD COLUMN status_leituras integer NOT NULL DEFAULT 0 CHECK (status_leituras >= 0),
    ADD COLUMN status_de_entrega text COLLATE "C" CHECK (
        status_de_entrega IN ('enviada', 'entregue', 'lida', 'falhou')
    ),
    ADD COLUMN codigo_da_falha text COLLATE "C" CHECK (codigo_da_falha ~ '^[0-9]{1,6}$'),
    ADD CONSTRAINT efeitos_operacao_status_ck CHECK (
        status_proxima_em IS NULL OR (status_vence_em IS NOT NULL AND estado = 'aceita')
    );

CREATE INDEX efeitos_operacao_status_idx
    ON core.efeitos_operacao (tenant_id, status_proxima_em)
    WHERE status_proxima_em IS NOT NULL;

COMMENT ON COLUMN core.efeitos_operacao.status_proxima_em IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.status_vence_em IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.status_leituras IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.status_de_entrega IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.codigo_da_falha IS 'classe:interna';
