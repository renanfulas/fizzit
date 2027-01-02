"""Interface pública do módulo `autorizacao`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Ponto único de decisão sobre quem vê o quê (ADR-21): `pode()`, `escopos_visiveis()`, `acessar()`
(decide e audita) e `contexto_do_bot()`. Toda função recebe a transação aberta pelo ponto de
entrada com `core.base.api.transacao` e nunca confirma nem desfaz (ADR-82); a conta é a da
transação. Sem crachá vigente que cubra o alvo, a resposta é recusa. Crachás da agência chegam
como `RelacaoDaAgencia` e são derivados na hora, nunca gravados (ADR-47).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import Connection

from contracts.classificacao import ClasseDeDado
from core.autorizacao.dominio.derivados import (
    Cracha,
    RelacaoDaAgencia,
    crachas_da_agencia,
    participa_da_equipe,
)
from core.autorizacao.dominio.escopo import Escopo, EscopoInvalido, Hierarquia, TipoDeEscopo, cobre
from core.autorizacao.dominio.matriz import (
    CLASSES_PESSOAIS,
    MATRIZ,
    Acao,
    Nivel,
    Papel,
    exige_auditoria,
    nivel_do_papel,
)
from core.autorizacao.dominio.template import (
    TemplateDaEquipeReprovado,
    validar_modelo_da_equipe,
    validar_template_da_equipe,
)
from core.autorizacao.infra import repositorio
from core.organizacao import api as organizacao

__all__ = [
    "MATRIZ",
    "Acao",
    "Campo",
    "Cracha",
    "Decisao",
    "Escopo",
    "EscopoInvalido",
    "Nivel",
    "Papel",
    "RelacaoDaAgencia",
    "TemplateDaEquipeReprovado",
    "TipoDeEscopo",
    "UltimoTitular",
    "acessar",
    "conceder_cracha",
    "contexto_do_bot",
    "criar_titular_da_conta",
    "escopos_visiveis",
    "nivel_concedido",
    "participa_do_canal_da_equipe",
    "pode",
    "revogar_cracha",
    "validar_modelo_da_equipe",
    "validar_template_da_equipe",
]


def _hierarquia(tx: Connection, alvo: Escopo) -> Hierarquia | None:
    if alvo.tipo is not TipoDeEscopo.LOJA or alvo.id is None:
        return None
    empresa_id = organizacao.empresa_da_loja(tx, alvo.id)
    if empresa_id is None:
        return None
    return Hierarquia(empresa_id, frozenset(organizacao.marcas_da_loja(tx, alvo.id)))


def _alvo_existe(tx: Connection, alvo: Escopo, hierarquia: Hierarquia | None) -> bool:
    """O dono do escopo é da conta da transação? A conta inteira sempre é."""
    if alvo.tipo is TipoDeEscopo.LOJA:
        return hierarquia is not None
    if alvo.tipo is TipoDeEscopo.EMPRESA:
        return alvo.id is not None and organizacao.empresa_existe(tx, alvo.id)
    if alvo.tipo is TipoDeEscopo.MARCA:
        return alvo.id is not None and organizacao.marca_existe(tx, alvo.id)
    return True


def _crachas(
    tx: Connection, pessoa_id: uuid.UUID, relacoes: Iterable[RelacaoDaAgencia]
) -> list[Cracha]:
    return repositorio.crachas_vigentes(tx, pessoa_id) + crachas_da_agencia(
        relacoes, datetime.now(UTC), pessoa_id
    )


def _nivel(
    crachas: Sequence[Cracha],
    acao: Acao,
    alvo: Escopo,
    hierarquia: Hierarquia | None,
    *,
    so_papel: Papel | None = None,
) -> Nivel:
    niveis = [
        nivel_do_papel(c.papel, acao)
        for c in crachas
        if (so_papel is None or c.papel is so_papel) and cobre(c.escopo, alvo, hierarquia)
    ]
    return max(niveis, default=Nivel.NENHUM)


def nivel_concedido(
    tx: Connection,
    pessoa_id: uuid.UUID,
    acao: Acao,
    alvo: Escopo,
    *,
    relacoes: Iterable[RelacaoDaAgencia] = (),
    na_marca: uuid.UUID | None = None,
) -> Nivel:
    """Maior nível que os crachás vigentes da pessoa dão na ação, sobre o alvo.

    Alvo (empresa, marca ou loja) que não existe na conta, ou pessoa sem crachá que o cubra, dá
    `NENHUM`. `na_marca`, com alvo de loja, é para a ação sobre o que é de uma só marca dela: o
    crachá de outra marca deixa de cobrir (ADR-146). Os de conta, empresa e loja não mudam.
    """
    acao = Acao(acao)
    if na_marca is not None and alvo.tipo is not TipoDeEscopo.LOJA:
        raise ValueError("na_marca só restringe alvo de loja")
    hierarquia = _hierarquia(tx, alvo)
    if na_marca is not None and hierarquia is not None:
        hierarquia = replace(hierarquia, marcas=hierarquia.marcas & {na_marca})
    if not _alvo_existe(tx, alvo, hierarquia):
        return Nivel.NENHUM
    return _nivel(_crachas(tx, pessoa_id, relacoes), acao, alvo, hierarquia)


def pode(
    tx: Connection,
    pessoa_id: uuid.UUID,
    acao: Acao,
    alvo: Escopo,
    *,
    nivel: Nivel = Nivel.COMPLETO,
    relacoes: Iterable[RelacaoDaAgencia] = (),
) -> bool:
    """A pessoa pode a ação sobre o alvo, no nível pedido ou acima? Sem crachá, `False`.

    Só lê (serve a transação somente leitura). Não audita: para acesso sensível use `acessar`.
    """
    pedido = Nivel(nivel)
    if pedido is Nivel.NENHUM:
        return False
    return nivel_concedido(tx, pessoa_id, acao, alvo, relacoes=relacoes) >= pedido


def escopos_visiveis(
    tx: Connection,
    pessoa_id: uuid.UUID,
    acao: Acao,
    *,
    nivel: Nivel = Nivel.COMPLETO,
    relacoes: Iterable[RelacaoDaAgencia] = (),
) -> frozenset[uuid.UUID]:
    """Ids das lojas da conta em que a pessoa pode a ação no nível pedido ou acima."""
    acao = Acao(acao)
    pedido = Nivel(nivel)
    if pedido is Nivel.NENHUM:
        return frozenset()
    crachas = _crachas(tx, pessoa_id, relacoes)
    visiveis: set[uuid.UUID] = set()
    marcas = organizacao.marcas_por_loja(tx)
    for loja_id, empresa_id in organizacao.lojas_da_conta(tx):
        hierarquia = Hierarquia(empresa_id, marcas.get(loja_id, frozenset()))
        if _nivel(crachas, acao, Escopo.loja(loja_id), hierarquia) >= pedido:
            visiveis.add(loja_id)
    return frozenset(visiveis)


@dataclass(frozen=True)
class Decisao:
    """Resultado de `acessar`. Não é booleano: use `.permitido`, para não ignorar a recusa."""

    permitido: bool

    def __bool__(self) -> bool:
        raise TypeError("use .permitido: o resultado de acessar não é booleano")


def acessar(
    tx: Connection,
    pessoa_id: uuid.UUID,
    acao: Acao,
    alvo: Escopo,
    *,
    objeto_id: uuid.UUID | None = None,
    nivel: Nivel = Nivel.COMPLETO,
    relacoes: Iterable[RelacaoDaAgencia] = (),
    na_marca: uuid.UUID | None = None,
) -> Decisao:
    """Decide como `pode` e, se o acesso é sensível, grava a auditoria na mesma transação.

    A auditoria guarda quem, o quê, onde, o id do objeto e o resultado, nunca o dado, e registra
    também a recusa. Devolve `Decisao` em vez de levantar: levantar desfaria a auditoria junto
    com a transação. Na recusa, o ponto de entrada deve confirmar a transação (para a auditoria
    da recusa ficar) antes de responder 403; ignorar o retorno é erro, e `Decisao` não vira
    booleano. Precisa de transação de escrita.
    """
    acao = Acao(acao)
    pedido = Nivel(nivel)
    concedido = nivel_concedido(tx, pessoa_id, acao, alvo, relacoes=relacoes, na_marca=na_marca)
    permitido = pedido is not Nivel.NENHUM and concedido >= pedido
    if exige_auditoria(acao, pedido):
        repositorio.inserir_auditoria(tx, pessoa_id, acao.value, alvo, objeto_id, permitido)
    return Decisao(permitido)


def participa_do_canal_da_equipe(
    tx: Connection,
    pessoa_id: uuid.UUID,
    loja_id: uuid.UUID,
    *,
    relacoes: Iterable[RelacaoDaAgencia] = (),
) -> bool:
    """Participação derivada dos crachás vigentes que cobrem a loja; nunca gravada (ADR-47)."""
    hierarquia = _hierarquia(tx, Escopo.loja(loja_id))
    if hierarquia is None:
        return False
    alvo = Escopo.loja(loja_id)
    return participa_da_equipe(
        c.papel for c in _crachas(tx, pessoa_id, relacoes) if cobre(c.escopo, alvo, hierarquia)
    )


def criar_titular_da_conta(tx: Connection, pessoa_id: uuid.UUID) -> uuid.UUID:
    """Primeiro titular da conta; só o provisionamento chama. Os demais vêm de `conceder_cracha`."""
    return repositorio.inserir_cracha(tx, pessoa_id, Papel.TITULAR, Escopo.conta())


def conceder_cracha(
    tx: Connection,
    concedente_id: uuid.UUID,
    pessoa_id: uuid.UUID,
    papel: Papel,
    escopo: Escopo,
) -> uuid.UUID:
    """Concede crachá de gerente, atendente ou bot; só quem gere crachás no escopo concede.

    Titular não se concede (não delegável). Sem crachá do concedente que cubra o escopo, ou com
    escopo que não existe na conta, levanta `PermissionError` sem gravar. Conceder e revogar na
    mesma conta se serializam até o fim da transação.
    """
    papel = Papel(papel)
    if papel is Papel.TITULAR:
        raise PermissionError("titular não é delegável")
    repositorio.titulares_vigentes(tx)  # trava antes de conferir: a permissão lida é a vigente
    if not pode(tx, concedente_id, Acao.GERIR_CRACHAS, escopo):
        raise PermissionError("sem crachá para conceder neste escopo")
    novo = repositorio.inserir_cracha(tx, pessoa_id, papel, escopo)
    repositorio.inserir_auditoria(tx, concedente_id, Acao.GERIR_CRACHAS.value, escopo, novo, True)
    return novo


class UltimoTitular(PermissionError):
    """A revogação deixaria a conta sem titular vigente."""


def revogar_cracha(tx: Connection, concedente_id: uuid.UUID, cracha_id: uuid.UUID) -> bool:
    """Revoga o crachá na hora (ADR-47); só o titular revoga. Devolve se havia crachá vigente.

    A remoção do acesso materializado fora do core é da Plataforma (ADR-56) e não está aqui.
    """
    # Primeiro trava os titulares, depois confere a permissão e o estado: quem perdeu o crachá
    # enquanto esperava não revoga, e revogação repetida não levanta.
    titulares = repositorio.titulares_vigentes(tx)
    if not pode(tx, concedente_id, Acao.GERIR_CRACHAS, Escopo.conta()):
        raise PermissionError("só o titular revoga crachás")
    if titulares <= 1 and repositorio.e_titular_vigente(tx, cracha_id):
        raise UltimoTitular("a conta não pode ficar sem titular")
    revogado = repositorio.revogar_cracha(tx, cracha_id)
    if revogado:
        repositorio.inserir_auditoria(
            tx, concedente_id, Acao.GERIR_CRACHAS.value, Escopo.conta(), cracha_id, True
        )
    return revogado


@dataclass(frozen=True)
class Campo:
    """Campo candidato ao contexto do bot, com a classe de dado declarada (ADR-37)."""

    nome: str
    classe: ClasseDeDado
    valor: object


# Valor que não esconde outro campo dentro dele. Texto livre continua dependendo da classe.
_ESCALARES = (str, int, float, Decimal, date, uuid.UUID, type(None))


def _sem_pessoais(campos: Sequence[Campo]) -> dict[str, object]:
    """Campos de classe não pessoal, só com valor escalar: um dicionário, lista ou modelo levaria
    dado pessoal aninhado sob uma classe inocente (#134, B3)."""
    saida: dict[str, object] = {}
    for campo in campos:
        if campo.classe in CLASSES_PESSOAIS:
            continue
        if not isinstance(campo.valor, _ESCALARES):
            raise TypeError(f"campo {campo.nome}: sem dados pessoais só aceita valor escalar")
        saida[campo.nome] = campo.valor
    return saida


def contexto_do_bot(
    tx: Connection,
    bot_id: uuid.UUID,
    loja_id: uuid.UUID,
    candidatos: Mapping[Acao, Sequence[Campo]],
) -> dict[Acao, dict[str, object]]:
    """Contexto do modelo montado pelo mesmo ponto de decisão (ADR-21).

    Para cada área candidata: sem nível sobre a loja, a área some; `AGREGADO` não entrega campo
    de linha; `SEM_PESSOAIS` tira as classes pessoal e sensível e levanta `TypeError` se um campo
    que sobra não for escalar; `COMPLETO` entrega tudo. Campo que o modelo não pode ver nunca chega
    a ele.
    """
    alvo = Escopo.loja(loja_id)
    hierarquia = _hierarquia(tx, alvo)
    saida: dict[Acao, dict[str, object]] = {}
    if hierarquia is None:
        return saida
    crachas = repositorio.crachas_vigentes(tx, bot_id)
    for acao, campos in candidatos.items():
        # Só crachá de bot conta: gerente ou titular da mesma identidade não amplia o modelo.
        nivel = _nivel(crachas, Acao(acao), alvo, hierarquia, so_papel=Papel.BOT)
        if nivel is Nivel.NENHUM:
            continue
        if nivel is Nivel.AGREGADO:
            saida[acao] = {}
        elif nivel is Nivel.SEM_PESSOAIS:
            saida[acao] = _sem_pessoais(campos)
        else:
            saida[acao] = {c.nome: c.valor for c in campos}
    return saida
