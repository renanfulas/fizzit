-- Último sinal do atendente já aplicado ao controle da conversa (C0.24; ADR-115).
--
-- O humano que escreve assume a conversa, e o que encerra o atendimento a devolve ao bot. A leitura
-- relê a mesma página várias vezes: a marca do registro já aplicado evita que ele valha de novo e
-- desfaça uma troca de controle posterior. Leva o id da mensagem (dado pessoal, ADR-98), só cifrado.
--
-- `nao_vista_desde` é a hora da mensagem de cliente que o atendente não viu: a resposta dele, dada
-- pelo celular, foi registrada depois dela, e o provedor já não mostra o cliente esperando.

ALTER TABLE core.entrada_leitura
    ADD COLUMN sinal_do_atendente_cifrado bytea
        CHECK (octet_length(sinal_do_atendente_cifrado) > 0),
    ADD COLUMN nao_vista_desde timestamptz;
CREATE INDEX entrada_leitura_nao_vista_idx
    ON core.entrada_leitura (tenant_id, canal_id, nao_vista_desde)
    WHERE nao_vista_desde IS NOT NULL;
COMMENT ON COLUMN core.entrada_leitura.sinal_do_atendente_cifrado IS 'classe:pessoal';
COMMENT ON COLUMN core.entrada_leitura.nao_vista_desde IS 'classe:interna';
