"""Catálogo de tools v1 e informações aprovadas."""

from __future__ import annotations

import inspect
import json

import pytest
from pydantic import ValidationError

from contracts.catalogo import FiltroDeCatalogo, PaginaDeCatalogo
from contracts.examples import proposta as exemplos
from contracts.fakes.catalogo import (
    AUTOR_FICTICIO,
    CatalogoFalso,
    carga_ficticia,
    escopo_ficticio,
)
from contracts.fakes.informacoes import HORARIO_FICTICIO, InformacoesFalsas
from contracts.ferramentas import (
    FERRAMENTAS,
    ArgumentosDeBuscarItens,
    ArgumentosDeListarInformacoes,
    ChamadaDeFerramenta,
    CodigoDeErroDaFerramenta,
    ErroDeFerramenta,
    NomeDaFerramenta,
    ResultadoDeBuscarItens,
    ResultadoDeListarInformacoes,
    ler_argumentos,
)
from contracts.informacoes import ConsultaDeInformacoes, InformacoesAprovadas


def _chamada(argumentos: str, nome: str = "buscar_itens") -> ChamadaDeFerramenta:
    return ChamadaDeFerramenta(id="chamada-0001", nome=nome, argumentos=argumentos)


def test_catalogo_de_tools() -> None:
    assert [f.nome for f in FERRAMENTAS] == list(NomeDaFerramenta)
    propriedades = {
        f.nome.value: set(json.loads(f.esquema_dos_argumentos)["properties"]) for f in FERRAMENTAS
    }
    assert propriedades == {
        "buscar_itens": {"termo", "grupo", "categoria", "cursor"},
        "listar_informacoes": set(),
    }
    for ferramenta in FERRAMENTAS:
        assert json.loads(ferramenta.esquema_dos_argumentos)["additionalProperties"] is False
        assert "x-classe-de-dado" not in ferramenta.esquema_dos_argumentos


def test_le_argumentos() -> None:
    lidos = ler_argumentos(_chamada(exemplos.ARGUMENTOS))
    assert isinstance(lidos, ArgumentosDeBuscarItens)
    assert lidos.filtro == FiltroDeCatalogo(termo="torta")
    vazio = ler_argumentos(_chamada("{}", "listar_informacoes"))
    assert isinstance(vazio, ArgumentosDeListarInformacoes)


@pytest.mark.parametrize(
    ("texto", "campos"),
    exemplos.ARGUMENTOS_INVALIDOS.values(),
    ids=exemplos.ARGUMENTOS_INVALIDOS,
)
def test_argumento_invalido_e_resultado(texto: str, campos: tuple[str, ...]) -> None:
    assert ler_argumentos(_chamada(texto)) == ErroDeFerramenta(
        erro=CodigoDeErroDaFerramenta.ARGUMENTOS_INVALIDOS, campos=campos
    )


def test_ferramenta_inventada() -> None:
    erro = ler_argumentos(_chamada("{}", "criar_pedido"))
    assert erro == ErroDeFerramenta(erro=CodigoDeErroDaFerramenta.FERRAMENTA_DESCONHECIDA)


def test_modelo_nao_ve_preco_nem_texto_aprovado() -> None:
    escopo = escopo_ficticio()
    catalogo = CatalogoFalso([escopo])
    catalogo.publicacao.publicar(carga_ficticia(escopo), esperada=None, autor=AUTOR_FICTICIO)
    pagina = catalogo.consulta.buscar(escopo, FiltroDeCatalogo(termo="torta"))
    assert isinstance(pagina, PaginaDeCatalogo)
    resultado = ResultadoDeBuscarItens.de(pagina)
    assert {item.id for item in resultado.itens} == {"P", "G"}
    texto = resultado.model_dump_json()
    assert "preco" not in texto and "2200" not in texto and "loja-norte" not in texto

    informacoes = InformacoesFalsas({escopo: [HORARIO_FICTICIO]}).listar(escopo)
    assuntos = ResultadoDeListarInformacoes.de(informacoes)
    assert [a.id for a in assuntos.assuntos] == ["horario"]
    assert HORARIO_FICTICIO.texto not in assuntos.model_dump_json()


def test_informacoes_por_escopo() -> None:
    norte, outra = escopo_ficticio(), escopo_ficticio("conta-bbbbbbbbbbbbbbbbr")
    consulta = InformacoesFalsas({norte: [HORARIO_FICTICIO]})
    assert isinstance(consulta, ConsultaDeInformacoes)
    assert consulta.listar(norte).itens == (HORARIO_FICTICIO,)
    assert consulta.listar(outra) == InformacoesAprovadas(escopo=outra, versao=None)
    with pytest.raises(ValidationError):
        InformacoesAprovadas(escopo=norte, versao=None, itens=(HORARIO_FICTICIO,))
    with pytest.raises(ValidationError):
        InformacoesAprovadas(escopo=norte, versao="v", itens=(HORARIO_FICTICIO,) * 2)


def test_consulta_de_informacoes_so_le_e_exige_escopo() -> None:
    metodos = {n for n in vars(ConsultaDeInformacoes) if not n.startswith("_")}
    assert metodos == {"listar"}
    escopo = inspect.signature(ConsultaDeInformacoes.listar).parameters["escopo"]
    assert escopo.default is inspect.Parameter.empty
