"""SQL da entrada por leitura (C0.20). Recebe a transação de quem chama; nunca confirma nem desfaz
(ADR-82).

Tabelas em `migrations/core/202612221000_claude_entrada_leitura.sql` (e `reler_desde`, em
`202612221300_claude_entrada_releitura.sql`, e `sinal_do_atendente_cifrado`, em
`202612232200_claude_entrada_atendente.sql`): `core.entrada_varredura` (uma
linha por canal) e `core.entrada_leitura` (uma por conversa). Id de mensagem só entra
cifrado. O `tenant_id` gravado é sempre a conta da transação (lida por quem chama com
`conta_da_transacao`).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, RowMapping, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.types import Text

from core.base.api import ChaveDaConta, CifraIlegivel, cifrar, decifrar, novo_id

_SEPARADOR = b"\x1f"
_ESTADO = (
    "id, conversa, devida_em, falhas, espera_alertada, ultima_vista_cifrada, reler_desde, "
    "sinal_do_atendente_cifrado"
)


def hora_do_banco(tx: Connection) -> datetime:
    """O relógio que grava `admitido_em`, um só para todos os processos."""
    valor = tx.execute(text("SELECT clock_timestamp()")).scalar_one()
    if not isinstance(valor, datetime):
        raise TypeError("o banco precisa devolver data com fuso")
    return valor


# -- varredura (uma linha por canal) ----------------------------------------------------------


def garantir_varredura(tx: Connection, conta: str, canal_id: str, agora: datetime) -> RowMapping:
    """`partida`, `marca` e `rodada` do canal; na primeira vez, grava `agora` como partida."""
    chaves = {"t": conta, "c": canal_id}
    tx.execute(
        text(
            "INSERT INTO core.entrada_varredura (tenant_id, id, canal_id, partida, marca) "
            "VALUES (:t, :i, :c, :a, :a) ON CONFLICT (tenant_id, canal_id) DO NOTHING"
        ),
        {**chaves, "i": novo_id(), "a": agora},
    )
    return (
        tx.execute(
            text(
                "SELECT partida, marca, rodada FROM core.entrada_varredura "
                "WHERE tenant_id = :t AND canal_id = :c"
            ),
            chaves,
        )
        .mappings()
        .one()
    )


def fechar_rodada(
    tx: Connection,
    conta: str,
    canal_id: str,
    rodada: int,
    *,
    marca: datetime | None,
    completa_em: datetime | None,
) -> bool:
    """Fecha a rodada e avança a marca (nunca para trás); `False` se outra rodada fechou antes.

    Trava a linha do canal até o fim da transação: duas rodadas nunca gravam ao mesmo tempo."""
    resultado: Any = tx.execute(
        text(
            "UPDATE core.entrada_varredura SET rodada = rodada + 1, "
            "marca = GREATEST(marca, CAST(:m AS timestamptz)), "
            "completa_em = COALESCE(CAST(:k AS timestamptz), completa_em), "
            "parada_alertada_em = CASE WHEN CAST(:k AS timestamptz) IS NULL "
            "THEN parada_alertada_em END "
            "WHERE tenant_id = :t AND canal_id = :c AND rodada = :r"
        ),
        {"t": conta, "c": canal_id, "r": rodada, "m": marca, "k": completa_em},
    )
    return bool(resultado.rowcount)


def marcar_parada(
    tx: Connection,
    conta: str,
    canal_id: str,
    *,
    agora: datetime,
    completa_antes_de: datetime,
    alertada_ate: datetime,
) -> uuid.UUID | None:
    """O id da varredura, se ela está parada e o último alerta é antigo; anota o alerta novo."""
    valor = tx.execute(
        text(
            "UPDATE core.entrada_varredura SET parada_alertada_em = :a "
            "WHERE tenant_id = :t AND canal_id = :c AND COALESCE(completa_em, partida) < :p "
            "AND (parada_alertada_em IS NULL OR parada_alertada_em <= :s) RETURNING id"
        ),
        {"t": conta, "c": canal_id, "a": agora, "p": completa_antes_de, "s": alertada_ate},
    ).scalar_one_or_none()
    return None if valor is None else uuid.UUID(str(valor))


def marcar_relogio_adiantado(
    tx: Connection,
    conta: str,
    canal_id: str,
    *,
    agora: datetime,
    alertada_ate: datetime,
) -> uuid.UUID | None:
    """O id da varredura do canal, se o último alerta de relógio dele é antigo; anota o novo.

    Quando anota, trava a linha do canal: chame antes de travar conversa, como `fechar_rodada`."""
    valor = tx.execute(
        text(
            "UPDATE core.entrada_varredura SET relogio_alertado_em = :a "
            "WHERE tenant_id = :t AND canal_id = :c "
            "AND (relogio_alertado_em IS NULL OR relogio_alertado_em <= :s) RETURNING id"
        ),
        {"t": conta, "c": canal_id, "a": agora, "s": alertada_ate},
    ).scalar_one_or_none()
    return None if valor is None else uuid.UUID(str(valor))


# -- estado de cada conversa ------------------------------------------------------------------


def estados(
    tx: Connection, conta: str, canal_id: str, conversas: Sequence[str]
) -> dict[str, RowMapping]:
    """O estado das conversas que já têm linha, por id da conversa."""
    if not conversas:
        return {}
    linhas = tx.execute(
        text(
            f"SELECT {_ESTADO} FROM core.entrada_leitura "
            "WHERE tenant_id = :t AND canal_id = :c AND conversa = ANY(:x)"
        ).bindparams(bindparam("x", type_=ARRAY(Text))),
        {"t": conta, "c": canal_id, "x": list(conversas)},
    ).mappings()
    return {str(linha["conversa"]): linha for linha in linhas}


def devidas(
    tx: Connection,
    conta: str,
    canal_id: str,
    *,
    falhas: int,
    em_rodizio: bool,
    limite: int,
    fora: Sequence[str] = (),
) -> Sequence[RowMapping]:
    """Conversas que ainda precisam ser lidas, a que espera há mais tempo primeiro. `em_rodizio`: só
    as que já falharam `falhas` vezes seguidas, a tentada há mais tempo primeiro; senão, só as
    outras. As de `fora` saem antes do limite."""
    filtro, ordem = ("falhas >= :f", "tentada_em") if em_rodizio else ("falhas < :f", "devida_em")
    return (
        tx.execute(
            text(
                f"SELECT {_ESTADO} FROM core.entrada_leitura "
                "WHERE tenant_id = :t AND canal_id = :c AND devida_em IS NOT NULL "
                f"AND {filtro} AND conversa <> ALL(:x) ORDER BY {ordem}, id LIMIT :l"
            ).bindparams(bindparam("x", type_=ARRAY(Text))),
            {"t": conta, "c": canal_id, "f": falhas, "l": limite, "x": list(fora)},
        )
        .mappings()
        .all()
    )


def garantir_conversa(tx: Connection, conta: str, canal_id: str, conversa: str) -> uuid.UUID:
    """O id da linha da conversa, criada se não existe."""
    chaves = {"t": conta, "c": canal_id, "v": conversa}
    tx.execute(
        text(
            "INSERT INTO core.entrada_leitura (tenant_id, id, canal_id, conversa) "
            "VALUES (:t, :i, :c, :v) ON CONFLICT (tenant_id, canal_id, conversa) DO NOTHING"
        ),
        {**chaves, "i": novo_id()},
    )
    valor = tx.execute(
        text(
            "SELECT id FROM core.entrada_leitura "
            "WHERE tenant_id = :t AND canal_id = :c AND conversa = :v"
        ),
        chaves,
    ).scalar_one()
    return uuid.UUID(str(valor))


def travar_conversa(tx: Connection, conta: str, canal_id: str, conversa: str) -> uuid.UUID:
    """Como `garantir_conversa`, com a linha travada até o fim da transação."""
    ident = garantir_conversa(tx, conta, canal_id, conversa)
    tx.execute(
        text("SELECT 1 FROM core.entrada_leitura WHERE tenant_id = :t AND id = :i FOR UPDATE"),
        {"t": conta, "i": ident},
    )
    return ident


def anotar_vista(tx: Connection, conta: str, ident: uuid.UUID, vista: bytes) -> None:
    """Grava a última mensagem vista, já cifrada para esta linha. A conversa que espera releitura
    mantém a do turno, que é até onde a releitura volta."""
    tx.execute(
        text(
            "UPDATE core.entrada_leitura SET ultima_vista_cifrada = :u "
            "WHERE tenant_id = :t AND id = :i AND reler_desde IS NULL"
        ),
        {"t": conta, "i": ident, "u": vista},
    )


def anotar_sinal(
    tx: Connection,
    conta: str,
    ident: uuid.UUID,
    sinal: bytes,
    *,
    anterior: bytes | None,
    nao_vista_desde: datetime | None,
    humano_ate: datetime | None,
) -> bool:
    """Grava o último sinal do atendente, já cifrado para esta linha; `False` se outra leitura
    trocou o `anterior`. Cada cifrado é único, então a comparação dos bytes basta.

    `nao_vista_desde` é a espera que o provedor não mostra (`dominio.leitura.nao_vista_desde`). A
    que já estava anotada só continua se é de depois de tudo o que o humano escreveu
    (`humano_ate`); sem ele, no encerramento, ela acaba."""
    resultado: Any = tx.execute(
        text(
            "UPDATE core.entrada_leitura SET sinal_do_atendente_cifrado = :s, "
            "nao_vista_desde = LEAST(CAST(:n AS timestamptz), CASE WHEN nao_vista_desde > "
            "CAST(:h AS timestamptz) THEN nao_vista_desde END) "
            "WHERE tenant_id = :t AND id = :i "
            "AND sinal_do_atendente_cifrado IS NOT DISTINCT FROM CAST(:a AS bytea)"
        ),
        {
            "t": conta,
            "i": ident,
            "s": sinal,
            "a": anterior,
            "n": nao_vista_desde,
            "h": humano_ate,
        },
    )
    return bool(resultado.rowcount)


def sinal_mudou(
    tx: Connection, conta: str, canal_id: str, conversa: str, anterior: bytes | None
) -> bool:
    """`True` se outra leitura trocou o sinal depois do plano que viu `anterior`. Trava a linha da
    conversa até o fim da transação."""
    atual = tx.execute(
        text(
            "SELECT sinal_do_atendente_cifrado FROM core.entrada_leitura "
            "WHERE tenant_id = :t AND canal_id = :c AND conversa = :v FOR UPDATE"
        ),
        {"t": conta, "c": canal_id, "v": conversa},
    ).scalar_one_or_none()
    return (None if atual is None else bytes(atual)) != anterior


def vencer_nao_vistas(
    tx: Connection, conta: str, canal_id: str, antes_de: datetime
) -> list[uuid.UUID]:
    """As conversas do canal com mensagem de cliente que o atendente não viu, escrita antes de
    `antes_de`. Cada uma sai uma vez."""
    linhas = tx.execute(
        text(
            "UPDATE core.entrada_leitura SET nao_vista_desde = NULL "
            "WHERE tenant_id = :t AND canal_id = :c AND nao_vista_desde < :a RETURNING id"
        ),
        {"t": conta, "c": canal_id, "a": antes_de},
    ).scalars()
    return sorted(uuid.UUID(str(i)) for i in linhas)


def deixar_em_dia(tx: Connection, conta: str, canal_id: str, conversa: str) -> None:
    """As falhas da conversa zeram, e ela não está mais devida, salvo se espera uma releitura que
    esta leitura, começada antes, não cumpriu."""
    tx.execute(
        text(
            "UPDATE core.entrada_leitura SET falhas = 0, "
            "devida_em = CASE WHEN reler_desde IS NOT NULL THEN devida_em END "
            "WHERE tenant_id = :t AND canal_id = :c AND conversa = :v AND devida_em IS NOT NULL"
        ),
        {"t": conta, "c": canal_id, "v": conversa},
    )


def deixar_devidas(
    tx: Connection, conta: str, canal_id: str, conversas: Sequence[str], agora: datetime
) -> None:
    """As conversas não couberam na rodada: ficam para a próxima, sem perder o lugar na fila."""
    if not conversas:
        return
    tx.execute(
        text(
            "INSERT INTO core.entrada_leitura (tenant_id, id, canal_id, conversa, devida_em) "
            "VALUES (:t, :i, :c, :v, :a) ON CONFLICT (tenant_id, canal_id, conversa) DO UPDATE "
            "SET devida_em = COALESCE(entrada_leitura.devida_em, EXCLUDED.devida_em)"
        ),
        [{"t": conta, "i": novo_id(), "c": canal_id, "v": v, "a": agora} for v in conversas],
    )


def fixar_vista(tx: Connection, conta: str, ident: uuid.UUID, vista: bytes) -> None:
    """Guarda o que o turno viu: é até onde volta a releitura, se a resposta dele cair."""
    tx.execute(
        text(
            "UPDATE core.entrada_leitura SET vista_do_turno_cifrada = :v "
            "WHERE tenant_id = :t AND id = :i"
        ),
        {"t": conta, "i": ident, "v": vista},
    )


def exigir_releitura(tx: Connection, conta: str, ident: uuid.UUID) -> None:
    """A conversa fica devida e só volta a um turno depois de uma leitura planejada a partir daqui,
    que volta até o que o último turno viu."""
    tx.execute(
        text(
            "UPDATE core.entrada_leitura SET reler_desde = clock_timestamp(), "
            "devida_em = COALESCE(devida_em, clock_timestamp()), "
            "ultima_vista_cifrada = COALESCE(vista_do_turno_cifrada, ultima_vista_cifrada) "
            "WHERE tenant_id = :t AND id = :i"
        ),
        {"t": conta, "i": ident},
    )


def releitura_exigida(tx: Connection, conta: str, canal_id: str, conversa: str) -> datetime | None:
    """Desde quando a conversa espera uma releitura; `None` se não espera."""
    valor = tx.execute(
        text(
            "SELECT reler_desde FROM core.entrada_leitura WHERE tenant_id = :t "
            "AND canal_id = :c AND conversa = :v"
        ),
        {"t": conta, "c": canal_id, "v": conversa},
    ).scalar_one_or_none()
    return valor if isinstance(valor, datetime) else None


def cumprir_releitura(
    tx: Connection, conta: str, canal_id: str, conversa: str, exigida: datetime
) -> None:
    """Cumpre só a releitura `exigida`, a que a leitura viu no plano; a exigida depois segue de
    pé."""
    tx.execute(
        text(
            "UPDATE core.entrada_leitura SET reler_desde = NULL WHERE tenant_id = :t "
            "AND canal_id = :c AND conversa = :v AND reler_desde = :e"
        ),
        {"t": conta, "c": canal_id, "v": conversa, "e": exigida},
    )


def a_reler(tx: Connection, conta: str, limite: int) -> Sequence[RowMapping]:
    """`canal_id` e `conversa` das que esperam releitura e ainda não falharam desde então."""
    return (
        tx.execute(
            text(
                "SELECT canal_id, conversa FROM core.entrada_leitura WHERE tenant_id = :t "
                "AND reler_desde IS NOT NULL AND falhas = 0 ORDER BY reler_desde, id LIMIT :l"
            ),
            {"t": conta, "l": limite},
        )
        .mappings()
        .all()
    )


def anotar_falha(tx: Connection, conta: str, ident: uuid.UUID, agora: datetime) -> int:
    """Soma uma falha de leitura e deixa a conversa devida; devolve as falhas seguidas."""
    valor = tx.execute(
        text(
            "UPDATE core.entrada_leitura SET falhas = falhas + 1, tentada_em = :a, "
            "devida_em = COALESCE(devida_em, :a) WHERE tenant_id = :t AND id = :i RETURNING falhas"
        ),
        {"t": conta, "i": ident, "a": agora},
    ).scalar_one()
    return int(valor)


def anotar_colisao(
    tx: Connection, conta: str, ident: uuid.UUID, *, agora: datetime, alertada_ate: datetime
) -> bool:
    """`True` se a colisão desta conversa precisa de alerta agora (o anterior é antigo)."""
    resultado: Any = tx.execute(
        text(
            "UPDATE core.entrada_leitura SET colisao_em = :a WHERE tenant_id = :t AND id = :i "
            "AND (colisao_em IS NULL OR colisao_em <= :s)"
        ),
        {"t": conta, "i": ident, "a": agora, "s": alertada_ate},
    )
    return bool(resultado.rowcount)


def anotar_espera(tx: Connection, conta: str, ident: uuid.UUID, desde: datetime) -> bool:
    """`True` se esta espera (que começou em `desde`) ainda não tinha alerta."""
    resultado: Any = tx.execute(
        text(
            "UPDATE core.entrada_leitura SET espera_alertada = :d WHERE tenant_id = :t "
            "AND id = :i AND espera_alertada IS DISTINCT FROM :d"
        ),
        {"t": conta, "i": ident, "d": desde},
    )
    return bool(resultado.rowcount)


# -- ids de mensagem, cifrados -----------------------------------------------------------------


def _associado(ident: uuid.UUID, campo: bytes = b"ultima_vista") -> bytes:
    return _SEPARADOR.join((b"core.entrada_leitura", ident.bytes, campo))


def cifrar_vista(chave: ChaveDaConta, ident: uuid.UUID, id_mensagem: str) -> bytes:
    """Cifra o id da última mensagem vista para a linha `ident`."""
    return cifrar(chave, id_mensagem.encode(), associado=_associado(ident))


def abrir_vista(chave: ChaveDaConta, linha: RowMapping | None) -> str | None:
    """O id da última mensagem vista, ou `None` se a conversa nunca foi lida ou se o cifrado não
    abre (a leitura então volta até o ponto de partida, e a deduplicação absorve a repetição)."""
    return _abrir(chave, linha, "ultima_vista_cifrada", b"ultima_vista")


def cifrar_sinal(chave: ChaveDaConta, ident: uuid.UUID, marca: str) -> bytes:
    """Cifra a marca do último sinal do atendente para a linha `ident`."""
    return cifrar(chave, marca.encode(), associado=_associado(ident, b"sinal_do_atendente"))


def abrir_sinal(chave: ChaveDaConta, linha: RowMapping | None) -> str | None:
    """A marca do último sinal aplicado; `None` se não há ou se o cifrado não abre. Os registros já
    vistos continuam reconhecidos pela deduplicação (`core.entrada_evento`)."""
    return _abrir(chave, linha, "sinal_do_atendente_cifrado", b"sinal_do_atendente")


def _abrir(chave: ChaveDaConta, linha: RowMapping | None, coluna: str, campo: bytes) -> str | None:
    if linha is None or linha[coluna] is None:
        return None
    associado = _associado(uuid.UUID(str(linha["id"])), campo)
    try:
        return decifrar(chave, bytes(linha[coluna]), associado=associado).decode()
    except CifraIlegivel:
        return None
