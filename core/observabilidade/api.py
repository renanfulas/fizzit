"""Interface pública do módulo `observabilidade`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Usa apenas a API do OpenTelemetry (ADR-85): sem SDK configurado pelo `bootstrap/`, os spans não
gravam nada e nenhuma chamada daqui falha. Atributo nunca leva dado pessoal, por lista de
permissão: só passa chave de `CHAVES_PERMITIDAS`, e o valor precisa caber no formato restrito da
chave. Texto de domínio (canal, etapa, resultado, motivo, estado...) só passa se estiver na lista
fechada da chave em `VALORES_PERMITIDOS`; id só como UUID canônico em minúsculas, versão 4 ou 7 e
variante RFC 4122; `fizzit.tenant` só no formato de id de conta. Números têm até 7 dígitos na parte
inteira. Todo o resto é descartado. Como defesa em profundidade, texto que tenha `@` ou oito
dígitos ou mais seguidos (separados ou não por espaço, `.`, `-`, `/`, `_`, `+`, parênteses) sai
como `MASCARA`, data inclusive (pode ser nascimento), para sinalizar a tentativa. Só há duas
exceções: UUID v4/v7 em chave de id e o sufixo de data compacta (`-AAAAMMDD`, ano 2020 ou depois)
de id de modelo em `gen_ai.request.model`.

`fizzit.tenant` só aceita o id de conta do contrato `TenantId` (ADR-105): `conta-` aleatório com
verificador, que sai inteiro mesmo com oito dígitos seguidos, ou `quarentena-<celula>`. Limite
conhecido: `http.route` (modelo de rota), `gen_ai.request.model` e o nome da célula seguem formato,
não lista fechada.

O span só é exposto pelo invólucro `SpanSeguro`, que não deixa gravar evento, exceção nem
renomear. Mensagem de exceção não vai ao span, só o tipo.
"""

from __future__ import annotations

import asyncio
import contextvars
import math
import re
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import date
from enum import Enum

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.trace import (
    NonRecordingSpan,
    Span,
    SpanContext,
    Status,
    StatusCode,
    TraceFlags,
    TracerProvider,
)

from contracts.conta import PREFIXO_DO_ID_DE_CONTA, id_de_conta_valido

MASCARA = "[mascarado]"
NOME_DO_INSTRUMENTO = "fizzit.core"

AtributoValor = str | bool | int | float

_PROVEDOR_INJETADO: contextvars.ContextVar[TracerProvider | None] = contextvars.ContextVar(
    "fizzit_provedor_de_spans", default=None
)


class Formato(Enum):
    """Formato que o valor de uma chave permitida precisa ter."""

    ENUM = "enum"  # valor da lista fechada da chave em `VALORES_PERMITIDOS`
    ID = "id"  # UUID canônico em minúsculas, versão 4 ou 7, variante RFC 4122
    CONTA = "conta"  # id de conta do contrato `TenantId` (ADR-105)
    INTEIRO = "inteiro"  # int com no máximo 7 dígitos
    NUMERO = "numero"  # INTEIRO ou float finito com parte inteira de no máximo 7 dígitos
    BOOLEANO = "booleano"
    TIPO_ERRO = "tipo_erro"  # nome de classe de exceção
    METODO_HTTP = "metodo_http"
    STATUS_HTTP = "status_http"  # int de 100 a 599
    MODELO = "modelo"  # id de modelo, com sufixo opcional de data compacta (`-AAAAMMDD`)
    ROTA = "rota"  # modelo de rota (`/webhooks/{canal}`), nunca a URL com parâmetros


