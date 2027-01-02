"""O processo da página: monta a partir do ambiente e atende.

Só desenvolvimento, por enquanto (ADR-119). O processo recusa subir com qualquer credencial do
atendimento no ambiente: quem o invadir não pode achar a chave da conta nem outro papel do banco.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

from aiohttp import web
from pydantic import ValidationError
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from bootstrap.atendimento.alertas import VARIAVEL_DO_DESTINO, coletor_do_destino
from bootstrap.atendimento.configuracao import resolver_segredo
from bootstrap.observabilidade import configurar_observabilidade
from bootstrap.pagina.configuracao import carregar
from bootstrap.pagina.preparo import (
    PapelLargo,
    PapelSemPreparo,
    conferir_papel,
    preparar_pagina,
)
from bootstrap.pagina.rota import CONEXOES, PaginaPublica, criar_app
from core.base.api import SeloPublico, criar_engine
from core.kernel.api import ReferenciasDoLink

PROIBIDAS = (
    "MASTER_KEY_REF",
    "RETENTION_KEY_REF",
    "FIZZIT_COFRE_DEV",
    "FIZZIT_ATENDIMENTO_CONFIG",
    "DATABASE_URL",
    "DATABASE_MIGRATIONS_URL",
    "CONTROL_PLANE_DATABASE_URL",
)
"""Do atendimento. Nenhuma pode estar no ambiente da página."""

_CONEXAO = {
    "connect_timeout": 5,
    "keepalives": 1,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 3,
}
_PAPEL_LARGO = (
    "o papel de FIZZIT_PAGINA_DATABASE_URL alcança mais que as tabelas da página: "
    "crie um só para ela"
)


def _exigir(ambiente: Mapping[str, str], nome: str) -> str:
    valor = ambiente.get(nome, "").strip()
    if not valor:
        raise SystemExit(f"falta a variável {nome}")
    return valor


def _url(ambiente: Mapping[str, str], nome: str) -> URL:
    try:
        return make_url(_exigir(ambiente, nome)).set(drivername="postgresql+psycopg")
    except ArgumentError:
        raise SystemExit(f"{nome} não é um endereço de banco") from None


def _so_desenvolvimento(ambiente: Mapping[str, str]) -> None:
    if ambiente.get("APP_ENV") != "development":
        raise SystemExit("a página só roda com APP_ENV=development (ADR-119)")


def preparar(ambiente: Mapping[str, str]) -> None:
    """Dá ao papel da página o mínimo. Roda com a credencial do dono, fora do processo da página."""
    _so_desenvolvimento(ambiente)
    papel = _url(ambiente, "FIZZIT_PAGINA_DATABASE_URL").username
    dono = criar_engine(_url(ambiente, "DATABASE_MIGRATIONS_URL"), isolation_level="AUTOCOMMIT")
    try:
        with dono.connect() as con:
            preparar_pagina(con, papel=str(papel))
    except PapelLargo:
        raise SystemExit(_PAPEL_LARGO) from None
    except PapelSemPreparo:
        raise SystemExit("o papel de FIZZIT_PAGINA_DATABASE_URL não existe: crie-o antes") from None
    finally:
        dono.dispose()


def montar(ambiente: Mapping[str, str]) -> tuple[PaginaPublica, str, int]:
    _so_desenvolvimento(ambiente)
    for nome in PROIBIDAS:
        if ambiente.get(nome, "").strip():
            raise SystemExit(f"{nome} é do atendimento e não pode estar no ambiente da página")
    try:
        configuracao = carregar(Path(_exigir(ambiente, "FIZZIT_PAGINA_CONFIG")))
    except ValidationError as erro:
        campos = sorted({".".join(map(str, e["loc"])) for e in erro.errors(include_input=False)})
        raise SystemExit(f"configuração da página inválida em: {', '.join(campos)}") from None
    except (OSError, ValueError):
        raise SystemExit("FIZZIT_PAGINA_CONFIG não aponta para um JSON que se leia") from None
    try:
        segredo = bytes.fromhex(resolver_segredo(configuracao.segredo_do_link_ref, ambiente))
        referencias = ReferenciasDoLink(segredo)
    except ValueError:
        raise SystemExit("o segredo do link precisa de 32 bytes ou mais em hexadecimal") from None
    try:
        coletor = coletor_do_destino(ambiente.get(VARIAVEL_DO_DESTINO, "").strip())
    except ValueError:
        raise SystemExit(f"{VARIAVEL_DO_DESTINO} precisa ser `log` ou um endereço https") from None
    engine = criar_engine(
        _url(ambiente, "FIZZIT_PAGINA_DATABASE_URL"),
        pool_size=CONEXOES,
        max_overflow=0,
        connect_args=dict(_CONEXAO),
    )
    try:
        with engine.connect() as con:
            conferir_papel(con)
    except PapelLargo:
        raise SystemExit(_PAPEL_LARGO) from None
    except PapelSemPreparo:
        raise SystemExit("o papel da página não está preparado: rode `preparar` antes") from None
    pagina = PaginaPublica(
        configuracao,
        engine,
        referencias=referencias,
        selo=SeloPublico(bytes.fromhex(configuracao.selo_publico)),
        coletor=coletor,
        relogio=lambda: datetime.now(UTC),
    )
    return pagina, configuracao.escuta, configuracao.porta


def servir(ambiente: Mapping[str, str]) -> None:
    pagina, escuta, porta = montar(ambiente)
    configurar_observabilidade(ambiente)
    # Sem log de acesso: ele escreveria o link.
    web.run_app(criar_app(pagina), host=escuta, port=porta, access_log=None)
