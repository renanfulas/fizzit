-- Conta da transação para as políticas de RLS do core (ADR-18, ADR-42, ADR-94).
--
-- Usa `current_setting` sem `missing_ok`: parâmetro nunca definido na conexão já falha. Depois de
-- um `SET LOCAL` encerrado, o parâmetro fica vazio na conexão; por isso a função também levanta
-- erro quando o valor está vazio. Consulta sem conta falha, nunca devolve zero linhas.
-- STABLE e SECURITY INVOKER: nada de SECURITY DEFINER sobre dado de conta (ADR-42).

CREATE FUNCTION core.base_conta_atual() RETURNS text
LANGUAGE plpgsql
STABLE
SECURITY INVOKER
PARALLEL SAFE
SET search_path = pg_catalog, pg_temp
AS $funcao$
DECLARE
    conta text := current_setting('app.tenant_id');
BEGIN
    IF conta IS NULL OR btrim(conta) = '' THEN
        RAISE EXCEPTION 'consulta sem conta: app.tenant_id não definido na transação'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN conta;
END
$funcao$;

COMMENT ON FUNCTION core.base_conta_atual() IS
    'Conta da transação (SET LOCAL app.tenant_id); levanta erro sem conta. Usada pelas políticas.';