# Lista fechada. Chave nova entra aqui, com formato e teste, depois de conferir que não carrega dado
# pessoal nem credencial. Chave fora da lista é descartada em silêncio. `fizzit.pack` e
# `fizzit.capacidade` ficam fora: o domínio é aberto (vem dos plugins); só entram com lista fechada.
CHAVES_PERMITIDAS: Mapping[str, Formato] = {
    # Contexto do turno e da operação (domínio fechado, valores em `VALORES_PERMITIDOS`)
    "fizzit.canal": Formato.ENUM,
    "fizzit.etapa": Formato.ENUM,
    "fizzit.resultado": Formato.ENUM,
    "fizzit.motivo": Formato.ENUM,
    "fizzit.modulo": Formato.ENUM,
    "fizzit.operacao": Formato.ENUM,
    "fizzit.provedor": Formato.ENUM,
    "fizzit.modo": Formato.ENUM,
    "fizzit.estado": Formato.ENUM,
    "fizzit.ok": Formato.BOOLEANO,
    "fizzit.repetido": Formato.BOOLEANO,
    "fizzit.itens": Formato.INTEIRO,
    "fizzit.tentativa": Formato.INTEIRO,
    "fizzit.revisao": Formato.INTEIRO,
    "fizzit.versao": Formato.INTEIRO,
    "fizzit.duracao_ms": Formato.NUMERO,
    # Conta e ids opacos (nunca telefone, e-mail, documento ou nome)
    "fizzit.tenant": Formato.CONTA,
    "fizzit.loja_id": Formato.ID,
    "fizzit.conversa_id": Formato.ID,
    "fizzit.turno_id": Formato.ID,
    "fizzit.pedido_id": Formato.ID,
    "fizzit.rascunho_id": Formato.ID,
    "fizzit.efeito_id": Formato.ID,
    "fizzit.envelope_id": Formato.ID,
    # Convenções semânticas do OpenTelemetry necessárias
    "error.type": Formato.TIPO_ERRO,
    "http.request.method": Formato.METODO_HTTP,
    "http.response.status_code": Formato.STATUS_HTTP,
    "http.route": Formato.ROTA,
    "gen_ai.operation.name": Formato.ENUM,
    "gen_ai.request.model": Formato.MODELO,
    "gen_ai.usage.input_tokens": Formato.INTEIRO,
    "gen_ai.usage.output_tokens": Formato.INTEIRO,
}

# Valores aceitos por chave de domínio fechado. Ponto de partida: canais (ADR-07), etapas e estados
# do turno, do pedido, da conversa e da outbox descritos no guia e nas ADRs, módulos da ADR-78,
# fornecedores públicos e `gen_ai.operation.name` da convenção do OTel. Valor novo entra aqui, com
# teste; valor fora da lista é descartado (ou mascarado, se parecer dado pessoal).
VALORES_PERMITIDOS: Mapping[str, frozenset[str]] = {
    "fizzit.canal": frozenset({"whatsapp", "site", "instagram", "api", "equipe"}),
    "fizzit.etapa": frozenset({
        "entrada", "quarentena", "claim", "contexto", "modelo", "tool", "proposta", "aplicacao",
        "confirmacao", "fechamento", "aceite", "pagamento", "preparo", "envio", "outbox",
        "handoff", "reconciliacao", "restore", "exclusao", "transcricao",
    }),
    "fizzit.resultado": frozenset({
        "ok", "erro", "recusado", "repetido", "ignorado", "expirado", "cancelado", "handoff",
        "quarentena", "tempo_esgotado", "sem_llm",
    }),
    "fizzit.motivo": frozenset({
        "duplicado", "limite", "assinatura_invalida", "formato_invalido", "conta_divergente",
        "sem_autorizacao", "cracha_revogado", "revisao_vencida", "versao_vencida",
        "estado_incompativel", "aguardando_humano", "pagamento_pendente", "aceite_pendente",
        "expirado", "cancelado", "tempo_esgotado", "provedor_indisponivel", "sem_orcamento",
        "modelo_indisponivel", "erro_de_pack", "sem_estoque", "fora_do_horario",
    }),
    "fizzit.modulo": frozenset({
        "base", "observabilidade", "organizacao", "configuracao", "autorizacao", "contatos",
        "catalogo", "conhecimento", "recursos", "midia", "entrada", "envio", "efeitos",
        "pagamentos", "kernel", "conversas", "agente",
    }),
    "fizzit.operacao": frozenset({
        "receber", "consultar", "gravar", "enviar", "confirmar", "cancelar", "aceitar", "cobrar",
        "estornar", "reconciliar", "iniciar_preparo", "despachar", "agendar", "publicar",
        "assumir", "devolver",
    }),
    "fizzit.provedor": frozenset({
        "meta", "chatwoot", "mercado_pago", "uber", "ifood", "google", "anthropic", "fake",
    }),
    "fizzit.modo": frozenset({"llm", "sem_llm", "humano"}),
    "fizzit.estado": frozenset({
        "rascunho", "aguardando_confirmacao", "confirmado", "aguardando_aceite", "aceito",
        "aguardando_pagamento", "pago", "em_preparo", "pronto", "saiu_para_entrega", "entregue",
        "cancelado", "expirado", "recusado", "estornado", "com_bot", "aguardando_humano",
        "com_humano", "pendente", "enviado", "falhou", "quarentena",
    }),
    "gen_ai.operation.name": frozenset({
        "chat", "text_completion", "generate_content", "embeddings", "execute_tool",
    }),
}  # fmt: skip

