"""A página pública de pagamento atacada pelo HTTP (C2.11).

O link, o pedido e a cobrança são os de verdade, de `CenaDoLink`. A página roda com o próprio
engine, do papel restrito no Postgres, atrás de um proxy confiável simulado que diz o IP e o
protocolo de quem visita. Endereços da faixa reservada para documentação.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

from aiohttp.test_utils import TestClient, TestServer
from multidict import CIMultiDict, CIMultiDictProxy
from sqlalchemy import Engine

from bootstrap.atendimento.alertas import AlertaExterno
from bootstrap.pagina.configuracao import ConfiguracaoDaPagina
from bootstrap.pagina.rota import PaginaPublica, criar_app
from core.kernel.tests.apoio_link import CenaDoLink

ENDERECO = "https://pagar.example.com"
SITE = "pagar.example.com"
VISITANTE = "203.0.113.10"
FORMULARIO = "application/x-www-form-urlencoded"

LIMITES: dict[str, int] = {
    "segundos_da_janela": 600,
    "visitas_por_link": 1000,
    "visitas_por_ip": 1000,
    "toques_por_link": 100,
    "bloqueios_ate_alertar": 1000,
    "bytes_do_corpo": 2048,
    "segundos_para_o_corpo": 5,
    "segundos_do_banco": 10,
    "segundos_entre_atualizacoes": 15,
}
"""Do ensaio, folgados: cada ataque aperta o seu. Não são sugestão para instalação."""


def dados_da_configuracao(**mudancas: Any) -> dict[str, Any]:
    limites = LIMITES | {k: v for k, v in mudancas.items() if k in LIMITES}
    outras = {k: v for k, v in mudancas.items() if k not in LIMITES}
    return {
        "endereco_publico": ENDERECO,
        "escuta": "127.0.0.1",
        "porta": 8090,
        "proxies": ["127.0.0.1/32"],
        "segredo_do_link_ref": "env:FIZZIT_LINK_SEGREDO",
        "selo_publico": "00" * 32,
        "limites": limites,
    } | outras


@dataclass(frozen=True)
class Resposta:
    status: int
    cabecalhos: CIMultiDictProxy[str]
    texto: str

    def comparavel(self) -> tuple[int, dict[str, str], str]:
        """Tudo o que quem ataca vê, menos a hora."""
        vistos = {k: v for k, v in self.cabecalhos.items() if k != "Date"}
        return self.status, vistos, self.texto


@dataclass
class Site:
    """Um processo da página. `cena` dá o segredo do link, a parte pública do selo e o relógio."""

    cena: CenaDoLink
    engine: Engine
    mudancas: Mapping[str, Any] = field(default_factory=dict)
    alertas: list[AlertaExterno] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.pagina = PaginaPublica(
            ConfiguracaoDaPagina.model_validate(dados_da_configuracao(**self.mudancas)),
            self.engine,
            referencias=self.cena.referencias,
            selo=self.cena.selo.publico,
            coletor=self.alertas.append,
            relogio=self.cena.cena.kernel.agora,
        )

    def pedir(
        self,
        metodo: str,
        caminho: str,
        *,
        ip: str = VISITANTE,
        corpo: Any = None,
        cabecalhos: Sequence[tuple[str, str]] = (),
        sem: Sequence[str] = (),
    ) -> Resposta:
        """`cabecalhos` se somam aos do proxy, como os que o visitante manda; `sem` tira."""
        todos = CIMultiDict(
            [
                (nome, valor)
                for nome, valor in (("Host", SITE), ("X-Forwarded-Proto", "https"))
                if nome not in sem
            ]
        )
        enviados = [valor for nome, valor in cabecalhos if nome == "X-Forwarded-For"]
        for nome, valor in cabecalhos:
            if nome != "X-Forwarded-For":
                todos[nome] = valor
        # O proxy acrescenta ao fim quem ele viu; o que veio antes é só o que o visitante escreveu.
        todos["X-Forwarded-For"] = ", ".join([*enviados, ip])

        async def rodar() -> Resposta:
            async with TestClient(TestServer(criar_app(self.pagina))) as cliente:
                resposta = await cliente.request(
                    metodo, caminho, headers=todos, data=corpo, allow_redirects=False
                )
                texto = (await resposta.read()).decode()
                return Resposta(resposta.status, resposta.headers, texto)

        return asyncio.run(rodar())

    def abrir(self, link: str, **opcoes: Any) -> Resposta:
        return self.pedir("GET", f"/p/{link}", **opcoes)

    def tocar(self, link: str, campos: Any = None, **opcoes: Any) -> Resposta:
        """Sem `campos`, o que o formulário da primeira revisão manda."""
        escolhidos = {"revisao": "1", "versao": "1"} if campos is None else campos
        cabecalhos = [("Content-Type", FORMULARIO), *opcoes.pop("cabecalhos", ())]
        return self.pedir(
            "POST", f"/p/{link}", corpo=urlencode(escolhidos), cabecalhos=cabecalhos, **opcoes
        )

    def motivos(self) -> list[str]:
        return [a.motivo for a in self.alertas]
