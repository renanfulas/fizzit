-- Operações não terminadas por agregado (C0.21): o turno espera a resposta anterior da conversa.

CREATE INDEX efeitos_operacao_agregado_idx
    ON core.efeitos_operacao (tenant_id, agregado_tipo, agregado_id)
    WHERE estado IN ('pendente', 'em_voo', 'desconhecida');
