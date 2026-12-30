"""SQL de `pagamentos`. Recebe a transação de quem chama; nunca confirma nem desfaz (ADR-82).

Toda consulta filtra pela conta da sessão além da RLS. Quem muda a cobrança já travou o pedido.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Row, text

from core.pagamentos.dominio.modelos import DestinoDaCobranca, MotivoDaExcecao

_COBRANCA = "core.pagamentos_cobranca"
_ESTORNO = "core.pagamentos_estorno"
_EXCECAO = "core.pagamentos_excecao"
_ESQUECIDA = "core.pagamentos_esquecida"
_CONFERENCIA = "core.pagamentos_conferencia"
_RESTAURACAO = "core.pagamentos_restauracao"


def _um(tx: Connection, sql: str, **valores: object) -> Row[Any] | None:
    return tx.execute(text(sql), valores).one_or_none()


def _varios(tx: Connection, sql: str, **valores: object) -> Sequence[Row[Any]]:
    return tx.execute(text(sql), valores).all()


def _inserir(tx: Connection, tabela: str, valores: dict[str, object], conflito: str = "") -> bool:
    """Os nomes de coluna são sempre literais do código."""
    nomes = ", ".join(valores)
    marcas = ", ".join(f":{nome}" for nome in valores)
    sql = f"INSERT INTO {tabela} ({nomes}) VALUES ({marcas}) {conflito} RETURNING 1"
    return tx.execute(text(sql), valores).first() is not None


def _mudar(tx: Connection, tabela: str, conta: str, id_: UUID, valores: dict[str, object]) -> None:
    campos = ", ".join(f"{nome} = :{nome}" for nome in valores)
    tx.execute(
        text(f"UPDATE {tabela} SET {campos} WHERE tenant_id = :conta_ AND id = :id_"),
        {**valores, "conta_": conta, "id_": id_},
    )


def _marcar_alerta(tx: Connection, tabela: str, conta: str, id_: UUID, motivo: str) -> bool:
    return (
        tx.execute(
            text(
                f"UPDATE {tabela} SET alertas = array_append(alertas, :m) "
                "WHERE tenant_id = :t AND id = :i AND NOT :m = ANY(alertas) RETURNING 1"
            ),
            {"t": conta, "i": id_, "m": motivo},
        ).first()
        is not None
    )


# --- Cobrança ------------------------------------------------------------------------------------


def inserir_cobranca(tx: Connection, valores: dict[str, object]) -> None:
    _inserir(tx, _COBRANCA, valores)


def ler_cobranca(tx: Connection, conta: str, id_: UUID, *, travar: bool = False) -> Row[Any] | None:
    fim = " FOR UPDATE" if travar else ""
    return _um(
        tx, f"SELECT * FROM {_COBRANCA} WHERE tenant_id = :t AND id = :i{fim}", t=conta, i=id_
    )


def cobrancas_do_pedido(
    tx: Connection, conta: str, pedido: str, *, travar: bool = False
) -> Sequence[Row[Any]]:
    """Da primeira à última."""
    fim = " FOR UPDATE" if travar else ""
    return _varios(
        tx,
        f"SELECT * FROM {_COBRANCA} WHERE tenant_id = :t AND pedido_id = :p "
        f"ORDER BY revisao, tentativa{fim}",
        t=conta,
        p=pedido,
    )


def listar_acompanhadas(
    tx: Connection, conta: str, limite: int, apos: UUID | None
) -> Sequence[Row[Any]]:
    return _varios(
        tx,
        f"SELECT id FROM {_COBRANCA} WHERE tenant_id = :t AND acompanhar "
        "AND (CAST(:a AS uuid) IS NULL OR id > :a) ORDER BY id LIMIT :l",
        t=conta,
        a=apos,
        l=limite,
    )


def mudar_cobranca(tx: Connection, conta: str, id_: UUID, **valores: object) -> None:
    _mudar(tx, _COBRANCA, conta, id_, valores)


def encerrar_pedido(tx: Connection, conta: str, pedido: str, agora: datetime) -> None:
    """O pedido acabou: toda cobrança dele volta à fila, para fechar ou procurar pagamento."""
    tx.execute(
        text(
            f"UPDATE {_COBRANCA} SET pedido_encerrado = true, acompanhar = true, proxima_em = :a, "
            "releituras = releituras + 1 "
            "WHERE tenant_id = :t AND pedido_id = :p"
        ),
        {"t": conta, "p": pedido, "a": agora},
    )


def reler_ja(tx: Connection, conta: str, ids: Iterable[UUID], agora: datetime) -> None:
    """Vale também com uma chamada em voo: quem a conclui vê que `releituras` subiu."""
    tx.execute(
        text(
            f"UPDATE {_COBRANCA} SET acompanhar = true, releituras = releituras + 1, "
            "proxima_em = least(proxima_em, :a) "
            "WHERE tenant_id = :t AND id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"t": conta, "ids": list(ids), "a": agora},
    )


def achar_no_provedor(
    tx: Connection,
    conta: str,
    destino: tuple[str, str],
    *,
    externo: str | None,
    chave: str | None,
) -> Row[Any] | None:
    """Pela nossa chave ou, sem ela, pelo id do provedor."""
    return _um(
        tx,
        f"SELECT * FROM {_COBRANCA} WHERE tenant_id = :t AND provedor = :p AND recebedor = :r "
        "AND (chave = :c OR id_externo = :e) ORDER BY (chave = :c) DESC NULLS LAST LIMIT 1",
        t=conta,
        p=destino[0],
        r=destino[1],
        c=chave,
        e=externo,
    )


def nascidas_no_periodo(
    tx: Connection, conta: str, destino: tuple[str, str], desde: datetime, ate: datetime
) -> Sequence[Row[Any]]:
    """Só as que, com certeza, o provedor criou dentro do período."""
    return _varios(
        tx,
        f"SELECT * FROM {_COBRANCA} WHERE tenant_id = :t AND provedor = :p AND recebedor = :r "
        "AND enviada_em >= :d AND nascida_em < :a ORDER BY id",
        t=conta,
        p=destino[0],
        r=destino[1],
        d=desde,
        a=ate,
    )


def marcar_alerta(tx: Connection, conta: str, id_: UUID, motivo: str) -> bool:
    """`False`: este alerta já saiu, mesmo que já entregue."""
    return _marcar_alerta(tx, _COBRANCA, conta, id_, motivo)


def soltar_alertas(tx: Connection, conta: str, id_: UUID, motivos: Iterable[str]) -> None:
    """O provedor respondeu: outra sequência de falhas é outro alerta."""
    tx.execute(
        text(
            f"UPDATE {_COBRANCA} SET alertas = "
            "ARRAY(SELECT x FROM unnest(alertas) x WHERE NOT x = ANY(CAST(:m AS text[]))) "
            "WHERE tenant_id = :t AND id = :i AND alertas && CAST(:m AS text[])"
        ),
        {"t": conta, "i": id_, "m": list(motivos)},
    )


def destinos(tx: Connection, conta: str) -> Sequence[Row[Any]]:
    return _varios(
        tx,
        f"SELECT DISTINCT provedor, recebedor, empresa_id FROM {_COBRANCA} WHERE tenant_id = :t "
        "ORDER BY 1, 2, 3",
        t=conta,
    )


# --- Estorno -------------------------------------------------------------------------------------


def inserir_estorno(tx: Connection, valores: dict[str, object]) -> bool:
    return _inserir(tx, _ESTORNO, valores, "ON CONFLICT (tenant_id, cobranca_id) DO NOTHING")


def ler_estorno(tx: Connection, conta: str, id_: UUID, *, travar: bool = False) -> Row[Any] | None:
    fim = " FOR UPDATE" if travar else ""
    return _um(
        tx, f"SELECT * FROM {_ESTORNO} WHERE tenant_id = :t AND id = :i{fim}", t=conta, i=id_
    )


def estorno_da_cobranca(tx: Connection, conta: str, cobranca: UUID) -> Row[Any] | None:
    return _um(
        tx,
        f"SELECT * FROM {_ESTORNO} WHERE tenant_id = :t AND cobranca_id = :c",
        t=conta,
        c=cobranca,
    )


def listar_estornos_abertos(
    tx: Connection, conta: str, limite: int, apos: UUID | None
) -> Sequence[Row[Any]]:
    return _varios(
        tx,
        f"SELECT id FROM {_ESTORNO} WHERE tenant_id = :t "
        "AND situacao IN ('pendente', 'incerta', 'solicitada') "
        "AND (CAST(:a AS uuid) IS NULL OR id > :a) ORDER BY id LIMIT :l",
        t=conta,
        a=apos,
        l=limite,
    )


def mudar_estorno(tx: Connection, conta: str, id_: UUID, **valores: object) -> None:
    _mudar(tx, _ESTORNO, conta, id_, valores)


def marcar_alerta_do_estorno(tx: Connection, conta: str, id_: UUID, motivo: str) -> bool:
    return _marcar_alerta(tx, _ESTORNO, conta, id_, motivo)


# --- Exceção -------------------------------------------------------------------------------------


def inserir_excecao(tx: Connection, valores: dict[str, object]) -> bool:
    return _inserir(
        tx,
        _EXCECAO,
        valores,
        "ON CONFLICT (tenant_id, motivo, provedor, recebedor, objeto) "
        "WHERE resolvida_em IS NULL DO NOTHING",
    )


def fato_ja_resolvido(
    tx: Connection, conta: str, motivo: str, destino: tuple[str, str], objeto: str, fato: str
) -> bool:
    """Uma pessoa já resolveu este caso vendo exatamente isto."""
    return (
        _um(
            tx,
            f"SELECT 1 FROM {_EXCECAO} WHERE tenant_id = :t AND motivo = :m AND provedor = :p "
            "AND recebedor = :r AND objeto = :o AND visto = :v AND resolvida_em IS NOT NULL "
            "LIMIT 1",
            t=conta,
            m=motivo,
            p=destino[0],
            r=destino[1],
            o=objeto,
            v=fato,
        )
        is not None
    )


def mudar_fato(
    tx: Connection, conta: str, motivo: str, destino: tuple[str, str], objeto: str, fato: str
) -> UUID | None:
    """O id da exceção aberta, se o fato dela mudou agora."""
    linha = _um(
        tx,
        f"UPDATE {_EXCECAO} SET visto = :v WHERE tenant_id = :t AND motivo = :m "
        "AND provedor = :p AND recebedor = :r AND objeto = :o AND resolvida_em IS NULL "
        "AND visto IS DISTINCT FROM :v RETURNING id",
        t=conta,
        m=motivo,
        p=destino[0],
        r=destino[1],
        o=objeto,
        v=fato,
    )
    return None if linha is None else linha.id


def prender_a_restauracao(
    tx: Connection, conta: str, motivo: str, destino: tuple[str, str], objeto: str, id_: UUID
) -> None:
    """Exceção que já estava aberta quando a restauração a achou de novo."""
    tx.execute(
        text(
            f"UPDATE {_EXCECAO} SET restauracao_id = :i WHERE tenant_id = :t AND motivo = :m "
            "AND provedor = :p AND recebedor = :r AND objeto = :o AND resolvida_em IS NULL"
        ),
        {"t": conta, "m": motivo, "p": destino[0], "r": destino[1], "o": objeto, "i": id_},
    )


def ler_excecao(tx: Connection, conta: str, id_: UUID, *, travar: bool = False) -> Row[Any] | None:
    fim = " FOR UPDATE" if travar else ""
    return _um(
        tx, f"SELECT * FROM {_EXCECAO} WHERE tenant_id = :t AND id = :i{fim}", t=conta, i=id_
    )


def excecoes_abertas(
    tx: Connection, conta: str, limite: int, apos: UUID | None
) -> Sequence[Row[Any]]:
    return _varios(
        tx,
        f"SELECT * FROM {_EXCECAO} WHERE tenant_id = :t AND resolvida_em IS NULL "
        "AND (CAST(:a AS uuid) IS NULL OR id > :a) ORDER BY id LIMIT :l",
        t=conta,
        a=apos,
        l=limite,
    )


def excecoes_da_cobranca(tx: Connection, conta: str, cobranca: UUID) -> set[MotivoDaExcecao]:
    linhas = _varios(
        tx,
        f"SELECT motivo FROM {_EXCECAO} WHERE tenant_id = :t AND cobranca_id = :c "
        "AND resolvida_em IS NULL",
        t=conta,
        c=cobranca,
    )
    return {MotivoDaExcecao(linha.motivo) for linha in linhas}


def assumir_excecao(tx: Connection, conta: str, id_: UUID, pessoa: str) -> bool:
    return (
        _um(
            tx,
            f"UPDATE {_EXCECAO} SET responsavel = :r WHERE tenant_id = :t AND id = :i "
            "AND resolvida_em IS NULL RETURNING 1",
            t=conta,
            i=id_,
            r=pessoa,
        )
        is not None
    )


def resolver_excecao(
    tx: Connection, conta: str, id_: UUID, *, por: str, decisao: str, agora: datetime
) -> None:
    _mudar(
        tx,
        _EXCECAO,
        conta,
        id_,
        {"resolvida_em": agora, "resolvida_por": por, "decisao": decisao},
    )


def resolver_da_cobranca(
    tx: Connection,
    conta: str,
    cobranca: UUID,
    motivos: Iterable[MotivoDaExcecao],
    *,
    por: str,
    decisao: str,
    agora: datetime,
) -> int:
    return tx.execute(
        text(
            f"UPDATE {_EXCECAO} SET resolvida_em = :a, resolvida_por = :p, decisao = :d "
            "WHERE tenant_id = :t AND cobranca_id = :c AND resolvida_em IS NULL "
            "AND motivo = ANY(CAST(:m AS text[]))"
        ),
        {
            "t": conta,
            "c": cobranca,
            "m": [m.value for m in motivos],
            "a": agora,
            "p": por,
            "d": decisao,
        },
    ).rowcount


def vencer_excecoes(tx: Connection, conta: str, agora: datetime, limite: int) -> list[UUID]:
    """Marca as que passaram do prazo, ou que não têm prazo publicado, uma vez cada."""
    linhas = _varios(
        tx,
        f"UPDATE {_EXCECAO} SET atraso_alertado = true WHERE tenant_id = :t AND id IN ("
        f"SELECT id FROM {_EXCECAO} WHERE tenant_id = :t AND resolvida_em IS NULL "
        "AND NOT atraso_alertado AND (prazo IS NULL OR prazo <= :a) "
        "ORDER BY id LIMIT :l FOR UPDATE SKIP LOCKED) RETURNING id",
        t=conta,
        a=agora,
        l=limite,
    )
    return [linha.id for linha in linhas]


# --- Cobrança que só o provedor conhece ----------------------------------------------------------


def guardar_esquecida(tx: Connection, valores: dict[str, object]) -> None:
    """A que já era conhecida volta a ser lida agora.

    `vale` só cai na leitura dela: a lista que a trouxe pode ser mais velha do que o pagamento.
    """
    _inserir(
        tx,
        _ESQUECIDA,
        valores,
        "ON CONFLICT (tenant_id, provedor, recebedor, id_externo) DO UPDATE "
        "SET chave = coalesce(excluded.chave, pagamentos_esquecida.chave), "
        "vale = pagamentos_esquecida.vale OR excluded.vale, "
        "acompanhar = true, versao = pagamentos_esquecida.versao + 1, "
        "proxima_em = least(pagamentos_esquecida.proxima_em, excluded.proxima_em)",
    )


def ler_esquecida(tx: Connection, conta: str, id_: UUID) -> Row[Any] | None:
    return _um(
        tx,
        f"SELECT * FROM {_ESQUECIDA} WHERE tenant_id = :t AND id = :i FOR UPDATE",
        t=conta,
        i=id_,
    )


def mudar_esquecida(tx: Connection, conta: str, id_: UUID, **valores: object) -> None:
    _mudar(tx, _ESQUECIDA, conta, id_, valores)


def listar_esquecidas(
    tx: Connection, conta: str, limite: int, apos: UUID | None
) -> Sequence[Row[Any]]:
    return _varios(
        tx,
        f"SELECT id FROM {_ESQUECIDA} WHERE tenant_id = :t AND acompanhar "
        "AND (CAST(:a AS uuid) IS NULL OR id > :a) ORDER BY id LIMIT :l",
        t=conta,
        a=apos,
        l=limite,
    )


def esquecidas_com_chave(tx: Connection, conta: str, chaves: Iterable[str]) -> Sequence[Row[Any]]:
    """Em qualquer provedor e recebedor: a empresa pode ter trocado depois."""
    return _varios(
        tx,
        f"SELECT * FROM {_ESQUECIDA} WHERE tenant_id = :t "
        "AND chave = ANY(CAST(:c AS text[])) ORDER BY id",
        t=conta,
        c=list(chaves),
    )


def reler_esquecida(
    tx: Connection, conta: str, destino: tuple[str, str], externo: str, agora: datetime
) -> bool:
    return (
        _um(
            tx,
            f"UPDATE {_ESQUECIDA} SET acompanhar = true, versao = versao + 1, "
            "proxima_em = least(proxima_em, :a) "
            "WHERE tenant_id = :t AND provedor = :p AND recebedor = :r AND id_externo = :e "
            "RETURNING 1",
            t=conta,
            p=destino[0],
            r=destino[1],
            e=externo,
            a=agora,
        )
        is not None
    )


# --- Conferência e restauração -------------------------------------------------------------------


def inserir_conferencia(
    tx: Connection,
    conta: str,
    id_: UUID,
    destino: DestinoDaCobranca,
    desde: datetime,
    ate: datetime,
    restauracao: UUID | None,
) -> None:
    _inserir(
        tx,
        _CONFERENCIA,
        {
            "tenant_id": conta,
            "id": id_,
            "provedor": destino.provedor,
            "recebedor": destino.recebedor,
            "empresa_id": UUID(destino.empresa.id),
            "restauracao_id": restauracao,
            "desde": desde,
            "ate": ate,
        },
    )


def ler_conferencia(tx: Connection, conta: str, id_: UUID) -> Row[Any] | None:
    return _um(
        tx,
        f"SELECT * FROM {_CONFERENCIA} WHERE tenant_id = :t AND id = :i FOR UPDATE",
        t=conta,
        i=id_,
    )


def concluir_conferencia(
    tx: Connection, conta: str, id_: UUID, *, ate: datetime, agora: datetime, provada: bool
) -> None:
    _mudar(
        tx,
        _CONFERENCIA,
        conta,
        id_,
        {"ate": ate, "concluida_em": agora, "provada": provada},
    )


def conferido_ate(tx: Connection, conta: str, provedor: str, recebedor: str) -> datetime | None:
    linha = _um(
        tx,
        f"SELECT max(ate) AS ate FROM {_CONFERENCIA} WHERE tenant_id = :t AND provedor = :p "
        "AND recebedor = :r AND concluida_em IS NOT NULL",
        t=conta,
        p=provedor,
        r=recebedor,
    )
    return None if linha is None else linha.ate


def conferencias_por_ler(tx: Connection, conta: str, restauracao: UUID) -> Sequence[Row[Any]]:
    return _varios(
        tx,
        f"SELECT * FROM {_CONFERENCIA} WHERE tenant_id = :t AND restauracao_id = :r "
        "AND concluida_em IS NULL ORDER BY id",
        t=conta,
        r=restauracao,
    )


def iniciar_restauracao(
    tx: Connection, conta: str, restauracao: UUID, desde: datetime, agora: datetime
) -> None:
    """Põe em dúvida tudo o que ainda anda e solta as chamadas do processo antigo."""
    _inserir(
        tx,
        _RESTAURACAO,
        {
            "tenant_id": conta,
            "restauracao_id": restauracao,
            "desde": desde,
            "iniciada_em": agora,
        },
    )
    valores = {"t": conta, "a": agora}
    tx.execute(
        text(
            f"UPDATE {_COBRANCA} SET da_restauracao = true, proxima_em = :a, admissao_id = NULL, "
            "admissao_modo = NULL, admissao_ate = NULL WHERE tenant_id = :t AND acompanhar"
        ),
        valores,
    )
    tx.execute(
        text(
            f"UPDATE {_ESTORNO} SET da_restauracao = true, admissao_id = NULL, "
            "admissao_modo = NULL, admissao_ate = NULL WHERE tenant_id = :t "
            "AND situacao IN ('pendente', 'incerta', 'solicitada')"
        ),
        {"t": conta},
    )


def restauracoes_em_aberto(tx: Connection, conta: str) -> Sequence[Row[Any]]:
    """O `desde` das que não acabaram ou não têm os recebedores confirmados, com os destinos.

    Trava as restaurações.

    A que não tem destino nenhum também vem, com o destino nulo: o período dela vale igual.
    """
    return _varios(
        tx,
        f"SELECT r.desde, c.provedor, c.recebedor, c.empresa_id FROM {_RESTAURACAO} r "
        f"LEFT JOIN {_CONFERENCIA} c ON c.tenant_id = r.tenant_id "
        "AND c.restauracao_id = r.restauracao_id WHERE r.tenant_id = :t "
        "AND (r.concluida_em IS NULL OR r.recebedores_confirmados_em IS NULL) "
        "AND r.substituida_por IS NULL "
        "ORDER BY c.provedor, c.recebedor, c.id FOR UPDATE OF r",
        t=conta,
    )


def substituir_restauracoes(tx: Connection, conta: str, nova: UUID) -> None:
    """As que não acabaram param de contar: a dúvida delas passou inteira para `nova`.

    Os casos que ninguém resolveu vão junto, porque a lista nova pode não mostrar o item de novo.
    """
    tx.execute(
        text(
            f"UPDATE {_EXCECAO} SET restauracao_id = :n WHERE tenant_id = :t "
            "AND resolvida_em IS NULL AND restauracao_id IN ("
            f"SELECT restauracao_id FROM {_RESTAURACAO} WHERE tenant_id = :t "
            "AND restauracao_id <> :n AND concluida_em IS NULL AND substituida_por IS NULL)"
        ),
        {"t": conta, "n": nova},
    )
    tx.execute(
        text(
            f"UPDATE {_RESTAURACAO} SET substituida_por = :n WHERE tenant_id = :t "
            "AND restauracao_id <> :n AND concluida_em IS NULL AND substituida_por IS NULL"
        ),
        {"t": conta, "n": nova},
    )


def restauracao(tx: Connection, conta: str, id_: UUID) -> Row[Any] | None:
    return _um(
        tx,
        f"SELECT * FROM {_RESTAURACAO} WHERE tenant_id = :t AND restauracao_id = :i FOR UPDATE",
        t=conta,
        i=id_,
    )


def restauracao_concluida(tx: Connection, conta: str, id_: UUID) -> bool:
    return (
        _um(
            tx,
            f"SELECT 1 FROM {_RESTAURACAO} WHERE tenant_id = :t AND restauracao_id = :i "
            "AND concluida_em IS NOT NULL",
            t=conta,
            i=id_,
        )
        is not None
    )


def restaurada_desde(tx: Connection, conta: str, inicio: datetime) -> bool:
    """Alguma restauração desta conta foi liberada depois de `inicio`, ou ainda está em curso."""
    return (
        _um(
            tx,
            f"SELECT 1 FROM {_RESTAURACAO} WHERE tenant_id = :t "
            "AND substituida_por IS NULL "
            "AND (concluida_em IS NULL OR concluida_em >= :d) LIMIT 1",
            t=conta,
            d=inicio,
        )
        is not None
    )


def restaurada_sem_prova_desde(
    tx: Connection, conta: str, destino: tuple[str, str], inicio: datetime
) -> bool:
    """Como `restaurada_desde`, e a lista deste destino não provou o que existe lá."""
    return (
        _um(
            tx,
            f"SELECT 1 FROM {_RESTAURACAO} r WHERE r.tenant_id = :t "
            "AND r.substituida_por IS NULL "
            "AND (r.concluida_em IS NULL OR r.concluida_em >= :d) AND NOT EXISTS ("
            f"SELECT 1 FROM {_CONFERENCIA} c WHERE c.tenant_id = :t "
            "AND c.restauracao_id = r.restauracao_id AND c.provedor = :p AND c.recebedor = :r "
            "AND c.provada) LIMIT 1",
            t=conta,
            d=inicio,
            p=destino[0],
            r=destino[1],
        )
        is not None
    )


def outro_destino_sem_prova_desde(
    tx: Connection, conta: str, destino: tuple[str, str], inicio: datetime
) -> bool:
    """Como `restaurada_desde`, e a lista de algum outro destino dela não provou o que tem lá."""
    return (
        _um(
            tx,
            f"SELECT 1 FROM {_RESTAURACAO} r JOIN {_CONFERENCIA} c "
            "ON c.tenant_id = r.tenant_id AND c.restauracao_id = r.restauracao_id "
            "WHERE r.tenant_id = :t AND r.substituida_por IS NULL "
            "AND (r.concluida_em IS NULL OR r.concluida_em >= :d) "
            "AND (c.provedor, c.recebedor) <> (:p, :r) AND NOT c.provada LIMIT 1",
            t=conta,
            d=inicio,
            p=destino[0],
            r=destino[1],
        )
        is not None
    )


def recebedores_por_confirmar(tx: Connection, conta: str) -> bool:
    """Alguma restauração que vale ainda não teve a lista de recebedores confirmada."""
    return (
        _um(
            tx,
            f"SELECT 1 FROM {_RESTAURACAO} WHERE tenant_id = :t AND substituida_por IS NULL "
            "AND recebedores_confirmados_em IS NULL LIMIT 1",
            t=conta,
        )
        is not None
    )


def destinos_por_confirmar(tx: Connection, conta: str) -> Sequence[Row[Any]]:
    """Como `restauracoes_em_aberto`, das que esperam a confirmação, mesmo já concluídas."""
    return _varios(
        tx,
        "SELECT r.restauracao_id, r.desde, c.provedor, c.recebedor, c.empresa_id "
        f"FROM {_RESTAURACAO} r LEFT JOIN {_CONFERENCIA} c ON c.tenant_id = r.tenant_id "
        "AND c.restauracao_id = r.restauracao_id WHERE r.tenant_id = :t "
        "AND r.substituida_por IS NULL AND r.recebedores_confirmados_em IS NULL "
        "ORDER BY c.provedor, c.recebedor, c.id FOR UPDATE OF r",
        t=conta,
    )


def confirmar_recebedores(
    tx: Connection, conta: str, ids: Iterable[UUID], pessoa: str, agora: datetime
) -> None:
    """Só as que a pessoa viu: uma iniciada depois continua por confirmar."""
    for id_ in ids:
        tx.execute(
            text(
                f"UPDATE {_RESTAURACAO} SET recebedores_confirmados_em = :a, "
                "recebedores_confirmados_por = :p WHERE tenant_id = :t AND restauracao_id = :i "
                "AND substituida_por IS NULL AND recebedores_confirmados_em IS NULL"
            ),
            {"t": conta, "i": id_, "a": agora, "p": pessoa},
        )


def concluir_restauracao(tx: Connection, conta: str, id_: UUID, agora: datetime) -> None:
    tx.execute(
        text(
            f"UPDATE {_RESTAURACAO} SET concluida_em = :a "
            "WHERE tenant_id = :t AND restauracao_id = :i"
        ),
        {"t": conta, "i": id_, "a": agora},
    )


def pendentes_da_restauracao(tx: Connection, conta: str, id_: UUID) -> tuple[int, int, int]:
    """Listas por ler, cobranças e devoluções por reler, e exceções que uma pessoa não resolveu."""
    linha = _um(
        tx,
        f"SELECT (SELECT count(*) FROM {_CONFERENCIA} WHERE tenant_id = :t "
        "AND restauracao_id = :i AND concluida_em IS NULL) AS listas, "
        f"(SELECT count(*) FROM {_COBRANCA} WHERE tenant_id = :t AND da_restauracao) + "
        f"(SELECT count(*) FROM {_ESTORNO} WHERE tenant_id = :t AND da_restauracao) AS leituras, "
        f"(SELECT count(*) FROM {_EXCECAO} WHERE tenant_id = :t AND restauracao_id = :i "
        "AND resolvida_em IS NULL) AS excecoes",
        t=conta,
        i=id_,
    )
    assert linha is not None
    return int(linha.listas), int(linha.leituras), int(linha.excecoes)
