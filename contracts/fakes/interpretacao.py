"""Fake do interpretador de eventos v1 e kit de contrato. Contrato: interpretação v1.

``InterpretadorFalso`` cumpre ``InterpretadorDeEvento`` sobre um corpo JSON fictício (o formato de
``corpo_ficticio``), inclusive os erros: serve para os testes de ``core/entrada`` rodarem sem
conector.

``casos_de_contrato(amostras)`` devolve as verificações que valem para qualquer interpretador, no
formato de ``contracts.fakes.canal.CasoDeContrato``. O formato do corpo é de cada provedor, então
quem implementa entrega as ``AmostrasDoProvedor`` (corpos com mensagem e a mensagem esperada,
corpos sem mensagem do cliente e corpos inválidos) e o kit acrescenta corpos hostis que nenhum
provedor aceita. O conector roda a mesma lista contra o fake (com ``amostras_ficticias()``) e
contra a implementação real (com amostras sintéticas escritas à mão,
ADR-98 e ADR-112). Cada caso recebe uma
implementação nova.

Pureza: os casos ligam um gancho de auditoria do Python (``sys.addaudithook``) enquanto a
implementação interpreta. Abrir arquivo, criar ou conectar socket, resolver nome, ``time.sleep``,
iniciar thread ou subprocesso e as demais operações de ``EVENTOS_PROIBIDOS`` e
``PREFIXOS_PROIBIDOS`` são **bloqueadas** (o gancho levanta ``EfeitoProibido``) e registradas, e o
caso reprova. O gancho vale para o processo inteiro enquanto a chamada dura: uma thread do próprio
conector que faça rede nesse instante também reprova. Espera por trava, ``Event`` ou ``sleep``
guardado antes da chamada não gera evento; o tempo-limite a pega. O gancho não pode ser removido
depois de instalado; fora da chamada ele não faz nada.

Brechas conhecidas do monitor (o kit não prova pureza; reprova só o que vê):

- Socket, arquivo ou conexão **abertos antes** da chamada: escrever ou ler neles (``send``,
  ``write``) não gera evento de auditoria; só abrir, conectar e resolver nome geram.
- ``logging.FileHandler`` (ou outro handler de arquivo e rede) já aberto: o registro sai pelo
  arquivo aberto antes, sem evento. Por isso o caso "interpretação não loga o corpo" põe um
  handler no logger raiz em ``DEBUG`` durante a chamada e reprova se o marcador do corpo, o
  remetente, o texto ou o id da mensagem aparecem em algum registro. Logger com
  ``propagate=False`` ou nível próprio acima de ``DEBUG`` escapa dessa captura.
- Extensão em C (inclusive bibliotecas de parse aceleradas) pode fazer I/O sem evento de
  auditoria.
- Espera por trava, ``Event``, ``select`` ou ``sleep`` guardado antes da chamada: só o tempo.
"""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from typing import Any

from pydantic import ValidationError

from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.rotas import origem_ficticia
from contracts.interpretacao import (
    CAMPO_CORPO,
    CAMPOS_DA_MENSAGEM,
    TAMANHO_DE_REFERENCIA,
    TEMPO_LIMITE_DO_INTERPRETADOR,
    InterpretadorDeEvento,
    MensagemInvalida,
    MensagemRecebida,
    blindar,
)
from contracts.rotas import OrigemAutenticada

MARCADOR_PADRAO = "MARCADOR-DO-CORPO-0001"
"""Texto que todo corpo inválido das amostras contém; nenhuma exceção pode repeti-lo."""

# ---------------------------------------------------------------------------------------------
# Formato fictício e fake
# ---------------------------------------------------------------------------------------------


