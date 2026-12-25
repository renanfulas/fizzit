"""Catálogo de tools do agente. Versão: v1.

Decisões: ADR-86 (só leitura, escopo do servidor, erro estruturado), ADR-88 (portas de consulta) e
ADR-121 (quais tools existem).

São duas, uma pergunta cada, e nenhuma tem efeito:

- ``buscar_itens`` lê ``ConsultaDeCatalogo.buscar``;
- ``listar_informacoes`` lê ``ConsultaDeInformacoes.listar``.

O agente recebe a chamada do modelo, lê os argumentos com ``ler_argumentos``, junta o escopo do
turno e devolve o resultado como JSON. Regras:

- **Escopo não é argumento.** Conta, marca, loja, contato e crachá vêm do turno. Argumento extra é
  recusado, então o modelo não consegue pedir outra loja.
- **O resultado não tem preço, nem o texto aprovado.** O modelo escolhe pelo id; quem escreve o
  valor e o texto é o pack, com o dado do servidor.
- **Erro é resultado** (``ErroDeFerramenta``): o modelo pode corrigir e tentar de novo, dentro do
  teto de chamadas do turno, que é do agente.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Self

from pydantic import ConfigDict, Field, ValidationError

from contracts.catalogo import (
    LIMITE_DA_PAGINA,
    CursorDoCatalogo,
    DescricaoDeCatalogo,
    Disponibilidade,
    FiltroDeCatalogo,
    ItemDeCatalogo,
    NomeDeCatalogo,
    PaginaDeCatalogo,
)
from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import IdExterno, IdOpaco
from contracts.esquema_json import em_texto, esquema_do_modelo
from contracts.informacoes import LIMITE_DE_INFORMACOES, InformacoesAprovadas
from contracts.modelo import ModeloImutavel, SemEntradaNoErro

VERSAO_DAS_FERRAMENTAS = 1
"""Sobe quando muda tool, argumento, resultado ou descrição; identifica a candidata nos evals."""

_SEM_ENTRADA_NO_ERRO = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class NomeDaFerramenta(StrEnum):
    """Tools que o agente oferece ao modelo. Versão: v1."""

    BUSCAR_ITENS = "buscar_itens"
    LISTAR_INFORMACOES = "listar_informacoes"


# ---------------------------------------------------------------------------------------------
# Definição e chamada
# ---------------------------------------------------------------------------------------------


class DefinicaoDeFerramenta(ModeloImutavel):
    """O que o provedor mostra ao modelo sobre uma tool. Versão: v1.

    ``esquema_dos_argumentos`` é JSON Schema em texto estável (``contracts.esquema_json``).
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    nome: Annotated[NomeDaFerramenta, classe(ClasseDeDado.INTERNA)]
    descricao: Annotated[str, Field(min_length=1, max_length=1000), classe(ClasseDeDado.INTERNA)]
    esquema_dos_argumentos: Annotated[
        str, Field(min_length=2, max_length=10_000), classe(ClasseDeDado.INTERNA)
    ]


