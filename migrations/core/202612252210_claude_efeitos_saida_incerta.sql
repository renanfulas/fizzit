-- A dúvida de que a mensagem saiu não se apaga (issue #137, B3; ADR-131).
--
-- `saida_incerta` liga quando uma pessoa reenvia uma operação que pode já ter saído, e quando um
-- restore devolve uma escalada que pode ter sido reenviada depois do ponto. Sem ela, a escalada
-- seguinte, por recusas, diria que nada saiu. Nenhuma linha existente precisa dela: nada foi
-- reenviado por decisão até aqui, e o motivo de cada escalada já diz se há dúvida.

ALTER TABLE core.efeitos_operacao ADD COLUMN saida_incerta boolean NOT NULL DEFAULT false;
COMMENT ON COLUMN core.efeitos_operacao.saida_incerta IS 'classe:interna';