def corpo_ficticio(
    *,
    evento: str = "mensagem",
    conversa: str = "conversa-0001",
    remetente: str = "remetente-0001",
    id_mensagem: str = "wamid.ficticio-0001",
    texto: str | None = "Cliente Teste quer um pedido",
    midias: Sequence[str] = (),
    contato: str | None = None,
    opcao_id: str | None = None,
) -> bytes:
    """Corpo JSON do formato fictício que ``InterpretadorFalso`` lê; ``contato`` só se dado.

    ``evento`` ``"mensagem"`` é mensagem do cliente; ``"status"`` (aviso de entrega) não é.
    """
    dados: dict[str, Any] = {"evento": evento}
    if evento == "mensagem":
        dados.update(
            conversa=conversa,
            remetente=remetente,
            id_mensagem=id_mensagem,
            texto=texto,
            midias=list(midias),
        )
        if contato is not None:
            dados["contato"] = contato
        if opcao_id is not None:
            dados["opcao_id"] = opcao_id
    else:
        dados.update(conversa=conversa, id_mensagem=id_mensagem, status="entregue")
    return json.dumps(dados, ensure_ascii=False).encode("utf-8")


@dataclass
class InterpretadorFalso:
    """``InterpretadorDeEvento`` v1 sobre o JSON de ``corpo_ficticio``.

    - ``"evento": "mensagem"`` vira ``MensagemRecebida`` com os campos como vieram (nada é
      redigido); ``"evento": "status"`` é ``None``; qualquer outra coisa é ``MensagemInvalida``.
    - Só CPU: ``json.loads`` e o modelo do contrato. ``blindar`` garante o erro único sem eco.
    - ``chamadas`` conta as interpretações (para testar que a repetição deduplicada não
      interpreta de novo).
    """

    chamadas: int = 0
    _trava: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    @blindar
    def interpretar(self, origem: OrigemAutenticada, corpo: bytes) -> MensagemRecebida | None:
        with self._trava:
            self.chamadas += 1
        dados = json.loads(corpo)
        if type(dados) is not dict:
            raise MensagemInvalida(CAMPO_CORPO)
        evento = dados.get("evento")
        if evento == "status":
            return None
        if evento != "mensagem":
            raise MensagemInvalida(CAMPO_CORPO)
        midias = dados.get("midias", [])
        if type(midias) is not list:
            raise MensagemInvalida("midias")
        return MensagemRecebida(
            conversa=dados["conversa"],
            remetente=dados["remetente"],
            id_mensagem=dados["id_mensagem"],
            texto=dados["texto"],
            midias=tuple(midias),
            contato=dados.get("contato"),
            opcao_id=dados.get("opcao_id"),
        )


# ---------------------------------------------------------------------------------------------
# Monitor de pureza
# ---------------------------------------------------------------------------------------------

EVENTOS_PROIBIDOS: frozenset[str] = frozenset(
    {
        "open",
        "time.sleep",
        "_thread.start_new_thread",
        "array.__new__.from_file",
        "fcntl.ioctl",
        "fcntl.fcntl",
        "fcntl.flock",
        "fcntl.lockf",
        "pty.spawn",
        "resource.setrlimit",
        "signal.pthread_kill",
        "syslog.openlog",
        "syslog.syslog",
    }
)
"""Eventos de auditoria que o interpretador não pode gerar (nome exato)."""

PREFIXOS_PROIBIDOS: tuple[str, ...] = (
    "socket.",
    "ssl.",
    "select.",
    "subprocess.",
    "os.",
    "shutil.",
    "tempfile.",
    "glob.",
    "pathlib.",
    "mmap.",
    "sqlite3.",
    "dbm.",
    "urllib.",
    "http.client.",
    "ftplib.",
    "smtplib.",
    "poplib.",
    "imaplib.",
    "nntplib.",
    "telnetlib.",
    "webbrowser.",
    "ctypes.",
    "winreg.",
    "_winapi.",
    "msvcrt.",
)
"""Prefixos de eventos de auditoria proibidos (rede, disco, processo, sistema)."""


