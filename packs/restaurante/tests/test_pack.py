"""Pack restaurante contra os casos do contrato de pack v1 e as regras próprias do segmento."""

from __future__ import annotations

import ast
import re
import tomllib
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest

from contracts.catalogo import ItemDeCatalogo
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.catalogo import escopo_ficticio, item_ficticio
from contracts.fakes.informacoes import HORARIO_FICTICIO
from contracts.fakes.pack import casos_do_pack, entrada_ficticia
from contracts.ferramentas import NomeDaFerramenta
from contracts.informacoes import InformacaoAprovada
from contracts.pack import (
    CapacidadeDoPack,
    Encaminhamento,
    Pack,
    PedidoDeEscolha,
    Sugestao,
    conferir_proposta,
    conferir_resposta,
)
from contracts.proposta import IntencaoProposta, ItemProposto, MotivoDePessoa, Proposta
from packs.restaurante import PackRestaurante
from packs.restaurante.manifesto import CONSULTAR_INFORMACAO, CONSULTAR_ITEM

PASTA = Path(__file__).resolve().parents[1]
CASOS = casos_do_pack(intencao_de_item=CONSULTAR_ITEM, intencao_de_informacao=CONSULTAR_INFORMACAO)
Resposta = Sugestao | PedidoDeEscolha | Encaminhamento

PEQUENA = item_ficticio("P", "Torta pequena", 1250, grupo="Torta", variacao="Pequena")
GRANDE = item_ficticio("G", "Torta grande", 2200, grupo="Torta", variacao="Grande")
SUCO = item_ficticio("S", "Suco de laranja", 750)


def item(*candidatos: str, quantidade: int | None = None) -> ItemProposto:
    return ItemProposto(candidatos=candidatos, quantidade=quantidade)


def sobre(*itens: ItemProposto) -> IntencaoProposta:
    return IntencaoProposta(nome=CONSULTAR_ITEM, itens=itens)


def assunto(*ids: str) -> IntencaoProposta:
    return IntencaoProposta(nome=CONSULTAR_INFORMACAO, informacoes=ids)


def avaliar(
    *intencoes: IntencaoProposta,
    catalogo: tuple[ItemDeCatalogo, ...] = (PEQUENA, GRANDE, SUCO),
    informacoes: tuple[InformacaoAprovada, ...] = (HORARIO_FICTICIO,),
) -> Resposta:
    pack = PackRestaurante()
    entrada = entrada_ficticia(Proposta(intencoes=intencoes), *catalogo, informacoes=informacoes)
    conferir_proposta(entrada.proposta, pack.manifesto)
    resposta = pack.avaliar(entrada)
    conferir_resposta(entrada, resposta)
    return resposta


@pytest.mark.parametrize("caso", CASOS, ids=lambda c: c.nome)
def test_cumpre_o_contrato(caso: CasoDeContrato) -> None:
    caso.verificar(caso.executar(PackRestaurante()))


# --- Manifesto e fronteiras -------------------------------------------------------------------


