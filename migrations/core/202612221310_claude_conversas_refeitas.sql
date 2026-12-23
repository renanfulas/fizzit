-- Resposta refeita: a mesma mensagem volta em outro turno (C0.21; ADR-110).
--
-- `refeitas` nulo: o turno vale para a mensagem. Preenchido: a resposta daquele turno foi encerrada
-- sem envio, e o número diz quantas vezes a mensagem já foi refeita, contando esta. A mensagem segue
-- em no máximo um turno que vale.

ALTER TABLE core.conversas_turno_envelope
    ADD COLUMN refeitas integer CHECK (refeitas >= 0),
    DROP CONSTRAINT conversas_turno_envelope_pkey,
    ADD PRIMARY KEY (tenant_id, turno_id, envelope_id);
CREATE UNIQUE INDEX conversas_turno_envelope_vale_uq
    ON core.conversas_turno_envelope (tenant_id, envelope_id) WHERE refeitas IS NULL;
CREATE INDEX conversas_turno_envelope_refeitas_idx
    ON core.conversas_turno_envelope (tenant_id, envelope_id) WHERE refeitas IS NOT NULL;
COMMENT ON COLUMN core.conversas_turno_envelope.refeitas IS 'classe:interna';
