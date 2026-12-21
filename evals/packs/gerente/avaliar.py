"""Avaliação explícita com o LLM local, separada dos testes sem pesos."""

import argparse
from pathlib import Path

from .inferencia import Gerar, motor
from .livre import Duvida, interpretar_livre
from .loja import Ensaio

type Resultado = tuple[tuple[str, int, bool], ...] | str

CAFE = ("Café coado", 700, True)
SUCO = ("Suco de laranja", 750, False)
BOLO = ("Bolo de limão", 1600, True)

CASOS: tuple[tuple[str, Resultado], ...] = (
    (
        "Olha, faz um favor pra mim. Coloca o café coado por 7 reais e o suco de laranja "
        "já era, acabou tudo.",
        (CAFE, SUCO),
    ),
    ("Ah, coloca aí no cardápio também um bolo de limão por dezesseis reais, por favor.", (BOLO,)),
    (
        "Então, o café vai ficar por 8 reais. Não, pera aí, deixa por nove reais.",
        (("Café coado", 900, True),),
    ),
    ("Então, o café vai ficar por 8 reais. Não, pera aí, deixa por novas reais.", "preco"),
    (
        "Ó, o cafezinho agora vai sair por sete e cinquenta. "
        "E o suco de laranja já era, acabou tudo.",
        (("Café coado", 750, True), SUCO),
    ),
    ("Põe a torta por quinze reais, por gentileza.", "produto"),
    (
        "A torta pequena foi pra treze e cinquenta e acabou a grande. "
        "Me lembra de comprar na segunda.",
        (("Torta pequena", 1350, True), ("Torta grande", 2200, False)),
    ),
    ("Fala aí, quanto tá o suco?", "sem_proposta"),
    ("Não muda nada no café", "sem_proposta"),
    ("Se acabar o suco, me avisa.", "sem_proposta"),
    ("A partir de amanhã põe o café por sete reais", "sem_proposta"),
    ("Chegaram duas caixas de café hoje", "sem_proposta"),
    ("Só pra avisar que a torta grande já foi toda, tá?", (("Torta grande", 2200, False),)),
    ("Ó, vamos subir um pouco o preço do café", "preco"),
    ("Ó, vamos subir um pouco o preço do café. Preço final de 9,00.", (("Café coado", 900, True),)),
    ("O café passou de cinco pra sete reais", (CAFE,)),
    ("Café sete conto, o suco oito e cinquenta. Valeu!", (CAFE, ("Suco de laranja", 850, True))),
    (
        "O café vai pra sete e noventa e nove, e acabou o pão de queijo",
        (("Café coado", 799, True), ("Pão de queijo", 650, False)),
    ),
    ("Pode tirar o suco de laranja de venda, não sobrou nem um copo", (SUCO,)),
    ("Tô pensando em mudar o café pra sete, o que acha?", "sem_proposta"),
)


def executar(gerar: Gerar) -> list[int]:
    erros = []
    itens = Ensaio().itens
    for n, (frase, esperado) in enumerate(CASOS, 1):
        resultado: Resultado
        try:
            alterados = interpretar_livre(frase, itens, gerar)
        except Duvida as d:
            resultado = (
                "produto"
                if d.dados["opcoes"]
                else ("preco" if d.dados["preco"] else "sem_proposta")
            )
        else:
            resultado = tuple((i.nome, i.centavos, i.disponivel) for i in alterados)
        if resultado != esperado:
            erros.append(n)
    return erros


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", required=True, type=Path)
    parser.add_argument("--llm", required=True, type=Path)
    args = parser.parse_args()
    with motor(args.runtime, args.llm) as gerar:
        erros = executar(gerar)
    print(f"{len(CASOS) - len(erros)}/{len(CASOS)} casos do fluxo de fala livre")
    if erros:
        raise SystemExit(f"Revisar casos {erros}")


if __name__ == "__main__":
    main()
