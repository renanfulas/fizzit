"""Módulo `observabilidade` do core (ADR-78, ADR-85).

Spans e atributos sobre a API do OpenTelemetry, com atributo sem dado pessoal e id de correlação
(`api.iniciar_span`, `api.definir_atributo`, `api.id_correlacao_atual`). O SDK, o exportador OTLP
e a amostragem ficam em `bootstrap/observabilidade.py` e só ligam com endpoint configurado.
"""
