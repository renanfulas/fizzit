-- Contato do consumidor com dado pessoal cifrado e índice cego por conta (ADR-11, ADR-37, ADR-95).
--
-- Telefone e e-mail: coluna cifrada com a chave da conta (`bytea`) e coluna de índice cego
-- (`v<n>:<64 hex>`, HMAC calculado na aplicação com a chave do índice da conta). Nome e endereço
-- ficam só cifrados: não se busca por eles. Toda coluna pessoal tem classe `pessoal`, inclusive o
-- índice (dado pessoal pseudonimizado, ADR-95). Busca só por igualdade, com tenant_id primeiro:
-- nada de LIKE, prefixo nem ordenação pelo índice. Unicidade por (conta, índice do telefone).
-- Chave (tenant_id, id) com UUIDv7 e RLS forçada (ADR-18, ADR-42, ADR-49, ADR-94).

CREATE TABLE core.contatos_contato (
    tenant_id text NOT NULL CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$'),
    id uuid NOT NULL,
    telefone_cifrado bytea NOT NULL CHECK (octet_length(telefone_cifrado) >= 29),
    telefone_indice text NOT NULL CHECK (telefone_indice ~ '^v[0-9]+:[0-9a-f]{64}$'),
    email_cifrado bytea CHECK (octet_length(email_cifrado) >= 29),
    email_indice text CHECK (email_indice ~ '^v[0-9]+:[0-9a-f]{64}$'),
    nome_cifrado bytea CHECK (octet_length(nome_cifrado) >= 29),
    endereco_cifrado bytea CHECK (octet_length(endereco_cifrado) >= 29),
    criado_em timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    CONSTRAINT contatos_contato_telefone_uq UNIQUE (tenant_id, telefone_indice),
    CONSTRAINT contatos_contato_email_par CHECK ((email_cifrado IS NULL) = (email_indice IS NULL))
);
CREATE INDEX contatos_contato_email_idx
    ON core.contatos_contato (tenant_id, email_indice) WHERE email_indice IS NOT NULL;

-- Classe de dado por coluna (ADR-37, ADR-94).
COMMENT ON COLUMN core.contatos_contato.tenant_id IS 'classe:interna';
COMMENT ON COLUMN core.contatos_contato.id IS 'classe:interna';
COMMENT ON COLUMN core.contatos_contato.telefone_cifrado IS 'classe:pessoal';
COMMENT ON COLUMN core.contatos_contato.telefone_indice IS 'classe:pessoal';
COMMENT ON COLUMN core.contatos_contato.email_cifrado IS 'classe:pessoal';
COMMENT ON COLUMN core.contatos_contato.email_indice IS 'classe:pessoal';
COMMENT ON COLUMN core.contatos_contato.nome_cifrado IS 'classe:pessoal';
COMMENT ON COLUMN core.contatos_contato.endereco_cifrado IS 'classe:pessoal';
COMMENT ON COLUMN core.contatos_contato.criado_em IS 'classe:interna';

ALTER TABLE core.contatos_contato ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.contatos_contato FORCE ROW LEVEL SECURITY;
CREATE POLICY contatos_contato_conta ON core.contatos_contato
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
