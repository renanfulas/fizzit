"""Aceite da C0.6: controle bot/humano com versão (ADR-54, ADR-58, ADR-66, ADR-96).

Escrito antes do código (risco alto): estes testes falham até `core.envio.api` oferecer o que
segue. Os testes fazem o papel do `bootstrap/`: só eles abrem transação, por
`core.base.api.transacao` (ADR-82). O envio sai pela outbox de `core/efeitos` (C0.4d), com o
provedor falso e o ciclo do worker de `apoio.py`.

O estado bot/humano é a versão de controle do core; o status da conversa no Chatwoot é só sinal
até o ensaio da pergunta 5 (ADR-96, condição 4). Nada aqui lê, recebe ou simula esse status: só
`assumir` e `devolver_ao_bot` mudam o controle.

Contrato esperado de `core.envio.api`
-------------------------------------

- `Controle` (`StrEnum`): `BOT = "bot"`, `HUMANO = "humano"`.
- `EstadoDoControle(conversa_id: UUID, controle: Controle, versao: int)`, imutável.
- `estado_do_controle(tx, conversa_id) -> EstadoDoControle`: conversa sem registro está com o
  bot, versão 0; só lê.
- `assumir(tx, conversa_id) -> EstadoDoControle`: o humano toma a conversa; sobe a versão e passa a
  `HUMANO`, com trava na linha do controle (a mesma que a admissão de envio usa, ADR-54). Assumir
  de novo, já com o humano, devolve o estado sem mudar a versão.
- `devolver_ao_bot(tx, conversa_id) -> EstadoDoControle`: sobe a versão e volta a `BOT`; já com o
  bot, devolve o estado sem mudar a versão.
- `PedidoDeResposta(conversa_id: UUID, origem: str, destinatario: UUID, versao_controle: int,
  carga: bytes)`: resposta do bot montada pelo servidor (C0.9); `origem` é a chave da origem na
  outbox (por exemplo `conversas:turno:<uuid>`), `versao_controle` é a versão lida na etapa 1 do
  turno, `repr` sem `carga`.
- `responder(tx, chave: ChaveDaConta, pedido) -> RespostaRegistrada | RespostaRecusada`, na
  transação de escrita do turno (etapa 3 da ADR-89), com trava na linha do controle: versão atual
  diferente da do pedido dá `RespostaRecusada("controle_mudou")`; humano no controle dá
  `RespostaRecusada("humano_no_controle")`; nos dois casos nada vai para a outbox. Senão registra
  em `core.efeitos.api.registrar_operacao` uma operação `CONVERSACIONAL` com `agregado =
  RefAgregado(AGREGADO_CONVERSA, conversa_id)`, `versao_controle` do pedido, o `destinatario` e a
  `carga`, e devolve `RespostaRegistrada(operacao_id: UUID)`. `RespostaRecusada(motivo)` e
  `RespostaRegistrada` comparam por valor.
- `AGREGADO_CONVERSA = "conversa"`.
- `ConferenteDoControle()`: cumpre `core.efeitos.api.ConferenteDePrecondicoes` para o agregado
  `AGREGADO_CONVERSA`: na transação de admissão do despachante, com a mesma trava da linha do
  controle, devolve `None` se o controle está com o bot na versão da conferência e
  `"controle_mudou"` em qualquer outro caso. O `bootstrap/` o registra para esse tipo de agregado;
  os outros tipos seguem com os conferentes dos seus donos (aqui, um que aceita tudo).

Banco (`migrations/core/`, prefixo `envio_`, RLS forçada pela política padrão, `tenant_id`
primeiro na chave, classe em cada coluna).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine

from core.envio.tests.apoio import (
    A,
    ProvedorFalso,
    Relogio,
    api,
    aviso_transacional,
    chaves_ficticias,
    ciclos,
    conferir_catalogo,
    despachante,
    engine_curto,
    limpar_core,
    situacao,
)

pytestmark = pytest.mark.banco


@pytest.fixture
def banco_envio(engine_admin: Engine, engine_app: Engine) -> Iterator[Engine]:
    limpar_core(engine_admin)
    engine = engine_curto(engine_app)
    yield engine
    engine.dispose()


@pytest.fixture
def chaves() -> dict[str, Any]:
    return chaves_ficticias()


def _resposta(conversa: UUID, destinatario: UUID, versao: int, marcador: str) -> Any:
    return api("core.envio.api").PedidoDeResposta(
        conversa_id=conversa,
        origem=f"conversas:turno:{uuid4()}",
        destinatario=destinatario,
        versao_controle=versao,
        carga=('{"para": "Cliente Teste", "texto": "' + marcador + '"}').encode(),
    )


def _em_a(engine: Engine, chamada: Any, *args: Any) -> Any:
    from core.base.api import transacao

    with transacao(engine, A) as tx:
        return chamada(tx, *args)


def _outbox_vazia(engine: Engine) -> bool:
    from core.base.api import transacao

    efeitos = api("core.efeitos.api")
    with transacao(engine, A, somente_leitura=True) as tx:
        return bool(efeitos.listar_pendencias(tx) == [] and efeitos.listar_falhas(tx) == [])


def test_com_humano_no_controle_o_bot_nao_responde(
    banco_envio: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    envio = api("core.envio.api")
    efeitos = api("core.efeitos.api")
    relogio = Relogio()
    provedor = ProvedorFalso()
    worker = despachante(chaves, provedor, relogio)
    conversa, destinatario = uuid4(), uuid4()

    inicial = _em_a(banco_envio, envio.estado_do_controle, conversa)
    assert inicial == envio.EstadoDoControle(
        conversa_id=conversa, controle=envio.Controle.BOT, versao=0
    )

    # O atendente assume. Assumir de novo não muda a versão.
    humano = _em_a(banco_envio, envio.assumir, conversa)
    assert humano.controle == envio.Controle.HUMANO
    assert humano.versao > inicial.versao
    assert _em_a(banco_envio, envio.assumir, conversa) == humano
    assert _em_a(banco_envio, envio.estado_do_controle, conversa) == humano

    # O turno leu o estado com o humano no controle e tenta responder: recusado, nada na outbox.
    recusa = _em_a(
        banco_envio,
        lambda tx, p: envio.responder(tx, chaves[A], p),
        _resposta(conversa, destinatario, humano.versao, "MARCADOR-HUMANO"),
    )
    assert recusa == envio.RespostaRecusada("humano_no_controle")
    # Com a versão de antes da tomada: recusado também.
    antiga = _em_a(
        banco_envio,
        lambda tx, p: envio.responder(tx, chaves[A], p),
        _resposta(conversa, destinatario, inicial.versao, "MARCADOR-ANTIGO"),
    )
    assert antiga == envio.RespostaRecusada("controle_mudou")
    ciclos(worker, banco_envio, relogio, A, voltas=3)
    assert provedor.executadas == [], "o bot falou com o humano no controle"
    assert _outbox_vazia(banco_envio)

    # Devolvida ao bot, a resposta com a versão nova sai uma vez.
    bot = _em_a(banco_envio, envio.devolver_ao_bot, conversa)
    assert bot.controle == envio.Controle.BOT
    assert bot.versao > humano.versao
    registrada = _em_a(
        banco_envio,
        lambda tx, p: envio.responder(tx, chaves[A], p),
        _resposta(conversa, destinatario, bot.versao, "MARCADOR-BOT"),
    )
    assert isinstance(registrada, envio.RespostaRegistrada)
    feita = situacao(banco_envio, A, registrada.operacao_id)
    assert feita.classe == efeitos.ClasseDoEfeito.CONVERSACIONAL
    assert feita.versao_controle == bot.versao
    assert feita.agregado == efeitos.RefAgregado(tipo=envio.AGREGADO_CONVERSA, id=conversa)
    ciclos(worker, banco_envio, relogio, A, voltas=3)
    assert provedor.executadas == [registrada.operacao_id]
    assert situacao(banco_envio, A, registrada.operacao_id).estado == (
        efeitos.EstadoDaOperacao.ACEITA
    )

    conferir_catalogo(engine_admin, "envio_")


def test_handoff_invalida_so_mensagem_conversacional_antiga(
    banco_envio: Engine, chaves: dict[str, Any]
) -> None:
    envio = api("core.envio.api")
    efeitos = api("core.efeitos.api")
    relogio = Relogio()
    provedor = ProvedorFalso()
    worker = despachante(chaves, provedor, relogio)
    conversa, destinatario = uuid4(), uuid4()

    # Com o bot no controle, o turno registra uma resposta; o kernel, um aviso transacional
    # (pedido confirmado) para o mesmo cliente. Nada saiu ainda.
    estado = _em_a(banco_envio, envio.estado_do_controle, conversa)
    conversacional = _em_a(
        banco_envio,
        lambda tx, p: envio.responder(tx, chaves[A], p),
        _resposta(conversa, destinatario, estado.versao, "MARCADOR-UPSELL"),
    )
    assert isinstance(conversacional, envio.RespostaRegistrada)
    transacional = _em_a(
        banco_envio,
        lambda tx, p: efeitos.registrar_operacao(tx, chaves[A], p),
        aviso_transacional(destinatario, "MARCADOR-CONFIRMADO"),
    )

    # O atendente assume antes do despacho.
    humano = _em_a(banco_envio, envio.assumir, conversa)
    assert humano.versao > estado.versao

    # Só a conversacional antiga cai; o aviso transacional sai, e a fila do cliente segue.
    ciclos(worker, banco_envio, relogio, A, voltas=4)
    assert provedor.executadas == [transacional.operacao_id]
    caida = situacao(banco_envio, A, conversacional.operacao_id)
    assert caida.estado == efeitos.EstadoDaOperacao.BLOQUEADA
    assert caida.motivo == "controle_mudou"
    assert situacao(banco_envio, A, transacional.operacao_id).estado == (
        efeitos.EstadoDaOperacao.ACEITA
    )

    # Resposta nova com a versão antiga também cai, já no registro.
    tardia = _em_a(
        banco_envio,
        lambda tx, p: envio.responder(tx, chaves[A], p),
        _resposta(conversa, destinatario, estado.versao, "MARCADOR-TARDIO"),
    )
    assert tardia == envio.RespostaRecusada("controle_mudou")

    # Devolvida ao bot, só a resposta com a versão nova sai; a antiga nunca é reenviada.
    bot = _em_a(banco_envio, envio.devolver_ao_bot, conversa)
    nova = _em_a(
        banco_envio,
        lambda tx, p: envio.responder(tx, chaves[A], p),
        _resposta(conversa, destinatario, bot.versao, "MARCADOR-NOVO"),
    )
    assert isinstance(nova, envio.RespostaRegistrada)
    ciclos(worker, banco_envio, relogio, A, voltas=4)
    assert provedor.executadas == [transacional.operacao_id, nova.operacao_id]
    assert situacao(banco_envio, A, conversacional.operacao_id).estado == (
        efeitos.EstadoDaOperacao.BLOQUEADA
    )
