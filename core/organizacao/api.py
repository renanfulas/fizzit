"""Interface pública do módulo `organizacao`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Empresa, marca, loja e local de estoque da conta, ligados por relações (ADR-19). Toda função
recebe a transação aberta pelo ponto de entrada com `core.base.api.transacao` e nunca confirma,
desfaz nem abre outra (ADR-82). A conta é a da transação: não há parâmetro de conta.

Credenciais de pagamento, canal e entrega ficam no escopo dono (empresa, marca ou loja), com o
segredo cifrado pela chave da conta (ADR-11, ADR-45): `guardar_credencial` e `resolver_credencial`.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Connection

from core.base.api import ChaveDaConta, cifrar, decifrar, exigir_chave_da_transacao
from core.organizacao.dominio.credencial import (
    CredencialAusente,
    CredencialResolvida,
    EscopoInvalido,
    TipoDeCredencial,
    contexto_do_segredo,
    escopo_do_dono,
    escopos_aceitos,
)
from core.organizacao.dominio.fuso import FusoInvalido, validar_fuso
from core.organizacao.dominio.nome import contexto_do_nome, validar_nome_cadastral
from core.organizacao.infra import credenciais, repositorio

__all__ = [
    "CredencialAusente",
    "CredencialResolvida",
    "EscopoInvalido",
    "FusoInvalido",
    "TipoDeCredencial",
    "criar_empresa",
    "criar_local_estoque",
    "criar_loja",
    "criar_marca",
    "empresa_da_loja",
    "fuso_da_loja",
    "gravar_nome_cadastral",
    "guardar_credencial",
    "ligar_local_estoque_a_loja",
    "lojas_da_conta",
    "ligar_marca_a_loja",
    "ler_nome_cadastral",
    "locais_estoque_da_loja",
    "marcas_da_loja",
    "nome_da_loja",
    "resolver_credencial",
]


def criar_empresa(tx: Connection, nome: str) -> uuid.UUID:
    """Cria uma empresa na conta da transação e devolve o id (UUIDv7)."""
    return repositorio.inserir_empresa(tx, nome)


def gravar_nome_cadastral(
    tx: Connection, chave: ChaveDaConta, empresa_id: uuid.UUID, nome: str
) -> None:
    """Guarda cifrado o nome de quem recebe, como o banco do pagador o mostra (ADR-136).

    A página de pagamento e a conversa o exibem. Nome fora da forma, ou com número de documento de
    pessoa, levanta `ValueError` (`validar_nome_cadastral`); empresa fora da conta, `LookupError`.
    """
    limpo = validar_nome_cadastral(nome)
    conta = exigir_chave_da_transacao(tx, chave)
    cifrado = cifrar(chave, limpo.encode(), associado=contexto_do_nome(empresa_id))
    if not repositorio.gravar_nome_cadastral(tx, conta, empresa_id, cifrado):
        raise LookupError("empresa fora da conta da transação")


def ler_nome_cadastral(tx: Connection, chave: ChaveDaConta, empresa_id: uuid.UUID) -> str | None:
    """O nome de quem recebe, ou `None` se a empresa não o cadastrou ou não é da conta."""
    conta = exigir_chave_da_transacao(tx, chave)
    cifrado = repositorio.ler_nome_cadastral(tx, conta, empresa_id)
    if cifrado is None:
        return None
    return decifrar(chave, cifrado, associado=contexto_do_nome(empresa_id)).decode()


def nome_da_loja(tx: Connection, loja_id: uuid.UUID) -> str | None:
    """Nome da loja, ou `None` se ela não existe na conta da transação."""
    return repositorio.ler_nome_da_loja(tx, loja_id)


def criar_marca(tx: Connection, nome: str) -> uuid.UUID:
    """Cria uma marca na conta da transação e devolve o id (UUIDv7)."""
    return repositorio.inserir_marca(tx, nome)


def criar_loja(tx: Connection, empresa_id: uuid.UUID, nome: str, fuso: str) -> uuid.UUID:
    """Cria uma loja da empresa; `fuso` é nome IANA (`FusoInvalido` antes do banco)."""
    return repositorio.inserir_loja(tx, empresa_id, nome, validar_fuso(fuso))


def criar_local_estoque(tx: Connection, nome: str) -> uuid.UUID:
    """Cria um local de estoque na conta da transação e devolve o id (UUIDv7)."""
    return repositorio.inserir_local_estoque(tx, nome)


def ligar_marca_a_loja(tx: Connection, loja_id: uuid.UUID, marca_id: uuid.UUID) -> None:
    """Liga marca e loja da mesma conta; repetir não duplica."""
    repositorio.inserir_loja_marca(tx, loja_id, marca_id)


def ligar_local_estoque_a_loja(
    tx: Connection, local_estoque_id: uuid.UUID, loja_id: uuid.UUID
) -> None:
    """Liga um local de estoque a uma loja da mesma conta; repetir não duplica."""
    repositorio.inserir_local_estoque_loja(tx, local_estoque_id, loja_id)


def fuso_da_loja(tx: Connection, loja_id: uuid.UUID) -> str | None:
    """Fuso IANA da loja, ou `None` se a loja não existe na conta."""
    return repositorio.ler_fuso_da_loja(tx, loja_id)


def empresa_da_loja(tx: Connection, loja_id: uuid.UUID) -> uuid.UUID | None:
    """Id da empresa da loja, ou `None` se a loja não existe na conta da transação."""
    return repositorio.ler_empresa_da_loja(tx, loja_id)


def empresa_existe(tx: Connection, empresa_id: uuid.UUID) -> bool:
    """A empresa é da conta da transação?"""
    return repositorio.existe_empresa(tx, empresa_id)


def marca_existe(tx: Connection, marca_id: uuid.UUID) -> bool:
    """A marca é da conta da transação?"""
    return repositorio.existe_marca(tx, marca_id)


def marcas_por_loja(tx: Connection) -> dict[uuid.UUID, frozenset[uuid.UUID]]:
    """Marcas de cada loja da conta numa consulta só; loja sem marca não aparece."""
    return repositorio.ler_marcas_por_loja(tx)


def lojas_da_conta(tx: Connection) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Pares (loja, empresa) da conta da transação, em ordem de id."""
    return repositorio.ler_lojas_da_conta(tx)