class EfeitoProibido(RuntimeError):
    """Levantada pelo gancho de auditoria quando o interpretador tenta um efeito proibido."""


_estado = threading.Lock()
_ativo = False
_vistos: list[str] = []
_gancho_instalado = False


def _proibido(evento: str) -> bool:
    return evento in EVENTOS_PROIBIDOS or evento.startswith(PREFIXOS_PROIBIDOS)


def _gancho(evento: str, _argumentos: tuple[Any, ...]) -> None:
    if _ativo and _proibido(evento):
        _vistos.append(evento)
        raise EfeitoProibido(evento)


def _instalar_gancho() -> None:
    global _gancho_instalado
    with _estado:
        if not _gancho_instalado:
            sys.addaudithook(_gancho)
            _gancho_instalado = True


@contextmanager
def monitorar_pureza() -> Iterator[list[str]]:
    """Bloqueia e registra efeitos proibidos enquanto o bloco roda; devolve a lista de eventos.

    Um bloco por vez no processo (os casos não rodam em paralelo). ``time.sleep`` nem sempre gera
    evento de auditoria, então o módulo ``time`` também tem ``sleep`` trocado durante o bloco
    (registra ``time.sleep`` e levanta ``EfeitoProibido``); quem guardou ``sleep`` antes, por
    ``from time import sleep``, só é pego pelo tempo-limite.
    """
    global _ativo
    _instalar_gancho()
    vistos: list[str] = []
    sleep_original = time.sleep
    with _estado:
        _vistos.clear()
        _ativo = True
    time.sleep = _sleep_proibido  # type: ignore[assignment]
    try:
        yield vistos
    finally:
        time.sleep = sleep_original
        with _estado:
            _ativo = False
            vistos.extend(_vistos)
            _vistos.clear()


def _sleep_proibido(_segundos: float) -> None:
    _vistos.append("time.sleep")
    raise EfeitoProibido("time.sleep")


