-- Credencial de pagamento só na loja ou na empresa, nunca na marca (ADR-45, ADR-19).
--
-- O recebedor do Pix vem da empresa da loja que vendeu. A marca não tem empresa e se liga a lojas
-- de empresas diferentes (relação N:N): pagamento na marca mandaria o Pix de uma loja para o
-- recebedor de outra empresa. A `api` de `organizacao` já recusa antes do banco; o CHECK é defesa
-- em profundidade contra gravação por outro caminho.

ALTER TABLE core.organizacao_credencial
    ADD CONSTRAINT organizacao_credencial_pagamento_sem_marca
    CHECK (tipo <> 'pagamento' OR marca_id IS NULL);
