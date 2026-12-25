-- Retenção da entrada (issue #230; ADR-39, ADR-49, ADR-127).
--
-- A limpeza roda no papel da aplicação, em lotes, e precisa apagar das duas trilhas da entrada,
-- que antes só aceitavam acréscimo (#46, B5). O banco segura o prazo: linha com menos de 90 dias
-- não sai, qualquer que seja a configuração ou o erro de quem chama. Apagar cedo de
-- `core.entrada_evento` faria uma mensagem antiga ser lida e respondida de novo.

CREATE FUNCTION core.entrada_trilha_no_prazo() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    -- O argumento do gatilho é a coluna de tempo da tabela.
    IF (to_jsonb(OLD) ->> TG_ARGV[0])::timestamptz > clock_timestamp() - interval '90 days' THEN
        RAISE EXCEPTION 'trilha da entrada ainda no prazo de retenção não se apaga';
    END IF;
    RETURN OLD;
END;
$$;
CREATE TRIGGER entrada_evento_no_prazo
    BEFORE DELETE ON core.entrada_evento
    FOR EACH ROW EXECUTE FUNCTION core.entrada_trilha_no_prazo('recebido_em');
CREATE TRIGGER entrada_quarentena_descarte_no_prazo
    BEFORE DELETE ON core.entrada_quarentena_descarte
    FOR EACH ROW EXECUTE FUNCTION core.entrada_trilha_no_prazo('descartado_em');

-- O que já venceu, do mais antigo. O registro do que o atendente fez (namespace `atendente...`) não
-- entra: apagado, ele voltaria a trocar quem atende a conversa (ADR-115).
CREATE INDEX entrada_envelope_consumido_idx
    ON core.entrada_envelope (tenant_id, consumido_em, id) WHERE consumido_em IS NOT NULL;
CREATE INDEX entrada_evento_recebido_idx
    ON core.entrada_evento (tenant_id, recebido_em, id) WHERE NOT starts_with(namespace, 'atendente');
CREATE INDEX entrada_quarentena_descarte_em_idx
    ON core.entrada_quarentena_descarte (tenant_id, descartado_em, id);
