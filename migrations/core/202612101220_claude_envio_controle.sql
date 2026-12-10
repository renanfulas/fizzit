-- Controle bot/humano da conversa, com versão (C0.6; ADR-54, ADR-58, ADR-66, ADR-96).
--
-- Uma linha por conversa do core (`conversa_id`, o id estável de `core.conversas_conversa`): quem
-- está no controle e a versão, que sobe a cada troca. A tomada pelo humano, a devolução ao bot, o
-- registro da resposta do bot e a admissão de envio da outbox (`ConferenteDoControle`) travam a
-- mesma linha com `FOR UPDATE`: a mensagem conversacional com versão antiga nunca sai. O estado do
-- Chatwoot não entra aqui (ADR-96, condição 4). Conversa sem linha está com o bot, versão 0.
--
-- Chave com tenant_id primeiro e RLS forçada com a política de `core/base` (ADR-18, ADR-42, ADR-94).

CREATE TABLE core.envio_controle (
    tenant_id text NOT NULL
        CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$' AND NOT starts_with(tenant_id, 'quarentena-')),
    conversa_id uuid NOT NULL,
    controle text COLLATE "C" NOT NULL CHECK (controle IN ('bot', 'humano')),
    versao bigint NOT NULL CHECK (versao >= 0),
    atualizado_em timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, conversa_id)
);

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
