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
from itertools import pairwise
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
from contracts.fakes.conta import outra_conta_ficticia
from contracts.interpretacao import MensagemRecebida
from contracts.leitura import (
    AutorDaMensagem,
    ConversaLida,
    Encerramento,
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

    - ``conversa`` e ``mensagens``: uma conversa que está em ``em_espera`` e todas as mensagens
      dela, na ordem em que o provedor as registrou, da mais nova para a mais antiga, em mais de
      uma página do leitor. Ponha também uma nota interna no provedor, sem listá-la aqui. As
      mensagens precisam ter:

      - os quatro autores, e ao menos duas de humano;
      - a mais nova ``automatica``: a saudação não encerra a espera do cliente;
      - uma com ``escrita_em`` anterior ao da vizinha mais antiga (resposta pelo celular que
        chegou atrasada ao provedor): a ordem não é a da hora;
      - uma de cliente com ``texto`` ``None`` e sem mídias (localização, por exemplo);
      - uma de cliente sem id no canal de origem, com ``recebida.id_mensagem`` igual ao ``id``.
    - ``sem_origem``: id da mensagem de saída, entre as de humano, cuja origem o provedor de teste
      não informa (sem remetente, por exemplo).
    - ``desde`` e ``alteradas``: o resultado de ``listar_alteradas(desde)``, em mais de uma página.
      Ponha também uma conversa alterada antes de ``desde``, sem listá-la aqui.
    - ``em_espera``: o resultado de ``listar_em_espera()``, em mais de uma página. Inclua uma
      conversa alterada antes de ``desde``: quem espera não depende da varredura.
    - ``alheia``: conversa que a credencial vê, mas é de outra caixa do provedor, com mensagem de
      cliente. Está alterada depois de ``desde`` e em espera, então só o filtro de caixa a separa;
      leva o canal do leitor, porque é assim que um leitor sem o filtro a devolveria.
    - ``encerramentos``: os que uma pessoa da equipe fez em ``conversa``, do mais novo para o mais
      antigo, com ``mais_novas`` contado sobre ``mensagens`` inteira, não sobre uma página. Vazio
      para o leitor que não os informa: o caso então exige que ele não invente nenhum. Se houver,
      ao menos um cai no meio de uma página que não é a primeira, senão a posição não é
      exercitada e o caso reprova. Ponha também no provedor uma reabertura e os encerramentos por
      tempo e por regra, sem listá-los aqui.
    """

    conversa: ConversaNoCanal
    mensagens: tuple[MensagemLida, ...]
    sem_origem: str
    desde: datetime
    alteradas: tuple[ConversaLida, ...]
    em_espera: tuple[ConversaLida, ...]
    alheia: ConversaLida
    encerramentos: tuple[Encerramento, ...] = ()


def cenario_ficticio() -> CenarioDeLeitura:
    """Cenário que ``LeitorFalso`` traz por padrão (conta ``conta-aaaaaaaaaaaaaaaag``)."""
    canal = CanalRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="canal-0001")

    def ha(minutos: int) -> datetime:
        return INSTANTE_PADRAO - timedelta(minutes=minutos)

    def saida(n: int, autor: AutorDaMensagem, minutos: int) -> MensagemLida:
        return MensagemLida(id=f"mensagem-{n:04d}", autor=autor, escrita_em=ha(minutos))

    def de_cliente(n: int, minutos: int, texto: str | None, origem: str) -> MensagemLida:
        recebida = _recebida(CONVERSA_FICTICIA, origem, texto)
        return MensagemLida(
            id=f"mensagem-{n:04d}",
            autor=AutorDaMensagem.CLIENTE,
            escrita_em=ha(minutos),
            recebida=recebida,
        )

    def conversa(id_conversa: str, alterada: int, esperando: int | None = None) -> ConversaLida:
        return ConversaLida(
            conversa=ConversaNoCanal(canal=canal, id=id_conversa),
            alterada_em=ha(alterada),
            esperando_desde=None if esperando is None else ha(esperando),
        )

    recente = conversa(CONVERSA_FICTICIA, 1, 2)
    respondida = conversa("conversa-0002", 30)
    no_limite = conversa("conversa-0003", 60, 65)
    antiga = conversa("conversa-0004", 180, 180)
    pelo_celular = saida(5, AutorDaMensagem.HUMANO, 25)
    return CenarioDeLeitura(
        conversa=recente.conversa,
        mensagens=(
            saida(7, AutorDaMensagem.AUTOMATICA, 1),
            de_cliente(6, 2, "Cliente Teste pergunta se ainda dá tempo", "wamid.ficticio-0006"),
            pelo_celular,
            saida(4, AutorDaMensagem.HUMANO, 20),
            saida(3, AutorDaMensagem.BOT, 28),
            de_cliente(2, 30, None, "wamid.ficticio-0002"),
            de_cliente(1, 31, "Cliente Teste quer dois pães de queijo", "mensagem-0001"),
        ),
        sem_origem=pelo_celular.id,
        desde=ha(60),
        alteradas=(recente, respondida, no_limite),
        em_espera=(antiga, no_limite, recente),
        alheia=conversa("conversa-de-outra-caixa-0001", 5, 5),
        # Entre as duas respostas do atendente, e entre a última dele e a volta do cliente.
        encerramentos=(
            Encerramento(id="encerramento-0002", mais_novas=2),
            Encerramento(id="encerramento-0001", mais_novas=3),
        ),
    )


def _recebida(conversa: str, id_mensagem: str, texto: str | None) -> MensagemRecebida:
    return MensagemRecebida(
        conversa=conversa,
        remetente="remetente-0001",
        id_mensagem=id_mensagem,
        texto=texto,
        contato=CONTATO_FICTICIO,
    )


# ---------------------------------------------------------------------------------------------
# Fake
# ---------------------------------------------------------------------------------------------


def _mensagens_ficticias() -> dict[str, list[MensagemLida]]:
    cenario = cenario_ficticio()
    alheia = cenario.alheia.conversa.id
    da_outra_caixa = MensagemLida(
        id="mensagem-de-outra-caixa-0001",
        autor=AutorDaMensagem.CLIENTE,
        escrita_em=cenario.alheia.alterada_em,
        recebida=_recebida(alheia, "wamid.ficticio-0009", "Cliente Teste fala com outra caixa"),
    )
    return {cenario.conversa.id: list(cenario.mensagens), alheia: [da_outra_caixa]}


def _conversas_ficticias() -> list[ConversaLida]:
    cenario = cenario_ficticio()
    return list(dict.fromkeys(cenario.alteradas + cenario.em_espera))


@dataclass
class LeitorFalso:
    """``LeitorDeConversas`` v1 em memória, com o ``cenario_ficticio()`` por padrão.

    - ``conversas`` (em qualquer ordem) e ``mensagens`` (por id de conversa, da mais nova para a
      mais antiga) são o "provedor": o teste as altera, inclusive no meio de uma listagem.
    - ``alheias`` são conversas de outra caixa que a credencial vê: ficam fora das listagens, e
      lê-las é ``FalhaDeLeitura``, mesmo com ``mensagens``.
    - As listagens paginam por posição, como a maioria dos provedores: conversa que muda no meio
      desloca as outras. As mensagens paginam a partir do id da última devolvida.
    - ``encerrar`` registra que uma pessoa da equipe encerrou o atendimento. O encerramento fica no
      lugar dele quando ``mensagens`` muda; o que cai entre duas páginas vem nas duas. Os do
      cenário só existem com as mensagens do cenário.
    - ``programar_falha`` faz uma leitura seguinte falhar; ``leituras`` conta as que chegaram ao
      "provedor", inclusive as que falharam.
    """

    canal: CanalRef = field(default_factory=lambda: cenario_ficticio().conversa.canal)
    conversas: list[ConversaLida] = field(default_factory=_conversas_ficticias)
    mensagens: dict[str, list[MensagemLida]] = field(default_factory=_mensagens_ficticias)
    alheias: list[ConversaLida] = field(default_factory=lambda: [cenario_ficticio().alheia])
    por_pagina: int = 2
    leituras: int = 0
    _falhas: dict[int, FalhaDeLeitura] = field(default_factory=dict)
    # Por conversa, o mais novo primeiro: o id e as mensagens que já existiam ao encerrar.
    _encerrados: dict[str, list[tuple[str, frozenset[str]]]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        cenario = cenario_ficticio()
        if self.mensagens.get(cenario.conversa.id) == list(cenario.mensagens):
            for e in reversed(cenario.encerramentos):
                self.encerrar(cenario.conversa.id, mais_novas=e.mais_novas)

    def encerrar(self, conversa: str, *, mais_novas: int = 0) -> str:
        """Uma pessoa da equipe encerra a conversa agora; com ``mais_novas``, antes das tantas
        últimas mensagens. Devolve o id do encerramento. Não muda ``conversas``: o teste que
        precisa que a listagem mostre a conversa de novo altera ``alterada_em``."""
        ids = [m.id for m in self.mensagens[conversa]]
        if not 0 <= mais_novas <= len(ids):
            raise ValueError("mais_novas passa das mensagens da conversa")
        novo = f"encerramento-{sum(map(len, self._encerrados.values())) + 1:04d}"
        self._encerrados.setdefault(conversa, []).insert(0, (novo, frozenset(ids[mais_novas:])))
        return novo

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
        if mensagens is None or conversa.id in {c.conversa.id for c in self.alheias}:
            raise FalhaDeLeitura(CODIGO_CONVERSA_INEXISTENTE, definitiva=False)
        inicio = 0
        if cursor is not None:
            ids = [m.id for m in mensagens]
            if cursor not in ids:
                raise FalhaDeLeitura("cursor_invalido", definitiva=False)
            inicio = ids.index(cursor) + 1
        fim = inicio + self.por_pagina
        itens = tuple(mensagens[inicio:fim])
        return PaginaDeMensagens(
            itens=itens,
            proxima=itens[-1].id if fim < len(mensagens) else None,
            encerramentos=tuple(
                e.model_copy(update={"mais_novas": e.mais_novas - inicio})
                for e in self._encerramentos(conversa.id)
                if inicio <= e.mais_novas <= inicio + len(itens)
            ),
        )

    def _encerramentos(self, conversa: str) -> list[Encerramento]:
        """Os da conversa, com ``mais_novas`` contado sobre ela inteira."""
        ids = [m.id for m in self.mensagens[conversa]]
        encerramentos = [
            Encerramento(
                id=ident,
                mais_novas=next((n for n, i in enumerate(ids) if i in anteriores), len(ids)),
            )
            for ident, anteriores in self._encerrados.get(conversa, [])
        ]
        return sorted(encerramentos, key=lambda e: e.mais_novas)

    def _pagina_de_conversas(
        self, achadas: Sequence[ConversaLida], cursor: str | None
    ) -> PaginaDeConversas:
        posicao = "0" if cursor is None else cursor
        if not (posicao.isascii() and posicao.isdigit() and len(posicao) < 10):
            raise FalhaDeLeitura("cursor_invalido", definitiva=False)
        inicio = int(posicao)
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
CASO_ENCERRAMENTOS = "informa só os encerramentos por pessoa da equipe, cada um no seu lugar"
CASO_ALTERADAS = "lista as conversas alteradas desde o instante, sem omitir"
CASO_EM_ESPERA = "lista quem espera resposta, o mais antigo primeiro"
CASO_FALHA_DE_LEITURA = "falha de leitura nunca vira página"
CASO_OUTRO_CANAL = "recusa conversa de outro canal ou conta sem ler"
CASO_OUTRA_CAIXA = "não lista nem lê conversa inexistente ou de outra caixa do provedor"

CONVERSA_INEXISTENTE = "999999999"
"""Id que nenhum provedor de teste tem; numérico para servir também a quem só aceita número."""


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

    _conferir_mensagens_do_cenario(cenario, exigir)
    alteradas, em_espera, alheia = cenario.alteradas, cenario.em_espera, cenario.alheia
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
    exigir(
        alheia.conversa.canal == cenario.conversa.canal
        and alheia.conversa not in {c.conversa for c in alteradas + em_espera}
        and alheia.alterada_em >= cenario.desde
        and alheia.esperando_desde is not None,
        "alheia precisa ser outra conversa, com o canal do leitor, alterada depois de desde e em "
        "espera",
    )


def _conferir_mensagens_do_cenario(
    cenario: CenarioDeLeitura, exigir: Callable[[bool, str], None]
) -> None:
    mensagens = cenario.mensagens
    faltam = set(AutorDaMensagem) - {m.autor for m in mensagens}
    exigir(not faltam, f"mensagens sem autor {', '.join(sorted(faltam))}")
    exigir(len({m.id for m in mensagens}) == len(mensagens), "mensagens com id repetido")
    humanas = {m.id for m in mensagens if m.autor is AutorDaMensagem.HUMANO}
    exigir(len(humanas) >= 2, "precisa de ao menos duas mensagens de humano")
    exigir(cenario.sem_origem in humanas, "sem_origem precisa ser uma mensagem de humano")
    exigir(
        any(nova.escrita_em < antiga.escrita_em for nova, antiga in pairwise(mensagens)),
        "nenhuma mensagem com escrita_em anterior ao da vizinha mais antiga",
    )
    recebidas = [(m.id, m.recebida) for m in mensagens if m.recebida is not None]
    exigir(all(r.conversa == cenario.conversa.id for _, r in recebidas), "mensagem alheia")
    exigir(
        any(r.texto is None and not r.midias for _, r in recebidas),
        "nenhuma mensagem de cliente sem texto e sem mídia",
    )
    exigir(
        any(r.id_mensagem == id_lido for id_lido, r in recebidas),
        "nenhuma mensagem de cliente sem id no canal de origem",
    )
    exigir(
        mensagens[0].autor is AutorDaMensagem.AUTOMATICA
        and cenario.conversa in {c.conversa for c in cenario.em_espera},
        "a conversa lida precisa terminar em mensagem automática e estar em em_espera",
    )
    numa_pagina_so = _tentar(
        lambda: PaginaDeMensagens(itens=mensagens, encerramentos=cenario.encerramentos)
    )
    exigir(
        isinstance(numa_pagina_so, PaginaDeMensagens),
        "encerramentos fora de ordem, com id repetido ou além das mensagens",
    )


@dataclass(frozen=True)
class _Lido:
    """As páginas de uma consulta, em ordem, e como ela terminou."""

    paginas: tuple[Any, ...]
    erro: str | None

    @property
    def itens(self) -> tuple[Any, ...]:
        return tuple(item for pagina in self.paginas for item in pagina.itens)


def _ler_tudo(
    ler: Callable[[str | None], Any],
    tipo: type[PaginaDeMensagens] | type[PaginaDeConversas],
    maximo: int,
) -> _Lido:
    paginas: tuple[Any, ...] = ()
    cursor: str | None = None
    for _ in range(maximo):
        pagina = _tentar(ler, cursor)
        if type(pagina) is not tipo:
            return _Lido(paginas, f"esperava {tipo.__name__}, veio {type(pagina).__name__}")
        paginas += (pagina,)
        cursor = pagina.proxima
        if cursor is None:
            return _Lido(paginas, None)
    return _Lido(paginas, f"a listagem não terminou em {maximo} páginas")


def _exigir_falha(nome: str, saida: Any) -> None:
    """``FalhaDeLeitura`` sem cadeia. Da cadeia só se mostra o tipo: ela pode ter o corpo."""
    _exigir(
        isinstance(saida, FalhaDeLeitura),
        f"{nome}: esperava FalhaDeLeitura, veio {type(saida).__name__}",
    )
    for elo in (saida.__cause__, saida.__context__):
        _exigir(
            elo is None,
            f"{nome}: FalhaDeLeitura encadeia {type(elo).__name__}, que pode guardar o corpo; "
            "levante fora do except",
        )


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
    exercitado": a paginação é onde a mensagem se perde. O provedor de teste responde a
    ``CONVERSA_INEXISTENTE`` como responde a uma conversa que não existe.

    ``provocar_falha(impl)`` arma a implementação para a próxima chamada de leitura falhar no
    provedor (no conector, resposta 503, corpo truncado ou acima do limite), quantas tentativas
    internas ele fizer. O padrão serve só ao ``LeitorFalso``; leitor sem ``programar_falha`` e sem
    o gancho reprova. Rode a lista uma vez por tipo de falha do provedor e por requisição que a
    leitura faz: se ela consulta a conversa e depois a página, a falha da segunda também conta.

    O que os casos não provam: ``definitiva`` de cada falha, mudança no provedor no meio da
    listagem, nem que o encerramento automático fica de fora se o provedor de teste não tem
    nenhum. São testes de cada conector.
    """
    _conferir_cenario(cenario)
    return [
        _caso_das_mensagens(cenario),
        _caso_dos_encerramentos(cenario),
        _caso_das_alteradas(cenario),
        _caso_da_espera(cenario),
        _caso_da_falha(cenario, provocar_falha),
        _caso_de_outro_canal(cenario, provocar_falha),
        _caso_de_outra_caixa(cenario),
    ]


def _ler_a_conversa_duas_vezes(impl: LeitorDeConversas, cenario: CenarioDeLeitura) -> list[_Lido]:
    """A segunda leitura é igual à primeira: ler não consome nada."""
    return [
        _ler_tudo(
            lambda cursor: impl.ler_mensagens(cenario.conversa, cursor),
            PaginaDeMensagens,
            len(cenario.mensagens) + 2,
        )
        for _ in range(2)
    ]


def _caso_das_mensagens(cenario: CenarioDeLeitura) -> CasoDeContrato:
    def executar(impl: LeitorDeConversas) -> list[_Lido]:
        return _ler_a_conversa_duas_vezes(impl, cenario)

    def verificar(leituras: list[_Lido]) -> None:
        for lido in leituras:
            _exigir_paginada("ler_mensagens", lido)
            _exigir(
                [m.id for m in lido.itens] == [m.id for m in cenario.mensagens],
                "mensagem pulada, repetida, a mais ou fora da ordem de registro (da mais nova "
                f"para a mais antiga): vieram {len(lido.itens)} de {len(cenario.mensagens)}",
            )
            for lida, esperada in zip(lido.itens, cenario.mensagens, strict=True):
                _exigir_igual(lida, esperada, sem_origem=esperada.id == cenario.sem_origem)

    return CasoDeContrato(CASO_MENSAGENS, executar, verificar)


def _exigir_igual(lida: MensagemLida, esperada: MensagemLida, *, sem_origem: bool) -> None:
    """Compara campo a campo, sem pôr id nem conteúdo na mensagem do erro."""
    qual = "saída de origem não informada" if sem_origem else f"mensagem de {esperada.autor}"
    _exigir(lida.autor is esperada.autor, f"{qual}: esperava {esperada.autor}, veio {lida.autor}")
    for campo in ("escrita_em", "recebida"):
        _exigir(
            getattr(lida, campo) == getattr(esperada, campo),
            f"{qual}: {campo} diferente do que está no provedor",
        )


def _caso_dos_encerramentos(cenario: CenarioDeLeitura) -> CasoDeContrato:
    def executar(impl: LeitorDeConversas) -> list[_Lido]:
        return _ler_a_conversa_duas_vezes(impl, cenario)

    def verificar(leituras: list[_Lido]) -> None:
        for lido in leituras:
            _exigir(lido.erro is None, f"ler_mensagens: {lido.erro}")
            _exigir_encerramentos(lido, cenario.encerramentos)

    return CasoDeContrato(CASO_ENCERRAMENTOS, executar, verificar)


def _exigir_encerramentos(lido: _Lido, esperados: Sequence[Encerramento]) -> None:
    """Soma as páginas e compara, sem pôr id na mensagem do erro."""
    lugares: dict[str, set[int]] = {}  # na conversa inteira; repetido na borda dá um lugar só
    exercitado = False
    antes = 0
    for pagina in lido.paginas:
        for e in pagina.encerramentos:
            lugares.setdefault(e.id, set()).add(antes + e.mais_novas)
            exercitado |= antes > 0 and 0 < e.mais_novas < len(pagina.itens)
        antes += len(pagina.itens)
    ids = {e.id for e in esperados}
    a_mais, omitidos = len(lugares.keys() - ids), len(ids - lugares.keys())
    _exigir(
        not a_mais,
        f"{a_mais} encerramento(s) a mais: automático, reabertura ou que não está no provedor",
    )
    _exigir(not omitidos, f"{omitidos} encerramento(s) omitido(s)")
    _exigir(
        list(lugares.items()) == [(e.id, {e.mais_novas}) for e in esperados],
        "encerramento fora do lugar ou da ordem, ou repetido em lugares diferentes",
    )
    _exigir(
        exercitado or not esperados,
        "posição não exercitada: nenhum encerramento no meio de uma página depois da primeira",
    )


def _exigir_paginada(nome: str, lido: _Lido) -> None:
    _exigir(lido.erro is None, f"{nome}: {lido.erro}")
    _exigir(len(lido.paginas) > 1, f"{nome}: paginação não exercitada, coube numa página")


def _caso_das_alteradas(cenario: CenarioDeLeitura) -> CasoDeContrato:
    def executar(impl: LeitorDeConversas) -> list[_Lido]:
        def desde(instante: datetime) -> _Lido:
            return _ler_tudo(
                lambda cursor: impl.listar_alteradas(instante, cursor),
                PaginaDeConversas,
                2 * len(cenario.alteradas) + 2,
            )

        # A terceira listagem é desde o instante da mais recente: o limite inclui só ela.
        return [desde(cenario.desde), desde(cenario.desde), desde(cenario.alteradas[0].alterada_em)]

    def verificar(leituras: list[_Lido]) -> None:
        completa, repetida, no_limite = leituras
        for lido in (completa, repetida):
            _exigir_paginada("listar_alteradas", lido)
            _exigir_conversas("listar_alteradas", lido, cenario.alteradas)
        _exigir_conversas("listar_alteradas no limite", no_limite, cenario.alteradas[:1])

    return CasoDeContrato(CASO_ALTERADAS, executar, verificar)


def _caso_da_espera(cenario: CenarioDeLeitura) -> CasoDeContrato:
    def executar(impl: LeitorDeConversas) -> list[_Lido]:
        maximo = 2 * len(cenario.em_espera) + 2
        return [_ler_tudo(impl.listar_em_espera, PaginaDeConversas, maximo) for _ in range(2)]

    def verificar(leituras: list[_Lido]) -> None:
        for lido in leituras:
            _exigir_paginada("listar_em_espera", lido)
            _exigir_conversas("listar_em_espera", lido, cenario.em_espera)

    return CasoDeContrato(CASO_EM_ESPERA, executar, verificar)


def _exigir_conversas(nome: str, lido: _Lido, esperadas: Sequence[ConversaLida]) -> None:
    _exigir(lido.erro is None, f"{nome}: {lido.erro}")
    # Repetir conversa entre páginas é permitido; vale a primeira vez que ela aparece.
    vistas: dict[ConversaNoCanal, ConversaLida] = {}
    for item in lido.itens:
        vistas.setdefault(item.conversa, item)
    omitidas = sum(c.conversa not in vistas for c in esperadas)
    _exigir(not omitidas, f"{nome}: {omitidas} conversa(s) omitida(s)")
    _exigir(
        list(vistas.values()) == list(esperadas),
        f"{nome}: conversa a mais, fora da ordem ou com horário diferente do provedor",
    )


def _operacoes(
    impl: LeitorDeConversas, cenario: CenarioDeLeitura
) -> dict[str, Callable[[str | None], Any]]:
    return {
        "ler_mensagens": lambda cursor: impl.ler_mensagens(cenario.conversa, cursor),
        "listar_alteradas": lambda cursor: impl.listar_alteradas(cenario.desde, cursor),
        "listar_em_espera": impl.listar_em_espera,
    }


def _caso_da_falha(
    cenario: CenarioDeLeitura, provocar_falha: Callable[[Any], None]
) -> CasoDeContrato:
    def executar(impl: LeitorDeConversas) -> list[tuple[str, Any]]:
        operacoes = _operacoes(impl, cenario)
        # Primeiro uma página boa de cada, para a falha acontecer também no meio da listagem.
        segundas = {
            nome: getattr(_tentar(ler, None), "proxima", None) for nome, ler in operacoes.items()
        }
        saidas: list[tuple[str, Any]] = []
        for nome, ler in operacoes.items():
            segunda = segundas[nome]
            if segunda is None:
                saidas.append((f"{nome} sem segunda página", None))
            for pagina, cursor in (("primeira", None), ("segunda", segunda)):
                provocar_falha(impl)
                saidas.append((f"{nome}, {pagina} página", _tentar(ler, cursor)))
        return saidas

    def verificar(saidas: list[tuple[str, Any]]) -> None:
        for nome, saida in saidas:
            _exigir_falha(nome, saida)

    return CasoDeContrato(CASO_FALHA_DE_LEITURA, executar, verificar)


def _caso_de_outro_canal(
    cenario: CenarioDeLeitura, provocar_falha: Callable[[Any], None]
) -> CasoDeContrato:
    canal = cenario.conversa.canal
    alheios = (
        CanalRef(tenant_id=canal.tenant_id, id=f"{canal.id}-outro"),
        CanalRef(tenant_id=outra_conta_ficticia(canal.tenant_id), id=canal.id),
    )

    def executar(impl: LeitorDeConversas) -> list[Any]:
        saidas = []
        for alheio in alheios:
            # Com a falha armada, quem lê antes de conferir o canal responde FalhaDeLeitura.
            provocar_falha(impl)
            alvo = cenario.conversa.model_copy(update={"canal": alheio})
            saidas.append(_tentar(impl.ler_mensagens, alvo))
        return saidas

    def verificar(saidas: list[Any]) -> None:
        for saida in saidas:
            _exigir(
                isinstance(saida, CanalDivergente),
                f"esperava CanalDivergente antes de ler, veio {type(saida).__name__}",
            )

    return CasoDeContrato(CASO_OUTRO_CANAL, executar, verificar)


def _caso_de_outra_caixa(cenario: CenarioDeLeitura) -> CasoDeContrato:
    alheia = cenario.alheia.conversa
    inexistente = cenario.conversa.model_copy(update={"id": CONVERSA_INEXISTENTE})

    def executar(impl: LeitorDeConversas) -> tuple[dict[str, Any], dict[str, _Lido]]:
        lidas = {
            "conversa de outra caixa": _tentar(impl.ler_mensagens, alheia),
            "conversa inexistente": _tentar(impl.ler_mensagens, inexistente),
        }
        maximo = 2 * len(cenario.alteradas + cenario.em_espera) + 4
        listagens = {
            nome: _ler_tudo(ler, PaginaDeConversas, maximo)
            for nome, ler in _operacoes(impl, cenario).items()
            if nome != "ler_mensagens"
        }
        return lidas, listagens

    def verificar(resultado: tuple[dict[str, Any], dict[str, _Lido]]) -> None:
        lidas, listagens = resultado
        for nome, saida in lidas.items():
            _exigir_falha(nome, saida)
            _exigir(
                (saida.codigo, saida.definitiva) == (CODIGO_CONVERSA_INEXISTENTE, False),
                f"{nome}: esperava {CODIGO_CONVERSA_INEXISTENTE}, não definitiva",
            )
        for nome, lido in listagens.items():
            _exigir(
                alheia not in {item.conversa for item in lido.itens},
                f"{nome} devolveu conversa de outra caixa do provedor",
            )

    return CasoDeContrato(CASO_OUTRA_CAIXA, executar, verificar)