_NOME_SPAN = re.compile(r"[a-z0-9_.]{1,64}")
_TIPO_ERRO = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_ROTA = re.compile(r"/[a-z0-9_/{}.\-]{0,63}")
# Segmentos em minúsculas separados por `-` ou `.`; a data compacta, se houver, é o último segmento.
_MODELO = re.compile(r"(?P<nome>[a-z][a-z0-9]*(?:[.\-][a-z0-9]+)*?)(?:-(?P<data>\d{8}))?")
_MAX_MODELO = 64
_ANO_MINIMO_MODELO = 2020
_PADROES = {
    Formato.TIPO_ERRO: _TIPO_ERRO,
    Formato.ROTA: _ROTA,
}
_METODOS_HTTP = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "_OTHER"})
_MAX_INTEIRO = 9_999_999  # 8 dígitos já cabem telefone fixo, CEP e data compacta
_STATUS_HTTP = range(100, 600)

# Defesa em profundidade: `@` (e-mail), ou 8 dígitos ou mais separados só por espaço e pontuação
# comum (telefone, CPF, CNPJ, CEP, RG, data). Não há isenção para data: pode ser nascimento.
_DIGITOS = re.compile(r"\d(?:[\s().\-/_+]*\d){7,}")


def parece_pessoal(valor: str) -> bool:
    """Texto com `@` ou oito dígitos ou mais seguidos, separados ou não por pontuação comum."""
    return "@" in valor or bool(_DIGITOS.search(valor))


def _data_de_modelo(compacta: str) -> bool:
    try:
        data = date(int(compacta[:4]), int(compacta[4:6]), int(compacta[6:]))
    except ValueError:
        return False
    return data.year >= _ANO_MINIMO_MODELO


def _id_de_modelo(valor: str) -> AtributoValor | None:
    if len(valor) > _MAX_MODELO:
        return None
    achado = _MODELO.fullmatch(valor)
    if achado is None:
        return None
    nome, data = achado.group("nome"), achado.group("data")
    if data is not None and _data_de_modelo(data):
        return MASCARA if parece_pessoal(nome) else valor
    return MASCARA if parece_pessoal(valor) else valor


_VERSOES_UUID = frozenset({4, 7})


def _uuid_aceito(valor: str) -> bool:
    """UUID canônico em minúsculas, versão 4 ou 7, variante RFC 4122.

    Os bits fixos de versão e variante barram o UUID forjado só com dígitos (`0000...-0119...`).
    """
    try:
        lido = uuid.UUID(valor)
    except ValueError:
        return False
    return str(lido) == valor and lido.variant == uuid.RFC_4122 and lido.version in _VERSOES_UUID


def _texto_no_formato(formato: Formato, chave: str, valor: str) -> bool:
    if formato is Formato.ENUM:
        return valor in VALORES_PERMITIDOS.get(chave, frozenset())
    if formato is Formato.ID:
        return _uuid_aceito(valor)
    if formato is Formato.CONTA:
        return id_de_conta_valido(valor)
    if formato is Formato.METODO_HTTP:
        return valor in _METODOS_HTTP
    padrao = _PADROES.get(formato)
    return padrao is not None and bool(padrao.fullmatch(valor))


