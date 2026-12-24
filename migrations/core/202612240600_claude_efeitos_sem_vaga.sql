-- Desde quando o envio não sai por falta de vaga no pool de chamadas (#158). Nulo depois de
-- qualquer tentativa que chegou a ter vaga.
ALTER TABLE core.efeitos_operacao ADD COLUMN sem_vaga_desde timestamptz;

COMMENT ON COLUMN core.efeitos_operacao.sem_vaga_desde IS 'classe:interna';