class _Coletor(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.registros: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.registros.append(record)


def _texto_do_registro(registro: logging.LogRecord) -> str:
    partes = [str(registro.msg), repr(registro.args)]
    with suppress(Exception):
        partes.append(registro.getMessage())
    if registro.exc_info and registro.exc_info[1] is not None:
        partes.append(_texto_da_excecao(registro.exc_info[1]))
    if registro.exc_text:
        partes.append(registro.exc_text)
    if registro.stack_info:
        partes.append(registro.stack_info)
    return "\n".join(partes)


@contextmanager
def capturar_logs() -> Iterator[list[str]]:
    """Põe um handler no logger raiz em ``DEBUG`` durante o bloco; devolve o texto dos registros.

    O texto é montado depois do bloco (formatar traceback lê arquivo, fora do monitor).
    """
    raiz = logging.getLogger()
    nivel = raiz.level
    coletor = _Coletor()
    # Primeiro da lista: um handler que formata o traceback na hora (e lê arquivo, bloqueado
    # pelo monitor) ou relança erro não impede a coleta.
    raiz.handlers.insert(0, coletor)
    raiz.setLevel(logging.DEBUG)
    textos: list[str] = []
    try:
        yield textos
    finally:
        raiz.removeHandler(coletor)
        raiz.setLevel(nivel)
        textos.extend(_texto_do_registro(registro) for registro in coletor.registros)


# ---------------------------------------------------------------------------------------------
# Amostras e casos de contrato
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class AmostrasDoProvedor:
    """Corpos do provedor que o kit usa, todos com dados sintéticos (ADR-98).

    - ``com_mensagem``: pares (corpo, mensagem esperada). Inclua um com mídia, um só com mídia
      (``texto`` ``None``), um com remetente que tenha forma de cartão (por exemplo
      ``4111111111111111``) e texto com número de cartão de teste: a mensagem esperada traz os
      dois intactos.
    - ``sem_mensagem``: corpos de evento que não é mensagem do cliente (status, mensagem da
      própria caixa, nota interna): o resultado é ``None``.
    - ``invalidos``: corpos que precisam dar ``MensagemInvalida`` (JSON truncado, campo faltando,
      tipo errado, conversa com forma de telefone, mídia como URL). Todos contêm ``marcador``.
    - ``grandes``: corpos válidos perto de ``TAMANHO_DE_REFERENCIA`` para o tempo-limite
      (opcional; o kit sempre mede os hostis de ``corpos_hostis``).
    - ``origem``: a origem autenticada passada a ``interpretar``.
    """

    com_mensagem: Sequence[tuple[bytes, MensagemRecebida]]
    sem_mensagem: Sequence[bytes]
    invalidos: Sequence[bytes]
    marcador: str = MARCADOR_PADRAO
    grandes: Sequence[bytes] = ()
    origem: OrigemAutenticada = field(default_factory=origem_ficticia)


def corpos_hostis(marcador: str = MARCADOR_PADRAO) -> list[bytes]:
    """Corpos que nenhum provedor aceita, até ``TAMANHO_DE_REFERENCIA``.

    Todos, menos o vazio, contêm o marcador.
    """
    m = marcador.encode("utf-8")
    preenchimento = TAMANHO_DE_REFERENCIA - len(m)
    return [
        b"",
        m,
        b"\xff\xfe" + m,
        b"[" * preenchimento + m,
        b'{"a":' * (preenchimento // 5) + m,
        (m + b" ") * (TAMANHO_DE_REFERENCIA // (len(m) + 1)),
        b'{"' + m + b'":"\\ud83d"}',
        b'{"texto":"' + m + b"\x00\x01\x02" + b'"}',
    ]


def amostras_ficticias(marcador: str = MARCADOR_PADRAO) -> AmostrasDoProvedor:
    """Amostras do formato de ``corpo_ficticio``, as que o fake passa."""

    def esperada(**campos: Any) -> MensagemRecebida:
        base: dict[str, Any] = {
            "conversa": "conversa-0001",
            "remetente": "remetente-0001",
            "id_mensagem": "wamid.ficticio-0001",
            "texto": "Cliente Teste quer um pedido",
            "midias": (),
        }
        base.update(campos)
        return MensagemRecebida(**base)

    cartao_de_teste = "4111111111111111"
    com_mensagem = [
        (corpo_ficticio(), esperada()),
        (
            corpo_ficticio(midias=("midia-0001", "123456")),
            esperada(midias=("midia-0001", "123456")),
        ),
        (
            corpo_ficticio(texto=None, midias=("midia-0002",)),
            esperada(texto=None, midias=("midia-0002",)),
        ),
        (
            corpo_ficticio(texto=None, opcao_id="confirmar:pedido-teste:2"),
            esperada(texto=None, opcao_id="confirmar:pedido-teste:2"),
        ),
        (
            corpo_ficticio(remetente=cartao_de_teste, texto=f"meu cartão {cartao_de_teste}"),
            esperada(remetente=cartao_de_teste, texto=f"meu cartão {cartao_de_teste}"),
        ),
        (
            corpo_ficticio(conversa="42", texto="olá, ação, 😀"),
            esperada(conversa="42", texto="olá, ação, 😀"),
        ),
    ]
    valido = corpo_ficticio(conversa=marcador)
    invalidos = [
        valido[: len(valido) // 2],
        corpo_ficticio(evento="desconhecido", conversa=marcador),
        corpo_ficticio(conversa="+5511999990000", texto=marcador),
        corpo_ficticio(midias=(f"https://example.com/{marcador}",), texto=marcador),
        corpo_ficticio(remetente="", texto=marcador),
        json.dumps({"evento": "mensagem", "texto": marcador}).encode(),
        json.dumps({"evento": "mensagem", "conversa": 5511, "texto": marcador}).encode(),
        json.dumps(
            {
                "evento": "mensagem",
                "conversa": "conversa-0001",
                "remetente": "remetente-0001",
                "id_mensagem": "wamid.ficticio-0001",
                "texto": marcador,
                "midias": f"midia-{marcador}",
            }
        ).encode(),
    ]
    grandes = [corpo_ficticio(texto="a" * (TAMANHO_DE_REFERENCIA - 300))]
    return AmostrasDoProvedor(
        com_mensagem=com_mensagem,
        sem_mensagem=[corpo_ficticio(evento="status")],
        invalidos=invalidos,
        marcador=marcador,
        grandes=grandes,
    )


@dataclass(frozen=True)
class Chamada:
    """Resultado de uma chamada observada pelo kit: o retorno ou a exceção, o tempo e os efeitos."""

    corpo: bytes
    retorno: Any = None
    erro: BaseException | None = None
    segundos: float = 0.0
    efeitos: tuple[str, ...] = ()


def chamar(impl: InterpretadorDeEvento, origem: OrigemAutenticada, corpo: bytes) -> Chamada:
    """Chama ``interpretar`` sob o monitor de pureza e mede o tempo. Não levanta.

    O tempo é o menor de até três tentativas (só repete se passar do limite), para não reprovar
    por pausa do sistema; efeitos de qualquer tentativa contam.
    """
    limite = TEMPO_LIMITE_DO_INTERPRETADOR.total_seconds()
    tentativas: list[Chamada] = []
    efeitos: list[str] = []
    for _ in range(3):
        retorno: Any = None
        erro: Exception | None = None
        with monitorar_pureza() as vistos:
            inicio = time.perf_counter()
            try:
                retorno = impl.interpretar(origem, corpo)
            except Exception as capturada:  # o kit observa qualquer exceção da implementação
                erro = capturada
            segundos = time.perf_counter() - inicio
        efeitos.extend(vistos)
        tentativas.append(Chamada(corpo, retorno, erro, segundos))
        if efeitos or segundos <= limite:
            break
    melhor = min(tentativas, key=lambda tentativa: tentativa.segundos)
    return replace(melhor, efeitos=tuple(efeitos))


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise AssertionError(mensagem)


def _cadeia(erro: BaseException) -> list[BaseException]:
    vistas: list[BaseException] = []
    atual: BaseException | None = erro
    while atual is not None and atual not in vistas:
        vistas.append(atual)
        candidatas = [c for c in (atual.__cause__, atual.__context__) if c is not None]
        for extra in candidatas[1:]:
            if extra not in vistas:
                vistas.append(extra)
        atual = candidatas[0] if candidatas else None
    return vistas


def _texto_da_excecao(erro: BaseException) -> str:
    partes = [repr(erro), str(erro), repr(erro.args), repr(getattr(erro, "__notes__", ""))]
    with suppress(TypeError):
        partes.append(repr(vars(erro)))
    if isinstance(erro, ValidationError):
        partes.append(repr(erro.errors(include_input=True, include_context=True)))
    for atributo in ("doc", "object", "input"):
        if hasattr(erro, atributo):
            partes.append(repr(getattr(erro, atributo)))
    return "\n".join(partes)


def _descreve(chamada: Chamada) -> str:
    """Descrição da chamada para a mensagem de falha, sem o corpo nem o retorno."""
    erro = "nenhuma" if chamada.erro is None else type(chamada.erro).__name__
    return (
        f"corpo de {len(chamada.corpo)} bytes; exceção {erro}; retorno "
        f"{type(chamada.retorno).__name__}"
    )


def _exigir_invalida(chamada: Chamada, marcador: str) -> None:
    erro = chamada.erro
    _exigir(
        type(erro) is MensagemInvalida,
        f"corpo inválido precisa dar só MensagemInvalida: {_descreve(chamada)}",
    )
    assert erro is not None
    _exigir(erro.__cause__ is None, "MensagemInvalida com __cause__: levante fora do except")
    _exigir(
        erro.__context__ is None,
        "MensagemInvalida com __context__: 'from None' não basta, levante fora do except",
    )
    for elo in _cadeia(erro):
        _exigir(
            marcador not in _texto_da_excecao(elo),
            f"a cadeia da exceção repete o corpo ({type(elo).__name__})",
        )
    campo = getattr(erro, "campo", None)
    _exigir(
        campo is None or campo in (*CAMPOS_DA_MENSAGEM, CAMPO_CORPO),
        "MensagemInvalida.campo fora da lista do contrato",
    )


def _exigir_pura(chamada: Chamada) -> None:
    _exigir(
        not chamada.efeitos,
        f"interpretar com efeito proibido: {sorted(set(chamada.efeitos))}",
    )
    _exigir(
        not isinstance(chamada.erro, EfeitoProibido),
        "interpretar tentou efeito proibido",
    )


def casos_de_contrato(
    amostras: AmostrasDoProvedor,
) -> list[CasoDeContrato]:
    """Verificações do ``InterpretadorDeEvento`` v1 que valem para qualquer implementação.

    Cada ``executar`` recebe uma implementação nova e chama ``interpretar`` pelo kit (``chamar``):
    com monitor de pureza e tempo medido, sem deixar exceção escapar. Toda chamada, de qualquer
    caso, também precisa ser pura.
    """
    origem = amostras.origem
    hostis = corpos_hostis(amostras.marcador)

    def todas(impl: InterpretadorDeEvento, corpos: Sequence[bytes]) -> list[Chamada]:
        return [chamar(impl, origem, corpo) for corpo in corpos]

    def mensagens(impl: InterpretadorDeEvento) -> list[Chamada]:
        return todas(impl, [corpo for corpo, _ in amostras.com_mensagem])

    def verificar_mensagens(chamadas: list[Chamada]) -> None:
        _exigir(bool(chamadas), "amostras sem corpo com mensagem")
        for chamada, (_, esperada) in zip(chamadas, amostras.com_mensagem, strict=True):
            _exigir_pura(chamada)
            _exigir(chamada.erro is None, f"mensagem válida recusada: {_descreve(chamada)}")
            _exigir(
                type(chamada.retorno) is MensagemRecebida,
                f"precisa devolver MensagemRecebida exata: {_descreve(chamada)}",
            )
            for nome in CAMPOS_DA_MENSAGEM:
                _exigir(
                    getattr(chamada.retorno, nome) == getattr(esperada, nome),
                    f"campo {nome} diferente do esperado (redigido ou alterado?)",
                )

    def sem_mensagem(impl: InterpretadorDeEvento) -> list[Chamada]:
        return todas(impl, amostras.sem_mensagem)

    def verificar_sem_mensagem(chamadas: list[Chamada]) -> None:
        _exigir(bool(chamadas), "amostras sem corpo de evento sem mensagem")
        for chamada in chamadas:
            _exigir_pura(chamada)
            _exigir(
                chamada.erro is None and chamada.retorno is None,
                f"evento sem mensagem do cliente precisa dar None: {_descreve(chamada)}",
            )

    def invalidos(impl: InterpretadorDeEvento) -> list[Chamada]:
        for corpo in amostras.invalidos:
            _exigir(
                amostras.marcador.encode("utf-8") in corpo,
                "todo corpo inválido das amostras precisa conter o marcador",
            )
        return todas(impl, [*amostras.invalidos, *hostis])

    def verificar_invalidos(chamadas: list[Chamada]) -> None:
        _exigir(bool(amostras.invalidos), "amostras sem corpo inválido")
        for chamada in chamadas:
            _exigir_pura(chamada)
            _exigir_invalida(chamada, amostras.marcador)

    def pureza(impl: InterpretadorDeEvento) -> list[Chamada]:
        corpos = [
            *(corpo for corpo, _ in amostras.com_mensagem),
            *amostras.sem_mensagem,
            *amostras.invalidos,
            *amostras.grandes,
            *hostis,
        ]
        return todas(impl, corpos)

    def verificar_pureza(chamadas: list[Chamada]) -> None:
        for chamada in chamadas:
            _exigir_pura(chamada)

    def tempo(impl: InterpretadorDeEvento) -> list[Chamada]:
        return todas(impl, [*amostras.grandes, *hostis, *amostras.invalidos])

    def verificar_tempo(chamadas: list[Chamada]) -> None:
        limite = TEMPO_LIMITE_DO_INTERPRETADOR.total_seconds()
        for chamada in chamadas:
            _exigir(
                chamada.segundos <= limite,
                f"interpretar levou {chamada.segundos:.3f} s (limite {limite:.3f} s): "
                f"{_descreve(chamada)}",
            )

    def deterministica(impl: InterpretadorDeEvento) -> list[tuple[Chamada, Chamada]]:
        corpos = [*(c for c, _ in amostras.com_mensagem), *amostras.sem_mensagem]
        primeiras = todas(impl, corpos)
        # Um corpo inválido no meio não pode deixar estado que mude a leitura seguinte.
        todas(impl, hostis[:2])
        return list(zip(primeiras, todas(impl, corpos), strict=True))

    def verificar_deterministica(pares: list[tuple[Chamada, Chamada]]) -> None:
        for primeira, segunda in pares:
            _exigir_pura(primeira)
            _exigir_pura(segunda)
            _exigir(
                primeira.retorno == segunda.retorno and type(primeira.erro) is type(segunda.erro),
                "o mesmo corpo deu resultados diferentes",
            )

    def logs(impl: InterpretadorDeEvento) -> list[str]:
        corpos = [
            *(corpo for corpo, _ in amostras.com_mensagem),
            *amostras.sem_mensagem,
            *amostras.invalidos,
            *hostis,
        ]
        with capturar_logs() as registros:
            todas(impl, corpos)
        return registros

    def verificar_logs(registros: list[str]) -> None:
        proibidos = {amostras.marcador}
        for _, esperada in amostras.com_mensagem:
            for valor in (
                esperada.remetente,
                esperada.id_mensagem,
                esperada.texto,
                esperada.contato,
                esperada.opcao_id,
            ):
                if valor is not None and len(valor) > 3:
                    proibidos.add(valor)
        for registro in registros:
            for valor in proibidos:
                _exigir(valor not in registro, "interpretar logou corpo ou campo da mensagem")

    return [
        CasoDeContrato("mensagem do cliente vira MensagemRecebida", mensagens, verificar_mensagens),
        CasoDeContrato(
            "evento sem mensagem do cliente é None", sem_mensagem, verificar_sem_mensagem
        ),
        CasoDeContrato(
            "corpo inválido dá só MensagemInvalida, sem eco", invalidos, verificar_invalidos
        ),
        CasoDeContrato(
            "interpretação sem rede, disco, thread nem espera", pureza, verificar_pureza
        ),
        CasoDeContrato("interpretação dentro do tempo-limite", tempo, verificar_tempo),
        CasoDeContrato("interpretação determinística", deterministica, verificar_deterministica),
        CasoDeContrato("interpretação não loga o corpo", logs, verificar_logs),
    ]


def verificar_interpretador(
    fabrica: Callable[[], InterpretadorDeEvento], amostras: AmostrasDoProvedor
) -> None:
    """Roda todos os casos contra implementações novas de ``fabrica``; reprova no primeiro.

    Atalho para quem não usa o laço do kit X0.3; a falha cita o nome do caso.
    """
    for caso in casos_de_contrato(amostras):
        try:
            caso.verificar(caso.executar(fabrica()))
        except AssertionError as erro:
            raise AssertionError(f"{caso.nome}: {erro}") from None
