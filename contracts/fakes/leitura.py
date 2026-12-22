"""Fake do leitor de conversas v1 e casos de contrato. Contrato: leitura v1.

``LeitorFalso`` cumpre ``LeitorDeConversas`` sobre listas em memória, inclusive os erros, para os
testes do core rodarem sem conector.

``casos_de_contrato(cenario)`` devolve as verificações que valem para qualquer leitor, no formato
de ``contracts.fakes.canal.CasoDeContrato``. O formato do provedor é de cada conector: quem
implementa põe um ``CenarioDeLeitura`` no provedor de teste dele (dados sintéticos, ADR-98) e o kit
confere que o leitor devolve exatamente aquilo. Cada caso recebe uma implementação nova.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from contracts.canal import (
    CODIGO_CONVERSA_INEXISTENTE,
    CanalDivergente,
    CanalRef,
    ConversaNoCanal,
)
from contracts.fakes.canal import (
    CONTATO_FICTICIO,
    CONVERSA_FICTICIA,
    INSTANTE_PADRAO,
    CasoDeContrato,
)
from contracts.interpretacao import MensagemRecebida
from contracts.leitura import (
    AutorDaMensagem,
    ConversaLida,
    FalhaDeLeitura,
    LeitorDeConversas,
    MensagemLida,
    PaginaDeConversas,
    PaginaDeMensagens,
)

# ---------------------------------------------------------------------------------------------
# Cenário
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CenarioDeLeitura:
    """O que está no provedor de teste e o que o leitor precisa devolver.

    - ``conversa`` e ``mensagens``: uma conversa e todas as mensagens dela, da mais nova para a
      mais antiga, em mais de uma página do leitor e com os quatro autores. Ponha também uma nota
      interna no provedor, sem listá-la aqui: o leitor não pode devolvê-la.
    - ``desde`` e ``alteradas``: o resultado de ``listar_alteradas(desde)``, em mais de uma página.
      Ponha também uma conversa alterada antes de ``desde``, sem listá-la aqui.
    - ``em_espera``: o resultado de ``listar_em_espera()``, em mais de uma página. Inclua uma
      conversa alterada antes de ``desde``: quem espera não depende da varredura.
    """

    conversa: ConversaNoCanal
    mensagens: tuple[MensagemLida, ...]
    desde: datetime
    alteradas: tuple[ConversaLida, ...]
    em_espera: tuple[ConversaLida, ...]


def cenario_ficticio() -> CenarioDeLeitura:
    """Cenário que ``LeitorFalso`` traz por padrão (conta ``empresa-aaaa``)."""
    canal = CanalRef(tenant_id="empresa-aaaa", id="canal-0001")

    def ha(minutos: int) -> datetime:
        return INSTANTE_PADRAO - timedelta(minutes=minutos)

    def lida(n: int, autor: AutorDaMensagem, minutos: int, texto: str = "") -> MensagemLida:
        recebida = None
        if autor is AutorDaMensagem.CLIENTE:
            recebida = MensagemRecebida(
                conversa=CONVERSA_FICTICIA,
                remetente="remetente-0001",
                id_mensagem=f"wamid.ficticio-{n:04d}",
                texto=texto,
                contato=CONTATO_FICTICIO,
            )
        return MensagemLida(
            id=f"mensagem-{n:04d}", autor=autor, escrita_em=ha(minutos), recebida=recebida
        )

    def conversa(id_conversa: str, alterada: int, esperando: int | None = None) -> ConversaLida:
        return ConversaLida(
            conversa=ConversaNoCanal(canal=canal, id=id_conversa),
            alterada_em=ha(alterada),
            esperando_desde=None if esperando is None else ha(esperando),
        )

    recente = conversa(CONVERSA_FICTICIA, 2, 2)
    respondida = conversa("conversa-0002", 30)
    no_limite = conversa("conversa-0003", 60, 65)
    antiga = conversa("conversa-0004", 180, 180)
    return CenarioDeLeitura(
        conversa=recente.conversa,
        mensagens=(
            lida(5, AutorDaMensagem.CLIENTE, 2, "Cliente Teste pergunta se ainda dá tempo"),
            lida(4, AutorDaMensagem.AUTOMATICA, 10),
            lida(3, AutorDaMensagem.HUMANO, 20),
            lida(2, AutorDaMensagem.BOT, 30),
            lida(1, AutorDaMensagem.CLIENTE, 31, "Cliente Teste quer dois pães de queijo"),
        ),
        desde=ha(60),
        alteradas=(recente, respondida, no_limite),
        em_espera=(antiga, no_limite, recente),
    )


# ---------------------------------------------------------------------------------------------
# Fake
# ---------------------------------------------------------------------------------------------


def _mensagens_ficticias() -> dict[str, list[MensagemLida]]:
    cenario = cenario_ficticio()
    return {cenario.conversa.id: list(cenario.mensagens)}


def _conversas_ficticias() -> list[ConversaLida]:
    cenario = cenario_ficticio()
    return list(dict.fromkeys(cenario.alteradas + cenario.em_espera))


@dataclass
class LeitorFalso:
    """``LeitorDeConversas`` v1 em memória, com o ``cenario_ficticio()`` por padrão.

    - ``conversas`` (em qualquer ordem) e ``mensagens`` (por id de conversa, da mais nova para a
      mais antiga) são o "provedor": o teste as altera, inclusive no meio de uma listagem.
    - As listagens paginam por posição, como a maioria dos provedores: conversa que muda no meio
      desloca as outras. As mensagens paginam a partir do id da última devolvida.
    - ``programar_falha`` faz uma leitura seguinte falhar; ``leituras`` conta as que chegaram ao
      "provedor", inclusive as que falharam.
    """

    canal: CanalRef = field(default_factory=lambda: cenario_ficticio().conversa.canal)
    conversas: list[ConversaLida] = field(default_factory=_conversas_ficticias)
    mensagens: dict[str, list[MensagemLida]] = field(default_factory=_mensagens_ficticias)
    por_pagina: int = 2
    leituras: int = 0
    _falhas: dict[int, FalhaDeLeitura] = field(default_factory=dict)

    def programar_falha(self, falha: FalhaDeLeitura, *, depois_de: int = 0) -> None:
        """A próxima leitura falha com ``falha``; com ``depois_de``, só depois de tantas darem
        certo (``depois_de=1`` faz falhar a segunda página de uma listagem)."""
        self._falhas[self.leituras + depois_de + 1] = falha

    def listar_alteradas(self, desde: datetime, cursor: str | None = None) -> PaginaDeConversas:
        if desde.utcoffset() is None:
            raise ValueError("desde precisa de fuso")
        self._ler()
        achadas = [c for c in self.conversas if c.alterada_em >= desde]
        achadas.sort(key=lambda c: c.alterada_em, reverse=True)
        return self._pagina_de_conversas(achadas, cursor)

    def listar_em_espera(self, cursor: str | None = None) -> PaginaDeConversas:
        self._ler()
        esperas = [(c.esperando_desde, c) for c in self.conversas if c.esperando_desde is not None]
        esperas.sort(key=lambda espera: espera[0])
        return self._pagina_de_conversas([c for _, c in esperas], cursor)

    def ler_mensagens(
        self, conversa: ConversaNoCanal, cursor: str | None = None
    ) -> PaginaDeMensagens:
        if conversa.canal != self.canal:
            raise CanalDivergente("conversa de outro canal ou conta")
        self._ler()
        mensagens = self.mensagens.get(conversa.id)
        if mensagens is None:
            raise FalhaDeLeitura(CODIGO_CONVERSA_INEXISTENTE, definitiva=False)
        inicio = 0
        if cursor is not None:
            ids = [m.id for m in mensagens]
            if cursor not in ids:
                raise FalhaDeLeitura("cursor-invalido", definitiva=False)
            inicio = ids.index(cursor) + 1
        fim = inicio + self.por_pagina
        itens = tuple(mensagens[inicio:fim])
        return PaginaDeMensagens(
            itens=itens, proxima=itens[-1].id if fim < len(mensagens) else None
        )

    def _pagina_de_conversas(
        self, achadas: Sequence[ConversaLida], cursor: str | None
    ) -> PaginaDeConversas:
        inicio = 0 if cursor is None else int(cursor)
        fim = inicio + self.por_pagina
        return PaginaDeConversas(
            itens=tuple(achadas[inicio:fim]), proxima=str(fim) if fim < len(achadas) else None
        )

    def _ler(self) -> None:
        self.leituras += 1
        falha = self._falhas.pop(self.leituras, None)
        if falha is not None:
            raise falha


# ---------------------------------------------------------------------------------------------
# Casos de contrato
# ---------------------------------------------------------------------------------------------

CASO_MENSAGENS = "lê as mensagens da mais nova para a mais antiga, sem pular entre páginas"
CASO_ALTERADAS = "lista as conversas alteradas desde o instante, sem omitir"
CASO_EM_ESPERA = "lista quem espera resposta, o mais antigo primeiro"
CASO_FALHA_DE_LEITURA = "falha de leitura nunca vira página"
CASO_OUTRO_CANAL = "recusa conversa de outro canal ou conta sem ler"


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise AssertionError(mensagem)


def _tentar(acao: Callable[..., Any], *args: Any) -> Any:
    try:
        return acao(*args)
    except Exception as erro:  # o caso reprova com mensagem clara, sem deixar escapar
        return erro


def _conferir_cenario(cenario: CenarioDeLeitura) -> None:
    """``ValueError`` se o cenário deixaria algum leitor errado passar."""

    def exigir(condicao: bool, falta: str) -> None:
        if not condicao:
            raise ValueError(f"cenário insuficiente: {falta}")

    mensagens, alteradas, em_espera = cenario.mensagens, cenario.alteradas, cenario.em_espera
    faltam = set(AutorDaMensagem) - {m.autor for m in mensagens}
    exigir(not faltam, f"mensagens sem autor {', '.join(sorted(faltam))}")
    exigir(len({m.id for m in mensagens}) == len(mensagens), "mensagens com id repetido")
    exigir(
        all(m.recebida is None or m.recebida.conversa == cenario.conversa.id for m in mensagens),
        "mensagem de outra conversa",
    )
    exigir(cenario.desde.utcoffset() is not None, "desde sem fuso")
    for nome, conversas in (("alteradas", alteradas), ("em_espera", em_espera)):
        exigir(len(conversas) >= 2, f"{nome} precisa de ao menos duas conversas")
        exigir(
            len({c.conversa for c in conversas}) == len(conversas), f"{nome} com conversa repetida"
        )
        exigir(
            all(c.conversa.canal == cenario.conversa.canal for c in conversas),
            f"{nome} com conversa de outro canal",
        )
    alteracoes = [c.alterada_em for c in alteradas]
    exigir(
        alteracoes == sorted(set(alteracoes), reverse=True) and alteracoes[-1] >= cenario.desde,
        "alteradas fora da ordem, com o mesmo instante ou antes de desde",
    )
    esperas = [c.esperando_desde for c in em_espera if c.esperando_desde is not None]
    exigir(
        len(esperas) == len(em_espera) and esperas == sorted(set(esperas)),
        "em_espera fora da ordem, com o mesmo instante ou sem esperando_desde",
    )


@dataclass(frozen=True)
class _Lido:
    """Itens de todas as páginas de uma consulta, quantas páginas foram e como terminou."""

    itens: tuple[Any, ...]
    paginas: int
    erro: str | None


def _ler_tudo(
    ler: Callable[[str | None], Any],
    tipo: type[PaginaDeMensagens] | type[PaginaDeConversas],
    maximo: int,
) -> _Lido:
    itens: tuple[Any, ...] = ()
    cursor: str | None = None
    for paginas in range(1, maximo + 1):
        pagina = _tentar(ler, cursor)
        if type(pagina) is not tipo:
            return _Lido(itens, paginas, f"esperava {tipo.__name__}, veio {type(pagina).__name__}")
        itens += pagina.itens
        cursor = pagina.proxima
        if cursor is None:
            return _Lido(itens, paginas, None)
    return _Lido(itens, maximo, f"a listagem não terminou em {maximo} páginas")


def _programar_no_fake(impl: Any) -> None:
    if not hasattr(impl, "programar_falha"):
        raise AssertionError("falta o gancho provocar_falha: a falha de leitura não foi exercitada")
    impl.programar_falha(FalhaDeLeitura("falha-ficticia", definitiva=False))


def casos_de_contrato(
    cenario: CenarioDeLeitura,
    provocar_falha: Callable[[Any], None] = _programar_no_fake,
) -> list[CasoDeContrato]:
    """Verificações do ``LeitorDeConversas`` v1 que valem para qualquer implementação.

    ``cenario`` é o que está no provedor de teste (``CenarioDeLeitura``); insuficiente para pegar
    um leitor errado levanta ``ValueError``. Resultado que cabe numa página só reprova com "não
    exercitado": a paginação é onde a mensagem se perde.

    ``provocar_falha(impl)`` arma a implementação para a próxima chamada de leitura falhar no
    provedor (no conector, resposta 503, corpo truncado ou acima do limite), quantas tentativas
    internas ele fizer. O padrão serve só ao ``LeitorFalso``; leitor sem ``programar_falha`` e sem
    o gancho reprova. Rode a lista uma vez por tipo de falha do provedor.

    O que os casos não provam: ``definitiva`` de cada falha, conversa inexistente e mudança no
    provedor no meio da listagem. São testes de cada conector.
    """
    _conferir_cenario(cenario)
    conversa = cenario.conversa

    def mensagens(impl: LeitorDeConversas) -> tuple[_Lido, _Lido]:
        def ler() -> _Lido:
            return _ler_tudo(
                lambda cursor: impl.ler_mensagens(conversa, cursor),
                PaginaDeMensagens,
                len(cenario.mensagens) + 2,
            )

        return ler(), ler()

    def verificar_mensagens(leituras: tuple[_Lido, _Lido]) -> None:
        for lido in leituras:  # a segunda igual à primeira: ler não consome nada
            _exigir(lido.erro is None, f"leitura das mensagens: {lido.erro}")
            _exigir(lido.paginas > 1, "paginação não exercitada: as mensagens couberam numa página")
            ids = [m.id for m in lido.itens]
            _exigir(
                ids == [m.id for m in cenario.mensagens],
                "mensagem pulada, repetida, a mais ou fora da ordem (da mais nova para a mais "
                f"antiga): vieram {len(ids)} de {len(cenario.mensagens)}",
            )
            for posicao, (lida, esperada) in enumerate(
                zip(lido.itens, cenario.mensagens, strict=True)
            ):
                for campo in ("autor", "escrita_em", "recebida"):
                    _exigir(
                        getattr(lida, campo) == getattr(esperada, campo),
                        f"mensagem na posição {posicao} com {campo} diferente do provedor",
                    )

    def conferir_conversas(nome: str, lido: _Lido, esperadas: Sequence[ConversaLida]) -> None:
        _exigir(lido.erro is None, f"{nome}: {lido.erro}")
        # Repetir conversa entre páginas é permitido; vale a primeira vez que ela aparece.
        vistas: dict[ConversaNoCanal, ConversaLida] = {}
        for item in lido.itens:
            vistas.setdefault(item.conversa, item)
        faltam = [c for c in esperadas if c.conversa not in vistas]
        _exigir(not faltam, f"{nome}: {len(faltam)} conversa(s) omitida(s)")
        _exigir(
            list(vistas.values()) == list(esperadas),
            f"{nome}: conversa a mais, fora da ordem ou com horário diferente do provedor",
        )

    def alteradas(impl: LeitorDeConversas) -> list[tuple[_Lido, list[ConversaLida]]]:
        resultados = []
        # O segundo instante é o da mais recente: só ela vale, e o limite é inclusivo.
        for desde in (cenario.desde, cenario.desde, cenario.alteradas[0].alterada_em):

            def ler(cursor: str | None, desde: datetime = desde) -> PaginaDeConversas:
                return impl.listar_alteradas(desde, cursor)

            lido = _ler_tudo(ler, PaginaDeConversas, 2 * len(cenario.alteradas) + 2)
            resultados.append((lido, [c for c in cenario.alteradas if c.alterada_em >= desde]))
        return resultados

    def verificar_alteradas(resultados: list[tuple[_Lido, list[ConversaLida]]]) -> None:
        for lido, esperadas in resultados:
            conferir_conversas("listar_alteradas", lido, esperadas)
        _exigir(
            resultados[0][0].paginas > 1,
            "paginação não exercitada: as conversas alteradas couberam numa página",
        )

    def em_espera(impl: LeitorDeConversas) -> tuple[_Lido, _Lido]:
        def ler() -> _Lido:
            return _ler_tudo(
                impl.listar_em_espera, PaginaDeConversas, 2 * len(cenario.em_espera) + 2
            )

        return ler(), ler()

    def verificar_em_espera(leituras: tuple[_Lido, _Lido]) -> None:
        for lido in leituras:
            conferir_conversas("listar_em_espera", lido, cenario.em_espera)
            _exigir(
                lido.paginas > 1,
                "paginação não exercitada: as conversas em espera couberam numa página",
            )

    def falha(impl: LeitorDeConversas) -> list[tuple[str, Any]]:
        operacoes: tuple[tuple[str, Callable[[str | None], Any]], ...] = (
            ("ler_mensagens", lambda cursor: impl.ler_mensagens(conversa, cursor)),
            ("listar_alteradas", lambda cursor: impl.listar_alteradas(cenario.desde, cursor)),
            ("listar_em_espera", impl.listar_em_espera),
        )
        # Primeiro uma página boa de cada, para a falha seguinte ser também na segunda página.
        cursores = [getattr(_tentar(ler, None), "proxima", None) for _, ler in operacoes]
        saidas: list[tuple[str, Any]] = []
        for (nome, ler), segunda in zip(operacoes, cursores, strict=True):
            if segunda is None:
                saidas.append((f"{nome} sem segunda página", None))
            for pagina, cursor in (("primeira", None), ("segunda", segunda)):
                provocar_falha(impl)
                saidas.append((f"{nome}, {pagina} página", _tentar(ler, cursor)))
        return saidas

    def verificar_falha(saidas: list[tuple[str, Any]]) -> None:
        for nome, saida in saidas:
            _exigir(
                isinstance(saida, FalhaDeLeitura),
                f"{nome}: esperava FalhaDeLeitura, veio {type(saida).__name__}",
            )

    def outro_canal(impl: LeitorDeConversas) -> list[Any]:
        canal = conversa.canal
        alheios = (
            CanalRef(tenant_id=canal.tenant_id, id=f"{canal.id}-outro"),
            CanalRef(tenant_id=f"{canal.tenant_id}-outra", id=canal.id),
        )
        saidas = []
        for alheio in alheios:
            # Com a falha armada, quem lê antes de conferir o canal responde FalhaDeLeitura.
            provocar_falha(impl)
            alvo = conversa.model_copy(update={"canal": alheio})
            saidas.append(_tentar(impl.ler_mensagens, alvo))
        return saidas

    def verificar_outro_canal(saidas: list[Any]) -> None:
        for saida in saidas:
            _exigir(
                isinstance(saida, CanalDivergente),
                f"esperava CanalDivergente antes de ler, veio {type(saida).__name__}",
            )

    return [
        CasoDeContrato(CASO_MENSAGENS, mensagens, verificar_mensagens),
        CasoDeContrato(CASO_ALTERADAS, alteradas, verificar_alteradas),
        CasoDeContrato(CASO_EM_ESPERA, em_espera, verificar_em_espera),
        CasoDeContrato(CASO_FALHA_DE_LEITURA, falha, verificar_falha),
        CasoDeContrato(CASO_OUTRO_CANAL, outro_canal, verificar_outro_canal),
    ]
