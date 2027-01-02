-- Nome cadastral da empresa: o de quem recebe, como o banco do pagador o mostra (C2.10, ADR-136).
-- Cifrado com a chave da conta. Sem ele, o link de pagamento não sai.

ALTER TABLE core.organizacao_empresa ADD COLUMN nome_cadastral_cifrado bytea;

COMMENT ON COLUMN core.organizacao_empresa.nome_cadastral_cifrado IS 'classe:pessoal';
