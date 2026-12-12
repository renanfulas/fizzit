-- Classe de `core.efeitos_operacao.id_externo` passa a interna (ADR-100, item 2(a); issue #67).
--
-- Corrige o cabeçalho de `202612101000_claude_efeitos_outbox.sql`, que dizia que o id devolvido
-- pelo provedor "pode embutir o telefone (WAMID)" e por isso tinha classe pessoal em texto claro.
-- Pela ADR-98 (item 5) e pela ADR-96, a coluna guarda só o id do transporte (o do Chatwoot),
-- opaco e nunca WAMID: `id_externo_valido` (core/efeitos/dominio/modelos.py) recusa, no envio, na
-- reconciliação, na gravação e na leitura, o texto que contém WAMID real e o texto com forma de
-- telefone (`^\+?\d{10,15}$`); um id recusado não chega à coluna, e a operação fica `aceita` sem
-- id, com o alerta `id_externo_fora_do_contrato`. `Recibo.id_externo` (contracts/canal.py) já é
-- `interna`.
--
-- Escopo: vale para ids de provedores cujo contrato declare id opaco não pessoal. Provedor novo
-- cujo id seja pessoal ou financeiro (ADR-37) reabre a classe antes de usar a outbox; se ela
-- voltar a pessoal, a coluna passa a cifrada e a busca por ela exige índice cego (ADR-95). Como
-- interna, a coluna não entra na exportação do titular e sai com a exclusão da conta. Risco que
-- sobra: um id em outro formato com telefone embutido (dígitos com separador, base64 sem o
-- prefixo `wamid.`) não é detectado e depende do contrato do transporte e do kit do conector
-- (X0.4). Sem mudança de dados nem de estrutura: só o comentário de classe.

COMMENT ON COLUMN core.efeitos_operacao.id_externo IS 'classe:interna';
