"""Tradução entre o contrato e a Messages API. Funções puras, sem rede."""

from __future__ import annotations

import json
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from contracts.ferramentas import ChamadaDeFerramenta
from contracts.proposta import Proposta
from contracts.provedor_de_modelo import (
    ChamadasDoModelo,
    CodigoDaFalhaDoModelo,
    FalaDaLoja,
    FalaDoCliente,
    FalhaDoModelo,
    Mensagem,
    PedidoAoModelo,
    RespostaDoModelo,
    UsoDeTokens,
)

INICIO_PELA_LOJA = "[A conversa começou pela loja.]"
MARCA_DE_TRANSCRICAO = "[Transcrição automática de áudio ou imagem do cliente]\n"
EM_BRANCO = "[mensagem em branco]"

# Restrições que a API recusa (minItems só vale 0 ou 1). Viram texto na descrição, e quem confere
# de verdade é o modelo Pydantic do contrato.
_SO_NA_DESCRICAO = {
    "minimum": "Mínimo",
    "maximum": "Máximo",
    "maxItems": "Máximo de itens",
}


# ---------------------------------------------------------------------------------------------
# Pedido
# ---------------------------------------------------------------------------------------------


def corpo_do_pedido(pedido: PedidoAoModelo, esforco: str | None) -> bytes:
    """O JSON do pedido. As instruções vão em ``system``; fala e resultado de tool, nunca."""
    saida: dict[str, Any] = {
        "format": {"type": "json_schema", "schema": _esquema(pedido.esquema_da_proposta)}
    }
    if esforco is not None:
        saida["effort"] = esforco
    corpo: dict[str, Any] = {
        "model": pedido.modelo,
        "max_tokens": pedido.maximo_de_tokens,
        # Tools e instruções se repetem entre conversas da conta: o cache cobre as duas.
        "system": [
            {
                "type": "text",
                "text": pedido.instrucoes,
                "cache_control": {"type": "ephemeral"},
            }
        ],
        "messages": _mensagens(pedido.mensagens),
        "output_config": saida,
    }
    if pedido.ferramentas:
        corpo["tools"] = [
            {
                "name": f.nome.value,
                "description": f.descricao,
                "input_schema": _esquema(f.esquema_dos_argumentos),
                "strict": True,
            }
            for f in pedido.ferramentas
        ]
    # Só ASCII: um surrogate solto no histórico quebraria o `encode` com o pedido dentro do erro.
    return json.dumps(corpo, separators=(",", ":")).encode()


def _mensagens(mensagens: tuple[Mensagem, ...]) -> list[dict[str, Any]]:
    """Mensagens com papéis alternados; os resultados de um passo vão juntos, como a API pede."""
    saida: list[dict[str, Any]] = []
    for mensagem in mensagens:
        papel, blocos = _blocos(mensagem)
        if not saida and papel == "assistant":  # a API exige começar pelo usuário
            saida.append({"role": "user", "content": [_texto(INICIO_PELA_LOJA)]})
        if saida and saida[-1]["role"] == papel:
            saida[-1]["content"].extend(blocos)
        else:
            saida.append({"role": papel, "content": blocos})
    return saida


def _blocos(mensagem: Mensagem) -> tuple[str, list[dict[str, Any]]]:
    if isinstance(mensagem, FalaDoCliente):
        marca = MARCA_DE_TRANSCRICAO if mensagem.transcrita else ""
        return "user", [_texto(mensagem.texto, marca)]
    if isinstance(mensagem, FalaDaLoja):
        return "assistant", [_texto(mensagem.texto)]
    if isinstance(mensagem, ChamadasDoModelo):
        return "assistant", [
            {"type": "tool_use", "id": c.id, "name": c.nome, "input": _objeto(c.argumentos)}
            for c in mensagem.chamadas
        ]
    return "user", [
        {
            "type": "tool_result",
            "tool_use_id": mensagem.chamada,
            "content": mensagem.conteudo,
            "is_error": mensagem.erro,
        }
    ]


def _texto(texto: str, marca: str = "") -> dict[str, Any]:
    # A API recusa bloco só com espaços.
    return {"type": "text", "text": marca + (texto if texto.strip() else EM_BRANCO)}


def _objeto(argumentos: str) -> dict[str, Any]:
    try:
        lido = json.loads(argumentos)
    except (ValueError, RecursionError):
        return {}
    return lido if isinstance(lido, dict) else {}


