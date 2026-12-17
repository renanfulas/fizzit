-- Contexto do trace no envelope e na outbox (C0.7b; ADR-06, ADR-85).
--
-- O `traceparent` (W3C, versão 00) nasce do span do próprio servidor na entrada e é gravado com o
-- envelope (fila do turno) e com a operação da outbox; o worker e o despachante o retomam, de modo
-- que entrada, fila, turno, outbox e envio caem no mesmo trace. Nunca vem de campo do cliente.
-- Coluna anulável: sem SDK configurado não há span gravando e nada a retomar. Formato fechado:
-- 55 caracteres, minúsculas, sem trace nem span zerados.

ALTER TABLE core.entrada_envelope
    ADD COLUMN traceparent text COLLATE "C" CHECK (
        traceparent ~ '^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$'
        AND traceparent !~ '^00-0{32}-' AND traceparent !~ '^00-[0-9a-f]{32}-0{16}-'
    );
ALTER TABLE core.efeitos_operacao
    ADD COLUMN traceparent text COLLATE "C" CHECK (
        traceparent ~ '^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$'
        AND traceparent !~ '^00-0{32}-' AND traceparent !~ '^00-[0-9a-f]{32}-0{16}-'
    );

COMMENT ON COLUMN core.entrada_envelope.traceparent IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_operacao.traceparent IS 'classe:interna';
