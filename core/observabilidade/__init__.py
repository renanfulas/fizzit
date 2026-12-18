"""Módulo `observabilidade` do core (ADR-78, ADR-85).

Spans sobre a API do OpenTelemetry, entregues só como `SpanSeguro`, com atributo por lista de
permissão e id de correlação (`api.iniciar_span`, `api.definir_atributo`,
`api.id_correlacao_atual`, `api.contexto_atual`, `api.retomar_contexto`). O SDK, o exportador
OTLP, o saneador de spans e a amostragem ficam em
`bootstrap/observabilidade.py` e só ligam com endpoint configurado.

Amostragem: na origem é só `ParentBased(TraceIdRatioBased(OTEL_TRACES_SAMPLER_ARG))`, com
padrão 100% no piloto (ADR-104), e `OTEL_TRACES_SAMPLER` é ignorada. Guardar sempre traces
com erro e turnos com efeito (ADR-85) não cabe na amostragem da origem, que decide no início do
trace: exige tail sampling no coletor.
"""
