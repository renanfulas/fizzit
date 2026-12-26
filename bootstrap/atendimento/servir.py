"""O processo do atendimento: monta a instalação a partir do ambiente e roda as etapas.

`preparar` roda uma vez (e pode repetir): banco, chaves das contas e vínculos das rotas. `servir`
sobe a rota do aviso e, por conta, seis threads: o worker (avisos, turnos, envio), a varredura
de um minuto, a releitura do status dos envios, a retenção, a vigia e a entrega dos alertas. Vigia e
alertas ficam à parte porque são o que precisa funcionar quando as outras travam.

Só ambiente de desenvolvimento por enquanto: o cofre das chaves é um arquivo local, fora do
repositório. Nenhuma linha de log leva mais que o nome da etapa, o id da conta e o tipo do erro.
"""

from __future__ import annotations

import contextlib
import os
import secrets
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from aiohttp import web
from sqlalchemy import Engine, text
from sqlalchemy.engine import URL, make_url

from bootstrap.atendimento import saida
from bootstrap.atendimento.alertas import (
    VARIAVEL_DO_DESTINO,
    VigiaDasFalhas,
    coletor_do_destino,
)
from bootstrap.atendimento.canais import CanalLigado, FilaDeAvisos
from bootstrap.atendimento.ciclo import Atendimento
from bootstrap.atendimento.configuracao import (
    ConfiguracaoDoAtendimento,
    carregar,
    ligar_canal,
    ligar_copiloto,
    resolver_segredo,
    segredos_da_conta,
)
from bootstrap.atendimento.marcas import MarcasEmArquivo
from bootstrap.atendimento.notas import NotasParadasEmArquivo
from bootstrap.atendimento.preparo import (
    preparar_core,
    preparar_medicao,
    recusar_papel_sem_rls,
)
from bootstrap.atendimento.rota import RotaDoAviso, criar_app
from bootstrap.demonstracao import CofreEmArquivo
from bootstrap.observabilidade import configurar_observabilidade
from contracts.canal import CanalRef
from controle.api import Diretorio, aplicar_esquema
from core.base.api import (
    ChaveDaConta,
    ChaveJaExiste,
    chave_da_conta,
    criar_chave_da_conta,
    criar_engine,
)
from learning.medicao.registro import RegistroDeFatosPostgres

INTERVALO_DO_WORKER = 1.0
INTERVALO_DA_VARREDURA = 60.0
INTERVALO_DA_RETENCAO = 3600.0
THREADS_POR_CONTA = 6
"""worker, varredura, vigia, alertas, status e retenção."""
SEM_ESPERA = object()
"""Devolvido por um passo que tem mais a fazer já."""

# Corta conexão nova que não abre e consulta que o servidor, vivo, não termina. Não cobre conexão já
# aberta com o banco congelado: a etapa fica presa e não alerta (bootstrap/README.md).
_LIMITES_DA_CONEXAO = {
    "connect_timeout": 5,
    "options": "-c statement_timeout=30000",
    "keepalives": 1,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 3,
}


def _exigir(ambiente: Mapping[str, str], nome: str) -> str:
    valor = ambiente.get(nome, "").strip()
    if not valor:
        raise SystemExit(f"falta a variável {nome}")
    return valor


def _url(ambiente: Mapping[str, str], nome: str) -> URL:
    return make_url(_exigir(ambiente, nome)).set(drivername="postgresql+psycopg")


def _texto_da_url(url: URL) -> str:
    return url.render_as_string(hide_password=False)


def _motor_do_processo(url: str, **opcoes: int) -> Engine:
    return criar_engine(url, connect_args=dict(_LIMITES_DA_CONEXAO), **opcoes)


def _configuracao(ambiente: Mapping[str, str]) -> ConfiguracaoDoAtendimento:
    return carregar(Path(_exigir(ambiente, "FIZZIT_ATENDIMENTO_CONFIG")))


def _cofre(ambiente: Mapping[str, str]) -> CofreEmArquivo:
    if ambiente.get("APP_ENV") != "development":
        raise SystemExit("sem adaptador de cofre para produção: só roda com APP_ENV=development")
    return CofreEmArquivo(Path(_exigir(ambiente, "FIZZIT_COFRE_DEV")))


def _marcas(ambiente: Mapping[str, str]) -> MarcasEmArquivo:
    """Ao lado do cofre, e pela mesma regra: nunca volta junto com o banco (#137, B2)."""
    cofre = Path(_exigir(ambiente, "FIZZIT_COFRE_DEV"))
    return MarcasEmArquivo(cofre.with_name(f"{cofre.name}.marcas"))


