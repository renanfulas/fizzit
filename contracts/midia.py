"""Referência a mídia guardada pela conta (ADR-14, ADR-37). Versão: v1.

Só a referência opaca e o tipo de mídia, que o ``ChannelTransport`` usa para anexar um arquivo a
uma mensagem. Armazenamento, URL assinada, varredura, tamanho e retenção ficam no core e entram no
contrato de mídia da fase que os consome.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import _Referencia


class TipoDeMidia(StrEnum):
    """Tipos de mídia que um canal pode declarar e uma mensagem pode anexar. Versão: v1.

    Tipo novo entra como valor novo do enum, com nota no changelog.
    """

    IMAGEM = "imagem"
    AUDIO = "audio"
    VIDEO = "video"
    DOCUMENTO = "documento"


class MidiaRef(_Referencia):
    """Referência a uma mídia guardada pela conta. Versão: v1.

    Garantias: imutável, sem campos extras, comparável por valor e conferível por
    ``TenantContext.conferir``. Não diz onde o arquivo está nem dá acesso a ele; quem envia pede
    o acesso ao core. A classe do conteúdo do arquivo é do contrato de mídia, não desta referência.
    """

    tipo: Annotated[Literal["midia"], classe(ClasseDeDado.PUBLICA)] = "midia"
    tipo_de_midia: Annotated[TipoDeMidia, classe(ClasseDeDado.PUBLICA)]