class ChamadaDeFerramenta(SemEntradaNoErro, ModeloImutavel):
    """Chamada como o modelo a escreveu, ainda não conferida. Versão: v1.

    ``nome`` pode não existir e ``argumentos`` pode não ser JSON válido: quem confere é
    ``ler_argumentos``. ``argumentos`` pode repetir a fala do cliente e não vai a log.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    id: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]
    nome: Annotated[str, Field(max_length=128, repr=False), classe(ClasseDeDado.PESSOAL)]
    argumentos: Annotated[str, Field(max_length=4000, repr=False), classe(ClasseDeDado.PESSOAL)]


# ---------------------------------------------------------------------------------------------
# Argumentos
# ---------------------------------------------------------------------------------------------


class ArgumentosDeBuscarItens(SemEntradaNoErro, ModeloImutavel):
    """Argumentos de ``buscar_itens``: os de ``FiltroDeCatalogo`` e o cursor. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    termo: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=120,
            repr=False,
            description="Palavras do item, no singular. Vazio lista o catálogo.",
        ),
        classe(ClasseDeDado.PESSOAL),
    ] = None
    grupo: Annotated[
        NomeDeCatalogo | None,
        Field(repr=False, description="Grupo exato visto num resultado, para listar as variações."),
        classe(ClasseDeDado.PESSOAL),
    ] = None
    categoria: Annotated[
        NomeDeCatalogo | None,
        Field(repr=False, description="Categoria exata vista num resultado."),
        classe(ClasseDeDado.PESSOAL),
    ] = None
    cursor: Annotated[
        CursorDoCatalogo | None,
        Field(description="Valor de proxima do resultado anterior, com os mesmos filtros."),
        classe(ClasseDeDado.INTERNA),
    ] = None

    @property
    def filtro(self) -> FiltroDeCatalogo:
        """O filtro para ``ConsultaDeCatalogo.buscar``."""
        return FiltroDeCatalogo(termo=self.termo, grupo=self.grupo, categoria=self.categoria)


class ArgumentosDeListarInformacoes(ModeloImutavel):
    """``listar_informacoes`` não tem argumento. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO


type Argumentos = ArgumentosDeBuscarItens | ArgumentosDeListarInformacoes


# ---------------------------------------------------------------------------------------------
# Resultados
# ---------------------------------------------------------------------------------------------


class ItemParaModelo(ModeloImutavel):
    """O que o modelo vê de um item: sem preço. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    id: Annotated[IdOpaco, classe(ClasseDeDado.PUBLICA)]
    nome: Annotated[NomeDeCatalogo, classe(ClasseDeDado.PUBLICA)]
    disponibilidade: Annotated[Disponibilidade, classe(ClasseDeDado.PUBLICA)]
    grupo: Annotated[NomeDeCatalogo | None, classe(ClasseDeDado.PUBLICA)] = None
    variacao: Annotated[NomeDeCatalogo | None, classe(ClasseDeDado.PUBLICA)] = None
    categoria: Annotated[NomeDeCatalogo | None, classe(ClasseDeDado.PUBLICA)] = None
    descricao: Annotated[DescricaoDeCatalogo | None, classe(ClasseDeDado.PUBLICA)] = None

    @classmethod
    def de(cls, item: ItemDeCatalogo) -> Self:
        """O item sem o preço."""
        return cls.model_validate(item.model_dump(exclude={"preco"}))


class ResultadoDeBuscarItens(ModeloImutavel):
    """Resultado de ``buscar_itens``; vazio quer dizer que nada foi localizado. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    itens: Annotated[
        tuple[ItemParaModelo, ...], Field(max_length=LIMITE_DA_PAGINA), classe(ClasseDeDado.PUBLICA)
    ]
    proxima: Annotated[CursorDoCatalogo | None, classe(ClasseDeDado.INTERNA)] = None

    @classmethod
    def de(cls, pagina: PaginaDeCatalogo) -> Self:
        """A página do catálogo sem preço, escopo nem versão."""
        return cls(
            itens=tuple(ItemParaModelo.de(item) for item in pagina.itens), proxima=pagina.proxima
        )


class AssuntoParaModelo(ModeloImutavel):
    """Id e título de uma informação aprovada, sem o texto. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    id: Annotated[IdOpaco, classe(ClasseDeDado.PUBLICA)]
    titulo: Annotated[NomeDeCatalogo, classe(ClasseDeDado.PUBLICA)]


