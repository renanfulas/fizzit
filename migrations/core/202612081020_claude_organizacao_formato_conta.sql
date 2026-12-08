-- Formato da conta nas tabelas de organização (ADR-18, ADR-94).
--
-- A sessão de `core/base` já recusa conta fora do formato antes do banco; o CHECK é defesa em
-- profundidade para quem aplicar `app.tenant_id` por outro caminho. Mesmo formato de
-- `core.base.infra.sessao.FORMATO_CONTA`: minúsculas, dígitos e hífen, até 64 caracteres.

ALTER TABLE core.organizacao_empresa
    ADD CONSTRAINT organizacao_empresa_tenant_formato CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$');
ALTER TABLE core.organizacao_marca
    ADD CONSTRAINT organizacao_marca_tenant_formato CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$');
ALTER TABLE core.organizacao_loja
    ADD CONSTRAINT organizacao_loja_tenant_formato CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$');
ALTER TABLE core.organizacao_local_estoque
    ADD CONSTRAINT organizacao_local_estoque_tenant_formato
    CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$');
ALTER TABLE core.organizacao_loja_marca
    ADD CONSTRAINT organizacao_loja_marca_tenant_formato CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$');
ALTER TABLE core.organizacao_local_estoque_loja
    ADD CONSTRAINT organizacao_local_estoque_loja_tenant_formato
    CHECK (tenant_id ~ '^[a-z0-9-]{1,64}$');
