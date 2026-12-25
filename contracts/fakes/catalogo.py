"""Fakes do contrato de catálogo v1 e casos de contrato compartilhados. Contrato: catálogo v1.

- ``CatalogoFalso``: core em memória. ``consulta`` e ``publicacao`` são objetos separados, como na
  montagem real: quem recebe a consulta não alcança a publicação.
- ``FonteFalsa``: conector em memória, que valida linhas com os nomes de campo do contrato.
- ``casos_de_contrato``: para quem implementa consulta e publicação (core).
- ``casos_da_fonte``: para quem implementa ``FonteDeCatalogo`` (conector).
"""

from __future__ import annotations

import base64
import hashlib
import json
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import Any, Protocol

from pydantic import TypeAdapter, ValidationError

from contracts.catalogo import (
    LIMITE_DA_PAGINA,
    LIMITE_DE_ERROS,
    LIMITE_DE_IDS,
    LIMITE_DE_ITENS,
    AutorDaPublicacao,
    CampoDaCarga,
    CargaDeCatalogo,
    CargaRecusada,
    CatalogoPublicado,
    ConsultaDeCatalogo,
    CursorInvalido,
    Disponibilidade,
    ErroDaCarga,
    ErroDeCatalogo,
    EscopoDesconhecido,
    EscopoDoCatalogo,
    FiltroDeCatalogo,
    FonteDeCatalogo,
    FonteIndisponivel,
    ItemDeCatalogo,
    ItensConsultados,
    MotivoDaRecusa,
    PaginaDeCatalogo,
    PublicacaoDeCatalogo,
    SemCatalogo,
    VersaoInexistente,
    VersaoObsoleta,
    chave_de_texto,
)
from contracts.conta import IdOpaco, LojaRef, MarcaRef
from contracts.dinheiro import Moeda, Money
from contracts.fakes.canal import CasoDeContrato

_IDS: TypeAdapter[tuple[str, ...]] = TypeAdapter(tuple[IdOpaco, ...])

AUTOR_FICTICIO = AutorDaPublicacao(tipo="pessoa", id="operador-0001")


def escopo_ficticio(
    tenant_id: str = "conta-aaaaaaaaaaaaaaaag", loja: str = "loja-norte", marca: str = "marca-0001"
) -> EscopoDoCatalogo:
    """Escopo fictício: uma loja de uma marca de uma conta de teste."""
    return EscopoDoCatalogo(
        marca=MarcaRef(tenant_id=tenant_id, id=marca), loja=LojaRef(tenant_id=tenant_id, id=loja)
    )


def item_ficticio(
    id: str = "P",
    nome: str = "Torta pequena",
    centavos: int = 1250,
    *,
    esgotado: bool = False,
    grupo: str | None = None,
    variacao: str | None = None,
    categoria: str | None = None,
    descricao: str | None = None,
) -> ItemDeCatalogo:
    """Item fictício em BRL."""
    return ItemDeCatalogo(
        id=id,
        nome=nome,
        preco=Money(centavos=centavos, moeda=Moeda.BRL),
        disponibilidade=Disponibilidade.ESGOTADO if esgotado else Disponibilidade.DISPONIVEL,
        grupo=grupo,
        variacao=variacao,
        categoria=categoria,
        descricao=descricao,
    )


def carga_ficticia(escopo: EscopoDoCatalogo, *itens: ItemDeCatalogo) -> CargaDeCatalogo:
    """Carga em BRL; sem itens, a torta pequena e a grande, do mesmo grupo."""
    padrao = (
        item_ficticio(grupo="Torta", variacao="Pequena"),
        item_ficticio("G", "Torta grande", 2200, grupo="Torta", variacao="Grande"),
    )
    return CargaDeCatalogo(escopo=escopo, moeda=Moeda.BRL, itens=itens or padrao)


# ---------------------------------------------------------------------------------------------
# Consulta e publicação
# ---------------------------------------------------------------------------------------------


@dataclass
class _Estado:
    escopos: frozenset[EscopoDoCatalogo]
    agora: Callable[[], datetime]
    versoes: dict[EscopoDoCatalogo, list[tuple[ItemDeCatalogo, ...]]] = field(default_factory=dict)
    recibos: list[CatalogoPublicado] = field(default_factory=list)
    trava: threading.Lock = field(default_factory=threading.Lock)

    def vigente(self, escopo: EscopoDoCatalogo) -> tuple[int, tuple[ItemDeCatalogo, ...]] | None:
        with self.trava:
            versoes = self.versoes.get(escopo)
            return (len(versoes), versoes[-1]) if versoes else None


