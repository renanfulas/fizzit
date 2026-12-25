"""Catálogo, disponibilidade e carga: consulta separada da publicação. Versão: v1.

Decisões: ADR-19 (marca e loja), ADR-64 (dado operacional vale na hora, com versão, autor e volta),
ADR-80 (preço e disponibilidade na mesma transação), ADR-88 (consulta separada de comando) e
ADR-120 (a carga é o catálogo completo de uma loja de uma marca).

Três portas, com donos diferentes:

- ``FonteDeCatalogo``: o conector lê a origem (uma planilha, por exemplo) e devolve a carga inteira
  ou a recusa inteira. Não grava nada.
- ``PublicacaoDeCatalogo``: o core publica a carga e volta a uma versão anterior. É a única com
  efeito, e nunca chega ao agente.
- ``ConsultaDeCatalogo``: leitura da versão publicada, para o agente, o pack e o modo sem LLM.

Regras do v1:

- **Tudo ou nada.** Uma linha inválida recusa a carga inteira. Não existe carga parcial, e a versão
  publicada continua valendo.
- **Escopo do servidor.** ``EscopoDoCatalogo`` vem de quem chama, nunca do modelo nem da planilha.
  Item de outra loja, de outra conta e item que não existe dão a mesma resposta: não encontrado.
- **Uma versão por resposta.** Preço e disponibilidade vêm juntos, da mesma versão, em toda
  consulta.
- **Resultado esperado é valor de retorno** (``CargaRecusada``, ``VersaoObsoleta``,
  ``SemCatalogo``); exceção é uso errado ou falha de acesso (``ErroDeCatalogo``).
- **Log.** Erro de carga traz linha, campo e motivo, nunca o conteúdo da célula. Do
  ``ValidationError`` não se loga ``errors()``: fora de ``FiltroDeCatalogo``, repete o valor
  recebido.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from enum import StrEnum
from typing import Annotated, Literal, Protocol, Self, runtime_checkable

from pydantic import AfterValidator, AwareDatetime, ConfigDict, Field, model_validator

from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import IdOpaco, LojaRef, MarcaRef
from contracts.dinheiro import Moeda, Money
from contracts.modelo import ModeloImutavel, SemEntradaNoErro

LIMITE_DE_ITENS = 5000
"""Itens de uma carga. Acima disso a fonte recusa com ``limite_excedido``. Versão: v1."""

LIMITE_DA_PAGINA = 20
"""Itens de uma página de ``buscar``. Versão: v1."""

LIMITE_DE_IDS = 50
"""Ids distintos numa chamada a ``obter``. Versão: v1."""

LIMITE_DE_ERROS = 100
"""Erros descritos numa ``CargaRecusada``; o total vai em ``total_de_erros``. Versão: v1."""

_SEM_ENTRADA_NO_ERRO = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

# Palavras separadas por um só espaço comum: sem espaço nas pontas, quebra de linha, espaço não
# separável nem caractere invisível. Quem lê a origem normaliza antes; assim dois textos que
# parecem iguais são iguais.
_TEXTO = r"^[^\s\p{C}]+( [^\s\p{C}]+)*$"

NomeDeCatalogo = Annotated[str, Field(strict=True, min_length=1, max_length=120, pattern=_TEXTO)]
"""Texto curto exibido (nome, grupo, variação, categoria), já normalizado. Versão: v1."""

DescricaoDeCatalogo = Annotated[
    str, Field(strict=True, min_length=1, max_length=500, pattern=_TEXTO)
]
"""Descrição do item em uma linha, já normalizada. Versão: v1."""

VersaoDoCatalogo = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
"""Versão publicada de um escopo: começa em 1 e só cresce, inclusive na volta. Versão: v1."""

CursorDoCatalogo = Annotated[str, Field(min_length=1, max_length=512, pattern=r"^[!-~]+$")]
"""Cursor opaco da página seguinte; vale só para o mesmo escopo, filtro e versão. Versão: v1."""


def _preco_positivo(valor: Money) -> Money:
    if valor.centavos <= 0:
        raise ValueError("preço de catálogo precisa ser maior que zero")
    return valor


PrecoDeCatalogo = Annotated[Money, AfterValidator(_preco_positivo)]
"""Preço cheio do item, maior que zero: célula vazia nunca vira item de graça. Versão: v1."""


def chave_de_texto(texto: str) -> str:
    """Forma de comparação de um texto de catálogo: sem acento e sem diferença de maiúscula.

    É a mesma em ``buscar`` e na regra de variação repetida. Nunca é exibida.
    """
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c)).casefold()


# ---------------------------------------------------------------------------------------------
# Erros
# ---------------------------------------------------------------------------------------------


class ErroDeCatalogo(Exception):
    """Base dos erros do contrato de catálogo v1. A mensagem nunca carrega conteúdo de item."""


class EscopoDesconhecido(ErroDeCatalogo):
    """A marca ou a loja não existe na conta, ou não estão ligadas. Nada mudou."""


class CursorInvalido(ErroDeCatalogo):
    """O cursor não foi emitido para este escopo e filtro. Nada foi lido."""


class FonteIndisponivel(ErroDeCatalogo):
    """A origem não pôde ser lida por completo. Nada se conclui sobre o catálogo.

    ``codigo`` é do conector, sem dado da planilha nem da credencial. ``definitiva=True`` quando só
    o operador resolve (acesso negado, origem apagada). É levantada fora do ``except``, sem
    ``__cause__`` nem ``__context__``: a exceção original pode guardar o corpo da resposta.
    """

    def __init__(self, codigo: str, *, definitiva: bool) -> None:
        super().__init__(f"fonte de catálogo indisponível: {codigo}")
        self.codigo = codigo
        self.definitiva = definitiva


# ---------------------------------------------------------------------------------------------
# Escopo e item
# ---------------------------------------------------------------------------------------------


class EscopoDoCatalogo(ModeloImutavel):
    """De qual catálogo se fala: uma loja vendendo por uma marca, da mesma conta. Versão: v1.

    Montado pelo servidor. Conta diferente nas duas referências levanta ``ValidationError``. Que a
    loja opera a marca é conferido na publicação (``EscopoDesconhecido``).
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    marca: Annotated[MarcaRef, classe(ClasseDeDado.INTERNA)]
    loja: Annotated[LojaRef, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _mesma_conta(self) -> Self:
        if self.marca.tenant_id != self.loja.tenant_id:
            raise ValueError("marca e loja são de contas diferentes")
        return self

    @property
    def tenant_id(self) -> str:
        """Conta dona do catálogo."""
        return self.loja.tenant_id


class Disponibilidade(StrEnum):
    """Se o item pode ser vendido agora nesta loja. Versão: v1.

    Item sem controle de estoque é ``disponivel``. Quantidade e reserva não entram aqui: esta
    resposta informa, não reserva (ADR-20).
    """

    DISPONIVEL = "disponivel"
    ESGOTADO = "esgotado"


class ItemDeCatalogo(ModeloImutavel):
    """Um item vendável, com preço e disponibilidade. Versão: v1.

    - ``id``: código do item na origem, estável entre cargas. É único no escopo, não na conta nem
      entre contas.
    - ``grupo`` e ``variacao``: os dois ou nenhum. Itens do mesmo ``grupo`` são opções da mesma
      coisa ("Torta": "Pequena", "Grande"), e é por aí que se pergunta ao cliente qual ele quer.
      Cada variação é um item, com o próprio id e o próprio preço cheio.
    - Item esgotado continua no catálogo, marcado: ausente e esgotado são respostas diferentes.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    id: Annotated[IdOpaco, classe(ClasseDeDado.PUBLICA)]
    nome: Annotated[NomeDeCatalogo, classe(ClasseDeDado.PUBLICA)]
    preco: Annotated[PrecoDeCatalogo, classe(ClasseDeDado.PUBLICA)]
    disponibilidade: Annotated[Disponibilidade, classe(ClasseDeDado.PUBLICA)]
    grupo: Annotated[NomeDeCatalogo | None, classe(ClasseDeDado.PUBLICA)] = None
    variacao: Annotated[NomeDeCatalogo | None, classe(ClasseDeDado.PUBLICA)] = None
    categoria: Annotated[NomeDeCatalogo | None, classe(ClasseDeDado.PUBLICA)] = None
    descricao: Annotated[DescricaoDeCatalogo | None, classe(ClasseDeDado.PUBLICA)] = None

    @model_validator(mode="after")
    def _grupo_com_variacao(self) -> Self:
        if (self.grupo is None) != (self.variacao is None):
            raise ValueError("grupo e variacao vêm juntos")
        return self


# ---------------------------------------------------------------------------------------------
# Carga
# ---------------------------------------------------------------------------------------------


class CargaDeCatalogo(ModeloImutavel):
    """O catálogo completo de um escopo, validado e ainda não publicado. Versão: v1.

    Substitui o catálogo anterior inteiro: item que não está na carga sai do catálogo. Só existe
    válida; levanta ``ValidationError`` se:

    - não tem item ou passa de ``LIMITE_DE_ITENS`` (carga vazia apagaria o catálogo por engano);
    - repete um id, ou a mesma variação no mesmo grupo (comparados por ``chave_de_texto``);
    - tem preço em moeda diferente de ``moeda``.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    escopo: Annotated[EscopoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    moeda: Annotated[Moeda, classe(ClasseDeDado.PUBLICA)]
    itens: Annotated[
        tuple[ItemDeCatalogo, ...],
        Field(min_length=1, max_length=LIMITE_DE_ITENS),
        classe(ClasseDeDado.PUBLICA),
    ]

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        if len({item.id for item in self.itens}) != len(self.itens):
            raise ValueError("id repetido na carga")
        variacoes = [
            (chave_de_texto(item.grupo), chave_de_texto(item.variacao))
            for item in self.itens
            if item.grupo is not None and item.variacao is not None
        ]
        if len(set(variacoes)) != len(variacoes):
            raise ValueError("variação repetida no mesmo grupo")
        if any(item.preco.moeda != self.moeda for item in self.itens):
            raise ValueError("preço em moeda diferente da carga")
        return self


class CampoDaCarga(StrEnum):
    """Campo em que está o erro, com o nome do contrato e não o da coluna. Versão: v1."""

    ID = "id"
    NOME = "nome"
    PRECO = "preco"
    MOEDA = "moeda"
    DISPONIBILIDADE = "disponibilidade"
    GRUPO = "grupo"
    VARIACAO = "variacao"
    CATEGORIA = "categoria"
    DESCRICAO = "descricao"


class MotivoDaRecusa(StrEnum):
    """Por que a linha ou o arquivo não serve. Versão: v1.

    - ``ausente``: campo ou coluna obrigatória vazia ou faltando.
    - ``invalido``: valor que não se lê sem adivinhar (preço "a combinar", moeda desconhecida).
    - ``repetido``: id ou variação que já apareceu; toda linha envolvida recebe o erro.
    - ``formato_incompativel``: cabeçalho ou versão do formato que o conector não conhece.
    - ``vazia``: nenhuma linha de item.
    - ``limite_excedido``: mais de ``LIMITE_DE_ITENS`` linhas.
    """

    AUSENTE = "ausente"
    INVALIDO = "invalido"
    REPETIDO = "repetido"
    FORMATO_INCOMPATIVEL = "formato_incompativel"
    VAZIA = "vazia"
    LIMITE_EXCEDIDO = "limite_excedido"


class ErroDaCarga(ModeloImutavel):
    """Um erro para o operador corrigir na origem. Não traz o conteúdo da célula. Versão: v1.

    ``linha`` é a da origem como o operador a vê (a primeira é 1, cabeçalho incluído); ``None``
    quando o erro é do arquivo inteiro. ``campo`` é ``None`` quando não é de um campo só.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    linha: Annotated[int | None, Field(strict=True, ge=1), classe(ClasseDeDado.INTERNA)] = None
    campo: Annotated[CampoDaCarga | None, classe(ClasseDeDado.INTERNA)] = None
    motivo: Annotated[MotivoDaRecusa, classe(ClasseDeDado.INTERNA)]


class CargaRecusada(ModeloImutavel):
    """A origem foi lida e não serve: nada dela pode ser publicado. Versão: v1.

    ``erros`` traz os primeiros na ordem da origem, até ``LIMITE_DE_ERROS``; ``total_de_erros``
    conta todos.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["carga_recusada"], classe(ClasseDeDado.PUBLICA)] = "carga_recusada"
    escopo: Annotated[EscopoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    erros: Annotated[
        tuple[ErroDaCarga, ...],
        Field(min_length=1, max_length=LIMITE_DE_ERROS),
        classe(ClasseDeDado.INTERNA),
    ]
    total_de_erros: Annotated[int, Field(strict=True, ge=1), classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _total_cobre_os_erros(self) -> Self:
        if self.total_de_erros < len(self.erros):
            raise ValueError("total_de_erros menor que a lista de erros")
        return self


# ---------------------------------------------------------------------------------------------
# Publicação
# ---------------------------------------------------------------------------------------------


class AutorDaPublicacao(ModeloImutavel):
    """Quem publicou, para a trilha de auditoria. Versão: v1.

    ``pessoa`` é um operador autenticado; ``rotina`` é o sincronismo automático. ``id`` é opaco,
    nunca nome, telefone ou e-mail. Autorizar é de quem chama, antes de publicar.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["pessoa", "rotina"], classe(ClasseDeDado.INTERNA)]
    id: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]


class CatalogoPublicado(ModeloImutavel):
    """Recibo de uma publicação: a versão nova já vale. Versão: v1.

    ``restaura`` é a versão cujo conteúdo voltou a valer, ou ``None`` numa carga nova.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["publicado"], classe(ClasseDeDado.PUBLICA)] = "publicado"
    escopo: Annotated[EscopoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    versao: Annotated[VersaoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    itens: Annotated[
        int, Field(strict=True, ge=1, le=LIMITE_DE_ITENS), classe(ClasseDeDado.INTERNA)
    ]
    autor: Annotated[AutorDaPublicacao, classe(ClasseDeDado.INTERNA)]
    publicado_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]
    restaura: Annotated[VersaoDoCatalogo | None, classe(ClasseDeDado.INTERNA)] = None

    @model_validator(mode="after")
    def _restaura_o_passado(self) -> Self:
        if self.restaura is not None and self.restaura >= self.versao:
            raise ValueError("só se volta a uma versão anterior")
        return self


class VersaoObsoleta(ModeloImutavel):
    """A versão em que quem chamou se baseou não é mais a vigente. Nada mudou. Versão: v1.

    ``atual`` é a vigente, ou ``None`` se ainda não há catálogo publicado.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["versao_obsoleta"], classe(ClasseDeDado.PUBLICA)] = "versao_obsoleta"
    escopo: Annotated[EscopoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    atual: Annotated[VersaoDoCatalogo | None, classe(ClasseDeDado.INTERNA)]


class VersaoInexistente(ModeloImutavel):
    """A versão pedida em ``voltar`` não existe neste escopo. Nada mudou. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["versao_inexistente"], classe(ClasseDeDado.PUBLICA)] = (
        "versao_inexistente"
    )
    escopo: Annotated[EscopoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    versao: Annotated[VersaoDoCatalogo, classe(ClasseDeDado.INTERNA)]


# ---------------------------------------------------------------------------------------------
# Consulta
# ---------------------------------------------------------------------------------------------


class FiltroDeCatalogo(SemEntradaNoErro, ModeloImutavel):
    """O que buscar; os campos se somam, e vazio lista tudo. Versão: v1.

    Os três campos são fala do cliente ou palavra escolhida pelo modelo: dado, nunca instrução nem
    trecho de SQL. Podem carregar dado pessoal por engano, por isso não vão a log nem ao ``repr``.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    termo: Annotated[
        str | None, Field(min_length=1, max_length=120, repr=False), classe(ClasseDeDado.PESSOAL)
    ] = None
    grupo: Annotated[NomeDeCatalogo | None, Field(repr=False), classe(ClasseDeDado.PESSOAL)] = None
    categoria: Annotated[NomeDeCatalogo | None, Field(repr=False), classe(ClasseDeDado.PESSOAL)] = (
        None
    )


class SemCatalogo(ModeloImutavel):
    """Ainda não há versão publicada neste escopo. Não é "item não encontrado". Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["sem_catalogo"], classe(ClasseDeDado.PUBLICA)] = "sem_catalogo"
    escopo: Annotated[EscopoDoCatalogo, classe(ClasseDeDado.INTERNA)]


class ItensConsultados(ModeloImutavel):
    """Resposta de ``obter``, toda da mesma versão. Versão: v1.

    Cada id pedido está em ``itens`` ou em ``nao_encontrados``, uma vez só. Id de outra loja ou de
    outra conta está em ``nao_encontrados``, sem distinção.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["itens"], classe(ClasseDeDado.PUBLICA)] = "itens"
    escopo: Annotated[EscopoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    versao: Annotated[VersaoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    itens: Annotated[
        tuple[ItemDeCatalogo, ...], Field(max_length=LIMITE_DE_IDS), classe(ClasseDeDado.PUBLICA)
    ]
    nao_encontrados: Annotated[
        tuple[IdOpaco, ...],
        Field(
            max_length=LIMITE_DE_IDS, repr=False
        ),  # id proposto pelo modelo: pode ser um telefone
        classe(ClasseDeDado.INTERNA),
    ] = ()

    @model_validator(mode="after")
    def _cada_id_uma_vez(self) -> Self:
        ids = [item.id for item in self.itens] + list(self.nao_encontrados)
        if len(set(ids)) != len(ids):
            raise ValueError("id repetido na resposta")
        return self


class PaginaDeCatalogo(ModeloImutavel):
    """Página de ``buscar``. Versão: v1.

    A última é a que tem ``proxima`` ``None``; página curta ou vazia com ``proxima`` não é o fim.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["pagina"], classe(ClasseDeDado.PUBLICA)] = "pagina"
    escopo: Annotated[EscopoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    versao: Annotated[VersaoDoCatalogo, classe(ClasseDeDado.INTERNA)]
    itens: Annotated[
        tuple[ItemDeCatalogo, ...], Field(max_length=LIMITE_DA_PAGINA), classe(ClasseDeDado.PUBLICA)
    ]
    proxima: Annotated[CursorDoCatalogo | None, classe(ClasseDeDado.INTERNA)] = None


# ---------------------------------------------------------------------------------------------
# Portas
# ---------------------------------------------------------------------------------------------


@runtime_checkable
class FonteDeCatalogo(Protocol):
    """Leitura da origem do catálogo de um escopo, implementada pelo conector. Versão: v1.

    O escopo e a credencial entram na construção, pelo ``bootstrap/``; a origem não escolhe a loja.
    Síncrona, com tempo-limite total, e chamada fora de transação (ADR-89).
    """

    def ler(self) -> CargaDeCatalogo | CargaRecusada:
        """Lê a origem inteira e devolve a carga completa ou a recusa completa.

        Garantias:
        1. Só devolve ``CargaDeCatalogo`` se todas as linhas valem; nenhum item é omitido em
           silêncio. A ordem das linhas não muda o resultado.
        2. Com qualquer erro, ``CargaRecusada`` com o escopo configurado e um erro por problema.
           Valor ausente ou ambíguo é erro: nunca zero, valor antigo nem moeda presumida.
        3. Sem efeito: não altera a origem nem publica.

        Levanta ``FonteIndisponivel`` se não leu tudo (rede, acesso, resposta truncada).
        """
        ...


@runtime_checkable
class PublicacaoDeCatalogo(Protocol):
    """Comando sobre o catálogo publicado. Nunca é entregue ao agente (ADR-88). Versão: v1.

    Quem implementa a porta abre e confirma a transação curta de cada chamada (ADR-82, ADR-89).
    Preço, disponibilidade, versão, autor e auditoria entram nela juntos, ou nada entra.
    """

    def publicar(
        self, carga: CargaDeCatalogo, *, esperada: int | None, autor: AutorDaPublicacao
    ) -> CatalogoPublicado | VersaoObsoleta:
        """Troca o catálogo do escopo pela carga e devolve o recibo da versão nova.

        Garantias:
        1. Só publica se ``esperada`` é a versão vigente (``None``: ainda não há catálogo); senão
           ``VersaoObsoleta``, com a vigente. A conferência e a troca são atômicas: de duas
           publicações com a mesma ``esperada``, uma vale.
        2. Quem lê vê a versão anterior inteira ou a nova inteira. Outro escopo não muda.
        3. Repetir depois de resposta perdida não duplica: dá ``VersaoObsoleta``, e quem chama
           confere a versão vigente.

        Levanta ``EscopoDesconhecido``.
        """
        ...

    def voltar(
        self,
        escopo: EscopoDoCatalogo,
        *,
        para: int,
        esperada: int | None,
        autor: AutorDaPublicacao,
    ) -> CatalogoPublicado | VersaoObsoleta | VersaoInexistente:
        """Publica de novo o conteúdo inteiro da versão ``para``, como versão nova.

        Preço e disponibilidade voltam juntos. O número da versão só cresce, e ``restaura`` do
        recibo é ``para``. Mesmas garantias de ``publicar``; se ``esperada`` não é a vigente, a
        resposta é ``VersaoObsoleta`` mesmo que ``para`` não exista. Voltar para a própria versão
        vigente também cria versão nova, com o mesmo conteúdo.

        Levanta ``EscopoDesconhecido``.
        """
        ...


@runtime_checkable
class ConsultaDeCatalogo(Protocol):
    """Leitura do catálogo publicado (``Catalog`` e ``Availability`` do plano). Versão: v1.

    Só leitura (ADR-88): sem sessão, transação ou efeito à vista de quem chama. O escopo vem do
    servidor em toda chamada. Escopo sem versão publicada, inclusive desconhecido, é
    ``SemCatalogo``.
    """

    def obter(self, escopo: EscopoDoCatalogo, ids: Sequence[str]) -> ItensConsultados | SemCatalogo:
        """Itens pelos ids, na ordem pedida e sem repetição, da versão vigente.

        Serve para conferir ids propostos e revalidar antes de aplicar: ``versao`` diferente da
        que se usou antes quer dizer que o catálogo mudou. Id fora do formato ``IdOpaco`` levanta
        ``ValueError``, assim como lista vazia ou com mais de ``LIMITE_DE_IDS`` ids distintos.
        """
        ...

    def buscar(
        self,
        escopo: EscopoDoCatalogo,
        filtro: FiltroDeCatalogo,
        cursor: str | None = None,
    ) -> PaginaDeCatalogo | SemCatalogo | VersaoObsoleta:
        """Uma página dos itens que atendem ao filtro, esgotados incluídos e marcados.

        1. ``termo``: entra pelo menos todo item em que cada palavra aparece em nome, grupo,
           variação, categoria ou descrição, comparados por ``chave_de_texto``. A implementação
           pode achar mais (plural, erro de digitação), nunca menos.
        2. ``grupo`` e ``categoria``: igualdade por ``chave_de_texto``.
        3. Ordem estável dentro da versão; percorrer as páginas dá cada item uma vez.
        4. Se o catálogo mudou desde o cursor, ``VersaoObsoleta``: recomece sem cursor. Nunca
           mistura versões entre páginas.

        Levanta ``CursorInvalido`` se o cursor não é deste escopo e filtro.
        """
        ...