def marcas_da_loja(tx: Connection, loja_id: uuid.UUID) -> list[uuid.UUID]:
    """Ids das marcas ligadas à loja, na conta da transação."""
    return repositorio.ler_marcas_da_loja(tx, loja_id)


def locais_estoque_da_loja(tx: Connection, loja_id: uuid.UUID) -> list[uuid.UUID]:
    """Ids dos locais de estoque ligados à loja, na conta da transação."""
    return repositorio.ler_locais_da_loja(tx, loja_id)


def guardar_credencial(
    tx: Connection,
    chave: ChaveDaConta,
    *,
    tipo: TipoDeCredencial,
    segredo: str,
    empresa_id: uuid.UUID | None = None,
    marca_id: uuid.UUID | None = None,
    loja_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Grava a credencial no escopo dono: exatamente um entre empresa, marca e loja.

    Nenhum ou mais de um dono, ou escopo que o tipo não aceita (pagamento na marca), levanta
    `EscopoInvalido` antes do banco; chave de outra conta, `ChaveDeOutraConta`. O segredo vai ao
    banco só cifrado com a chave da conta, ligado a tipo, escopo e dono. Guardar de novo no mesmo
    `(tipo, dono)` substitui e devolve o mesmo id.
    """
    tipo = TipoDeCredencial(tipo)
    escopo, dono_id = escopo_do_dono(tipo, empresa_id, marca_id, loja_id)
    if not isinstance(segredo, str) or not segredo:
        raise ValueError("segredo vazio")
    conta = exigir_chave_da_transacao(tx, chave)
    cifrado = cifrar(chave, segredo.encode(), associado=contexto_do_segredo(tipo, escopo, dono_id))
    return credenciais.gravar(tx, conta, tipo, escopo, dono_id, cifrado)


def resolver_credencial(
    tx: Connection,
    chave: ChaveDaConta,
    *,
    tipo: TipoDeCredencial,
    loja_id: uuid.UUID,
    marca_id: uuid.UUID | None = None,
) -> CredencialResolvida:
    """Credencial da loja que vende: na loja, na marca (se ligada à loja) e na empresa da loja.

    Pagamento ignora a marca e resolve só na loja e na empresa da loja: o recebedor do Pix vem da
    empresa da loja que vendeu (ADR-45). Não cai para outro tipo, outra empresa nem a conta
    inteira. Sem credencial, ou com a loja fora da conta da transação, levanta
    `CredencialAusente`; chave de outra conta, `ChaveDeOutraConta` antes de ler qualquer tabela.
    """
    tipo = TipoDeCredencial(tipo)
    ordem = escopos_aceitos(tipo)
    conta = exigir_chave_da_transacao(tx, chave)
    empresa_id = credenciais.empresa_da_loja(tx, conta, loja_id)
    if empresa_id is None:
        raise CredencialAusente("loja fora da conta da transação")
    if marca_id is not None and (
        "marca" not in ordem or not credenciais.marca_ligada_a_loja(tx, conta, loja_id, marca_id)
    ):
        marca_id = None
    achadas = credenciais.candidatas(tx, conta, tipo, loja_id, marca_id, empresa_id)
    for escopo in ordem:
        if escopo in achadas:
            dono_id, cifrado = achadas[escopo]
            segredo = decifrar(
                chave, cifrado, associado=contexto_do_segredo(tipo, escopo, dono_id)
            ).decode()
            return CredencialResolvida(tipo=tipo, escopo=escopo, dono_id=dono_id, segredo=segredo)
    raise CredencialAusente("nenhuma credencial do tipo no escopo dono da loja")
