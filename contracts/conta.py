"""Referências da conta e contexto da conta (ADR-18, ADR-19, ADR-37). Versão: v1.

A conta (tenant) é a fronteira de isolamento. Dentro dela, a organização tem empresa, marca, loja e
local de estoque, ligados por relações (ADR-19). Este módulo publica só as referências opacas a
esses cadastros e o ``TenantContext``; nomes, endereços, CNPJ e as relações entre eles ficam no
core. Referências comerciais com versão, origem e validade entram na fase que as consome.

Toda referência carrega o ``tenant_id`` da conta dona: duas referências com o mesmo ``id`` em contas
diferentes são diferentes, e ``TenantContext.conferir`` recusa referência de outra conta.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from contracts.classificacao import ClasseDeDado, classe

# Id opaco: texto sem espaço, de 1 a 128 caracteres. Quem consome não interpreta o conteúdo.
IdOpaco = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^\S+$")]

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


class _Referencia(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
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


class TenantContext(BaseModel):
    """Contexto da conta em que uma operação roda. Versão: v1.

    Garantias:
    - ``tenant_id`` é a conta da operação; o core abre a sessão do banco com ele
      (``SET LOCAL app.tenant_id``). Não há contexto sem conta.
    - ``fuso_horario`` é o fuso padrão da conta para exibir datas; datas trafegam e ficam em UTC.
    - Imutável e sem campos extras.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    fuso_horario: Annotated[FusoIana, classe(ClasseDeDado.INTERNA)]

    def conferir[R: _Referencia](self, referencia: R) -> R:
        """Devolve a referência se ela é desta conta; senão levanta ``ContaDivergente``.

        Não consulta banco: compara só o ``tenant_id``. Existência do cadastro é do core.
        """
        if referencia.tenant_id != self.tenant_id:
            raise ContaDivergente(self.tenant_id, referencia.tenant_id)
        return referencia