def test_entry_point_aponta_para_a_fabrica() -> None:
    projeto = tomllib.loads((PASTA.parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
    alvo = projeto["project"]["entry-points"]["fizzit.packs"]["restaurante"]
    pack = EntryPoint("restaurante", alvo, "fizzit.packs").load()()
    assert isinstance(pack, Pack)
    assert pack.manifesto.nome == "restaurante"
    assert pack.manifesto.capacidades == set(CapacidadeDoPack)


def test_versao_do_manifesto_esta_no_changelog() -> None:
    changelog = (PASTA / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## {PackRestaurante().manifesto.versao} " in changelog


def test_manifesto_nao_traz_preco_prazo_nem_horario() -> None:
    manifesto = PackRestaurante().manifesto
    textos = [manifesto.instrucoes, *(i.descricao for i in manifesto.intencoes)]
    assert not [t for t in textos if re.search(r"\d|R\$", t)]


def test_instrucoes_do_pack_identificam_as_consultas_do_contrato() -> None:
    instrucoes = PackRestaurante().manifesto.instrucoes
    assert NomeDaFerramenta.BUSCAR_ITENS in instrucoes
    assert NomeDaFerramenta.LISTAR_INFORMACOES in instrucoes


def test_codigo_de_producao_nao_tem_como_consultar_nada() -> None:
    """Sem módulo de IO, relógio ou sorteio: só contratos, o próprio pack e tipos."""
    permitidos = {
        "__future__",
        "collections",
        "contracts",
        "dataclasses",
        "datetime",
        "enum",
        "packs",
        "pydantic",
        "types",
        "typing",
    }
    importados = set()
    for arquivo in PASTA.glob("*.py"):
        for no in ast.walk(ast.parse(arquivo.read_text(encoding="utf-8"))):
            if isinstance(no, ast.Import):
                importados |= {alias.name.split(".")[0] for alias in no.names}
            elif isinstance(no, ast.ImportFrom):
                importados.add((no.module or "packs").split(".")[0])
            elif isinstance(no, ast.Name):
                assert no.id not in {"open", "eval", "exec", "__import__"}
            elif isinstance(no, ast.Attribute):
                assert no.attr not in {"now", "utcnow", "today"}
    assert importados <= permitidos


def test_mesma_resposta_em_qualquer_conta_e_loja() -> None:
    proposta = Proposta(intencoes=(sobre(item("G", quantidade=2)), assunto("horario")))
    respostas = [
        PackRestaurante().avaliar(
            entrada_ficticia(
                proposta, GRANDE, informacoes=(HORARIO_FICTICIO,), escopo=escopo_ficticio(*onde)
            )
        )
        for onde in [
            ("conta-aaaaaaaaaaaaaaaag", "loja-norte"),
            ("conta-bbbbbbbbbbbbbbbbr", "loja-sul"),
        ]
    ]
    assert respostas[0] == respostas[1]


# --- Texto ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("centavos", "escrito"),
    [(5, "R$ 0,05"), (750, "R$ 7,50"), (123450, "R$ 1.234,50"), (100000000, "R$ 1.000.000,00")],
)
def test_preco_escrito_em_reais(centavos: int, escrito: str) -> None:
    resposta = avaliar(sobre(item("X")), catalogo=(item_ficticio("X", "Prato", centavos),))
    assert resposta == Sugestao(texto=f"Prato: {escrito}", itens=("X",))


def test_quantidade_dita_nao_vira_total() -> None:
    resposta = avaliar(sobre(item("G", quantidade=2)))
    assert resposta == Sugestao(texto="2 x Torta grande: R$ 22,00 cada", itens=("G",))


def test_variacao_aparece_quando_o_nome_nao_a_diz() -> None:
    itens = (
        item_ficticio("B1", "Bolo", 900, grupo="Bolo", variacao="Limão"),
        item_ficticio("B2", "Bolo LIMAO", 900, grupo="Bolo gelado", variacao="Limão"),
    )
    resposta = avaliar(sobre(item("B1"), item("B2")), catalogo=itens)
    assert isinstance(resposta, Sugestao)
    assert resposta.texto == "Bolo (Limão): R$ 9,00\nBolo LIMAO: R$ 9,00"


@pytest.mark.parametrize(
    ("nome", "variacao"),
    [
        ("Pizza margherita", "P"),
        ("Pizza de frango", "M"),
        ("Queijo meia cura", "Meia"),
        ("Suco natural", "Natural 1 l"),
    ],
)
def test_tamanho_que_so_aparece_dentro_do_nome_continua_no_texto(nome: str, variacao: str) -> None:
    unico = item_ficticio("X", nome, 3000, grupo=nome, variacao=variacao)
    resposta = avaliar(sobre(item("X")), catalogo=(unico,))
    assert isinstance(resposta, Sugestao)
    assert resposta.texto == f"{nome} ({variacao}): R$ 30,00"


def test_nome_que_termina_na_variacao_nao_a_repete() -> None:
    unico = item_ficticio("X", "Pizza margherita G", 6000, grupo="Pizza", variacao="g")
    resposta = avaliar(sobre(item("X")), catalogo=(unico,))
    assert isinstance(resposta, Sugestao)
    assert resposta.texto == "Pizza margherita G: R$ 60,00"


def test_quantidade_repetida_nao_some() -> None:
    """Duas vezes duas são quatro: a segunda linha não pode ser engolida como repetida."""
    resposta = avaliar(sobre(item("G", quantidade=2)), sobre(item("G", quantidade=2)))
    assert isinstance(resposta, Sugestao)
    assert resposta.texto == "\n".join(["2 x Torta grande: R$ 22,00 cada"] * 2)


def test_item_citado_duas_vezes_sai_uma_vez() -> None:
    resposta = avaliar(sobre(item("S")), sobre(item("S"), item("G")))
    assert resposta == Sugestao(
        texto="Suco de laranja: R$ 7,50\nTorta grande: R$ 22,00", itens=("S", "G")
    )


def test_item_e_informacao_na_mesma_resposta() -> None:
    resposta = avaliar(sobre(item("S")), assunto("horario"))
    assert resposta == Sugestao(
        texto=f"Suco de laranja: R$ 7,50\n{HORARIO_FICTICIO.texto}",
        itens=("S",),
        informacoes=("horario",),
    )


# --- Ambiguidade ------------------------------------------------------------------------------


def test_escolha_mostra_cada_opcao_com_o_dado_da_loja() -> None:
    esgotada = item_ficticio("G", "Torta grande", 2200, esgotado=True)
    resposta = avaliar(sobre(item("P", "G")), catalogo=(PEQUENA, esgotada))
    assert resposta == PedidoDeEscolha(
        texto=(
            "Qual destas opções você quer?\n"
            "Torta pequena: R$ 12,50\n"
            "Torta grande: R$ 22,00, esgotado agora"
        ),
        opcoes=("P", "G"),
    )


def test_escolha_avisa_que_ha_mais_a_responder() -> None:
    """O que ficou de fora da pergunta não some calado."""
    resposta = avaliar(sobre(item("P", "G"), item("S")), assunto("horario"))
    assert isinstance(resposta, PedidoDeEscolha)
    assert resposta.opcoes == ("P", "G")
    assert resposta.texto.endswith("\nAinda não respondi o resto da sua mensagem.")
    assert SUCO.nome not in resposta.texto


def test_opcao_fora_da_loja_sai_da_escolha() -> None:
    resposta = avaliar(sobre(item("P", "id-de-fora", "G")))
    assert isinstance(resposta, PedidoDeEscolha)
    assert resposta.opcoes == ("P", "G")
    assert "id-de-fora" not in resposta.texto


def test_so_um_candidato_da_loja_nao_e_escolhido_pelo_cliente() -> None:
    """Dois candidatos e um achado: o outro podia ser o que o cliente quis."""
    assert avaliar(sobre(item("G", "id-de-fora"))) == Encaminhamento(
        motivo=MotivoDePessoa.FORA_DO_ALCANCE
    )


# --- Fora da loja e sem aprovação -------------------------------------------------------------


@pytest.mark.parametrize("intencao", [sobre(), sobre(item("X")), sobre(item("X", "Y"))])
def test_nada_localizado(intencao: IntencaoProposta) -> None:
    resposta = avaliar(intencao)
    assert resposta == Sugestao(texto="Não localizei esse item no cardápio desta loja.")


def test_parte_nao_localizada_e_dita_sem_o_id() -> None:
    resposta = avaliar(sobre(item("id-de-fora"), item("S")))
    assert resposta == Sugestao(
        texto=(
            "Suco de laranja: R$ 7,50\n"
            "Nem tudo o que você citou foi localizado no cardápio desta loja."
        ),
        itens=("S",),
    )


@pytest.mark.parametrize(
    "intencoes",
    [
        (assunto(),),
        (assunto("frete"),),
        (assunto("horario", "frete"),),
        (sobre(item("S")), assunto("frete")),
        (sobre(item("P", "G")), assunto("frete")),
    ],
)
def test_assunto_sem_aprovacao_leva_tudo_a_uma_pessoa(
    intencoes: tuple[IntencaoProposta, ...],
) -> None:
    assert avaliar(*intencoes) == Encaminhamento(motivo=MotivoDePessoa.SEM_INFORMACAO)


# --- Tamanho ----------------------------------------------------------------------------------


def test_texto_maior_que_o_contrato_vai_a_uma_pessoa() -> None:
    longas = tuple(
        InformacaoAprovada(id=f"a{n}", titulo=f"Assunto {n}", texto=str(n) * 1000) for n in range(5)
    )
    ids = [informacao.id for informacao in longas]
    assert isinstance(avaliar(assunto(*ids[:3]), informacoes=longas), Sugestao)
    assert avaliar(assunto(*ids), informacoes=longas) == Encaminhamento(
        motivo=MotivoDePessoa.FORA_DO_ALCANCE
    )


def test_maior_escolha_possivel_cabe_no_contrato() -> None:
    itens = tuple(
        item_ficticio(
            f"I{n}",
            f"{n}" * 120,
            2**63 - 1,
            esgotado=True,
            grupo="g" * 120,
            variacao="v" * 119 + f"{n}",
        )
        for n in range(10)
    )
    resposta = avaliar(sobre(item(*(i.id for i in itens)), item("S")), catalogo=itens)
    assert isinstance(resposta, PedidoDeEscolha)
