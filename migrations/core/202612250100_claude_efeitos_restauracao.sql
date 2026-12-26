-- Restauração presa ao banco (#137): o item em dúvida pela restauração ganha marcador próprio, e a
-- trava ganha o id da restauração, que o recibo da reaplicação do diário precisa repetir.
--
-- As linhas que já existem são preenchidas pela troca de tipo com `USING`, e não por `UPDATE`: o
-- dono das tabelas obedece à RLS forçada e, sem conta na sessão, não alcançaria nenhuma.

ALTER TABLE core.efeitos_operacao ADD COLUMN da_restauracao boolean NOT NULL DEFAULT false;
ALTER TABLE core.efeitos_operacao
    ALTER COLUMN da_restauracao TYPE boolean
    USING coalesce(motivo IN ('restauracao', 'restauracao_nao_efetivada'), false);
-- O que a restauração pôs em dúvida nunca volta a sair sozinho (ADR-60; critério 4).
ALTER TABLE core.efeitos_operacao ADD CONSTRAINT efeitos_operacao_da_restauracao_ck
    CHECK (NOT da_restauracao OR estado NOT IN ('pendente', 'em_voo'));

ALTER TABLE core.efeitos_trava ADD COLUMN restauracao_id uuid;
ALTER TABLE core.efeitos_trava
    ALTER COLUMN restauracao_id TYPE uuid
    USING CASE WHEN motivo = 'restauracao' THEN gen_random_uuid() END;
ALTER TABLE core.efeitos_trava ADD CONSTRAINT efeitos_trava_restauracao_ck
    CHECK ((motivo = 'restauracao') = (restauracao_id IS NOT NULL));

-- Geração do diário de exclusões que este banco conhece: o id da última restauração concluída.
-- Quem publica no diário a apresenta, e o diário recusa a de um banco que ficou para trás.
ALTER TABLE core.efeitos_marca ADD COLUMN geracao_do_diario uuid;

COMMENT ON COLUMN core.efeitos_operacao.da_restauracao IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_trava.restauracao_id IS 'classe:interna';
COMMENT ON COLUMN core.efeitos_marca.geracao_do_diario IS 'classe:interna';
