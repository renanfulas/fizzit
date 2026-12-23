"""O processo do atendimento: monta a instalação a partir do ambiente e roda as etapas.

`preparar` roda uma vez (e pode repetir): banco, chaves das contas e vínculos das rotas. `servir`
sobe a rota do aviso e, por conta, três threads: o worker (avisos, turnos, envio, alertas), a
varredura de um minuto e a vigia, separada porque é a varredura que pode ter parado.

Só ambiente de desenvolvimento por enquanto: o cofre das chaves é um arquivo local, fora do
repositório. Nenhuma linha de log leva mais que o nome da etapa, o id da conta e o tipo do erro.
"""

from __future__ import annotations

import contextlib
import secrets
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from aiohttp import web
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url

from bootstrap.atendimento import saida
from bootstrap.atendimento.alertas import VARIAVEL_DO_DESTINO, coletor_do_destino
from bootstrap.atendimento.canais import CanalLigado, FilaDeAvisos
from bootstrap.atendimento.ciclo import Atendimento
from bootstrap.atendimento.configuracao import (
    ConfiguracaoDoAtendimento,
    carregar,
    ligar_canal,
    resolver_segredo,
    segredos_da_conta,
)
from bootstrap.atendimento.preparo import preparar_core
from bootstrap.atendimento.rota import RotaDoAviso, criar_app
from bootstrap.demonstracao import CofreEmArquivo
from bootstrap.observabilidade import configurar_observabilidade
from controle.api import Diretorio, aplicar_esquema
from core.base.api import (
    ChaveDaConta,
    ChaveJaExiste,
    chave_da_conta,
    criar_chave_da_conta,
    criar_engine,
)

INTERVALO_DO_WORKER = 1.0
INTERVALO_DA_VARREDURA = 60.0


def _exigir(ambiente: Mapping[str, str], nome: str) -> str:
    valor = ambiente.get(nome, "").strip()
    if not valor:
        raise SystemExit(f"falta a variável {nome}")
    return valor


def _url(ambiente: Mapping[str, str], nome: str) -> URL:
    return make_url(_exigir(ambiente, nome)).set(drivername="postgresql+psycopg")


def _texto_da_url(url: URL) -> str:
    return url.render_as_string(hide_password=False)


def _configuracao(ambiente: Mapping[str, str]) -> ConfiguracaoDoAtendimento:
    return carregar(Path(_exigir(ambiente, "FIZZIT_ATENDIMENTO_CONFIG")))


def _cofre(ambiente: Mapping[str, str]) -> CofreEmArquivo:
    if ambiente.get("APP_ENV") != "development":
        raise SystemExit("sem adaptador de cofre para produção: só roda com APP_ENV=development")
    return CofreEmArquivo(Path(_exigir(ambiente, "FIZZIT_COFRE_DEV")))


def _mestra(ambiente: Mapping[str, str]) -> bytes:
    try:
        return bytes.fromhex(resolver_segredo(_exigir(ambiente, "MASTER_KEY_REF"), ambiente))
    except ValueError:
        raise SystemExit("a chave mestra precisa ser 32 bytes em hexadecimal") from None


def _criar_mestra_se_faltar(ambiente: Mapping[str, str]) -> None:
    tipo, _, nome = _exigir(ambiente, "MASTER_KEY_REF").partition(":")
    if tipo != "file" or Path(nome).exists():
        return
    Path(nome).parent.mkdir(parents=True, exist_ok=True)
    with open(nome, "x", encoding="utf-8") as arquivo:
        arquivo.write(secrets.token_hex(32))


def preparar(ambiente: Mapping[str, str]) -> None:
    """Banco, chaves e vínculos. Repetir não muda o que já existe."""
    configuracao = _configuracao(ambiente)
    cofre = _cofre(ambiente)
    papel_app = str(_url(ambiente, "DATABASE_URL").username)
    dono = criar_engine(
        _texto_da_url(_url(ambiente, "DATABASE_MIGRATIONS_URL")), isolation_level="AUTOCOMMIT"
    )
    with dono.connect() as con:
        preparar_core(con, papel_app=papel_app)
    dono.dispose()

    controle = criar_engine(_texto_da_url(_url(ambiente, "CONTROL_PLANE_DATABASE_URL")))
    with controle.connect().execution_options(isolation_level="AUTOCOMMIT") as con:
        con.execute(text("CREATE SCHEMA IF NOT EXISTS controle"))
        if con.execute(text("SELECT to_regclass('controle.vinculo')")).scalar_one() is None:
            aplicar_esquema(con)

    _criar_mestra_se_faltar(ambiente)
    mestra = _mestra(ambiente)
    diretorio = Diretorio(controle, celula=configuracao.celula)
    for conta in configuracao.contas:
        with contextlib.suppress(ChaveJaExiste):
            criar_chave_da_conta(cofre, mestra, conta.conta)
        canal = ligar_canal(conta, segredos_da_conta(conta, ambiente))
        diretorio.vincular(canal.origem, canal.canal)
    controle.dispose()