def _pasta_das_notas_paradas(ambiente: Mapping[str, str]) -> Path:
    """Ao lado do cofre, como as marcas: o restore do banco não religa as notas (ADR-125)."""
    cofre = Path(_exigir(ambiente, "FIZZIT_COFRE_DEV"))
    return cofre.with_name(f"{cofre.name}.notas-paradas")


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
    descritor = os.open(nome, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descritor, "w", encoding="utf-8") as arquivo:
        arquivo.write(secrets.token_hex(32))


def _conferir_papel_da_aplicacao(engine: Engine) -> None:
    with engine.connect() as con:
        recusar_papel_sem_rls(con)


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
        preparar_medicao(con, papel_app=papel_app)
    dono.dispose()
    aplicacao = criar_engine(_texto_da_url(_url(ambiente, "DATABASE_URL")))
    _conferir_papel_da_aplicacao(aplicacao)
    aplicacao.dispose()

    controle = criar_engine(_texto_da_url(_url(ambiente, "CONTROL_PLANE_DATABASE_URL")))
    with controle.connect().execution_options(isolation_level="AUTOCOMMIT") as con:
        con.execute(text("CREATE SCHEMA IF NOT EXISTS controle"))
        if con.execute(text("SELECT to_regclass('controle.vinculo')")).scalar_one() is None:
            aplicar_esquema(con)

    # Só aqui: na partida, pasta que sumiu é volume não montado, e o copiloto não sobe.
    _pasta_das_notas_paradas(ambiente).mkdir(parents=True, exist_ok=True)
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
    falhas: VigiaDasFalhas
    falhas_da_entrega: VigiaDasFalhas

    @property
    def contas(self) -> list[str]:
        return sorted({canal.canal.tenant_id for canal in self.canais})


def _tamanho_do_pool(contas: int) -> int:
    """Uma conexão por thread de `iniciar_trabalhadores`: cada uma faz uma transação por vez."""
    return THREADS_POR_CONTA * contas


def _exigir_contas_no_diretorio(contas: Iterable[str], diretorio: Diretorio) -> None:
    """Só sobe worker de conta que o diretório conhece: a restauração suspende as contas dele, e
    uma conta de fora enviaria da outbox restaurada (#137, B1)."""
    faltando = sorted(set(contas) - set(diretorio.contas()))
    if faltando:
        raise SystemExit(
            f"conta fora do diretório: {', '.join(faltando)}. Rode `preparar` e, depois de um "
            "restore, `restauracao.iniciar` antes de `servir`"
        )


def montar(ambiente: Mapping[str, str]) -> Montagem:
    configuracao = _configuracao(ambiente)
    cofre, mestra = _cofre(ambiente), _mestra(ambiente)
    chaves: dict[str, ChaveDaConta] = {
        conta.conta: chave_da_conta(cofre, mestra, conta.conta) for conta in configuracao.contas
    }
    canais = [ligar_canal(c, segredos_da_conta(c, ambiente)) for c in configuracao.contas]
    copiloto = {
        CanalRef(tenant_id=c.conta, id=c.canal): ligar_copiloto(c.conta, c.copiloto, ambiente)
        for c in configuracao.contas
        if c.copiloto is not None
    }
    notas_paradas = NotasParadasEmArquivo(_pasta_das_notas_paradas(ambiente)) if copiloto else None
    engine = _motor_do_processo(
        _texto_da_url(_url(ambiente, "DATABASE_URL")),
        pool_size=_tamanho_do_pool(len(chaves)),
        max_overflow=2,
    )
    _conferir_papel_da_aplicacao(engine)
    diretorio = Diretorio(
        _motor_do_processo(_texto_da_url(_url(ambiente, "CONTROL_PLANE_DATABASE_URL"))),
        celula=configuracao.celula,
    )
    diretorio.recarregar()
    _exigir_contas_no_diretorio(chaves, diretorio)
    coletor = coletor_do_destino(ambiente.get(VARIAVEL_DO_DESTINO, "").strip())
    atendimento = Atendimento(
        engine,
        canais,
        chaves=chaves,
        coletor=coletor,
        relogio=lambda: datetime.now(UTC),
        marcas=_marcas(ambiente),
        copiloto=copiloto,
        notas_paradas=notas_paradas,
        medicao=RegistroDeFatosPostgres(engine) if copiloto else None,
    )
    fila = FilaDeAvisos()
    rota = RotaDoAviso(canais, diretorio, fila)
    return Montagem(
        atendimento,
        canais,
        fila,
        rota,
        diretorio,
        falhas=VigiaDasFalhas(coletor),
        falhas_da_entrega=VigiaDasFalhas(coletor),
    )


