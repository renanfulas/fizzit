"""Interface pública do módulo `observabilidade`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Usa apenas a API do OpenTelemetry (ADR-85): sem SDK configurado pelo `bootstrap/`, os spans não
gravam nada e nenhuma chamada daqui falha. Atributo nunca leva dado pessoal: chave de dado pessoal
é recusada, valor que pareça e-mail ou número de telefone, CPF ou CNPJ é mascarado e valor que não
seja texto, número ou booleano é descartado. Mensagem de exceção não vai ao span, só o tipo.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.trace import Span, Status, StatusCode

MASCARA = "[mascarado]"
NOME_DO_INSTRUMENTO = "fizzit.core"

AtributoValor = str | bool | int | float

# Termos que, como palavra da chave, indicam dado pessoal ou texto do cliente.
_TERMOS_PALAVRA = frozenset(
    {
        "nome", "name", "sobrenome", "fone", "phone", "celular", "mobile", "msisdn", "wa_id",
        "rua", "cep", "cpf", "cnpj", "mail", "texto", "text", "body", "conteudo", "content",
        "prompt", "resposta", "response", "address", "street", "message",
    }
)  # fmt: skip
# Termos longos o bastante para valer também como trecho de palavra ("telefonecliente").
_TERMOS_TRECHO = ("telefone", "endereco", "address", "email", "mensagem", "celular", "phone")

_SEPARADOR = re.compile(r"[^a-z0-9]+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
_NUMERO_LONGO = re.compile(r"\+?\d[\d\s().\-]{8,}\d")


def _chave_pessoal(chave: str) -> bool:
    minuscula = _CAMEL.sub("_", chave).lower()
    palavras = {p for p in _SEPARADOR.split(minuscula) if p}
    if palavras & _TERMOS_PALAVRA:
        return True
    compacta = _SEPARADOR.sub("", minuscula)
    return any(termo in compacta for termo in _TERMOS_TRECHO)


def _valor_pessoal(valor: str) -> bool:
    if _EMAIL.search(valor):
        return True
    return any(
        sum(c.isdigit() for c in trecho.group()) >= 10 for trecho in _NUMERO_LONGO.finditer(valor)
    )


def sanitizar_atributos(atributos: Mapping[str, object]) -> dict[str, AtributoValor]:
    """Devolve só os atributos seguros: recusa chave pessoal, mascara valor pessoal."""
    seguros: dict[str, AtributoValor] = {}
    for chave, valor in atributos.items():
        if _chave_pessoal(chave):
            continue
        if isinstance(valor, str):
            seguros[chave] = MASCARA if _valor_pessoal(valor) else valor
        elif isinstance(valor, bool | int | float):
            seguros[chave] = valor
    return seguros


def definir_atributo(span: Span, chave: str, valor: object) -> None:
    """Grava um atributo no span depois de sanitizar chave e valor."""
    for k, v in sanitizar_atributos({chave: valor}).items():
        span.set_attribute(k, v)


@contextmanager
def iniciar_span(nome: str, atributos: Mapping[str, object] | None = None) -> Iterator[Span]:
    """Abre um span filho do span atual (ou raiz) e o encerra ao sair do bloco.

    Em exceção, marca o span com erro e o tipo da exceção, sem a mensagem, e a repropaga.
    """
    tracer = trace.get_tracer(NOME_DO_INSTRUMENTO)
    with tracer.start_as_current_span(
        nome, record_exception=False, set_status_on_exception=False
    ) as span:
        if atributos:
            for chave, valor in sanitizar_atributos(atributos).items():
                span.set_attribute(chave, valor)
        try:
            yield span
        except BaseException as erro:
            span.set_attribute("error.type", type(erro).__name__)
            span.set_status(Status(StatusCode.ERROR))
            raise


def id_correlacao_atual() -> str | None:
    """Id de correlação (ADR-06): o trace id do span atual em 32 hexadecimais, ou `None`."""
    contexto = trace.get_current_span().get_span_context()
    if not contexto.is_valid:
        return None
    return format(contexto.trace_id, "032x")