def _inteiro_pequeno(valor: object) -> int | None:
    if isinstance(valor, int) and not isinstance(valor, bool) and abs(valor) <= _MAX_INTEIRO:
        return valor
    return None


def _float_pequeno(valor: float) -> float | None:
    if math.isfinite(valor) and abs(math.trunc(valor)) <= _MAX_INTEIRO:
        return valor
    return None


def _valor_seguro(formato: Formato, chave: str, valor: object) -> AtributoValor | None:
    """Devolve o valor aceito, `MASCARA` ou `None` (descartar)."""
    if formato is Formato.BOOLEANO:
        return valor if isinstance(valor, bool) else None
    if formato is Formato.INTEIRO:
        return _inteiro_pequeno(valor)
    if formato is Formato.STATUS_HTTP:
        inteiro = _inteiro_pequeno(valor)
        return inteiro if inteiro is not None and inteiro in _STATUS_HTTP else None
    if formato is Formato.NUMERO:
        if isinstance(valor, float):
            return _float_pequeno(valor)
        return _inteiro_pequeno(valor)
    if not isinstance(valor, str):
        return None
    if formato is Formato.MODELO:
        return _id_de_modelo(valor)
    if formato is Formato.ID and _uuid_aceito(valor):
        return valor  # UUID v4/v7 aleatório pode ter oito dígitos seguidos: não mascarar
    if (
        formato is Formato.CONTA
        and valor.startswith(PREFIXO_DO_ID_DE_CONTA)
        and id_de_conta_valido(valor)
    ):
        return valor  # idem para o id de conta aleatório
    if parece_pessoal(valor):
        return MASCARA
    return valor if _texto_no_formato(formato, chave, valor) else None


def sanitizar_atributos(atributos: Mapping[str, object]) -> dict[str, AtributoValor]:
    """Devolve só os atributos de chave permitida com valor no formato da chave."""
    seguros: dict[str, AtributoValor] = {}
    for chave, valor in atributos.items():
        formato = CHAVES_PERMITIDAS.get(chave)
        if formato is None:
            continue
        aceito = _valor_seguro(formato, chave, valor)
        if aceito is not None:
            seguros[chave] = aceito
    return seguros


def nome_de_span_valido(nome: str) -> bool:
    """Nome de span: `[a-z0-9_.]`, até 64 caracteres e sem sequência longa de dígitos."""
    return bool(_NOME_SPAN.fullmatch(nome)) and not parece_pessoal(nome)


class SpanSeguro:
    """Invólucro do span: só grava atributo sanitizado. Não expõe evento, exceção nem nome."""

    __slots__ = ("__span",)

    def __init__(self, span: Span) -> None:
        self.__span = span

    def definir_atributo(self, chave: str, valor: object) -> None:
        """Grava o atributo se a chave for permitida e o valor couber no formato dela."""
        self.definir_atributos({chave: valor})

    def definir_atributos(self, atributos: Mapping[str, object]) -> None:
        for chave, valor in sanitizar_atributos(atributos).items():
            self.__span.set_attribute(chave, valor)

    def esta_gravando(self) -> bool:
        return self.__span.is_recording()


def definir_atributo(span: SpanSeguro, chave: str, valor: object) -> None:
    """Atalho para `span.definir_atributo(chave, valor)`."""
    span.definir_atributo(chave, valor)


# Encerramento de gerador ou tarefa cancelada não é erro do turno.
_NAO_E_ERRO = (GeneratorExit, asyncio.CancelledError)


@contextmanager
def usar_provedor(provedor: TracerProvider) -> Iterator[None]:
    """Injeta o provedor dos spans no contexto atual (testes), sem tocar no provedor global.

    Vale para todo `iniciar_span` sem `provedor` explícito dentro do bloco, inclusive nas threads
    que copiam o contexto. O provedor global do OpenTelemetry só aceita uma troca por processo.
    """
    token = _PROVEDOR_INJETADO.set(provedor)
    try:
        yield
    finally:
        _PROVEDOR_INJETADO.reset(token)


