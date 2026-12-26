-- Resumo do que a sincronia publicou (ADR-132): a origem só vira versão nova quando muda, e a volta
-- feita por uma pessoa não é desfeita pela leitura seguinte. Nulo na volta e na publicação avulsa.
ALTER TABLE core.catalogo_publicacao
    ADD COLUMN resumo_da_carga bytea CHECK (octet_length(resumo_da_carga) = 32);
COMMENT ON COLUMN core.catalogo_publicacao.resumo_da_carga IS 'classe:interna';