def _tentar(nome: str, conta: str, etapa: Callable[[], object]) -> bool:
    try:
        etapa()
    except Exception as erro:  # noqa: BLE001 - uma etapa não derruba o processo nem as outras
        # Só o tipo: a mensagem de um erro de banco ou de rede pode trazer dado do cliente.
        saida.falha(nome, conta, type(erro).__name__)
        return False
    return True


def passo_do_worker(montagem: Montagem, conta: str) -> None:
    atendimento = montagem.atendimento
    for conversa in montagem.fila.tirar(conta):
        _tentar("leitura do aviso", conta, lambda c=conversa: atendimento.ler_conversa(c))  # type: ignore[misc]
    _tentar("turno", conta, lambda: atendimento.responder_turnos(conta))
    _tentar("envio", conta, lambda: atendimento.despachar(conta))


def passo_do_status(montagem: Montagem, conta: str) -> object:
    """Em thread própria: reler envios antigos não pode atrasar a resposta de quem espera.

    Com o lote cheio há mais na fila, e a próxima volta sai sem esperar (`SEM_ESPERA`).
    """
    cheio = False

    def reler() -> None:
        nonlocal cheio
        atendimento = montagem.atendimento
        cheio = atendimento.acompanhar(conta) >= atendimento.lote_da_releitura

    _tentar("status de entrega", conta, reler)
    return SEM_ESPERA if cheio else None


def passo_da_retencao(montagem: Montagem, conta: str) -> object:
    """Em thread própria: apagar o acumulado de meses não pode atrasar a leitura nem a resposta."""
    cheia = False

    def reter() -> None:
        nonlocal cheia
        feita = montagem.atendimento.reter(conta)
        cheia = feita.cheia
        for etapa, erro in feita.falhas:
            saida.falha(f"retenção ({etapa})", conta, erro)

    _tentar("retenção", conta, reter)
    return SEM_ESPERA if cheia else None


def passo_dos_alertas(montagem: Montagem, conta: str) -> None:
    """Em thread própria: com o Chatwoot pendurado, o worker demora e o alerta não pode esperar."""
    entregou = _tentar(
        "entrega de alertas", conta, lambda: montagem.atendimento.entregar_alertas(conta)
    )
    _tentar("alerta direto", conta, lambda: montagem.falhas_da_entrega.registrar(conta, entregou))


def passo_da_vigia(montagem: Montagem, conta: str) -> None:
    completou = _tentar("vigia", conta, lambda: montagem.atendimento.vigiar(conta))
    _tentar("alerta direto", conta, lambda: montagem.falhas.registrar(conta, completou))
    _tentar("rotas", conta, montagem.diretorio.recarregar)
    saida.avisos(montagem.rota.contagem)


def _repetir(parar: threading.Event, intervalo: float, passo: Callable[[], object]) -> None:
    while not parar.is_set():
        if passo() is not SEM_ESPERA:
            parar.wait(intervalo)


def iniciar_trabalhadores(montagem: Montagem, parar: threading.Event) -> list[threading.Thread]:
    threads = []
    for conta in montagem.contas:
        passos: tuple[tuple[str, float, Callable[[], object]], ...] = (
            ("worker", INTERVALO_DO_WORKER, lambda c=conta: passo_do_worker(montagem, c)),  # type: ignore[misc]
            (
                "varredura",
                INTERVALO_DA_VARREDURA,
                lambda c=conta: _tentar("varredura", c, lambda: montagem.atendimento.varrer(c)),  # type: ignore[misc]
            ),
            ("vigia", INTERVALO_DA_VARREDURA, lambda c=conta: passo_da_vigia(montagem, c)),  # type: ignore[misc]
            ("alertas", INTERVALO_DO_WORKER, lambda c=conta: passo_dos_alertas(montagem, c)),  # type: ignore[misc]
            ("status", INTERVALO_DO_WORKER, lambda c=conta: passo_do_status(montagem, c)),  # type: ignore[misc]
            ("retencao", INTERVALO_DA_RETENCAO, lambda c=conta: passo_da_retencao(montagem, c)),  # type: ignore[misc]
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
