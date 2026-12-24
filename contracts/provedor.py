"""O que é comum a todo provedor com efeito (pagamento, entrega): falhas e consulta por chave.

Versão: v1. Decisões: ADR-50 (intenção gravada antes da chamada), ADR-68 (tentativa submetida é
reconciliada) e ADR-123 (resultado desconhecido nunca autoriza repetir).

Uma chamada com efeito termina de três jeitos: o provedor respondeu, recusou
(``OperacaoRecusada``) ou não se sabe (``OperacaoDesconhecida``). No terceiro, quem chama consulta
pela mesma chave e não submete de novo, nem com a mesma chave nem com outra, enquanto a leitura não
provar que nada aconteceu (``NaoLocalizado.conclusiva``). Sem prova, vira alerta para uma pessoa.

Toda exceção daqui é levantada fora do ``except``, sem ``__cause__`` nem ``__context__``: a original
pode guardar o corpo, o endereço ou a credencial.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import ConfigDict

from contracts.classificacao import ClasseDeDado, classe
from contracts.modelo import ModeloImutavel

_CODIGO = re.compile(r"[a-z0-9_]{1,64}")

CODIGO_ILEGIVEL = "codigo_ilegivel"
"""Código usado quando o do provedor não cabe no formato seguro. Versão: v1."""


def _codigo_seguro(codigo: str) -> str:
    return codigo if _CODIGO.fullmatch(codigo) else CODIGO_ILEGIVEL


class ErroDeProvedor(Exception):
    """Base das falhas de provedor v1. Nenhuma carrega dado pessoal, valor nem credencial."""


class OperacaoRecusada(ErroDeProvedor):
    """O provedor provou que não aceitou a operação, ou ela nem foi enviada. Nada aconteceu.

    Vale a mesma prova de ``contracts.canal.RecusadoPeloProvedor``: status sem documentação de que
    o pedido não foi processado é ``OperacaoDesconhecida``. ``codigo`` tem só minúsculas, dígitos e
    ``_``; fora disso vira ``CODIGO_ILEGIVEL``. ``definitiva`` diz que repetir igual não adianta.
    """

    def __init__(self, codigo: str, *, definitiva: bool) -> None:
        self.codigo = _codigo_seguro(codigo)
        self.definitiva = definitiva
        super().__init__(f"operação recusada: {self.codigo}")


class OperacaoDesconhecida(ErroDeProvedor):
    """Tempo esgotado, conexão caída ou resposta ilegível: pode ter acontecido ou não.

    Não é falha nem permissão para repetir: consulte com a mesma chave.
    """

    def __init__(self) -> None:
        super().__init__("resultado desconhecido: consulte com a mesma chave")


class ConsultaIndisponivel(ErroDeProvedor):
    """A leitura falhou ou veio incompleta. Nada se conclui, nem que o recurso não existe."""

    def __init__(self, codigo: str) -> None:
        self.codigo = _codigo_seguro(codigo)
        super().__init__(f"consulta indisponível: {self.codigo}")


class ChaveDeOperacaoReutilizada(ErroDeProvedor):
    """A chave já foi usada com outra operação. Nada foi enviado."""


class AvisoNaoAutenticado(ErroDeProvedor):
    """A assinatura ou a origem do aviso não confere. Nada do corpo pode ser usado."""


class NaoLocalizado(ModeloImutavel):
    """A consulta por chave não achou a operação. Versão: v1.

    - ``conclusiva=True``: leitura completa, em provedor que busca pela nossa chave, e a tentativa
      original não pode mais produzir efeito. Só então se pode submeter, com a mesma chave.
    - ``conclusiva=False``: não dá para afirmar. É a resposta segura e a única de quem não busca
      por chave; nunca autoriza submeter.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    tipo: Annotated[Literal["nao_localizado"], classe(ClasseDeDado.PUBLICA)] = "nao_localizado"
    conclusiva: Annotated[bool, classe(ClasseDeDado.INTERNA)]
