-- Releitura exigida antes de refazer uma resposta (C0.21; ADR-110).
--
-- A resposta recusada porque a conversa mudou devolve as mensagens dela à fila. Quem mudou a conversa
-- pode ter sido um humano, e a leitura que o viu pode ter sido gravada antes da devolução. Por isso a
-- conversa só volta a um turno depois de uma leitura planejada com esta exigência (`reler_desde`) já
-- gravada: é ela que tira da fila o que o humano respondeu. Enquanto espera, a conversa fica devida.
-- `vista_do_turno_cifrada` é a última mensagem que o último turno viu (dado pessoal, ADR-98): a
-- releitura volta até ela, e não só até a última leitura, que pode já ter passado do humano.

ALTER TABLE core.entrada_leitura
    ADD COLUMN reler_desde timestamptz,
    ADD COLUMN vista_do_turno_cifrada bytea CHECK (octet_length(vista_do_turno_cifrada) > 0),
    ADD CONSTRAINT entrada_leitura_reler_ck CHECK (reler_desde IS NULL OR devida_em IS NOT NULL);
CREATE INDEX entrada_leitura_reler_idx
    ON core.entrada_leitura (tenant_id, reler_desde, id) WHERE reler_desde IS NOT NULL;
COMMENT ON COLUMN core.entrada_leitura.reler_desde IS 'classe:interna';
COMMENT ON COLUMN core.entrada_leitura.vista_do_turno_cifrada IS 'classe:pessoal';
