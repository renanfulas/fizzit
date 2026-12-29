-- Escolha estruturada de botão ou lista, recebida de evento autenticado (C2.7).
-- Cifrada pela chave da conta, com tabela, linha e campo como dados associados.
-- Envelopes anteriores seguem legíveis com o campo nulo.
ALTER TABLE core.entrada_envelope
    ADD COLUMN opcao_id_cifrado bytea CHECK (octet_length(opcao_id_cifrado) > 0),
    ADD CONSTRAINT entrada_envelope_opcao_sozinha_ck CHECK (
        opcao_id_cifrado IS NULL OR (texto_cifrado IS NULL AND cardinality(midias) = 0)
    );
COMMENT ON COLUMN core.entrada_envelope.opcao_id_cifrado IS 'classe:pessoal';
