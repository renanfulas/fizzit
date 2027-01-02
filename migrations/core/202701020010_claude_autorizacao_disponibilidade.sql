-- Quem confirma ou propõe uma pausa fica na auditoria (ADR-143, item 2). A lista acompanha
-- `core.autorizacao.dominio.matriz.Acao` (um teste compara as duas).

ALTER TABLE core.autorizacao_auditoria
    DROP CONSTRAINT autorizacao_auditoria_acao_conhecida,
    ADD CONSTRAINT autorizacao_auditoria_acao_conhecida CHECK (acao IN (
        'ler_conversas', 'ler_pedidos', 'ler_estoque', 'ler_catalogo', 'ler_financeiro',
        'ler_configuracao', 'ler_relatorios', 'exportar', 'gerir_crachas',
        'reenviar_envio', 'descartar_envio', 'alterar_disponibilidade'
    ));
