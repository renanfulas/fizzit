"""Nomes e famílias do cardápio usado no turno, sem preço ou dado da loja."""

import re
from dataclasses import dataclass

from evals.packs.gerente.fala import normalizar

_SEM_APELIDO = {
    "o",
    "a",
    "os",
    "as",
    "um",
    "uma",
    "pedido",
    "loja",
    "menu",
    "cardapio",
    "produto",
    "porcao",
    "unidade",
    "pacote",
}


@dataclass(frozen=True)
class Mencoes:
    padroes: dict[str, str]
    frase_sem_nomes: str
    ambiguos: tuple[str, ...] = ()
    trecho: tuple[int, int] | None = None


def _limitar(palavra: str) -> str:
    return rf"(?<!\w){palavra}(?!\w)"


def _grupo(palavras: set[str]) -> str:
    opcoes = "|".join(re.escape(p) for p in sorted(palavras, key=lambda p: (-len(p), p)))
    return rf"(?:{opcoes})"


def _formas(nome: str) -> tuple[str, str | None]:
    cabeca, _, complemento = nome.partition(" ")
    plural = cabeca + "s" if cabeca and cabeca[-1] in "aeiou" else cabeca
    cabecas = _grupo({cabeca, plural})
    completo = cabecas + (" " + re.escape(complemento) if complemento else "")
    apelido = None if cabeca in _SEM_APELIDO else _limitar(cabecas)
    return _limitar(completo), apelido


def localizar(frase: str, nomes: dict[str, str]) -> Mencoes:
    """O nome completo tem precedência sobre a família de produtos."""
    formas = {codigo: _formas(normalizar(nome)) for codigo, nome in nomes.items() if nome.strip()}
    coberto: set[int] = set()
    completo: dict[tuple[int, int], list[str]] = {}
    for codigo, (padrao, _) in formas.items():
        for trecho in re.finditer(padrao, frase):
            completo.setdefault(trecho.span(), []).append(codigo)

    padroes: dict[str, str] = {}
    for (inicio, fim), candidatos in sorted(
        completo.items(), key=lambda t: (t[0][0] - t[0][1], t[0][0])
    ):
        intervalo = set(range(inicio, fim))
        if intervalo & coberto:
            continue
        palavra = frase[inicio:fim]
        if " " not in palavra:
            candidatos = sorted(
                set(candidatos)
                | {
                    k
                    for k, (_, apelido) in formas.items()
                    if apelido is not None and re.fullmatch(apelido, palavra)
                }
            )
        if len(candidatos) > 1:
            return Mencoes({}, frase, tuple(sorted(candidatos)), (inicio, fim))
        codigo = candidatos[0]
        padroes[codigo] = formas[codigo][0]
        coberto.update(intervalo)

    # Marca apenas descrições completas como nomes. Uma família não encobre ingredientes.
    sem_nomes = "".join(" " if pos in coberto else letra for pos, letra in enumerate(frase))
    familias: dict[tuple[int, int], list[str]] = {}
    for codigo, (_, apelido) in formas.items():
        if apelido is None:
            continue
        for trecho in re.finditer(apelido, sem_nomes):
            familias.setdefault(trecho.span(), []).append(codigo)
    for (inicio, fim), candidatos in familias.items():
        if set(candidatos) == {"P", "G"}:
            continue  # A conversa existente pergunta o tamanho da torta sem presumir um.
        if len(candidatos) > 1:
            return Mencoes({}, frase, tuple(sorted(candidatos)), (inicio, fim))
        codigo = candidatos[0]
        if re.match(r"\s+(?:d[eoas]|com|sem|sabor)\b", frase[fim:]):
            return Mencoes({}, frase, (codigo,))
        apelido = formas[codigo][1]
        assert apelido is not None
        padroes.setdefault(codigo, apelido)
        coberto.update(range(inicio, fim))
    sem_mencoes = "".join(" " if pos in coberto else letra for pos, letra in enumerate(frase))
    return Mencoes(padroes, sem_mencoes)