class PublicacaoFalsa:
    """``PublicacaoDeCatalogo`` v1 em memória."""

    def __init__(self, estado: _Estado) -> None:
        self._estado = estado

    def publicar(
        self, carga: CargaDeCatalogo, *, esperada: int | None, autor: AutorDaPublicacao
    ) -> CatalogoPublicado | VersaoObsoleta:
        self._conferir(carga.escopo)
        with self._estado.trava:
            obsoleta = self._obsoleta(carga.escopo, esperada)
            return obsoleta or self._gravar(carga.escopo, carga.itens, autor, None)

    def voltar(
        self,
        escopo: EscopoDoCatalogo,
        *,
        para: int,
        esperada: int | None,
        autor: AutorDaPublicacao,
    ) -> CatalogoPublicado | VersaoObsoleta | VersaoInexistente:
        self._conferir(escopo)
        with self._estado.trava:
            obsoleta = self._obsoleta(escopo, esperada)
            if obsoleta is not None:
                return obsoleta
            versoes = self._estado.versoes.get(escopo, [])
            if not 1 <= para <= len(versoes):
                return VersaoInexistente(escopo=escopo, versao=para)
            return self._gravar(escopo, versoes[para - 1], autor, para)

    def _conferir(self, escopo: EscopoDoCatalogo) -> None:
        if escopo not in self._estado.escopos:
            raise EscopoDesconhecido("marca ou loja desconhecida")

    def _obsoleta(self, escopo: EscopoDoCatalogo, esperada: int | None) -> VersaoObsoleta | None:
        atual = len(self._estado.versoes.get(escopo, [])) or None
        return None if esperada == atual else VersaoObsoleta(escopo=escopo, atual=atual)

    def _gravar(
        self,
        escopo: EscopoDoCatalogo,
        itens: tuple[ItemDeCatalogo, ...],
        autor: AutorDaPublicacao,
        restaura: int | None,
    ) -> CatalogoPublicado:
        versoes = self._estado.versoes.setdefault(escopo, [])
        recibo = CatalogoPublicado(
            escopo=escopo,
            versao=len(versoes) + 1,
            itens=len(itens),
            autor=autor,
            publicado_em=self._estado.agora(),
            restaura=restaura,
        )
        versoes.append(itens)
        self._estado.recibos.append(recibo)
        return recibo


class ConsultaFalsa:
    """``ConsultaDeCatalogo`` v1 em memória. Não tem método de escrita."""

    def __init__(self, estado: _Estado, tamanho_da_pagina: int) -> None:
        self._vigente = estado.vigente
        self._tamanho = tamanho_da_pagina

    def obter(self, escopo: EscopoDoCatalogo, ids: Sequence[str]) -> ItensConsultados | SemCatalogo:
        pedidos = tuple(dict.fromkeys(_IDS.validate_python(tuple(ids))))
        if not 1 <= len(pedidos) <= LIMITE_DE_IDS:
            raise ValueError(f"peça de 1 a {LIMITE_DE_IDS} ids")
        vigente = self._vigente(escopo)
        if vigente is None:
            return SemCatalogo(escopo=escopo)
        versao, itens = vigente
        por_id = {item.id: item for item in itens}
        return ItensConsultados(
            escopo=escopo,
            versao=versao,
            itens=tuple(por_id[i] for i in pedidos if i in por_id),
            nao_encontrados=tuple(i for i in pedidos if i not in por_id),
        )

    def buscar(
        self, escopo: EscopoDoCatalogo, filtro: FiltroDeCatalogo, cursor: str | None = None
    ) -> PaginaDeCatalogo | SemCatalogo | VersaoObsoleta:
        consulta = _resumo_da_consulta(escopo, filtro)
        base, inicio = _abrir_cursor(cursor, consulta) if cursor is not None else (None, 0)
        vigente = self._vigente(escopo)
        if vigente is None:
            return SemCatalogo(escopo=escopo)
        versao, itens = vigente
        if base is not None and base != versao:
            return VersaoObsoleta(escopo=escopo, atual=versao)
        achados = sorted(
            (item for item in itens if _atende(item, filtro)),
            key=lambda item: (chave_de_texto(item.nome), item.id),
        )
        fim = inicio + self._tamanho
        return PaginaDeCatalogo(
            escopo=escopo,
            versao=versao,
            itens=tuple(achados[inicio:fim]),
            proxima=_fechar_cursor(consulta, versao, fim) if fim < len(achados) else None,
        )


def _atende(item: ItemDeCatalogo, filtro: FiltroDeCatalogo) -> bool:
    for pedido, valor in ((filtro.grupo, item.grupo), (filtro.categoria, item.categoria)):
        if pedido is not None and chave_de_texto(pedido) != chave_de_texto(valor or ""):
            return False
    textos = (item.nome, item.grupo, item.variacao, item.categoria, item.descricao)
    alvo = chave_de_texto(" ".join(texto for texto in textos if texto))
    return all(palavra in alvo for palavra in chave_de_texto(filtro.termo or "").split())


