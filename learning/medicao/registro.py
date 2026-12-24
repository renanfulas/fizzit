"""``RegistroDeFatos`` no Postgres, schema ``learning``. Contrato: medição v1.

Recebe o engine do ``bootstrap/``. Cada chamada é uma transação curta que aplica a conta com
``set_config(..., true)`` (o ``SET LOCAL``); a RLS isola as contas.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from pydantic import ConfigDict, TypeAdapter
from sqlalchemy import Connection, Engine, Row, text

from contracts.conta import ContaDivergente, TenantContext
from contracts.medicao import (
    FatoDeMedicao,
    GrupoDivergente,
    OrigemReutilizada,
    ResultadoDoRegistro,
)

_FATO: TypeAdapter[FatoDeMedicao] = TypeAdapter(
    FatoDeMedicao, config=ConfigDict(hide_input_in_errors=True)
)
_VERSOES = ("configuracao", "modelo", "prompt", "pack", "versao_do_pack")
_PROPRIOS = ("sugestao", "uso", "segundos", "desfecho")
_COLUNAS = (
    ("tenant_id", "tipo", "origem", "esquema", "conversa", "grupo", "ocorrido_em")
    + _VERSOES
    + _PROPRIOS
)

# Sem alvo: numa corrida, a segunda chave única (com o grupo) também pode acusar o conflito.
_FIXAR_GRUPO = text(
    "INSERT INTO learning.medicao_conversas (tenant_id, conversa, grupo) "
    "VALUES (:tenant_id, :conversa, :grupo) ON CONFLICT DO NOTHING"
)
_LER_GRUPO = text(
    "SELECT grupo FROM learning.medicao_conversas "
    "WHERE tenant_id = :tenant_id AND conversa = :conversa"
)
_INSERIR = text(
    f"INSERT INTO learning.medicao_fatos ({', '.join(_COLUNAS)}) "
    f"VALUES ({', '.join(':' + c for c in _COLUNAS)}) "
    "ON CONFLICT (tenant_id, tipo, origem) DO NOTHING RETURNING 1"
)
_SELECIONAR = f"SELECT {', '.join(_COLUNAS)} FROM learning.medicao_fatos"
_LER_ORIGEM = text(
    f"{_SELECIONAR} WHERE tenant_id = :tenant_id AND tipo = :tipo AND origem = :origem"
)
_LER_PERIODO = text(
    f"{_SELECIONAR} WHERE tenant_id = :tenant_id AND conversa IN ("
    "SELECT conversa FROM learning.medicao_fatos WHERE tenant_id = :tenant_id "
    "AND ocorrido_em >= :desde AND ocorrido_em < :ate) "
    "ORDER BY ocorrido_em, tipo, origem"
)


def _parametros(fato: FatoDeMedicao) -> dict[str, Any]:
    dados = fato.model_dump(mode="json")
    dados.update(dados.pop("versoes"))
    return {**dict.fromkeys(_PROPRIOS), **dados}


def _da_linha(linha: Row[Any]) -> FatoDeMedicao:
    valores = linha._asdict()
    dados: dict[str, Any] = {
        nome: valores[nome] for nome in ("tipo", "tenant_id", "esquema", "grupo", "ocorrido_em")
    }
    dados["origem"] = str(valores["origem"])
    dados["conversa"] = str(valores["conversa"])
    dados["versoes"] = {nome: valores[nome] for nome in _VERSOES}
    if valores["sugestao"] is not None:
        dados["sugestao"] = str(valores["sugestao"])
    if valores["uso"] is not None:
        dados["uso"] = valores["uso"]
    if valores["desfecho"] is not None:
        dados["desfecho"] = valores["desfecho"]
    if valores["tipo"] == "intervencao_humana":
        dados["segundos"] = valores["segundos"]
    return _FATO.validate_python(dados)


class RegistroDeFatosPostgres:
    """Grava cada fato uma vez e devolve os de um período para a medição."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def _transacao(self, contexto: TenantContext) -> Iterator[Connection]:
        # READ COMMITTED: quem perde a corrida precisa ler o fato que a outra transação gravou.
        base = self._engine.connect().execution_options(isolation_level="READ COMMITTED")
        with base as conexao, conexao.begin():
            conexao.execute(
                text("SELECT set_config('app.tenant_id', :conta, true)"),
                {"conta": contexto.tenant_id},
            )
            yield conexao

    def registrar(self, contexto: TenantContext, fato: FatoDeMedicao) -> ResultadoDoRegistro:
        if fato.tenant_id != contexto.tenant_id:
            raise ContaDivergente(contexto.tenant_id, fato.tenant_id)
        parametros = _parametros(fato)
        with self._transacao(contexto) as conexao:
            if self._ja_registrado(conexao, fato, parametros):
                return ResultadoDoRegistro.REPETIDO
            conexao.execute(_FIXAR_GRUPO, parametros)
            if conexao.execute(_LER_GRUPO, parametros).scalar_one() != fato.grupo:
                raise GrupoDivergente
            if conexao.execute(_INSERIR, parametros).first() is not None:
                return ResultadoDoRegistro.REGISTRADO
            # Outra transação gravou a mesma origem no intervalo.
            if not self._ja_registrado(conexao, fato, parametros):
                raise RuntimeError("conflito de origem sem fato gravado")
            return ResultadoDoRegistro.REPETIDO

    @staticmethod
    def _ja_registrado(
        conexao: Connection, fato: FatoDeMedicao, parametros: dict[str, Any]
    ) -> bool:
        linha = conexao.execute(_LER_ORIGEM, parametros).first()
        if linha is None:
            return False
        if _da_linha(linha) != fato:
            raise OrigemReutilizada
        return True

    def fatos(
        self, contexto: TenantContext, *, desde: datetime, ate: datetime
    ) -> list[FatoDeMedicao]:
        """Todos os fatos das conversas da conta com algum fato em ``[desde, ate)``."""
        if desde.utcoffset() is None or ate.utcoffset() is None:
            raise ValueError("período sem fuso")
        parametros = {"tenant_id": contexto.tenant_id, "desde": desde, "ate": ate}
        with self._transacao(contexto) as conexao:
            return [_da_linha(linha) for linha in conexao.execute(_LER_PERIODO, parametros)]
