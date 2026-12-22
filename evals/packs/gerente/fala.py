"""Vocabulário fechado para testar a revisão de uma fala, sem executar instruções."""

import re
import unicodedata

from pydantic import BaseModel, ConfigDict, Field

from contracts.privacidade import redigir_cartoes


class Item(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    nome: str = Field(min_length=2, max_length=50)
    unidade: str = "Unidade"
    centavos: int = Field(gt=0, le=999999)
    disponivel: bool = True


def normalizar(texto: str) -> str:
    ascii_pt = unicodedata.normalize("NFD", texto.lower())
    return " ".join("".join(c for c in ascii_pt if not unicodedata.combining(c)).split())


_UNIDADES = ["zero", "um", "dois", "tres", "quatro", "cinco", "seis", "sete", "oito", "nove"]
_PEQUENOS = _UNIDADES + [
    "dez",
    "onze",
    "doze",
    "treze",
    "quatorze",
    "quinze",
    "dezesseis",
    "dezessete",
    "dezoito",
    "dezenove",
]
_NUMEROS = {nome: n for n, nome in enumerate(_PEQUENOS)}
_NUMEROS.update({"uma": 1, "duas": 2, "catorze": 14})
for _n, _nome in enumerate(
    ["vinte", "trinta", "quarenta", "cinquenta", "sessenta", "setenta", "oitenta", "noventa"], 2
):
    _NUMEROS[_nome] = _n * 10
    for _u, _sufixo in enumerate(_UNIDADES[1:], 1):
        _NUMEROS[f"{_nome} e {_sufixo}"] = _n * 10 + _u

_ERRO = "Confira o preço. Use, por exemplo, 13,50 ou treze reais e cinquenta centavos."


def _numero(parte: str) -> int:
    if re.fullmatch(r"[0-9]{1,4}", parte):
        return int(parte)
    if parte not in _NUMEROS:
        raise ValueError(_ERRO)
    return _NUMEROS[parte]


def ler_preco(valor: str) -> int:
    valor = re.sub(r"^r\$\s*", "", normalizar(valor))
    decimal = re.fullmatch(r"([0-9]{1,4}),([0-9]{1,2})(?: reais)?", valor)
    if decimal:
        total = int(decimal[1]) * 100 + int(decimal[2].ljust(2, "0"))
    else:
        partes = re.fullmatch(r"(.+?) (?:real|reais)(?: e (.+?)(?: centavos?)?)?", valor)
        reais, centavos = valor, "0"
        if partes:
            reais, centavos = partes[1], partes[2] or "0"
        elif valor not in _NUMEROS and " e " in valor:
            reais, centavos = valor.rsplit(" e ", 1)
            if centavos not in _NUMEROS or _NUMEROS[centavos] < 10:
                raise ValueError(_ERRO)
        if _numero(centavos) > 99:
            raise ValueError(_ERRO)
        total = _numero(reais) * 100 + _numero(centavos)
    if not 0 < total <= 999999:
        raise ValueError(_ERRO)
    return total


def _buscar(nome: str, itens: tuple[Item, ...]) -> Item:
    nome = re.sub(r"^(?:a|o) ", "", nome)
    certos = [i for i in itens if normalizar(i.nome) == nome]
    if not certos and nome in {"pequena", "grande"}:
        certos = [i for i in itens if normalizar(i.nome).endswith(" " + nome)]
    if len(certos) != 1:
        raise ValueError(
            "Qual produto? Use o nome do cardápio, como torta pequena ou torta grande."
        )
    return certos[0]


def interpretar(texto: str, itens: tuple[Item, ...]) -> tuple[Item, ...]:
    """Rejeita o conjunto inteiro se sobrar algum trecho sem interpretação."""
    if not texto.strip() or len(texto) > 360 or redigir_cartoes(texto) != texto:
        raise ValueError("Use uma frase curta, apenas com produtos e preços fictícios.")
    frase = normalizar(texto).strip(" .!")
    lembrar = re.search(
        r"(?:[,\. ]+)(?:e )?me lembr[ae] de comprar na segunda(?:[ -]feira)?$", frase
    )
    if lembrar:
        frase = frase[: lembrar.start()]
    partes = re.split(
        r"[.,](?![0-9])\s*| e (?=acabou |voltou |(?:a |o )?\w+ (?:acabou|voltou)\b)", frase
    )
    novos: dict[str, Item] = {}
    usados: set[str] = set()
    for parte in partes:
        parte = parte.removeprefix("e ").strip()
        # A transcrição pode perder o segundo "r". A tolerância fica só no verbo.
        cadastro = re.fullmatch(
            r"(?:cadastre|cadastra|cadastrar|cadastar|adicionar|adicione) ([a-z ]+) por (.+)",
            parte,
        )
        estado = re.fullmatch(r"(acabou|voltou) (.+)|(.+) (acabou|voltou)", parte)
        ajuste = re.fullmatch(r"(.+?) (?:foi (?:pra|para)|custa|por|agora custa) (.+)", parte)
        if cadastro:
            nome = cadastro[1].strip()
            if len(partes) != 1 or not 2 <= len(nome) <= 50:
                raise ValueError("Cadastre um produto de cada vez, com nome e preço.")
            if any(normalizar(i.nome) == nome for i in itens):
                raise ValueError("Esse produto já existe. Diga o nome e o novo preço.")
            # Conservar a grafia do nome original quando veio com acento.
            original = " ".join(texto.strip().split()).split(" ", 1)[1][: len(nome)]
            if normalizar(original) != nome:
                raise ValueError("Confira o nome do novo produto.")
            item = Item(
                id=f"novo-{len(itens)}", nome=original.capitalize(), centavos=ler_preco(cadastro[2])
            )
        elif estado:
            atual = _buscar(estado[2] or estado[3], itens)
            item = atual.model_copy(update={"disponivel": (estado[1] or estado[4]) == "voltou"})
        elif ajuste:
            atual = _buscar(ajuste[1], itens)
            item = atual.model_copy(update={"centavos": ler_preco(ajuste[2])})
        else:
            raise ValueError("Não entendi a frase toda. Confira o texto ou use um exemplo.")
        if item.id in usados:
            raise ValueError("Há duas instruções para o mesmo produto. Envie uma de cada vez.")
        usados.add(item.id)
        if item not in itens:
            novos[item.id] = item
    if (
        lembrar
        and sum(
            not i.disponivel and i.id == a.id and a.disponivel
            for i in novos.values()
            for a in itens
        )
        != 1
    ):
        raise ValueError("Para lembrar a compra, informe qual produto acabou.")
    if not novos:
        raise ValueError("O cardápio já está assim.")
    return tuple(novos.values())
