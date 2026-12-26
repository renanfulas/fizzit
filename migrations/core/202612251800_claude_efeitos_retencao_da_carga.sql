-- Prazo da carga das operações terminadas (issue #230; ADR-130).
--
-- A carga é o texto que foi ao cliente. Passado o prazo, ela sai e a linha da operação fica: é a
-- origem gravada que impede repetir o efeito (critério 4). Só operação terminada e já sem
-- acompanhamento de entrega pode ficar sem carga. Pela mesma regra, operação sem carga nunca volta
-- à fila, e a escalada a conserva, porque uma pessoa ainda decide sobre ela.

ALTER TABLE core.efeitos_operacao
    ALTER COLUMN carga_cifrada DROP NOT NULL,
    ADD CONSTRAINT efeitos_operacao_sem_carga_ck CHECK (
        carga_cifrada IS NOT NULL
        OR (estado IN ('aceita', 'falhou', 'bloqueada') AND status_proxima_em IS NULL)
    );

-- O que a limpeza ainda tem a apagar, do mais antigo.
CREATE INDEX efeitos_operacao_carga_idx
    ON core.efeitos_operacao (tenant_id, atualizada_em, id)
    WHERE carga_cifrada IS NOT NULL
        AND estado IN ('aceita', 'falhou', 'bloqueada') AND status_proxima_em IS NULL;
