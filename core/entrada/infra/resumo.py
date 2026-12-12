"""Resumo do corpo com chave da conta (issue #46, item 10; ADR-11, ADR-95, ADR-97).

O `resumo` de `core.entrada_evento` e de `core.entrada_quarentena` só serve para notar o mesmo
`(namespace, id_evento)` chegando de novo com outro conteúdo (alerta `colisao`). Antes era o
SHA-256 do corpo, sem chave: um texto curto ("sim", um CEP, um nome) podia ser confirmado por
tentativa offline a partir do banco ou de um backup. Agora é HMAC-SHA256 com uma chave derivada da
chave da conta do escopo em que a linha mora: a da conta da rota no evento e na quarentena de
interpretação (ADR-100), a da pseudo-conta `quarentena-<celula>` na quarentena sem conta
(ADR-97). Apagar a chave da conta torna o resumo inútil, como o resto do dado dela (ADR-11).

Derivação: HMAC da chave de índice da conta (`core.base.api.chave_do_indice`, versão 1 fixa) com
um rótulo próprio, separado das mensagens do índice cego (que começam por
`fizzit/indice-cego/v1`). A versão é fixa de propósito: o resumo é comparado só com o da mesma
conta e não acompanha a rotação das versões vivas do índice (`VersoesDoIndice`), senão a
repetição de um evento antigo daria falsa colisão. Nada aqui vai ao SQL nem loga, e a chave crua
não fica em variável local.
"""

from __future__ import annotations

import hashlib
import hmac

from core.base.api import ChaveDaConta, chave_do_indice

_ROTULO_DA_CHAVE = b"fizzit/entrada/resumo-do-corpo/v1"
_VERSAO_DA_CHAVE = 1


def resumo_do_corpo(chave: ChaveDaConta, corpo: bytes) -> bytes:
    """HMAC-SHA256 do corpo como recebido, com a chave de resumo da conta de `chave` (32 bytes)."""
    return hmac.new(
        hmac.new(
            chave_do_indice(chave, versao=_VERSAO_DA_CHAVE), _ROTULO_DA_CHAVE, hashlib.sha256
        ).digest(),
        corpo,
        hashlib.sha256,
    ).digest()
