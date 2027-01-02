"""Configuração da página. Nada aqui tem valor padrão: o que falta impede a partida.

O arquivo não tem segredo: tem a referência a ele (`env:NOME` ou `file:caminho`).
"""

from __future__ import annotations

import json
from datetime import timedelta
from ipaddress import IPv4Network, IPv6Network
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from bootstrap.atendimento.configuracao import Referencia
from bootstrap.observabilidade import validar_endpoint
from core.base.api import SeloPublico

CAMINHO = "/p/{link}"


def _endereco(valor: str) -> str:
    """Só esquema e site, com `https`. `http` serve apenas ao próprio computador."""
    validar_endpoint("endereco_publico", valor)
    partes = urlsplit(valor)
    if valor != f"{partes.scheme}://{partes.netloc}" or valor != valor.lower():
        raise ValueError("endereco_publico leva só https:// e o site, em minúsculas")
    return valor


def _selo(valor: str) -> str:
    SeloPublico(bytes.fromhex(valor))
    return valor


Endereco = Annotated[str, AfterValidator(_endereco)]
_Contagem = Annotated[int, Field(strict=True, ge=0)]
_Positivo = Annotated[int, Field(strict=True, ge=1)]


def endereco_do_link(endereco_publico: str, referencia: str) -> str:
    """O endereço que vai na mensagem do cliente: sempre o da configuração, sem encurtador."""
    return endereco_publico + CAMINHO.format(link=referencia)


class _Modelo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class LimitesDaPagina(_Modelo):
    """Por processo e em memória; somam todas as contas.

    - `visitas_por_link` e `visitas_por_ip`: em cada janela; não barram pedido já confirmado.
    - `toques_por_link`: toques gravados em cada janela. Vale também para o confirmado.
    - `bloqueios_ate_alertar`: quantos na mesma janela chamam quem opera.
    """

    segundos_da_janela: _Positivo
    visitas_por_link: _Contagem
    visitas_por_ip: _Contagem
    toques_por_link: _Contagem
    bloqueios_ate_alertar: _Positivo
    bytes_do_corpo: _Positivo
    segundos_para_o_corpo: _Positivo
    segundos_do_banco: _Positivo
    segundos_entre_atualizacoes: _Positivo

    @property
    def janela(self) -> timedelta:
        return timedelta(seconds=self.segundos_da_janela)


class ConfiguracaoDaPagina(_Modelo):
    """O que quem opera decide.

    - `proxies`: as redes de quem termina o HTTPS na frente. Só delas se aceita o IP e o protocolo
      do visitante. Vazia, ninguém é acreditado, e o endereço público só pode ser o local.
    - `selo_publico`: a parte pública da chave do selo, em hexadecimal. Não é segredo.
    """

    endereco_publico: Endereco
    escuta: str
    porta: Annotated[int, Field(strict=True, ge=1, le=65535)]
    proxies: tuple[IPv4Network | IPv6Network, ...]
    segredo_do_link_ref: Referencia
    selo_publico: Annotated[str, AfterValidator(_selo)]
    limites: LimitesDaPagina


def carregar(arquivo: Path) -> ConfiguracaoDaPagina:
    return ConfiguracaoDaPagina.model_validate(json.loads(arquivo.read_text(encoding="utf-8")))
