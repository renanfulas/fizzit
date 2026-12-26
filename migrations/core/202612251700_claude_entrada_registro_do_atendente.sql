-- O registro do atendente não se apaga (issue #230; ADR-115, ADR-129).
--
-- `core.entrada_evento` guarda também o que o atendente fez na conversa (namespace `atendente...`).
-- Apagado, ele contaria como novo na releitura e trocaria quem atende: a conversa do bot voltaria
-- para uma pessoa, ou a de uma pessoa voltaria para o bot. Até aqui quem o poupava era só o filtro
-- da limpeza, porque o gatilho do prazo olha a idade, e a hora gravada é a da mensagem.
--
-- Vale para qualquer papel. A exclusão de conta (#134) precisa de um caminho controlado.

CREATE FUNCTION core.entrada_registro_do_atendente_fica() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'registro do atendente não se apaga';
END;
$$;
CREATE TRIGGER entrada_evento_do_atendente
    BEFORE DELETE ON core.entrada_evento
    FOR EACH ROW WHEN (starts_with(OLD.namespace, 'atendente'))
    EXECUTE FUNCTION core.entrada_registro_do_atendente_fica();
