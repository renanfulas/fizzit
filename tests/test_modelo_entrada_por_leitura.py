"""Especificação executável da ADR-110: aviso, leitura e conferência antes do envio.

O modelo percorre **todas** as ordens de eventos de uma conversa (cliente escreve, humano responde,
aviso se perde, gravação do Chatwoot atrasa, processo cai, envio fica sem resposta) e confere duas
regras em cada estado: o bot não fala depois do humano, e nenhum cliente fica sem resposta e sem
alerta.

Não testa o código do core: testa o desenho. Se a decisão mudar, mude o modelo junto. Cada
proteção tem um teste que a retira e exige que o modelo ache a quebra; assim ninguém a remove por
parecer redundante.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import NamedTuple

import pytest

CLIENTE, HUMANO, BOT = "cliente", "humano", "bot"

# Quebras possíveis. A fresta é o limite aceito na ADR-110: o humano responde nos milissegundos
# entre a conferência e o envio.
FRESTA = "humano responde entre a conferência e o envio"
FALA_DEPOIS_DO_HUMANO = "bot fala depois do humano"
RESPOSTA_EM_DOBRO = "resposta em dobro"
SEM_RESPOSTA = "cliente sem resposta e sem alerta"
LACO = "laço sem fim"


@dataclass(frozen=True)
class Desenho:
    """Proteções da ADR-110. Cada uma pode ser retirada para provar que faz falta."""

    rele_a_pagina: bool = True  # lê a última página inteira, não só o que vem depois da marca
    varre_alteradas: bool = True  # a varredura lê as conversas alteradas desde a última marca
    confere_antes_de_enviar: bool = True  # cancela se a conversa mudou desde o registro da resposta
    marca_atomica: bool = True  # a marca da varredura só avança junto com as mensagens
    lista_de_espera: bool = True  # lê e alerta pela lista de conversas sem resposta do Chatwoot


class Mensagem(NamedTuple):
    id: int
    autor: str
    visivel: bool  # a gravação no Chatwoot terminou e a API já a devolve
    recencia: int  # 2 e 1: dentro da janela da varredura; 0: fora dela


class Resposta(NamedTuple):
    fase: str  # registrada, conferida ou incerta
    atende: frozenset[int]
    ultima_vista: int


class Estado(NamedTuple):
    mensagens: tuple[Mensagem, ...] = ()
    esperando: bool = False  # `waiting_since` do Chatwoot
    avisos: frozenset[int] = frozenset()
    lidas: frozenset[int] = frozenset()
    marca: int = 0
    tratadas: frozenset[int] = frozenset()
    resposta: Resposta | None = None
    entregues: tuple[frozenset[int], ...] = ()
    alerta: bool = False
    quebras: frozenset[str] = frozenset()
    # Orçamento: quantas vezes cada coisa ainda pode acontecer.
    clientes: int = 0
    humanos: int = 0
    avisos_perdidos: int = 0
    avisos_nunca_enviados: int = 0
    gravacoes_lentas: int = 0
    quedas: int = 0
    timeouts: int = 0


Passo = tuple[str, Estado]


def _visiveis(e: Estado) -> list[Mensagem]:
    return [m for m in e.mensagens if m.visivel]


def _ler(e: Estado, d: Desenho) -> Estado:
    visiveis = _visiveis(e)
    novas = {m.id for m in visiveis if m.autor != BOT and (d.rele_a_pagina or m.id > e.marca)}
    return e._replace(
        lidas=e.lidas | novas, marca=max([e.marca, *(m.id for m in visiveis)], default=0)
    )


def _avancar_janela(e: Estado) -> Estado:
    """A varredura terminou: o que era recente antes dela sai da janela."""
    return e._replace(
        mensagens=tuple(m._replace(recencia=2 if m.recencia == 2 else 0) for m in e.mensagens)
    )


def _passar_tempo(e: Estado) -> Estado:
    return e._replace(mensagens=tuple(m._replace(recencia=min(m.recencia, 1)) for m in e.mensagens))


def _varrer(e: Estado, d: Desenho) -> Estado:
    le = (d.varre_alteradas and any(m.recencia for m in _visiveis(e))) or (
        d.lista_de_espera and e.esperando
    )
    seguinte = _avancar_janela(e)
    return _ler(seguinte, d) if le else seguinte


def _pendentes(e: Estado) -> frozenset[int]:
    autor = {m.id: m.autor for m in e.mensagens}
    ultimo_humano = max((i for i in e.lidas if autor[i] == HUMANO), default=0)
    return frozenset(i for i in e.lidas - e.tratadas if autor[i] == CLIENTE and i > ultimo_humano)


def _fica_visivel(e: Estado, id_: int, *, avisa: bool) -> Estado:
    e = e._replace(
        mensagens=tuple(m._replace(visivel=True) if m.id == id_ else m for m in e.mensagens)
    )
    return e._replace(esperando=True, avisos=e.avisos | {id_}) if avisa else e


def _enviar(e: Estado, r: Resposta, d: Desenho, *, chega: bool, sabe: bool) -> Estado:
    if chega:
        quebras = set(e.quebras)
        if any(m.autor == HUMANO and m.id > max(r.atende) for m in _visiveis(e)):
            houve_conferencia = d.confere_antes_de_enviar and all(
                m.id > r.ultima_vista for m in _visiveis(e) if m.autor == HUMANO
            )
            quebras.add(FRESTA if houve_conferencia else FALA_DEPOIS_DO_HUMANO)
        if any(r.atende & anterior for anterior in e.entregues):
            quebras.add(RESPOSTA_EM_DOBRO)
        nova = Mensagem(len(e.mensagens) + 1, BOT, True, 2)
        e = e._replace(
            mensagens=(*e.mensagens, nova),
            esperando=False,
            entregues=tuple(sorted((*e.entregues, r.atende), key=sorted)),
            quebras=frozenset(quebras),
        )
    return e._replace(resposta=None if sabe else r._replace(fase="incerta"))


def _passos_do_mundo(e: Estado) -> Iterator[Passo]:
    novo = len(e.mensagens) + 1
    if e.clientes:
        base = e._replace(
            clientes=e.clientes - 1, mensagens=(*e.mensagens, Mensagem(novo, CLIENTE, False, 2))
        )
        yield f"cliente escreve {novo}", _fica_visivel(base, novo, avisa=True)
        if e.gravacoes_lentas:
            yield (
                f"cliente escreve {novo}, gravação demora",
                base._replace(gravacoes_lentas=e.gravacoes_lentas - 1),
            )
        if e.avisos_nunca_enviados:
            yield (
                f"cliente escreve {novo}, Chatwoot cai antes de avisar",
                _fica_visivel(base, novo, avisa=False)._replace(
                    avisos_nunca_enviados=e.avisos_nunca_enviados - 1
                ),
            )
    for m in e.mensagens:
        if not m.visivel:
            yield f"gravação de {m.id} termina", _fica_visivel(e, m.id, avisa=True)
    if e.humanos and _visiveis(e):
        yield (
            f"humano responde {novo}",
            e._replace(
                humanos=e.humanos - 1,
                esperando=False,
                avisos=e.avisos | {novo},
                mensagens=(*e.mensagens, Mensagem(novo, HUMANO, True, 2)),
            ),
        )
    if any(m.recencia == 2 for m in e.mensagens):
        yield "tempo passa", _passar_tempo(e)


def _passos_da_leitura(e: Estado, d: Desenho) -> Iterator[Passo]:
    for aviso in sorted(e.avisos):
        sem_aviso = e._replace(avisos=e.avisos - {aviso})
        yield f"aviso de {aviso}", _ler(sem_aviso, d)
        if e.avisos_perdidos:
            yield (
                f"aviso de {aviso} se perde",
                sem_aviso._replace(avisos_perdidos=e.avisos_perdidos - 1),
            )
    yield "varredura", _varrer(e, d)
    if e.quedas and not d.marca_atomica:
        yield "queda no meio da varredura", _avancar_janela(e)._replace(quedas=e.quedas - 1)


def _passos_da_resposta(e: Estado, d: Desenho) -> Iterator[Passo]:
    r = e.resposta
    if r is None:
        if pendentes := _pendentes(e):
            yield (
                f"registra resposta a {sorted(pendentes)}",
                e._replace(
                    tratadas=e.tratadas | pendentes,
                    resposta=Resposta("registrada", pendentes, e.marca),
                ),
            )
    elif r.fase == "incerta":
        # Lê a conversa pelo marcador do envio. Sem achar, não reenvia: alerta.
        yield (
            "reconcilia",
            e._replace(resposta=None, alerta=e.alerta or r.atende not in e.entregues),
        )
    elif r.fase == "registrada" and d.confere_antes_de_enviar:
        if max(m.id for m in _visiveis(e)) == r.ultima_vista:
            yield "confere: nada mudou", e._replace(resposta=r._replace(fase="conferida"))
        else:
            sem_resposta = e._replace(tratadas=e.tratadas - r.atende, resposta=None)
            yield (
                "confere: conversa mudou, cancela e relê",
                _ler(sem_resposta, replace(d, rele_a_pagina=True)),
            )
    else:
        yield "envia", _enviar(e, r, d, chega=True, sabe=True)
        if e.timeouts:
            gasto = e._replace(timeouts=e.timeouts - 1)
            yield "envia, confirmação se perde", _enviar(gasto, r, d, chega=True, sabe=False)
            yield "envio não chega", _enviar(gasto, r, d, chega=False, sabe=False)
        if e.quedas and r.fase == "conferida":
            yield (
                "queda entre conferir e enviar",
                e._replace(quedas=e.quedas - 1, resposta=r._replace(fase="registrada")),
            )


def _passos(e: Estado, d: Desenho) -> Iterator[Passo]:
    yield from _passos_do_mundo(e)
    yield from _passos_da_leitura(e, d)
    yield from _passos_da_resposta(e, d)


def _desfecho(e: Estado, d: Desenho) -> frozenset[str]:
    """Nada mais acontece nem falha: depois de terminar o trabalho, sobrou cliente sem resposta?"""
    for m in e.mensagens:
        if not m.visivel:
            e = _fica_visivel(e, m.id, avisa=True)
    for _ in range(12):
        antes = e
        e = _passar_tempo(e)
        if e.avisos:
            e = _ler(e._replace(avisos=frozenset()), d)
        e = _varrer(e, d)
        for _ in range(20):
            seguinte = next(_passos_da_resposta(e, d), None)
            if seguinte is None:
                break
            e = seguinte[1]
        else:
            return e.quebras | {LACO}
        if e == antes:
            break
    atendidas = frozenset[int]().union(*e.entregues)
    ultimo_humano = max((m.id for m in e.mensagens if m.autor == HUMANO), default=0)
    faltou = any(
        m.autor == CLIENTE and m.id not in atendidas and m.id > ultimo_humano for m in e.mensagens
    )
    alertou = e.alerta or (d.lista_de_espera and e.esperando)
    return e.quebras | ({SEM_RESPOSTA} if faltou and not alertou else set())


def _explorar(inicial: Estado, d: Desenho, *, ate: str | None = None) -> dict[str, list[str]]:
    """Percorre todos os estados e devolve o menor caminho até cada quebra (ou só até ``até``)."""
    origem: dict[Estado, tuple[Estado, str] | None] = {inicial: None}
    desfechos: dict[Estado, frozenset[str]] = {}
    fila = deque([inicial])
    quebras: dict[str, list[str]] = {}
    while fila:
        estado = fila.popleft()
        parado = Estado(*estado[:10])  # sem orçamento: o mundo para e nada mais falha
        if parado not in desfechos:
            desfechos[parado] = _desfecho(parado, d)
        for quebra in desfechos[parado] - quebras.keys():
            caminho: list[str] = []
            passo = origem[estado]
            while passo is not None:
                caminho.append(passo[1])
                passo = origem[passo[0]]
            quebras[quebra] = caminho[::-1]
        if ate in quebras:
            break
        if estado.quebras - {FRESTA}:
            continue
        for nome, seguinte in _passos(estado, d):
            if seguinte not in origem:
                origem[seguinte] = (estado, nome)
                fila.append(seguinte)
    return quebras


CENARIOS = {
    "todas-as-falhas-com-uma-mensagem": Estado(
        clientes=1,
        humanos=1,
        avisos_perdidos=1,
        avisos_nunca_enviados=1,
        gravacoes_lentas=1,
        quedas=1,
        timeouts=1,
    ),
    "duas-mensagens-e-aviso-perdido": Estado(clientes=2, humanos=1, avisos_perdidos=1),
    "duas-mensagens-e-gravacao-lenta": Estado(clientes=2, humanos=1, gravacoes_lentas=1),
    "duas-mensagens-e-queda": Estado(clientes=2, humanos=1, quedas=1),
    "duas-mensagens-e-timeout": Estado(clientes=2, humanos=1, timeouts=1),
    "duas-mensagens-sem-aviso": Estado(clientes=2, humanos=1, avisos_nunca_enviados=1),
}


@pytest.mark.parametrize("cenario", CENARIOS)
def test_desenho_da_adr_110_so_deixa_a_fresta_aceita(cenario: str) -> None:
    quebras = _explorar(CENARIOS[cenario], Desenho())
    assert quebras.keys() <= {FRESTA}, quebras


@pytest.mark.parametrize(
    ("sem", "inicial", "quebra"),
    [
        (
            Desenho(rele_a_pagina=False),
            Estado(clientes=2, humanos=1, gravacoes_lentas=1),
            SEM_RESPOSTA,
        ),
        (
            Desenho(varre_alteradas=False),
            Estado(clientes=2, humanos=1, avisos_nunca_enviados=1),
            SEM_RESPOSTA,
        ),
        (
            Desenho(confere_antes_de_enviar=False),
            Estado(clientes=1, humanos=1),
            FALA_DEPOIS_DO_HUMANO,
        ),
        (
            Desenho(marca_atomica=False),
            Estado(clientes=1, avisos_nunca_enviados=1, quedas=1),
            SEM_RESPOSTA,
        ),
        (
            Desenho(lista_de_espera=False),
            Estado(clientes=1, avisos_perdidos=1, gravacoes_lentas=1),
            SEM_RESPOSTA,
        ),
    ],
    ids=[
        "sem-reler-a-pagina",
        "sem-varredura",
        "sem-conferencia",
        "sem-marca-atomica",
        "sem-lista-de-espera",
    ],
)
def test_sem_a_protecao_o_desenho_quebra(sem: Desenho, inicial: Estado, quebra: str) -> None:
    assert quebra in _explorar(inicial, sem, ate=quebra)
    # Com a proteção de volta, o mesmo cenário não quebra: a diferença é só ela.
    assert quebra not in _explorar(inicial, Desenho())


def test_so_com_webhook_a_mensagem_se_perde_em_silencio() -> None:
    """O desenho anterior: sem leitura, um aviso perdido é cliente sem resposta e sem alerta."""
    so_webhook = Desenho(varre_alteradas=False, lista_de_espera=False)
    quebras = _explorar(Estado(clientes=1, avisos_perdidos=1), so_webhook, ate=SEM_RESPOSTA)
    assert quebras[SEM_RESPOSTA] == ["cliente escreve 1", "aviso de 1 se perde"]
