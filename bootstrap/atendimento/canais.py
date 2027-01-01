"""O canal ligado de uma conta e a fila, em memória, das conversas avisadas."""

from __future__ import annotations

import threading
from dataclasses import dataclass

from bootstrap.atendimento.caixa import CaixaDeclarada
from connectors.chatwoot import CanalChatwoot
from contracts.canal import CanalRef, ConversaNoCanal, DescricaoDoCanal
from contracts.rotas import OrigemAutenticada


@dataclass(frozen=True, repr=False)
class CanalLigado:
    """Uma caixa do Chatwoot de uma conta. `instalacao` é o id opaco da instalação, que entra no
    endereço do aviso e na origem da rota."""

    instalacao: str
    origem: OrigemAutenticada
    descricao: DescricaoDoCanal
    chatwoot: CanalChatwoot
    caixa: CaixaDeclarada

    @property
    def canal(self) -> CanalRef:
        return self.descricao.canal


AVISOS_POR_VOLTA = 20
"""Leituras avisadas por volta do worker: com o Chatwoot lento, turno e envio não ficam atrás."""


class FilaDeAvisos:
    """Conversas avisadas, esperando a leitura. Aviso repetido da mesma conversa conta uma vez.

    Só em memória, de propósito: o aviso apenas acorda a leitura, e o que se perder aqui (fila
    cheia, processo que cai) a varredura acha (ADR-110)."""

    def __init__(self, *, maximo_por_conta: int = 1000) -> None:
        self._maximo = maximo_por_conta
        self._trava = threading.Lock()
        self._contas: dict[str, dict[tuple[str, str], ConversaNoCanal]] = {}

    def pedir(self, conversa: ConversaNoCanal) -> bool:
        """`False` se a fila da conta está cheia."""
        chave = (conversa.canal.id, conversa.id)
        with self._trava:
            fila = self._contas.setdefault(conversa.canal.tenant_id, {})
            if chave not in fila and len(fila) >= self._maximo:
                return False
            fila[chave] = conversa
            return True

    def tirar(self, conta: str, no_maximo: int = AVISOS_POR_VOLTA) -> list[ConversaNoCanal]:
        """As mais antigas primeiro; o resto fica para a próxima volta."""
        with self._trava:
            fila = self._contas.get(conta, {})
            return [fila.pop(chave) for chave in list(fila)[:no_maximo]]
