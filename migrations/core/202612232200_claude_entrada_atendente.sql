-- Último sinal do atendente já aplicado ao controle da conversa (C0.24; ADR-115).
--
-- O humano que escreve assume a conversa, e o que encerra o atendimento a devolve ao bot. A leitura
-- relê a mesma página várias vezes: a marca do registro já aplicado evita que ele valha de novo e
-- desfaça uma troca de controle posterior. Leva o id da mensagem (dado pessoal, ADR-98), só cifrado.

ALTER TABLE core.entrada_leitura
    ADD COLUMN sinal_do_atendente_cifrado bytea
        CHECK (octet_length(sinal_do_atendente_cifrado) > 0);
COMMENT ON COLUMN core.entrada_leitura.sinal_do_atendente_cifrado IS 'classe:pessoal';
