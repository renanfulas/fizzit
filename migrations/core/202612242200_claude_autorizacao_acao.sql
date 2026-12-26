-- A auditoria so aceita acao da matriz (ADR-21; issue #134, B6).
-- A lista acompanha `core.autorizacao.dominio.matriz.Acao` (um teste compara as duas).

ALTER TABLE core.autorizacao_auditoria
    ADD CONSTRAINT autorizacao_auditoria_acao_conhecida CHECK (acao IN (
        'ler_conversas', 'ler_pedidos', 'ler_estoque', 'ler_catalogo', 'ler_financeiro',
        'ler_configuracao', 'ler_relatorios', 'exportar', 'gerir_crachas'
    ));
