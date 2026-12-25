"""Referências da conta e contexto da conta (ADR-18, ADR-19, ADR-37). Versão: v1.

A conta (tenant) é a fronteira de isolamento. Dentro dela, a organização tem empresa, marca, loja e
local de estoque, ligados por relações (ADR-19). Este módulo publica só as referências opacas a
esses cadastros e o ``TenantContext``; nomes, endereços, CNPJ e as relações entre eles ficam no
core. Referências comerciais com versão, origem e validade entram na fase que as consome.

Toda referência carrega o ``tenant_id`` da conta dona: duas referências com o mesmo ``id`` em contas
diferentes são diferentes, e ``TenantContext.conferir`` recusa referência de outra conta.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import AfterValidator, Field

from contracts.classificacao import ClasseDeDado, classe
from contracts.modelo import ModeloImutavel

# Id opaco de cadastro: ASCII imprimível sem espaço (letras, dígitos, ``.``, ``_``, ``:``, ``-``),
# de 1 a 128 caracteres. Recusa NUL, quebra de linha e caracteres invisíveis (como U+200B). Quem
# consome não interpreta o conteúdo.
IdOpaco = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]{1,128}$")]

# Id vindo de fora (provedor, canal): ASCII imprimível sem espaço, de 1 a 256 caracteres. Aceita os
# caracteres de ids reais (como ``=``, ``+``, ``/`` e ``@`` de ids em base64) e recusa NUL, espaço,
# quebra de linha e caracteres invisíveis. Use ``IdOpaco`` para id nosso e este para id alheio.
IdExterno = Annotated[str, Field(min_length=1, max_length=256, pattern=r"^[!-~]{1,256}$")]

# Id da conta (tenant), ADR-105: ``conta-``, 16 caracteres aleatórios em base32 de Crockford
# minúsculo (sem ``i``, ``l``, ``o``, ``u``) e 1 verificador (Luhn mod 32). A única outra forma é a
# pseudo-conta ``quarentena-<celula>`` (ADR-57). O core, o trace e o plano de controle usam estas
# mesmas funções; o ``CHECK`` das tabelas repete o padrão, sem o verificador.
PREFIXO_DO_ID_DE_CONTA = "conta-"
ALFABETO_DO_ID_DE_CONTA = "0123456789abcdefghjkmnpqrstvwxyz"
PADRAO_DO_TENANT_ID = r"^(conta-[0-9a-hjkmnp-tv-z]{17}|quarentena-[a-z0-9-]{1,53})$"
_TENANT_ID = re.compile(PADRAO_DO_TENANT_ID[1:-1])


def verificador_do_id_de_conta(corpo: str) -> str:
    """Caractere verificador (Luhn mod 32) dos 16 caracteres aleatórios. Versão: v1.

    Pega a troca de um caractere e a de dois vizinhos, menos a de ``0`` com ``z`` (o mesmo limite
    do Luhn decimal com ``0`` e ``9``).
    """
    base = len(ALFABETO_DO_ID_DE_CONTA)
    soma, fator = 0, 2
    for caractere in reversed(corpo):
        parcela = fator * ALFABETO_DO_ID_DE_CONTA.index(caractere)
        soma += parcela // base + parcela % base
        fator = 3 - fator
    return ALFABETO_DO_ID_DE_CONTA[-soma % base]


def id_de_conta_valido(valor: str) -> bool:
    """``True`` para um ``conta-`` com verificador certo ou ``quarentena-<celula>``. v1."""
    if not _TENANT_ID.fullmatch(valor):
        return False
    if not valor.startswith(PREFIXO_DO_ID_DE_CONTA):
        return True
    corpo = valor[len(PREFIXO_DO_ID_DE_CONTA) : -1]
    return verificador_do_id_de_conta(corpo) == valor[-1]


def _conferir_tenant_id(valor: str) -> str:
    if not id_de_conta_valido(valor):
        raise ValueError("id de conta com verificador errado")
    return valor


TenantId = Annotated[
    str,
    Field(min_length=1, max_length=64, pattern=PADRAO_DO_TENANT_ID),
    AfterValidator(_conferir_tenant_id),
]

# Nome IANA de fuso ("America/Sao_Paulo", "UTC"). A existência do fuso é conferida por quem
# converte o horário, porque a base de fusos não é garantida em todo sistema.
FusoIana = Annotated[
    str,
    Field(min_length=1, max_length=64, pattern=r"^[A-Za-z][A-Za-z0-9_+\-]*(/[A-Za-z0-9_+\-]+)*$"),
]


class ContaDivergente(ValueError):
    """Referência de uma conta usada no contexto de outra."""

    def __init__(self, esperado: str, recebido: str) -> None:
        super().__init__("referência pertence a outra conta")
        self.esperado = esperado
        self.recebido = recebido


class _Referencia(ModeloImutavel):
    tenant_id: Annotated[TenantId, classe(ClasseDeDado.INTERNA)]
    id: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]


class EmpresaRef(_Referencia):
    """Referência à empresa da conta (CNPJ, recebedor, nota). Versão: v1.

    Só identifica; os dados da empresa ficam no core. Imutável e comparável por valor.
    """

    tipo: Annotated[Literal["empresa"], classe(ClasseDeDado.PUBLICA)] = "empresa"


class MarcaRef(_Referencia):
    """Referência à marca que o consumidor vê (nome, persona, catálogo, canais). Versão: v1."""

    tipo: Annotated[Literal["marca"], classe(ClasseDeDado.PUBLICA)] = "marca"


class LojaRef(_Referencia):
    """Referência à loja, a operação física (endereço, horário, área, equipe). Versão: v1."""

    tipo: Annotated[Literal["loja"], classe(ClasseDeDado.PUBLICA)] = "loja"


class LocalEstoqueRef(_Referencia):
    """Referência a um local de estoque. Versão: v1."""

    tipo: Annotated[Literal["local_estoque"], classe(ClasseDeDado.PUBLICA)] = "local_estoque"


ReferenciaDaConta = Annotated[
    EmpresaRef | MarcaRef | LojaRef | LocalEstoqueRef,
    Field(discriminator="tipo"),
]
"""Qualquer referência da conta, distinguida pelo campo ``tipo``. Versão: v1."""


class TenantContext(ModeloImutavel):
    """Contexto da conta em que uma operação roda. Versão: v1.

    Garantias:
    - ``tenant_id`` é a conta da operação; o core abre a sessão do banco com ele
      (``SET LOCAL app.tenant_id``). Não há contexto sem conta.
    - ``fuso_horario`` é o fuso padrão da conta para exibir datas; datas trafegam e ficam em UTC.
    - ``tenant_id`` segue ``TenantId`` (ADR-105), o formato do core.
    - Imutável e sem campos extras; ``model_copy`` e ``model_construct`` revalidam.
    """

    tenant_id: Annotated[TenantId, classe(ClasseDeDado.INTERNA)]
    fuso_horario: Annotated[FusoIana, classe(ClasseDeDado.INTERNA)]

    def conferir[R: _Referencia](self, referencia: R) -> R:
        """Devolve a referência se ela é desta conta; senão levanta ``ContaDivergente``.

        Não consulta banco: compara só o ``tenant_id``. Existência do cadastro é do core.
        """
        if referencia.tenant_id != self.tenant_id:
            raise ContaDivergente(self.tenant_id, referencia.tenant_id)
        return referencia