@contextmanager
def iniciar_span(
    nome: str,
    atributos: Mapping[str, object] | None = None,
    *,
    provedor: TracerProvider | None = None,
    raiz: bool = False,
) -> Iterator[SpanSeguro]:
    """Abre um span filho do span atual (ou raiz) e o encerra ao sair do bloco.

    `nome` segue `^[a-z0-9_.]+$` (até 64 caracteres, sem sequência longa de dígitos); fora disso,
    `ValueError` antes de abrir o span. `provedor` substitui o provedor global (testes).
    `raiz=True` abre o span num contexto vazio, sem pai (nem o span corrente nem um contexto remoto
    anexado): é como a entrada nasce o trace. Em exceção,
    marca o span com erro e o tipo da exceção, sem a mensagem, e a repropaga; `GeneratorExit` e
    `CancelledError` não marcam erro.
    """
    if not nome_de_span_valido(nome):
        raise ValueError("nome de span inválido: use só [a-z0-9_.], sem dado do cliente")
    escolhido = provedor if provedor is not None else _PROVEDOR_INJETADO.get()
    tracer = trace.get_tracer(NOME_DO_INSTRUMENTO, tracer_provider=escolhido)
    with tracer.start_as_current_span(
        nome,
        context=otel_context.Context() if raiz else None,
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        seguro = SpanSeguro(span)
        if atributos:
            seguro.definir_atributos(atributos)
        try:
            yield seguro
        except _NAO_E_ERRO:
            raise
        except BaseException as erro:
            seguro.definir_atributo("error.type", type(erro).__name__)
            span.set_status(Status(StatusCode.ERROR))
            raise


def id_correlacao_atual() -> str | None:
    """Id de correlação (ADR-06): o trace id do span atual em 32 hexadecimais, ou `None`."""
    contexto = trace.get_current_span().get_span_context()
    if not contexto.is_valid:
        return None
    return format(contexto.trace_id, "032x")


# Contexto do trace gravado no envelope, na fila e na outbox (ADR-85): o `traceparent` do W3C
# (versão 00), só com minúsculas e sem identificador zerado. Nasce do span corrente do próprio
# servidor; nunca se lê de cabeçalho nem de campo do cliente.
FORMATO_DO_TRACEPARENT = r"^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$"
_TRACEPARENT = re.compile(FORMATO_DO_TRACEPARENT)
_ZEROS_TRACE = "0" * 32
_ZEROS_SPAN = "0" * 16


def contexto_atual() -> str | None:
    """O `traceparent` do span atual, para gravar no envelope, na fila e na outbox.

    `None` sem span gravando (SDK desligado ou fora de um span): nada a retomar depois.
    """
    contexto = trace.get_current_span().get_span_context()
    if not contexto.is_valid:
        return None
    return (
        f"00-{format(contexto.trace_id, '032x')}-{format(contexto.span_id, '016x')}-"
        f"{format(int(contexto.trace_flags) & 0xFF, '02x')}"
    )


def traceparent_valido(valor: object) -> bool:
    """`valor` é um `traceparent` no formato fechado, sem trace nem span zerados."""
    if type(valor) is not str or _TRACEPARENT.fullmatch(valor) is None:
        return False
    return valor[3:35] != _ZEROS_TRACE and valor[36:52] != _ZEROS_SPAN


@contextmanager
def retomar_contexto(traceparent: str | None) -> Iterator[None]:
    """Retoma o trace gravado: os spans abertos no bloco entram no mesmo trace.

    Só aceita o que `contexto_atual` gravou. `None` ou valor fora do formato não faz nada (o
    bloco roda com o contexto de agora): contexto ruim nunca derruba o turno nem o envio.
    """
    if not traceparent_valido(traceparent):
        yield
        return
    assert traceparent is not None
    partes = traceparent.split("-")
    remoto = SpanContext(
        trace_id=int(partes[1], 16),
        span_id=int(partes[2], 16),
        is_remote=True,
        trace_flags=TraceFlags(int(partes[3], 16)),
    )
    token = otel_context.attach(trace.set_span_in_context(NonRecordingSpan(remoto)))
    try:
        yield
    finally:
        otel_context.detach(token)
