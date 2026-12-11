-- Envelope que não decifra sai da fila sem travar a conversa (achado A2 do issue #69).
--
-- O worker lê os pendentes envelope a envelope; o que não abre com a chave da conta (rotação de
-- chave, linha corrompida) é marcado em `ilegivel_em` e sai da fila do turno, com alerta, em vez de
-- segurar a conversa e, com muitas conversas assim, a fila da conta inteira. O envelope continua
-- na tabela, cifrado, para investigação. Pendente passa a ser `consumido_em IS NULL AND
-- ilegivel_em IS NULL`; um envelope nunca é consumido e ilegível ao mesmo tempo.

ALTER TABLE core.entrada_envelope ADD COLUMN ilegivel_em timestamptz;
ALTER TABLE core.entrada_envelope
    ADD CONSTRAINT entrada_envelope_saida_ck CHECK (consumido_em IS NULL OR ilegivel_em IS NULL);

COMMENT ON COLUMN core.entrada_envelope.ilegivel_em IS 'classe:interna';