class ResultadoDeListarInformacoes(ModeloImutavel):
    """Resultado de ``listar_informacoes``. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    assuntos: Annotated[
        tuple[AssuntoParaModelo, ...],
        Field(max_length=LIMITE_DE_INFORMACOES),
        classe(ClasseDeDado.PUBLICA),
    ]

    @classmethod
    def de(cls, informacoes: InformacoesAprovadas) -> Self:
        """Os assuntos, sem o texto aprovado."""
        return cls(
            assuntos=tuple(AssuntoParaModelo(id=i.id, titulo=i.titulo) for i in informacoes.itens)
        )


class CodigoDeErroDaFerramenta(StrEnum):
    """Por que a tool não respondeu. Versão: v1.

    - ``ferramenta_desconhecida`` e ``argumentos_invalidos``: erro do modelo, que pode corrigir.
    - ``recomece_a_busca``: cursor inválido ou catálogo mudou; buscar de novo sem cursor.
    - ``sem_catalogo``: a loja não publicou catálogo.
    - ``indisponivel``: tempo esgotado, falha ou tool desligada pelo circuit breaker.
    """

    FERRAMENTA_DESCONHECIDA = "ferramenta_desconhecida"
    ARGUMENTOS_INVALIDOS = "argumentos_invalidos"
    RECOMECE_A_BUSCA = "recomece_a_busca"
    SEM_CATALOGO = "sem_catalogo"
    INDISPONIVEL = "indisponivel"


class ErroDeFerramenta(ModeloImutavel):
    """Erro devolvido ao modelo como resultado; sem mensagem interna. Versão: v1.

    ``campos`` são os argumentos recusados, só com nomes que a tool tem.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    erro: Annotated[CodigoDeErroDaFerramenta, classe(ClasseDeDado.INTERNA)]
    campos: Annotated[tuple[str, ...], classe(ClasseDeDado.INTERNA)] = ()


# ---------------------------------------------------------------------------------------------
# Catálogo
# ---------------------------------------------------------------------------------------------

_ARGUMENTOS: dict[NomeDaFerramenta, type[ArgumentosDeBuscarItens | ArgumentosDeListarInformacoes]]
_ARGUMENTOS = {
    NomeDaFerramenta.BUSCAR_ITENS: ArgumentosDeBuscarItens,
    NomeDaFerramenta.LISTAR_INFORMACOES: ArgumentosDeListarInformacoes,
}

_DESCRICOES = {
    NomeDaFerramenta.BUSCAR_ITENS: (
        "Busca itens no catálogo desta loja. Devolve id, nome, disponibilidade, grupo, variação, "
        "categoria e descrição. Itens do mesmo grupo são opções da mesma coisa. Item esgotado "
        "aparece marcado. Lista vazia quer dizer que a loja não tem o item."
    ),
    NomeDaFerramenta.LISTAR_INFORMACOES: (
        "Lista os assuntos com resposta aprovada pela loja, como horário e políticas. Devolve id "
        "e título. Assunto que não está na lista precisa de uma pessoa."
    ),
}

FERRAMENTAS: tuple[DefinicaoDeFerramenta, ...] = tuple(
    DefinicaoDeFerramenta(
        nome=nome,
        descricao=_DESCRICOES[nome],
        esquema_dos_argumentos=em_texto(esquema_do_modelo(argumentos)),
    )
    for nome, argumentos in _ARGUMENTOS.items()
)
"""As tools do agente, em ordem fixa. Versão: v1."""


def ler_argumentos(chamada: ChamadaDeFerramenta) -> Argumentos | ErroDeFerramenta:
    """Argumentos validados da chamada, ou o erro para devolver ao modelo. Não executa nada.

    O tipo devolvido diz qual tool é. Campo que a tool não tem (uma loja, por exemplo) é
    ``argumentos_invalidos``.
    """
    if chamada.nome not in list(NomeDaFerramenta):
        return ErroDeFerramenta(erro=CodigoDeErroDaFerramenta.FERRAMENTA_DESCONHECIDA)
    modelo = _ARGUMENTOS[NomeDaFerramenta(chamada.nome)]
    try:
        return modelo.model_validate_json(chamada.argumentos)
    except ValidationError as erro:
        citados = {str(e["loc"][0]) for e in erro.errors(include_input=False) if e["loc"]}
    return ErroDeFerramenta(
        erro=CodigoDeErroDaFerramenta.ARGUMENTOS_INVALIDOS,
        campos=tuple(nome for nome in modelo.model_fields if nome in citados),
    )
