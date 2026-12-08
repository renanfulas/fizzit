"""Divisão de texto em trechos para a ingestão da base de conhecimento (ADR-78).

Regra pura, sem banco, rede, embeddings nem carregadores de fonte: recebe um texto e devolve
trechos ordenados, cada um com no máximo `tamanho` caracteres e, entre vizinhos, uma sobreposição de
até `sobreposicao` caracteres para não cortar o sentido ao meio. Quem chama (a ingestão, na onda 3)
decide a fonte, o título e os metadados; o divisor não os conhece.

A quebra tenta, nesta ordem, parágrafo (`\n\n`), linha (`\n`), palavra (` `) e, por último,
caractere, de modo que um trecho só rompe uma palavra quando ela sozinha excede o `tamanho`.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

TAMANHO_PADRAO = 1000
SOBREPOSICAO_PADRAO = 150
_SEPARADORES = ("\n\n", "\n", " ", "")
_CARACTERES_POR_TOKEN = 4


class Trecho(BaseModel):
    """Um trecho da base de conhecimento, pronto para virar embedding."""

    model_config = ConfigDict(frozen=True)

    indice: int = Field(ge=0, description="Posição do trecho no texto de origem, a partir de 0")
    texto: str = Field(min_length=1)
    estimativa_tokens: int = Field(ge=1, description="Estimativa grosseira: 4 caracteres por token")


def dividir_em_trechos(
    texto: str,
    *,
    tamanho: int = TAMANHO_PADRAO,
    sobreposicao: int = SOBREPOSICAO_PADRAO,
) -> list[Trecho]:
    """Divide `texto` em trechos de até `tamanho` caracteres.

    Texto vazio ou só de espaços devolve lista vazia. `tamanho` precisa ser positivo e
    `sobreposicao` não pode ser negativa (`ValueError`). A sobreposição efetiva fica limitada a
    `tamanho // 2`: cada trecho novo traz ao menos metade de conteúdo novo, e o número de trechos
    fica proporcional a `len(texto) / tamanho` (sobreposição quase igual ao tamanho geraria um
    trecho por caractere). Trecho que, depois de tirar o espaço das bordas, ficaria contido no
    anterior (só acrescentou espaço em branco) é descartado.
    """
    if tamanho < 1:
        raise ValueError("tamanho do trecho deve ser positivo")
    if sobreposicao < 0:
        raise ValueError("sobreposição não pode ser negativa")
    limpo = texto.strip()
    if not limpo:
        return []
    efetiva = min(sobreposicao, tamanho // 2)
    partes = [limpo] if len(limpo) <= tamanho else _dividir(limpo, _SEPARADORES, tamanho, efetiva)
    return [
        Trecho(
            indice=indice,
            texto=parte,
            estimativa_tokens=max(1, len(parte) // _CARACTERES_POR_TOKEN),
        )
        for indice, parte in enumerate(partes)
    ]


def _dividir(
    texto: str, separadores: tuple[str, ...], tamanho: int, sobreposicao: int
) -> list[str]:
    posicao = next(i for i, s in enumerate(separadores) if s == "" or s in texto)
    separador = separadores[posicao]
    restantes = separadores[posicao + 1 :]
    pedacos = texto.split(separador) if separador else list(texto)

    resultado: list[str] = []
    pequenos: list[str] = []
    for pedaco in pedacos:
        if not pedaco:
            continue
        if len(pedaco) <= tamanho:
            pequenos.append(pedaco)
            continue
        resultado.extend(_juntar(pequenos, separador, tamanho, sobreposicao))
        pequenos = []
        resultado.extend(_dividir(pedaco, restantes, tamanho, sobreposicao))
    resultado.extend(_juntar(pequenos, separador, tamanho, sobreposicao))
    return resultado


def _juntar(pedacos: list[str], separador: str, tamanho: int, sobreposicao: int) -> list[str]:
    """Agrupa pedaços pequenos em trechos de até `tamanho`, repetindo a cauda como sobreposição."""
    trechos: list[str] = []
    atual: list[str] = []
    total = 0  # comprimento de `separador.join(atual)`
    # Se desde o último trecho só entrou espaço em branco, o próximo, sem as bordas, cabe no
    # anterior; nesse caso ele não é emitido.
    conteudo_novo = False
    for pedaco in pedacos:
        if atual and total + len(separador) + len(pedaco) > tamanho:
            if conteudo_novo:
                trechos.append(separador.join(atual).strip())
            conteudo_novo = False
            while atual and (
                total > sobreposicao or total + len(separador) + len(pedaco) > tamanho
            ):
                total -= len(atual[0]) + (len(separador) if len(atual) > 1 else 0)
                atual.pop(0)
        total += len(pedaco) + (len(separador) if atual else 0)
        atual.append(pedaco)
        conteudo_novo = conteudo_novo or bool(pedaco.strip())
    if atual and conteudo_novo:
        trechos.append(separador.join(atual).strip())
    return [t for t in trechos if t]
