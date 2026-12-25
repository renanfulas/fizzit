-- Regras de `VersaoPublicada` (contracts/medicao.py) repetidas no banco (issue #256): identificador de
-- versão com forma de telefone (dez dígitos seguidos) ou de id de mensagem não entra nem por SQL
-- direto. O espaço separa as colunas: ele não cabe no formato de nenhuma delas.

ALTER TABLE learning.medicao_fatos
    ADD CONSTRAINT medicao_fatos_versao_sem_contato CHECK (
        (configuracao || ' ' || modelo || ' ' || prompt || ' ' || versao_do_pack) !~ '[0-9]{10}'
        AND (configuracao || ' ' || modelo || ' ' || prompt || ' ' || versao_do_pack)
            !~* '(^| )wamid'
    );