@dataclass
class Montagem:
    atendimento: Atendimento
    canais: list[CanalLigado]
    fila: FilaDeAvisos
    rota: RotaDoAviso
    diretorio: Diretorio

    @property
    def contas(self) -> list[str]:
        return sorted({canal.canal.tenant_id for canal in self.canais})


def montar(ambiente: Mapping[str, str]) -> Montagem:
    configuracao = _configuracao(ambiente)
    cofre, mestra = _cofre(ambiente), _mestra(ambiente)
    chaves: dict[str, ChaveDaConta] = {
        conta.conta: chave_da_conta(cofre, mestra, conta.conta) for conta in configuracao.contas
    }
    canais = [ligar_canal(c, segredos_da_conta(c, ambiente)) for c in configuracao.contas]
    # Três threads por conta, cada uma com uma transação por vez.
    engine = criar_engine(
        _texto_da_url(_url(ambiente, "DATABASE_URL")), pool_size=3 * len(chaves), max_overflow=2
    )
    diretorio = Diretorio(
        criar_engine(_texto_da_url(_url(ambiente, "CONTROL_PLANE_DATABASE_URL"))),
        celula=configuracao.celula,
    )
    diretorio.recarregar()
    atendimento = Atendimento(
        engine,
        canais,
        chaves=chaves,
        coletor=coletor_do_destino(ambiente.get(VARIAVEL_DO_DESTINO, "").strip()),
        relogio=lambda: datetime.now(UTC),
    )
    fila = FilaDeAvisos()
    return Montagem(atendimento, canais, fila, RotaDoAviso(canais, diretorio, fila), diretorio)


def _tentar(nome: str, conta: str, etapa: Callable[[], object]) -> None:
    try:
        etapa()
    except Exception as erro:  # noqa: BLE001 - uma etapa não derruba o processo nem as outras
        # Só o tipo: a mensagem de um erro de banco ou de rede pode trazer dado do cliente.
        saida.falha(nome, conta, type(erro).__name__)


def passo_do_worker(montagem: Montagem, conta: str) -> None:
    atendimento = montagem.atendimento
    for conversa in montagem.fila.tirar(conta):
        _tentar("leitura do aviso", conta, lambda c=conversa: atendimento.ler_conversa(c))  # type: ignore[misc]
    _tentar("turno", conta, lambda: atendimento.responder_turnos(conta))
    _tentar("envio", conta, lambda: atendimento.despachar(conta))
    _tentar("entrega de alertas", conta, lambda: atendimento.entregar_alertas(conta))


def passo_da_vigia(montagem: Montagem, conta: str) -> None:
    _tentar("vigia", conta, lambda: montagem.atendimento.vigiar(conta))
    _tentar("rotas", conta, montagem.diretorio.recarregar)
    saida.avisos(montagem.rota.contagem)


def _repetir(parar: threading.Event, intervalo: float, passo: Callable[[], None]) -> None:
    while not parar.is_set():
        passo()
        parar.wait(intervalo)


def iniciar_trabalhadores(montagem: Montagem, parar: threading.Event) -> list[threading.Thread]:
    threads = []
    for conta in montagem.contas:
        passos: tuple[tuple[str, float, Callable[[], None]], ...] = (
            ("worker", INTERVALO_DO_WORKER, lambda c=conta: passo_do_worker(montagem, c)),  # type: ignore[misc]
            (
                "varredura",
                INTERVALO_DA_VARREDURA,
                lambda c=conta: _tentar("varredura", c, lambda: montagem.atendimento.varrer(c)),  # type: ignore[misc]
            ),
            ("vigia", INTERVALO_DA_VARREDURA, lambda c=conta: passo_da_vigia(montagem, c)),  # type: ignore[misc]
        )
        for nome, intervalo, passo in passos:
            thread = threading.Thread(
                target=_repetir,
                args=(parar, intervalo, passo),
                name=f"{nome}-{conta}",
                daemon=True,
            )
            thread.start()
            threads.append(thread)
    return threads


def servir(ambiente: Mapping[str, str]) -> None:
    configurar_observabilidade(ambiente)
    montagem = montar(ambiente)
    parar = threading.Event()
    threads = iniciar_trabalhadores(montagem, parar)
    try:
        web.run_app(
            criar_app(montagem.rota),
            host=ambiente.get("FIZZIT_AVISOS_ENDERECO", "").strip() or "127.0.0.1",
            port=int(ambiente.get("FIZZIT_AVISOS_PORTA", "").strip() or 8080),
            access_log=None,
        )
    finally:
        parar.set()
        for thread in threads:
            thread.join(timeout=30)
