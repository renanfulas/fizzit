-- Controle bot/humano da conversa, com versão (C0.6; ADR-54, ADR-58, ADR-66, ADR-96).
--
-- O estado bot/humano é do core: a tomada (`assumir`), a devolução e a admissão de envio
-- conversacional usam a mesma trava desta linha e a mesma versão. O status da conversa no
-- Chatwoot não entra aqui: é sinal até o ensaio da pergunta 5 do spike (ADR-96, condição 4).
-- Conversa sem linha está com o bot, versão 0; a linha nasce na primeira trava.
--
-- `conversa_id` é o id da conversa no core (`core.conversas`). Chave (tenant_id, conversa_id),
-- RLS forçada com a política de `core/base` (ADR-18, ADR-42, ADR-94).

CREATE TABLE core.envio_controle (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    conversa_id uuid NOT NULL,
    controle text COLLATE "C" NOT NULL CHECK (controle IN ('bot', 'humano')),
    versao bigint NOT NULL CHECK (versao >= 0),
    atualizado_em timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, conversa_id)
);

-- Classe de dado por coluna (ADR-37, ADR-94).
COMMENT ON COLUMN core.envio_controle.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.envio_controle.conversa_id IS 'classe:interna';
COMMENT ON COLUMN core.envio_controle.controle IS 'classe:interna';
COMMENT ON COLUMN core.envio_controle.versao IS 'classe:interna';
COMMENT ON COLUMN core.envio_controle.atualizado_em IS 'classe:interna';

ALTER TABLE core.envio_controle ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.envio_controle FORCE ROW LEVEL SECURITY;
CREATE POLICY envio_controle_conta ON core.envio_controle
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
