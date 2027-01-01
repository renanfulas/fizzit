"""Apoio dos testes de aceite do atendimento (C0.9): duas contas fictícias, cada uma com a sua
instalação simulada do Chatwoot.

O Chatwoot é o simulado do conector, no nível do HTTP; o banco é real. Telefone na faixa
reservada, WAMID sintético e segredos inventados.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, text

from bootstrap.atendimento.alertas import AlertaExterno
from bootstrap.atendimento.canais import CanalLigado
from bootstrap.atendimento.ciclo import Atendimento, LimitesDoAtendimento
from bootstrap.atendimento.configuracao import ContaNoAtendimento, ligar_canal
from bootstrap.atendimento.marcas import MarcasEmMemoria
from connectors.chatwoot import SegredosDoChatwoot
from connectors.chatwoot.tests.simulado import (
    ATENDENTE,
    CAIXA,
    OUTRA_CAIXA,
    ChatwootSimulado,
    Resposta,
    com_status,
)
from core.base.api import ChaveDaConta, chave_da_conta, criar_chave_da_conta

CONTA_A = "conta-aaaaaaaaaaaaaaaag"
CONTA_B = "conta-bbbbbbbbbbbbbbbbr"
NOME_DA_CAIXA = "WhatsApp da loja"


class Relogio:
    """Relógio UTC real, com um deslocamento que o teste controla."""

    def __init__(self) -> None:
        self.deslocamento = timedelta()

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.deslocamento

    def avancar(self, delta: timedelta) -> None:
        self.deslocamento += delta


class Cofre:
    def __init__(self) -> None:
        self.guardadas: dict[str, bytes] = {}

    def ler(self, conta: str) -> bytes | None:
        return self.guardadas.get(conta)

    def gravar_se_ausente(self, conta: str, embrulhada: bytes) -> bool:
        if conta in self.guardadas:
            return False
        self.guardadas[conta] = embrulhada
        return True

    def apagar(self, conta: str) -> None:
        self.guardadas.pop(conta, None)


class Instalacao:
    """Uma instalação do Chatwoot, só de uma empresa. ``tempo_esgotado`` faz o POST estourar o
    tempo ``antes`` de a mensagem ser criada ou ``depois``."""

    def __init__(self, conta: str, sufixo: str, porta: int) -> None:
        self.conta = conta
        self.sufixo = sufixo
        self.porta = porta
        self.chatwoot = ChatwootSimulado()
        self.tempo_esgotado: str | None = None
        self.inbox_id = CAIXA  # o que vai na configuração; o teste troca para errar a caixa
        self.nomes_das_caixas = {CAIXA: NOME_DA_CAIXA, OUTRA_CAIXA: "Chat do site"}
        self.erro_na_caixa: int | None = None  # status de só `/inboxes/`; o resto responde
        self.segredo_do_aviso = f"segredo-ficticio-do-aviso-{sufixo}"

    def abrir_url(self, request: urllib.request.Request, timeout: float) -> Resposta:
        if request.get_method() == "POST" and self.tempo_esgotado is not None:
            if self.tempo_esgotado == "depois":
                self.chatwoot(request, timeout)
            raise TimeoutError
        _, achou, caixa = request.full_url.partition("/inboxes/")
        if achou and self.erro_na_caixa is not None:
            return com_status(self.erro_na_caixa)(request)
        resposta = self.chatwoot(request, timeout)
        if not achou:
            return resposta
        # O simulado dá o mesmo nome a toda caixa.
        dados = json.loads(resposta.getvalue())
        return Resposta(dados | {"name": self.nomes_das_caixas[int(caixa)]})

    def configuracao(self, *, marcador_verificado: bool = False) -> ContaNoAtendimento:
        return ContaNoAtendimento.model_validate(
            {
                "conta": self.conta,
                "canal": "canal-0001",
                "instalacao": f"instalacao-{self.sufixo}",
                "marca": "marca-0001",
                "nome_da_caixa": NOME_DA_CAIXA,
                "chatwoot": {
                    "base_url": f"http://127.0.0.1:{self.porta}",
                    "account_id": "1",
                    "inbox_id": str(self.inbox_id),
                    "marcador_verificado": marcador_verificado,
                },
                "token_ref": "env:TOKEN",
                "chave_marcador_ref": "env:MARCADOR",
                "segredos_do_aviso_ref": ["env:AVISO"],
            }
        )

    def ligar(self, *, marcador_verificado: bool = False) -> CanalLigado:
        segredos = SegredosDoChatwoot.model_validate(
            {
                "token": "token-ficticio",
                "chave_marcador": f"chave-ficticia-do-marcador-{self.sufixo}-0000".encode(),
                "segredos_do_aviso": [self.segredo_do_aviso],
            }
        )
        return ligar_canal(
            self.configuracao(marcador_verificado=marcador_verificado),
            segredos,
            abrir=self.abrir_url,
        )

    # -- o que acontece no Chatwoot -------------------------------------------------------

    def _agora_na_conversa(self, conversa: int) -> float:
        """Sempre depois da última mensagem: o simulado ordena por hora, e empate embaralha.

        O simulado põe a mensagem do bot 1 s à frente. Aqui se espera o relógio alcançá-la: o
        transporte usa a hora de verdade, e mensagem do futuro cairia em `fora_da_janela` por
        defeito do cenário."""
        proxima = float(self.chatwoot.conversas[conversa]["last_activity_at"]) + 0.001
        time.sleep(max(0.0, proxima - time.time()))
        return max(time.time(), proxima)

    def cliente_escreve(self, conversa: int = 1, texto: str = "Texto de teste") -> None:
        if conversa not in self.chatwoot.conversas:
            self.chatwoot.abrir(conversa, hora=int(time.time()))
        self.chatwoot.do_cliente(conversa, self._agora_na_conversa(conversa), content=texto)

    def atendente_responde(self, conversa: int = 1) -> None:
        self.chatwoot.escrever(conversa, self._agora_na_conversa(conversa), sender=ATENDENTE)

    def atendente_resolve(self, conversa: int = 1) -> None:
        """Uma pessoa da conta marca a conversa como resolvida."""
        self.chatwoot.resolver(conversa, self._agora_na_conversa(conversa))

    def celular_registra_atrasada(self, conversa: int = 1, *, ha: timedelta) -> None:
        """O atendente escreveu pelo celular há `ha`, e o Chatwoot só a registra agora."""
        agora = self._agora_na_conversa(conversa)
        self.chatwoot.escrever(
            conversa,
            agora,
            content_attributes={
                "external_created_at": int(agora - ha.total_seconds()),
                "external_echo": True,
            },
        )

    def aviso(self, conversa: int = 1) -> tuple[dict[str, str], bytes]:
        """O aviso ``message_created`` assinado, como o Chatwoot manda."""
        corpo = json.dumps(
            {"event": "message_created", "conversation": {"id": conversa, "inbox_id": CAIXA}}
        ).encode()
        hora = str(int(time.time()))
        assinatura = hmac.new(
            self.segredo_do_aviso.encode(), hora.encode() + b"." + corpo, hashlib.sha256
        ).hexdigest()
        return (
            {"X-Chatwoot-Signature": f"sha256={assinatura}", "X-Chatwoot-Timestamp": hora},
            corpo,
        )

    @property
    def enviadas(self) -> list[dict[str, Any]]:
        return self.chatwoot.posts


@dataclass
class Cenario:
    engine: Engine
    admin: Engine
    marcador_verificado: bool = False
    relogio: Relogio = field(default_factory=Relogio)
    alertas: list[AlertaExterno] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.a = Instalacao(CONTA_A, "aaaa", 3001)
        self.b = Instalacao(CONTA_B, "bbbb", 3002)
        cofre, mestra = Cofre(), secrets.token_bytes(32)
        self.chaves: dict[str, ChaveDaConta] = {}
        for conta in (CONTA_A, CONTA_B):
            criar_chave_da_conta(cofre, mestra, conta)
            self.chaves[conta] = chave_da_conta(cofre, mestra, conta)
        self.marcas = MarcasEmMemoria()
        self.atendimento = self.novo_atendimento()
        # A varredura já rodava antes da primeira mensagem: o que veio antes dela é histórico.
        self.relogio.avancar(timedelta(minutes=-2))
        for conta in (CONTA_A, CONTA_B):
            self.atendimento.varrer(conta)
        self.relogio.avancar(timedelta(minutes=2))

    def novo_atendimento(self, **limites: Any) -> Atendimento:
        return Atendimento(
            self.engine,
            [i.ligar(marcador_verificado=self.marcador_verificado) for i in (self.a, self.b)],
            chaves=self.chaves,
            coletor=self.alertas.append,
            relogio=self.relogio,
            marcas=self.marcas,
            limites=LimitesDoAtendimento(**limites),
        )

    def volta(self, *contas: str) -> None:
        """Uma passada do worker: varredura, turnos, despacho e alertas."""
        for conta in contas or (CONTA_A, CONTA_B):
            self.atendimento.varrer(conta)
            self.atendimento.responder_turnos(conta)
            self.atendimento.despachar(conta)
            self.atendimento.acompanhar(conta)
            self.atendimento.entregar_alertas(conta)

    def motivos(self) -> list[tuple[str, str]]:
        return [(a.modulo, a.motivo) for a in self.alertas]

    def consulta(self, sql: str, **parametros: Any) -> list[Any]:
        with self.admin.connect() as con:
            return list(con.execute(text(sql), parametros).all())

    def operacoes(self, conta: str) -> list[str]:
        return [
            str(linha[0])
            for linha in self.consulta(
                "SELECT estado FROM core.efeitos_operacao WHERE tenant_id = :t ORDER BY sequencia",
                t=conta,
            )
        ]


Fabrica = Callable[..., Cenario]
