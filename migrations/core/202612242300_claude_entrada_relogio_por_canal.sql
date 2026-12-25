-- Alerta `relogio_adiantado` por canal (issue #227; ADR-110).
--
-- O alerta era da conta: um canal adiantado escondia o outro, e não se sabia qual conferir. Ele
-- passa a levar a referência da linha do canal, e o silêncio entre repetições é anotado nela, como
-- o de `varredura_parada` em `parada_alertada_em`.

ALTER TABLE core.entrada_varredura ADD COLUMN relogio_alertado_em timestamptz;
COMMENT ON COLUMN core.entrada_varredura.relogio_alertado_em IS 'classe:interna';
