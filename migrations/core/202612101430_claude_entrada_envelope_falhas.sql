-- Falhas de leitura do envelope antes de marcá-lo ilegível (M3 da revisão do gate, issue #69).
--
-- Marcar `ilegivel_em` na primeira falha de decifragem tornaria permanente um erro transitório
-- (um cofre que devolve outra chave da conta marcaria todos os pendentes). Agora cada falha soma
-- em `falhas_de_leitura`; o envelope só sai da fila depois de `LimitesDoTurno.falhas_de_leitura`
-- falhas seguidas (uma leitura boa zera), e o operador devolve à fila o que foi marcado por engano
-- (`core.entrada.api.devolver_a_fila`). Sem dado do cliente.

ALTER TABLE core.entrada_envelope
    ADD COLUMN falhas_de_leitura integer NOT NULL DEFAULT 0 CHECK (falhas_de_leitura >= 0);

COMMENT ON COLUMN core.entrada_envelope.falhas_de_leitura IS 'classe:interna';
