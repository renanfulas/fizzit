"""Apoio dos testes de chamada abandonada e de pool de chamadas (issues #132 e #133, C0.7b).

- `ProvedorPendurado`: provedor que **não** deduplica pela chave, como o Chatwoot no modo
  transporte (ADR-96, condição 1). O envio que `preso` escolhe fica pendurado até o teste soltar o
  `threading.Event` (`liberar`), sem `sleep` longo; o que não é preso sai na hora. A leitura diz a
  verdade do que já saiu até aquele instante, o que é exatamente o que um provedor honesto faz com
  uma chamada ainda no meio do caminho.
- `despachante_sem_banco`, `tentativa`: só o que o `executar` precisa; nenhum banco.
- `despachante_com_banco`: o despachante dos testes de ciclo completo (`banco`).
- `abandonar_envios`: satura vagas do pool com envios que estouram o tempo-limite e ficam presos.

Dados fictícios: contas `conta-aaaaaaaaaaaaaaaag` e `conta-bbbbbbbbbbbbbbbbr`, ids e chaves
sintéticos.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

from core.efeitos.api import (
    Desfecho,
    Despachante,
    Efeito,
    EfeitoDesconhecido,
    LimitesDoDespacho,
    ModoDaTentativa,
    Reconciliacao,
    Reconciliado,
    Tentativa,
)
from core.efeitos.tests.apoio import (
    EM_VOO,
    ESPERA,
    INICIO,
    LOTE,
    PRAZO,
    A,
    ConferenteFalso,
    esperar,
)

SEGURANCA = 30.0
"""Rede de segurança do provedor pendurado: se o teste falhar antes de soltá-lo, a thread acaba
sozinha em vez de segurar a saída do pytest."""


class ProvedorPendurado:
    """Provedor sem deduplicação, com envio pendurado sob comando do teste.

    Fica pendurado o envio de uma operação em `presos` (o teste a acrescenta antes de chamar) e,
    com `so_o_primeiro`, também o primeiro envio que chegar. O resto sai na hora.
    """

    def __init__(self, *, so_o_primeiro: bool = False, enviar_ao_liberar: bool = True) -> None:
        self.presos: set[UUID] = set()
        self._so_o_primeiro = so_o_primeiro
        self._enviar_ao_liberar = enviar_ao_liberar
        self._trava = threading.Lock()
        self._primeiro = True
        self._contador = 0
        self.liberar = threading.Event()
        self.entrou = threading.Event()  # o primeiro envio pendurado chegou ao provedor
        self.presos_chegados = 0  # envios que chegaram e ficaram pendurados (acumulado)
        self.envios = 0  # chamadas de `executar` que chegaram ao provedor
        self.leituras = 0
        self.saidas: dict[str, int] = defaultdict(int)  # chave -> efeitos que saíram de verdade
        self.operacoes: list[UUID] = []  # operação de cada `executar` recebido, em ordem

    def _fica_preso(self, efeito: Efeito) -> bool:
        with self._trava:
            primeiro, self._primeiro = self._primeiro, False
        return efeito.operacao_id in self.presos or (self._so_o_primeiro and primeiro)

    def executar(self, efeito: Efeito) -> str:
        with self._trava:
            self.envios += 1
            self.operacoes.append(efeito.operacao_id)
        if self._fica_preso(efeito):
            with self._trava:
                self.presos_chegados += 1
            self.entrou.set()
            if not self.liberar.wait(SEGURANCA) or not self._enviar_ao_liberar:
                # Solta sem ter enviado: o provedor desistiu da chamada pendurada.
                raise EfeitoDesconhecido("liberado sem enviar")
        with self._trava:
            self._contador += 1
            self.saidas[efeito.chave_idempotencia] += 1
            return f"externo-{self._contador:04d}"

    def reconciliar(self, efeito: Efeito) -> Reconciliado:
        with self._trava:
            self.leituras += 1
            saiu = self.saidas[efeito.chave_idempotencia] > 0
        if saiu:
            return Reconciliado(situacao=Reconciliacao.EFETIVADO, id_externo="externo-lido-0001")
        return Reconciliado(situacao=Reconciliacao.NAO_EFETIVADO)

    def total_de_saidas(self) -> int:
        with self._trava:
            return sum(self.saidas.values())

    def soltar(self) -> None:
        self.liberar.set()


class _SemConferencia:
    def conferir(self, tx: Any, conferencia: Any) -> None:
        return None


def despachante_sem_banco(
    provedor: Any,
    *,
    tempo_limite: timedelta = timedelta(milliseconds=100),
    em_voo: timedelta = timedelta(seconds=60),
) -> Despachante:
    """Despachante só para `executar` (sem banco): relógio parado em `INICIO`."""
    return Despachante(
        provedor=provedor,
        conferente=_SemConferencia(),
        chaves=lambda conta: None,  # type: ignore[arg-type,return-value]
        alertar=lambda alerta: None,
        relogio=lambda: INICIO,
        limites=LimitesDoDespacho(
            em_voo=em_voo,
            espera=timedelta(seconds=10),
            prazo_de_reconciliacao=timedelta(minutes=30),
            lote=10,
            tempo_limite=tempo_limite,
        ),
    )


def tentativa(
    modo: ModoDaTentativa,
    *,
    operacao_id: UUID | None = None,
    conta: str = A,
) -> Tentativa:
    """Uma tentativa montada à mão, com id de tentativa novo a cada chamada."""
    operacao = operacao_id or uuid4()
    return Tentativa(
        conta=conta,
        operacao_id=operacao,
        destinatario=None,
        modo=modo,
        tentativa_id=uuid4(),
        acao="enviar_mensagem",
        chave_idempotencia=f"fz-{operacao}",
        prazo=INICIO + timedelta(seconds=60),
        carga=b"carga",
    )


def despachante_com_banco(
    provedor: Any,
    relogio: Any,
    chaves: dict[str, Any],
    alertas: list[Any],
    *,
    tempo_limite: timedelta = timedelta(milliseconds=200),
    silencio_da_conta: timedelta | None = None,
) -> Despachante:
    """Despachante dos testes de ciclo completo: conferente do andaime, alertas em `alertas`.
    Sem janela de silêncio do alerta da conta, salvo `silencio_da_conta`."""
    return Despachante(
        provedor=provedor,
        conferente=ConferenteFalso(),
        chaves=lambda conta: chaves[conta],
        alertar=alertas.append,
        relogio=relogio,
        limites=LimitesDoDespacho(
            em_voo=EM_VOO,
            espera=ESPERA,
            prazo_de_reconciliacao=PRAZO,
            lote=LOTE,
            silencio_da_conta=silencio_da_conta,
            tempo_limite=tempo_limite,
        ),
    )


def abandonar_envios(
    despachante: Despachante, provedor: ProvedorPendurado, contas: Sequence[str]
) -> list[Desfecho]:
    """Um envio por item de `contas`, todos ao mesmo tempo: cada um estoura o tempo-limite e fica
    preso no provedor. Só devolve com todos já pendurados no provedor, ocupando as vagas."""
    tentativas = [tentativa(ModoDaTentativa.ENVIAR, conta=conta) for conta in contas]
    provedor.presos.update(item.operacao_id for item in tentativas)
    esperados = provedor.presos_chegados + len(tentativas)
    with ThreadPoolExecutor(max_workers=max(1, len(tentativas))) as pool:
        desfechos = list(pool.map(despachante.executar, tentativas))
    assert esperar(lambda: provedor.presos_chegados >= esperados)
    return desfechos