def _resumo_da_consulta(escopo: EscopoDoCatalogo, filtro: FiltroDeCatalogo) -> str:
    texto = escopo.model_dump_json() + filtro.model_dump_json()
    return hashlib.sha256(texto.encode()).hexdigest()[:16]


def _fechar_cursor(consulta: str, versao: int, inicio: int) -> str:
    return base64.urlsafe_b64encode(json.dumps([consulta, versao, inicio]).encode()).decode()


def _abrir_cursor(cursor: str, consulta: str) -> tuple[int, int]:
    try:
        dona, versao, inicio = json.loads(base64.urlsafe_b64decode(cursor))
    except (ValueError, TypeError):
        dona, versao, inicio = None, 0, 0
    if dona != consulta:
        raise CursorInvalido("cursor de outra consulta")
    return versao, inicio


class CatalogoFalso:
    """Catálogo em memória. Contrato: catálogo v1.

    ``escopos`` são as lojas cadastradas: publicar em outro levanta ``EscopoDesconhecido``.
    ``publicacoes`` são os recibos, na ordem. ``tamanho_da_pagina`` serve para testar paginação com
    poucos itens. ``publicar`` concorrente com a mesma versão esperada dá um só recibo.
    """

    def __init__(
        self,
        escopos: Iterable[EscopoDoCatalogo],
        *,
        tamanho_da_pagina: int = LIMITE_DA_PAGINA,
        agora: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if not 1 <= tamanho_da_pagina <= LIMITE_DA_PAGINA:
            raise ValueError(f"página de 1 a {LIMITE_DA_PAGINA} itens")
        self._estado = _Estado(frozenset(escopos), agora)
        self.consulta: ConsultaDeCatalogo = ConsultaFalsa(self._estado, tamanho_da_pagina)
        self.publicacao: PublicacaoDeCatalogo = PublicacaoFalsa(self._estado)

    @property
    def publicacoes(self) -> tuple[CatalogoPublicado, ...]:
        return tuple(self._estado.recibos)


# ---------------------------------------------------------------------------------------------
# Fonte
# ---------------------------------------------------------------------------------------------


class FonteFalsa:
    """``FonteDeCatalogo`` v1 em memória, com as linhas já separadas por campo.

    Cada linha é um mapa com os campos de ``ItemDeCatalogo``, exceto que o preço vai em
    ``centavos``. A primeira linha é a 2, como numa planilha com cabeçalho. ``falha`` é levantada
    no lugar da leitura.
    """

    PRIMEIRA_LINHA = 2

    def __init__(
        self,
        escopo: EscopoDoCatalogo,
        linhas: Sequence[Mapping[str, object]],
        *,
        moeda: str = "BRL",
        falha: FonteIndisponivel | None = None,
    ) -> None:
        self._escopo = escopo
        self._linhas = tuple(dict(linha) for linha in linhas)
        self._moeda = moeda
        self._falha = falha

    def ler(self) -> CargaDeCatalogo | CargaRecusada:
        if self._falha is not None:
            raise FonteIndisponivel(self._falha.codigo, definitiva=self._falha.definitiva)
        if self._moeda not in list(Moeda):
            return self._recusar([(None, CampoDaCarga.MOEDA, MotivoDaRecusa.INVALIDO)])
        if not self._linhas:
            return self._recusar([(None, None, MotivoDaRecusa.VAZIA)])
        if len(self._linhas) > LIMITE_DE_ITENS:
            return self._recusar([(None, None, MotivoDaRecusa.LIMITE_EXCEDIDO)])
        erros: list[tuple[int | None, CampoDaCarga | None, MotivoDaRecusa]] = []
        lidos: list[tuple[int, ItemDeCatalogo]] = []
        for numero, linha in enumerate(self._linhas, start=self.PRIMEIRA_LINHA):
            item, da_linha = self._ler_linha(linha)
            erros += [(numero, campo, motivo) for campo, motivo in da_linha]
            if item is not None:
                lidos.append((numero, item))
        ids = [(n, linha.get("id")) for n, linha in enumerate(self._linhas, self.PRIMEIRA_LINHA)]
        erros += [(n, CampoDaCarga.ID, MotivoDaRecusa.REPETIDO) for n in _repetidos(ids)]
        variacoes = [
            (n, (chave_de_texto(item.grupo), chave_de_texto(item.variacao)))
            for n, item in lidos
            if item.grupo is not None and item.variacao is not None
        ]
        erros += [
            (n, CampoDaCarga.VARIACAO, MotivoDaRecusa.REPETIDO) for n in _repetidos(variacoes)
        ]
        if erros:
            return self._recusar(sorted(erros, key=lambda erro: erro[0] or 0))
        return CargaDeCatalogo(
            escopo=self._escopo, moeda=Moeda(self._moeda), itens=tuple(item for _, item in lidos)
        )

    def _ler_linha(
        self, linha: Mapping[str, object]
    ) -> tuple[ItemDeCatalogo | None, list[tuple[CampoDaCarga | None, MotivoDaRecusa]]]:
        dados = dict(linha)
        dados["preco"] = {"centavos": dados.pop("centavos", None), "moeda": self._moeda}
        try:
            return ItemDeCatalogo.model_validate(dados), []
        except ValidationError as erro:
            locais = [(e["loc"], e["type"]) for e in erro.errors(include_input=False)]
        achados: dict[CampoDaCarga | None, MotivoDaRecusa] = {}
        for local, tipo in locais:
            nome = local[0] if local else CampoDaCarga.VARIACAO
            campo = CampoDaCarga(nome) if nome in list(CampoDaCarga) else None
            chave = "centavos" if campo is CampoDaCarga.PRECO else str(nome)
            falta = tipo == "missing" or linha.get(chave) is None
            achados[campo] = MotivoDaRecusa.AUSENTE if falta else MotivoDaRecusa.INVALIDO
        return None, list(achados.items())

    def _recusar(
        self, erros: Sequence[tuple[int | None, CampoDaCarga | None, MotivoDaRecusa]]
    ) -> CargaRecusada:
        return CargaRecusada(
            escopo=self._escopo,
            erros=tuple(
                ErroDaCarga(linha=linha, campo=campo, motivo=motivo)
                for linha, campo, motivo in erros[:LIMITE_DE_ERROS]
            ),
            total_de_erros=len(erros),
        )


def _repetidos(pares: Iterable[tuple[int, object]]) -> list[int]:
    linhas: dict[object, list[int]] = {}
    for numero, chave in pares:
        if chave is not None:
            linhas.setdefault(chave, []).append(numero)
    return sorted(n for numeros in linhas.values() if len(numeros) > 1 for n in numeros)


# ---------------------------------------------------------------------------------------------
# Casos de contrato: consulta e publicação
# ---------------------------------------------------------------------------------------------


class ImplementacaoDeCatalogo(Protocol):
    """O par de portas sob teste, como ``CatalogoFalso`` as oferece."""

    @property
    def consulta(self) -> ConsultaDeCatalogo: ...

    @property
    def publicacao(self) -> PublicacaoDeCatalogo: ...


@dataclass(frozen=True, slots=True)
class EscoposDeTeste:
    """Escopos que a implementação sob teste precisa conhecer, sem catálogo publicado.

    ``norte`` e ``sul`` são lojas da mesma marca; ``outra_conta`` é de outra conta. O
    ``desconhecido`` não pode existir.
    """

    norte: EscopoDoCatalogo
    sul: EscopoDoCatalogo
    outra_conta: EscopoDoCatalogo
    desconhecido: EscopoDoCatalogo

    @property
    def cadastrados(self) -> tuple[EscopoDoCatalogo, ...]:
        return (self.norte, self.sul, self.outra_conta)


def escopos_de_teste() -> EscoposDeTeste:
    """Escopos fictícios; quem usa banco cadastra os três primeiros com os próprios ids."""
    return EscoposDeTeste(
        norte=escopo_ficticio(),
        sul=escopo_ficticio(loja="loja-sul"),
        outra_conta=escopo_ficticio("conta-bbbbbbbbbbbbbbbbr"),
        desconhecido=escopo_ficticio(loja="loja-inexistente"),
    )


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise AssertionError(mensagem)


def _tentar(acao: Callable[[], Any]) -> Any:
    try:
        return acao()
    except (ErroDeCatalogo, ValueError) as erro:
        return erro


def _todas_as_paginas(
    consulta: ConsultaDeCatalogo, escopo: EscopoDoCatalogo, filtro: FiltroDeCatalogo
) -> list[PaginaDeCatalogo]:
    paginas: list[PaginaDeCatalogo] = []
    cursor: str | None = None
    while True:
        resposta = consulta.buscar(escopo, filtro, cursor)
        if not isinstance(resposta, PaginaDeCatalogo):
            raise AssertionError(f"busca sem página: {resposta!r}")
        paginas.append(resposta)
        cursor = resposta.proxima
        if cursor is None:
            return paginas
        _exigir(len(paginas) < 100, "paginação não termina")


def casos_de_contrato(escopos: EscoposDeTeste | None = None) -> list[CasoDeContrato]:
    """Verificações de ``ConsultaDeCatalogo`` e ``PublicacaoDeCatalogo`` v1.

    Cada caso recebe uma ``ImplementacaoDeCatalogo`` sem nada publicado, com os escopos de
    ``escopos`` cadastrados.
    """
    e = escopos or escopos_de_teste()
    inicial = carga_ficticia(e.norte)
    nova = carga_ficticia(
        e.norte,
        item_ficticio("P", "Torta pequena", 1350, esgotado=True, grupo="Torta", variacao="Pequena"),
        item_ficticio("G", "Torta grande", 2450, grupo="Torta", variacao="Grande"),
    )
    autor = AUTOR_FICTICIO

    def publicar(
        impl: ImplementacaoDeCatalogo, carga: CargaDeCatalogo, esperada: int | None
    ) -> Any:
        return impl.publicacao.publicar(carga, esperada=esperada, autor=autor)

    def sem_catalogo(impl: ImplementacaoDeCatalogo) -> Any:
        return (
            impl.consulta.obter(e.norte, ["P"]),
            impl.consulta.buscar(e.norte, FiltroDeCatalogo()),
            impl.consulta.obter(e.desconhecido, ["P"]),
        )

    def verificar_sem_catalogo(saida: Any) -> None:
        for resposta in saida:
            _exigir(isinstance(resposta, SemCatalogo), "sem versão publicada não é SemCatalogo")

    def publica(impl: ImplementacaoDeCatalogo) -> Any:
        recibo = publicar(impl, inicial, None)
        return recibo, impl.consulta.obter(e.norte, ["G", "P", "G", "X"])

    def verificar_publica(saida: Any) -> None:
        recibo, lido = saida
        _exigir(isinstance(recibo, CatalogoPublicado), "carga válida não foi publicada")
        _exigir((recibo.escopo, recibo.versao, recibo.itens) == (e.norte, 1, 2), "recibo errado")
        _exigir(recibo.autor == autor and recibo.restaura is None, "recibo sem o autor")
        _exigir(lido.versao == 1 and lido.escopo == e.norte, "consulta fora da versão publicada")
        _exigir(lido.itens == (inicial.itens[1], inicial.itens[0]), "itens ou ordem errados")
        _exigir(lido.nao_encontrados == ("X",), "id inexistente não foi informado")

    def substitui(impl: ImplementacaoDeCatalogo) -> Any:
        publicar(impl, inicial, None)
        menor = carga_ficticia(e.norte, nova.itens[0])
        recibo = publicar(impl, menor, 1)
        return recibo, impl.consulta.obter(e.norte, ["P", "G"])

    def verificar_substitui(saida: Any) -> None:
        recibo, lido = saida
        _exigir(recibo.versao == 2 and lido.versao == 2, "a versão não avançou")
        _exigir(lido.itens == (nova.itens[0],), "preço e disponibilidade de versões misturadas")
        _exigir(lido.nao_encontrados == ("G",), "item fora da carga continuou no catálogo")

    def obsoleta(impl: ImplementacaoDeCatalogo) -> Any:
        cedo = publicar(impl, inicial, 1)
        publicar(impl, inicial, None)
        publicar(impl, nova, 1)
        return (
            cedo,
            publicar(impl, inicial, 1),
            publicar(impl, inicial, None),
            impl.publicacao.voltar(e.norte, para=99, esperada=1, autor=autor),
            impl.consulta.obter(e.norte, ["P", "G"]),
        )

    def verificar_obsoleta(saida: Any) -> None:
        cedo, *tarde, lido = saida
        _exigir(cedo == VersaoObsoleta(escopo=e.norte, atual=None), "versão que nunca existiu")
        for resposta in tarde:
            _exigir(resposta == VersaoObsoleta(escopo=e.norte, atual=2), f"aceitou: {resposta!r}")
        _exigir(lido.versao == 2 and lido.itens == nova.itens, "a recusa mudou o catálogo")

    def volta(impl: ImplementacaoDeCatalogo) -> Any:
        publicar(impl, inicial, None)
        publicar(impl, nova, 1)
        inexistente = impl.publicacao.voltar(e.norte, para=99, esperada=2, autor=autor)
        recibo = impl.publicacao.voltar(e.norte, para=1, esperada=2, autor=autor)
        return inexistente, recibo, impl.consulta.obter(e.norte, ["P", "G"])

    def verificar_volta(saida: Any) -> None:
        inexistente, recibo, lido = saida
        _exigir(
            inexistente == VersaoInexistente(escopo=e.norte, versao=99), "versão inexistente aceita"
        )
        _exigir((recibo.versao, recibo.restaura) == (3, 1), "a volta não criou versão nova")
        _exigir(lido.versao == 3 and lido.itens == inicial.itens, "a volta não trouxe tudo")

    def isolado(impl: ImplementacaoDeCatalogo) -> Any:
        publicar(impl, inicial, None)
        so_do_sul = item_ficticio("S", "Suco", 750)
        publicar(impl, carga_ficticia(e.sul, so_do_sul), None)
        sopa = item_ficticio("P", "Sopa", 850)
        publicar(impl, carga_ficticia(e.outra_conta, sopa), None)
        return (
            impl.consulta.obter(e.norte, ["P", "S"]),
            impl.consulta.obter(e.outra_conta, ["P", "G"]),
            impl.consulta.obter(e.norte, ["P"]),
            _todas_as_paginas(impl.consulta, e.norte, FiltroDeCatalogo(termo="suco")),
        )

    def verificar_isolado(saida: Any) -> None:
        norte, outra, de_novo, busca = saida
        _exigir(norte.itens == (inicial.itens[0],), "item errado na loja norte")
        _exigir(norte.nao_encontrados == ("S",), "item de outra loja apareceu")
        _exigir([i.nome for i in outra.itens] == ["Sopa"], "mesmo id trouxe item de outra conta")
        _exigir(outra.nao_encontrados == ("G",), "item de outra conta apareceu")
        _exigir(de_novo.itens == (inicial.itens[0],), "resposta de outra conta reaproveitada")
        _exigir(all(p.itens == () for p in busca), "busca trouxe item de outra loja")

    def desconhecido(impl: ImplementacaoDeCatalogo) -> Any:
        return (
            _tentar(lambda: publicar(impl, carga_ficticia(e.desconhecido), None)),
            _tentar(
                lambda: impl.publicacao.voltar(e.desconhecido, para=1, esperada=None, autor=autor)
            ),
        )

    def verificar_desconhecido(saida: Any) -> None:
        for resposta in saida:
            _exigir(isinstance(resposta, EscopoDesconhecido), "publicou em loja desconhecida")

    def busca(impl: ImplementacaoDeCatalogo) -> Any:
        itens = (
            item_ficticio("P", "Torta pequena", grupo="Torta", variacao="Pequena"),
            item_ficticio("C", "Café coado", 500, esgotado=True, categoria="Bebidas"),
            item_ficticio("S", "Suco", 750, categoria="Bebidas", descricao="Feito com maçã"),
        )
        publicar(impl, carga_ficticia(e.norte, *itens), None)
        filtros = (
            FiltroDeCatalogo(termo="CAFE"),
            FiltroDeCatalogo(termo="maca suco"),
            FiltroDeCatalogo(grupo="torta"),
            FiltroDeCatalogo(categoria="bebidas"),
            FiltroDeCatalogo(termo="torta", categoria="Bebidas"),
            FiltroDeCatalogo(termo="pudim"),
        )
        return [
            [i for p in _todas_as_paginas(impl.consulta, e.norte, filtro) for i in p.itens]
            for filtro in filtros
        ]

    def verificar_busca(saida: Any) -> None:
        bebidas, pudim = saida[3], saida[5]
        ids = [{item.id for item in achados} for achados in saida]
        # Por termo a implementação pode achar mais; por grupo e categoria, não.
        _exigir("C" in ids[0] and "S" in ids[1], f"busca por termo não achou: {ids}")
        _exigir(ids[2] == {"P"} and ids[3] == {"C", "S"}, f"grupo ou categoria errados: {ids}")
        _exigir("P" not in ids[4], "os campos do filtro não se somam")
        _exigir(pudim == [], "item inexistente virou resultado")
        esgotados = {i.id for i in bebidas if i.disponibilidade is Disponibilidade.ESGOTADO}
        _exigir(esgotados == {"C"}, "item esgotado sem a marca")

    def pagina(impl: ImplementacaoDeCatalogo) -> Any:
        itens = [item_ficticio(f"i{n:03}", f"Item {n % 7}", 100 + n) for n in range(45)]
        publicar(impl, carga_ficticia(e.norte, *itens), None)
        todos = FiltroDeCatalogo()
        paginas = _todas_as_paginas(impl.consulta, e.norte, todos)
        primeira = paginas[0]
        alheio = _tentar(
            lambda: impl.consulta.buscar(e.norte, FiltroDeCatalogo(termo="1"), primeira.proxima)
        )
        outra_loja = _tentar(lambda: impl.consulta.buscar(e.sul, todos, primeira.proxima))
        lixo = _tentar(lambda: impl.consulta.buscar(e.norte, todos, "nao-e-cursor"))
        publicar(impl, inicial, 1)
        velho = impl.consulta.buscar(e.norte, todos, primeira.proxima)
        return paginas, (alheio, outra_loja, lixo), velho

    def verificar_pagina(saida: Any) -> None:
        paginas, invalidos, velho = saida
        ids = [item.id for p in paginas for item in p.itens]
        _exigir(len(ids) == 45 and len(set(ids)) == 45, "página repetiu ou pulou item")
        for resposta in invalidos:
            _exigir(isinstance(resposta, CursorInvalido), f"cursor alheio aceito: {resposta!r}")
        _exigir(
            velho == VersaoObsoleta(escopo=e.norte, atual=2), "cursor continuou depois da mudança"
        )

    def limites(impl: ImplementacaoDeCatalogo) -> Any:
        publicar(impl, inicial, None)
        demais = [f"i{n}" for n in range(LIMITE_DE_IDS + 1)]
        pedidos: list[list[str]] = [[], demais, ["id com espaço"], [""]]
        return [_tentar(partial(impl.consulta.obter, e.norte, ids)) for ids in pedidos]

    def verificar_limites(saida: Any) -> None:
        for resposta in saida:
            _exigir(isinstance(resposta, ValueError), f"pedido fora do limite aceito: {resposta!r}")

    return [
        CasoDeContrato("sem versão publicada é SemCatalogo", sem_catalogo, verificar_sem_catalogo),
        CasoDeContrato("publica a carga e a consulta a vê", publica, verificar_publica),
        CasoDeContrato("a carga substitui o catálogo inteiro", substitui, verificar_substitui),
        CasoDeContrato("versão obsoleta não publica", obsoleta, verificar_obsoleta),
        CasoDeContrato("volta cria versão nova com tudo", volta, verificar_volta),
        CasoDeContrato("loja e conta isoladas com o mesmo id", isolado, verificar_isolado),
        CasoDeContrato("escopo desconhecido não publica", desconhecido, verificar_desconhecido),
        CasoDeContrato("busca sem acento, por grupo e categoria", busca, verificar_busca),
        CasoDeContrato("páginas de uma só versão", pagina, verificar_pagina),
        CasoDeContrato("recusa pedido de ids fora do limite", limites, verificar_limites),
    ]


# ---------------------------------------------------------------------------------------------
# Casos de contrato: fonte
# ---------------------------------------------------------------------------------------------

ITENS_DA_FONTE: tuple[ItemDeCatalogo, ...] = (
    item_ficticio(
        "P",
        "Torta pequena",
        1350,
        esgotado=True,
        grupo="Torta",
        variacao="Pequena",
        categoria="Doces",
        descricao="Serve quatro fatias",
    ),
    item_ficticio("G", "Torta grande", 123450, grupo="Torta", variacao="Grande", categoria="Doces"),
    item_ficticio("S", "Suco", 750),
)
"""O que ``CenarioDaFonte.valida`` precisa conter, nesta ordem."""


@dataclass(frozen=True, slots=True)
class CenarioDaFonte:
    """Fontes que o conector prepara no formato dele, uma por situação, todas do ``escopo``.

    ``valida`` contém ``ITENS_DA_FONTE``. Cada uma das outras muda só o detalhe indicado; os três
    itens ficam nas ``linhas`` da origem, na mesma ordem.
    """

    escopo: EscopoDoCatalogo
    linhas: tuple[int, int, int]
    valida: FonteDeCatalogo
    ultimo_preco_ilegivel: FonteDeCatalogo
    """O preço da terceira linha é o texto "a combinar"."""
    primeiro_nome_vazio: FonteDeCatalogo
    """O nome da primeira linha está vazio."""
    id_repetido: FonteDeCatalogo
    """A terceira linha tem o id da primeira."""
    variacao_repetida: FonteDeCatalogo
    """A segunda linha tem o grupo e a variação da primeira."""
    moeda_invalida: FonteDeCatalogo
    """A moeda informada não existe em ``Moeda``."""
    sem_itens: FonteDeCatalogo
    """A origem está no formato certo, sem linha de item."""
    formato_incompativel: FonteDeCatalogo | None
    """Falta uma coluna obrigatória ou a versão é outra. ``None`` se a origem não tem formato."""
    indisponivel: FonteDeCatalogo
    """A origem não responde ou responde pela metade."""


def casos_da_fonte() -> list[CasoDeContrato]:
    """Verificações de ``FonteDeCatalogo`` v1. Cada caso recebe um ``CenarioDaFonte``."""

    def ler(nome: str) -> Callable[[CenarioDaFonte], Any]:
        return lambda c: (c, _tentar(getattr(c, nome).ler))

    def verificar_valida(saida: Any) -> None:
        cenario, carga = saida
        _exigir(isinstance(carga, CargaDeCatalogo), f"carga válida recusada: {carga!r}")
        _exigir(carga.escopo == cenario.escopo, "carga de outro escopo")
        _exigir(carga.moeda is Moeda.BRL, "moeda errada")
        _exigir(carga.itens == ITENS_DA_FONTE, "itens diferentes dos da origem")

    def recusa(
        campo: CampoDaCarga | None, motivo: MotivoDaRecusa, posicoes: tuple[int, ...]
    ) -> Callable[[Any], None]:
        def verificar(saida: Any) -> None:
            cenario, recusada = saida
            _exigir(isinstance(recusada, CargaRecusada), f"não recusou a carga: {recusada!r}")
            _exigir(recusada.escopo == cenario.escopo, "recusa de outro escopo")
            esperados = {(cenario.linhas[p], campo, motivo) for p in posicoes}
            achados = {(erro.linha, erro.campo, erro.motivo) for erro in recusada.erros}
            _exigir(esperados <= achados, f"faltou erro: {achados}")
            _exigir(
                {linha for linha, _, _ in achados} == {linha for linha, _, _ in esperados},
                f"erro em linha que não tem problema: {achados}",
            )

        return verificar

    def do_arquivo(motivo: MotivoDaRecusa) -> Callable[[Any], None]:
        def verificar(saida: Any) -> None:
            _, recusada = saida
            _exigir(isinstance(recusada, CargaRecusada), f"não recusou a carga: {recusada!r}")
            _exigir(motivo in {erro.motivo for erro in recusada.erros}, "motivo errado")

        return verificar

    def verificar_moeda(saida: Any) -> None:
        _, recusada = saida
        _exigir(isinstance(recusada, CargaRecusada), "moeda desconhecida aceita ou presumida")
        achados = {(erro.campo, erro.motivo) for erro in recusada.erros}
        _exigir((CampoDaCarga.MOEDA, MotivoDaRecusa.INVALIDO) in achados, "erro sem a moeda")

    def ler_formato(cenario: CenarioDaFonte) -> Any:
        fonte = cenario.formato_incompativel
        return None if fonte is None else (cenario, _tentar(fonte.ler))

    def verificar_formato(saida: Any) -> None:
        if saida is not None:
            do_arquivo(MotivoDaRecusa.FORMATO_INCOMPATIVEL)(saida)

    def verificar_indisponivel(saida: Any) -> None:
        _, erro = saida
        _exigir(isinstance(erro, FonteIndisponivel), f"falha virou catálogo ou recusa: {erro!r}")
        _exigir(erro.__cause__ is None and erro.__context__ is None, "erro com a cadeia original")

    def repetir(cenario: CenarioDaFonte) -> Any:
        return cenario.valida.ler(), cenario.valida.ler()

    def verificar_repetir(saida: Any) -> None:
        _exigir(saida[0] == saida[1], "ler de novo mudou o resultado")

    m, c = MotivoDaRecusa, CampoDaCarga
    return [
        CasoDeContrato("entrega a carga completa", ler("valida"), verificar_valida),
        CasoDeContrato(
            "preço ilegível na última linha recusa tudo",
            ler("ultimo_preco_ilegivel"),
            recusa(c.PRECO, m.INVALIDO, (2,)),
        ),
        CasoDeContrato(
            "nome vazio na primeira linha recusa tudo",
            ler("primeiro_nome_vazio"),
            recusa(c.NOME, m.AUSENTE, (0,)),
        ),
        CasoDeContrato(
            "id repetido aponta as duas linhas",
            ler("id_repetido"),
            recusa(c.ID, m.REPETIDO, (0, 2)),
        ),
        CasoDeContrato(
            "variação repetida aponta as duas linhas",
            ler("variacao_repetida"),
            recusa(c.VARIACAO, m.REPETIDO, (0, 1)),
        ),
        CasoDeContrato("moeda inválida não é presumida", ler("moeda_invalida"), verificar_moeda),
        CasoDeContrato("origem sem itens é recusada", ler("sem_itens"), do_arquivo(m.VAZIA)),
        CasoDeContrato("formato incompatível é recusado", ler_formato, verificar_formato),
        CasoDeContrato(
            "origem indisponível não é catálogo vazio", ler("indisponivel"), verificar_indisponivel
        ),
        CasoDeContrato("leitura sem efeito", repetir, verificar_repetir),
    ]


def linha_da_fonte(item: ItemDeCatalogo) -> dict[str, object]:
    """O item como linha de ``FonteFalsa``."""
    linha: dict[str, object] = item.model_dump(exclude={"preco"}, mode="json")
    return {**linha, "centavos": item.preco.centavos}


def cenario_da_fonte_falsa() -> CenarioDaFonte:
    """``CenarioDaFonte`` montado com ``FonteFalsa``; modelo para o conector."""
    escopo = escopo_ficticio()
    p, g, s = (linha_da_fonte(item) for item in ITENS_DA_FONTE)

    def fonte(*linhas: Mapping[str, object], moeda: str = "BRL") -> FonteFalsa:
        return FonteFalsa(escopo, linhas, moeda=moeda)

    return CenarioDaFonte(
        escopo=escopo,
        linhas=(2, 3, 4),
        valida=fonte(p, g, s),
        ultimo_preco_ilegivel=fonte(p, g, {**s, "centavos": "a combinar"}),
        primeiro_nome_vazio=fonte({**p, "nome": None}, g, s),
        id_repetido=fonte(p, g, {**s, "id": p["id"]}),
        variacao_repetida=fonte(p, {**g, "variacao": p["variacao"]}, s),
        moeda_invalida=fonte(p, g, s, moeda="XXX"),
        sem_itens=fonte(),
        formato_incompativel=None,
        indisponivel=FonteFalsa(
            escopo, (p, g, s), falha=FonteIndisponivel("tempo_esgotado", definitiva=False)
        ),
    )
