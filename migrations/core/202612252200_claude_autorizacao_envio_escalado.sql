-- Decisão do gerente sobre o envio escalado (issue #137, B3; ADR-131).
--
-- A auditoria é o registro de quem decidiu, o quê, quando e sobre qual operação. Cada decisão tem a
-- sua ação, então a trilha imutável responde sozinha, sem tabela nova. A lista acompanha
-- `core.autorizacao.dominio.matriz.Acao` (um teste compara as duas).

ALTER TABLE core.autorizacao_auditoria
    DROP CONSTRAINT autorizacao_auditoria_acao_conhecida,
    ADD CONSTRAINT autorizacao_auditoria_acao_conhecida CHECK (acao IN (
        'ler_conversas', 'ler_pedidos', 'ler_estoque', 'ler_catalogo', 'ler_financeiro',
        'ler_configuracao', 'ler_relatorios', 'exportar', 'gerir_crachas',
        'reenviar_envio', 'descartar_envio'
    ));
