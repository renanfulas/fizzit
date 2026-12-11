-- Id do evento da entrada como dado pessoal: cifrado e deduplicado por índice cego (issue #54).
--
-- ADR-98 trata o WAMID como dado pessoal (classe `pessoal`, ADR-37). Hoje o `id_evento` é o id da
-- mensagem por instalação do Chatwoot (ADR-96), nunca o WAMID; esta migração é defesa em
-- profundidade para um transporte que use o WAMID como id do evento. Nas quatro tabelas da
-- entrada que guardavam `id_evento` em claro (`entrada_evento`, `entrada_quarentena`,
-- `entrada_quarentena_descarte` e `entrada_envelope`, este da C0.6), a coluna em claro sai e
-- entram:
--
-- - `id_evento_cifrado`: AES-GCM com a chave da conta (na quarentena e no descarte, a chave da
--   pseudo-conta `quarentena-<celula>`, ADR-97), dado associado com tabela, linha e campo;
-- - `id_evento_indice`: índice cego `v<n>:<64 hex>` (HMAC-SHA256 com a chave de índice da conta,
--   finalidade `id_evento` e versão na mensagem, ADR-95), calculado na aplicação. Nenhum id em
--   claro vai ao SQL, nem como parâmetro.
--
-- A deduplicação passa a ser `UNIQUE (tenant_id, namespace, id_evento_indice)`; a aplicação
-- consulta todas as versões vivas do índice antes de gravar, sob trava consultiva, para que uma
-- reentrega com índice `v1` depois da troca para `v2` não seja admitida duas vezes (ADR-98).
--
-- Sem perder deduplicação: o SQL não tem a chave da conta para calcular o índice de linhas
-- antigas. As tabelas nunca foram ligadas a uma rota no `bootstrap/` (issue #46), então estão vazias
-- em toda instalação; se alguma tiver linha, o `ADD COLUMN ... NOT NULL` sem valor padrão falha e
-- a migração inteira é desfeita (o executor roda cada arquivo numa transação), sem apagar nada. Uma
-- instalação com dado nessas tabelas precisaria de migração em duas fases com reindexação pela
-- aplicação antes de remover a coluna em claro.

-- core.entrada_evento: deduplicação durável da admissão na conta.
ALTER TABLE core.entrada_evento DROP CONSTRAINT entrada_evento_dedup_uq;
ALTER TABLE core.entrada_evento DROP COLUMN id_evento;
ALTER TABLE core.entrada_evento
    ADD COLUMN id_evento_cifrado bytea NOT NULL CHECK (octet_length(id_evento_cifrado) > 0),
    ADD COLUMN id_evento_indice text COLLATE "C" NOT NULL
        CHECK (id_evento_indice ~ '^v[1-9][0-9]{0,4}:[0-9a-f]{64}$');
ALTER TABLE core.entrada_evento
    ADD CONSTRAINT entrada_evento_dedup_uq UNIQUE (tenant_id, namespace, id_evento_indice);

-- core.entrada_quarentena: deduplicação na pseudo-conta da célula.
ALTER TABLE core.entrada_quarentena DROP CONSTRAINT entrada_quarentena_dedup_uq;
ALTER TABLE core.entrada_quarentena DROP COLUMN id_evento;
ALTER TABLE core.entrada_quarentena
    ADD COLUMN id_evento_cifrado bytea NOT NULL CHECK (octet_length(id_evento_cifrado) > 0),
    ADD COLUMN id_evento_indice text COLLATE "C" NOT NULL
        CHECK (id_evento_indice ~ '^v[1-9][0-9]{0,4}:[0-9a-f]{64}$');
ALTER TABLE core.entrada_quarentena
    ADD CONSTRAINT entrada_quarentena_dedup_uq UNIQUE (tenant_id, namespace, id_evento_indice);

-- core.entrada_quarentena_descarte: registro sem conteúdo do que venceu.
ALTER TABLE core.entrada_quarentena_descarte DROP CONSTRAINT entrada_quarentena_descarte_uq;
ALTER TABLE core.entrada_quarentena_descarte DROP COLUMN id_evento;
ALTER TABLE core.entrada_quarentena_descarte
    ADD COLUMN id_evento_cifrado bytea NOT NULL CHECK (octet_length(id_evento_cifrado) > 0),
    ADD COLUMN id_evento_indice text COLLATE "C" NOT NULL
        CHECK (id_evento_indice ~ '^v[1-9][0-9]{0,4}:[0-9a-f]{64}$');
ALTER TABLE core.entrada_quarentena_descarte
    ADD CONSTRAINT entrada_quarentena_descarte_uq
        UNIQUE (tenant_id, namespace, id_evento_indice, recebido_em);

-- core.entrada_envelope: segunda barreira contra dois envelopes do mesmo evento.
ALTER TABLE core.entrada_envelope DROP CONSTRAINT entrada_envelope_evento_uq;
ALTER TABLE core.entrada_envelope DROP COLUMN id_evento;
ALTER TABLE core.entrada_envelope
    ADD COLUMN id_evento_cifrado bytea NOT NULL CHECK (octet_length(id_evento_cifrado) > 0),
    ADD COLUMN id_evento_indice text COLLATE "C" NOT NULL
        CHECK (id_evento_indice ~ '^v[1-9][0-9]{0,4}:[0-9a-f]{64}$');
ALTER TABLE core.entrada_envelope
    ADD CONSTRAINT entrada_envelope_evento_uq UNIQUE (tenant_id, namespace, id_evento_indice);

-- Classe de dado (ADR-37, ADR-95, ADR-98): o cifrado e o índice cego são pessoais.
COMMENT ON COLUMN core.entrada_evento.id_evento_cifrado IS 'classe:pessoal';
COMMENT ON COLUMN core.entrada_evento.id_evento_indice IS 'classe:pessoal';
COMMENT ON COLUMN core.entrada_quarentena.id_evento_cifrado IS 'classe:pessoal';
COMMENT ON COLUMN core.entrada_quarentena.id_evento_indice IS 'classe:pessoal';
COMMENT ON COLUMN core.entrada_quarentena_descarte.id_evento_cifrado IS 'classe:pessoal';
COMMENT ON COLUMN core.entrada_quarentena_descarte.id_evento_indice IS 'classe:pessoal';
COMMENT ON COLUMN core.entrada_envelope.id_evento_cifrado IS 'classe:pessoal';
COMMENT ON COLUMN core.entrada_envelope.id_evento_indice IS 'classe:pessoal';