def _esquema(texto: str) -> Any:
    return _adaptar(json.loads(texto))


def _adaptar(no: Any) -> Any:
    """Schema no subconjunto que a API aceita, com todo campo obrigatório (``null`` onde cabe)."""
    if isinstance(no, list):
        return [_adaptar(valor) for valor in no]
    if not isinstance(no, dict):
        return no
    saida: dict[str, Any] = {}
    limites: list[str] = []
    for chave, valor in no.items():
        if chave in ("properties", "$defs"):  # as chaves são nomes, não palavras do JSON Schema
            saida[chave] = {nome: _adaptar(definicao) for nome, definicao in valor.items()}
        elif chave in _SO_NA_DESCRICAO:
            limites.append(f"{_SO_NA_DESCRICAO[chave]}: {valor}.")
        elif chave == "minItems":
            saida[chave] = min(valor, 1)
        elif chave not in ("default", "minLength", "maxLength"):
            saida[chave] = _adaptar(valor)
    if limites:
        saida["description"] = " ".join([*filter(None, [saida.get("description")]), *limites])
    if no.get("type") == "object":
        saida["required"] = list(saida.setdefault("properties", {}))
        saida["additionalProperties"] = False
    return saida


# ---------------------------------------------------------------------------------------------
# Resposta
# ---------------------------------------------------------------------------------------------


class _DoClaude(BaseModel):
    # Campo novo na resposta não é erro: o provedor pode acrescentar.
    model_config = ConfigDict(frozen=True, extra="ignore", hide_input_in_errors=True)


class _Uso(_DoClaude):
    input_tokens: Annotated[int, Field(ge=0)]
    output_tokens: Annotated[int, Field(ge=0)]
    cache_creation_input_tokens: Annotated[int | None, Field(ge=0)] = None
    cache_read_input_tokens: Annotated[int | None, Field(ge=0)] = None


class _Mensagem(_DoClaude):
    model: str
    stop_reason: str | None
    content: Annotated[list[dict[str, Any]], Field(repr=False)]
    usage: _Uso


def ler_resposta(corpo: bytes) -> RespostaDoModelo:
    """A resposta no contrato, ou ``FalhaDoModelo`` com o uso cobrado. Não conserta saída."""
    mensagem = _abrir(corpo)
    if mensagem is None:
        raise FalhaDoModelo(CodigoDaFalhaDoModelo.SAIDA_INVALIDA)
    u = mensagem.usage
    uso = UsoDeTokens(
        # `input_tokens` não inclui o que passou pelo cache.
        entrada=u.input_tokens
        + (u.cache_creation_input_tokens or 0)
        + (u.cache_read_input_tokens or 0),
        saida=u.output_tokens,
    )
    if mensagem.stop_reason == "refusal":
        raise FalhaDoModelo(CodigoDaFalhaDoModelo.RECUSA, uso=uso)
    resposta = _montar(mensagem, uso)
    if resposta is None:
        raise FalhaDoModelo(CodigoDaFalhaDoModelo.SAIDA_INVALIDA, uso=uso)
    return resposta


def _abrir(corpo: bytes) -> _Mensagem | None:
    try:
        return _Mensagem.model_validate_json(corpo)
    except ValidationError:
        return None


def _montar(mensagem: _Mensagem, uso: UsoDeTokens) -> RespostaDoModelo | None:
    """Só nos dois fins completos; cortada ou fora do schema (`max_tokens` etc.) dá ``None``."""
    try:
        if mensagem.stop_reason == "tool_use":
            chamadas = tuple(
                ChamadaDeFerramenta(
                    id=b["id"],
                    nome=b["name"],
                    argumentos=json.dumps(b["input"], ensure_ascii=False),
                )
                for b in mensagem.content
                if b.get("type") == "tool_use"
            )
            return RespostaDoModelo(modelo=mensagem.model, uso=uso, chamadas=chamadas)
        # Chamada num fim que não é o dela: o contrato manda não ficar com a proposta.
        chamou = any(b.get("type") == "tool_use" for b in mensagem.content)
        if mensagem.stop_reason == "end_turn" and not chamou:
            textos = [b["text"] for b in mensagem.content if b.get("type") == "text"]
            proposta = Proposta.model_validate_json(textos[-1])
            return RespostaDoModelo(modelo=mensagem.model, uso=uso, proposta=proposta)
    except (ValidationError, KeyError, IndexError):
        pass
    return None
