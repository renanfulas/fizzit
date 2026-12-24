"""Formato ``catalogo-1``: das células da aba à carga inteira ou à recusa inteira.

Linha 1: ``formato | catalogo-1 | moeda | BRL``. Linha 2: nomes das colunas. Da 3 em diante, um item
por linha. O que não se lê sem adivinhar é erro, com linha, campo e motivo e sem o conteúdo.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Hashable, Iterable, Sequence
from decimal import Decimal
from typing import Final

from pydantic import TypeAdapter, ValidationError

from contracts.catalogo import (
    LIMITE_DE_ERROS,
    LIMITE_DE_ITENS,
    CampoDaCarga,
    CargaDeCatalogo,
    CargaRecusada,
    DescricaoDeCatalogo,
    Disponibilidade,
    ErroDaCarga,
    EscopoDoCatalogo,
    ItemDeCatalogo,
    MotivoDaRecusa,
    NomeDeCatalogo,
    chave_de_texto,
)
from contracts.conta import IdOpaco
from contracts.dinheiro import Moeda, Money

from .client import AbaLida, Celula, Linha

VERSAO: Final = "catalogo-1"
LOCALIDADE: Final = "pt_BR"

_Erro = tuple[int | None, CampoDaCarga | None, MotivoDaRecusa]
_C, _M = CampoDaCarga, MotivoDaRecusa

_COLUNAS = {campo.value: campo for campo in CampoDaCarga if campo is not _C.MOEDA}
_OBRIGATORIAS = (_C.ID, _C.NOME, _C.PRECO, _C.DISPONIBILIDADE)
_TEXTOS: dict[CampoDaCarga, TypeAdapter[str]] = {
    _C.ID: TypeAdapter(IdOpaco),
    _C.NOME: TypeAdapter(NomeDeCatalogo),
    _C.GRUPO: TypeAdapter(NomeDeCatalogo),
    _C.VARIACAO: TypeAdapter(NomeDeCatalogo),
    _C.CATEGORIA: TypeAdapter(NomeDeCatalogo),
    _C.DESCRICAO: TypeAdapter(DescricaoDeCatalogo),
}

# Vírgula nos centavos; ponto só separa milhar, e só quando há centavos ("1.234" sozinho pode ser
# milhar ou decimal). Até 999.999.999,99.
_PRECO = re.compile(
    r"(?:R\$ ?)?(?:"
    r"(0|[1-9][0-9]{0,8})(?:,([0-9]{1,2}))?"
    r"|([1-9][0-9]{0,2}(?:\.[0-9]{3}){1,2}),([0-9]{2})"
    r")"
)


def _texto(celula: Celula) -> str:
    """O texto normalizado; ``""`` se vazia. Número, lógico e erro valem pelo que se vê."""
    valor = celula.valor
    cru = valor.texto if valor is not None and valor.texto is not None else celula.exibido
    return " ".join(unicodedata.normalize("NFC", cru).split())


def _vazia(celula: Celula) -> bool:
    return not _texto(celula) and (celula.valor is None or celula.valor.texto is not None)


def _sem_valor_de_texto(celula: Celula) -> bool:
    """Erro de fórmula ou caixa de seleção, que nenhum campo aceita."""
    return celula.valor is not None and (
        celula.valor.erro is not None or celula.valor.logico is not None
    )


def _centavos(celula: Celula) -> int | None:
    """Centavos inteiros, ou ``None`` se o preço não se lê sem adivinhar.

    Célula numérica só vale se o valor guardado é exatamente o exibido: senão a planilha mostra
    um preço arredondado, ou o que se digitou virou outra coisa (data, milhar).
    """
    lido = _PRECO.fullmatch(_texto(celula))
    if lido is None or _sem_valor_de_texto(celula):
        return None
    reais = lido[1] or lido[3].replace(".", "")
    centavos = int(reais) * 100 + int((lido[2] or lido[4] or "").ljust(2, "0"))
    numero = celula.valor.numero if celula.valor is not None else None
    if numero is not None and numero != Decimal(centavos).scaleb(-2):
        return None
    return centavos or None


def _campo_de_texto(campo: CampoDaCarga, celula: Celula) -> str | None:
    """O texto dentro do contrato, ou ``None`` se inválido."""
    texto = _texto(celula)
    if _sem_valor_de_texto(celula):
        return None
    numero = celula.valor.numero if celula.valor is not None else None
    if campo is _C.ID and numero is not None and (not texto.isdecimal() or texto != str(numero)):
        return None  # o formato da célula mudaria o id: "007", "7,89E+09", data
    try:
        return _TEXTOS[campo].validate_python(texto)
    except ValidationError:
        return None


def _colunas(linha: Linha) -> tuple[dict[int, CampoDaCarga], list[_Erro]]:
    colunas: dict[int, CampoDaCarga] = {}
    conhecido = True
    for posicao, celula in enumerate(linha.celulas):
        if _vazia(celula):
            continue
        campo = _COLUNAS.get(chave_de_texto(_texto(celula)))
        if campo is None or campo in colunas.values():
            conhecido = False
        else:
            colunas[posicao] = campo
    faltam = [campo for campo in _OBRIGATORIAS if campo not in colunas.values()]
    if conhecido and not faltam:
        return colunas, []
    return colunas, [
        (2, None, _M.FORMATO_INCOMPATIVEL),
        *((2, campo, _M.AUSENTE) for campo in faltam),
    ]


def _formato(linha: Linha) -> list[_Erro]:
    celulas = linha.celulas + (Celula(),) * 4
    rotulo, versao, rotulo_da_moeda, moeda, *sobra = celulas
    if (
        chave_de_texto(_texto(rotulo)) != "formato"
        or _texto(versao) != VERSAO
        or chave_de_texto(_texto(rotulo_da_moeda)) != "moeda"
        or not all(_vazia(celula) for celula in sobra)
    ):
        return [(1, None, _M.FORMATO_INCOMPATIVEL)]
    if _vazia(moeda):
        return [(1, _C.MOEDA, _M.AUSENTE)]
    # A leitura do preço ("R$", vírgula) é do real; moeda nova pede outra versão do formato.
    return [] if _texto(moeda) == Moeda.BRL else [(1, _C.MOEDA, _M.INVALIDO)]


class _Item:
    """Campos lidos de uma linha, com os erros dela."""

    def __init__(self, numero: int, linha: Linha, colunas: dict[int, CampoDaCarga]) -> None:
        self.numero = numero
        self.textos: dict[CampoDaCarga, str] = {}
        self.preco: int | None = None
        self.disponibilidade: Disponibilidade | None = None
        self.erros: list[_Erro] = []
        preenchidos: set[CampoDaCarga] = set()
        fora = False
        for posicao, celula in enumerate(linha.celulas):
            if _vazia(celula):
                continue
            campo = colunas.get(posicao)
            if campo is None:
                fora = True
                continue
            preenchidos.add(campo)
            if not self._ler(campo, celula):
                self._errar(campo, _M.INVALIDO)
        if fora:
            self._errar(None, _M.FORMATO_INCOMPATIVEL)
        exigidos = set(_OBRIGATORIAS)
        if preenchidos & {_C.GRUPO, _C.VARIACAO}:
            exigidos |= {_C.GRUPO, _C.VARIACAO}
        for campo in exigidos - preenchidos:
            self._errar(campo, _M.AUSENTE)

    def _errar(self, campo: CampoDaCarga | None, motivo: MotivoDaRecusa) -> None:
        self.erros.append((self.numero, campo, motivo))

    def _ler(self, campo: CampoDaCarga, celula: Celula) -> bool:
        if campo is _C.PRECO:
            self.preco = _centavos(celula)
            return self.preco is not None
        if campo is _C.DISPONIBILIDADE:
            palavra = chave_de_texto(_texto(celula))
            if palavra in list(Disponibilidade):
                self.disponibilidade = Disponibilidade(palavra)
            return self.disponibilidade is not None
        texto = _campo_de_texto(campo, celula)
        if texto is not None:
            self.textos[campo] = texto
        return texto is not None

    @property
    def variacao(self) -> tuple[str, str] | None:
        grupo, variacao = self.textos.get(_C.GRUPO), self.textos.get(_C.VARIACAO)
        if grupo is None or variacao is None:
            return None
        return chave_de_texto(grupo), chave_de_texto(variacao)

    def item(self) -> ItemDeCatalogo:
        return ItemDeCatalogo.model_validate(
            {
                **{campo.value: texto for campo, texto in self.textos.items()},
                "preco": Money.model_validate({"centavos": self.preco, "moeda": Moeda.BRL}),
                "disponibilidade": self.disponibilidade,
            }
        )


def _repetidos(pares: Iterable[tuple[int, Hashable | None]]) -> list[int]:
    linhas: dict[Hashable, list[int]] = {}
    for numero, chave in pares:
        if chave is not None:
            linhas.setdefault(chave, []).append(numero)
    return [n for numeros in linhas.values() if len(numeros) > 1 for n in numeros]


def _recusar(escopo: EscopoDoCatalogo, erros: Sequence[_Erro]) -> CargaRecusada:
    ordem = [None, *CampoDaCarga]
    na_ordem = sorted(erros, key=lambda erro: (erro[0] or 0, ordem.index(erro[1])))
    return CargaRecusada(
        escopo=escopo,
        erros=tuple(
            ErroDaCarga(linha=linha, campo=campo, motivo=motivo)
            for linha, campo, motivo in na_ordem[:LIMITE_DE_ERROS]
        ),
        total_de_erros=len(erros),
    )


def interpretar(aba: AbaLida, escopo: EscopoDoCatalogo) -> CargaDeCatalogo | CargaRecusada:
    """A carga com todas as linhas, ou a recusa com um erro por problema."""
    primeira, segunda, *demais = (*aba.linhas, Linha(), Linha())
    erros = _formato(primeira)
    if any(motivo is _M.FORMATO_INCOMPATIVEL for _, _, motivo in erros):
        return _recusar(escopo, erros)
    if aba.localidade != LOCALIDADE:
        # Noutra localidade a planilha pode ter trocado "12,50" por 1250 ao digitar.
        erros.append((None, _C.PRECO, _M.FORMATO_INCOMPATIVEL))
    colunas, do_cabecalho = _colunas(segunda)
    if do_cabecalho:
        return _recusar(escopo, erros + do_cabecalho)
    preenchidas = [
        (numero, linha)
        for numero, linha in enumerate(demais, start=3)
        if not all(_vazia(celula) for celula in linha.celulas)
    ]
    if not preenchidas:
        return _recusar(escopo, [*erros, (None, None, _M.VAZIA)])
    if len(preenchidas) > LIMITE_DE_ITENS:
        return _recusar(escopo, [*erros, (None, None, _M.LIMITE_EXCEDIDO)])
    itens = [_Item(numero, linha, colunas) for numero, linha in preenchidas]
    for item in itens:
        erros += item.erros
    ids = ((item.numero, item.textos.get(_C.ID)) for item in itens)
    erros += [(numero, _C.ID, _M.REPETIDO) for numero in _repetidos(ids)]
    variacoes = ((item.numero, item.variacao) for item in itens)
    erros += [(numero, _C.VARIACAO, _M.REPETIDO) for numero in _repetidos(variacoes)]
    if erros:
        return _recusar(escopo, erros)
    return CargaDeCatalogo(
        escopo=escopo, moeda=Moeda.BRL, itens=tuple(item.item() for item in itens)
    )
