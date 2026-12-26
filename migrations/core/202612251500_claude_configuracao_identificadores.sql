-- Os identificadores da candidata são os do conteúdo (issue #256): sem isso, SQL direto gravaria uma
-- versão que se diz de um modelo e roda outro, e a trilha e a medição apontariam o errado.
-- `IS NOT DISTINCT FROM` porque campo ausente no conteúdo daria nulo, que um CHECK aceita.

ALTER TABLE core.configuracao_candidata
    ADD CONSTRAINT configuracao_candidata_identificadores_do_conteudo CHECK (
        modelo IS NOT DISTINCT FROM conteudo ->> 'modelo'
        AND pack IS NOT DISTINCT FROM conteudo #>> '{pack,nome}'
        AND versao_do_pack IS NOT DISTINCT FROM conteudo #>> '{pack,versao}'
    );
