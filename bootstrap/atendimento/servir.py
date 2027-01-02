"""O processo do atendimento: monta a instalação a partir do ambiente e roda as etapas.

`preparar` roda uma vez (e pode repetir): banco, chaves das contas e vínculos das rotas. `servir`
sobe a rota do aviso e, por conta, seis threads: o worker (avisos, turnos, envio), a varredura
de um minuto, a releitura do status dos envios, a retenção, a vigia e a entrega dos alertas. Vigia e
alertas ficam à parte porque são o que precisa funcionar quando as outras travam. Na conta com
copiloto os turnos saem do worker e ganham threads próprias, uma por cliente atendido ao mesmo
tempo: o modelo demora, e o envio não espera por ele (ADR-134).

Só ambiente de desenvolvimento por enquanto: o cofre das chaves é um arquivo local, fora do
repositório. Nenhuma linha de log leva mais que o nome da etapa, o id da conta e o tipo do erro.
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import threading
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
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
from bootstrap.atendimento.avaliacao import Caso, carregar_casos
from bootstrap.atendimento.canais import CanalLigado, FilaDeAvisos
from bootstrap.atendimento.catalogos import (
    LojaJaCadastrada,
    SincroniaDosCatalogos,
    cadastrar_loja,
    ligar_catalogo,
    ligar_catalogo_sem_parar,
    lojas_cadastradas,
    mostrar,
)
from bootstrap.atendimento.ciclo import Atendimento
from bootstrap.atendimento.configuracao import (
    ConfiguracaoDoAtendimento,
    carregar,
    ligar_canal,
    ligar_copiloto,
    resolver_segredo,
    segredos_da_conta,
    segredos_da_planilha,
)
from bootstrap.atendimento.marcas import MarcasEmArquivo
from bootstrap.atendimento.notas import NotasParadasEmArquivo
from bootstrap.atendimento.preparo import (
    preparar_core,
    preparar_medicao,
    recusar_papel_sem_rls,
)
from bootstrap.atendimento.publicacao import (
    Motivo,
    PublicacaoRecusada,
    carregar_pedido,
    montar_conteudo,
    publicar_copiloto,
)
from bootstrap.atendimento.rota import RotaDoAviso, criar_app
from bootstrap.atendimento.simulacao import (
    carregar_roteiro,
    perguntar_no_terminal,
    simulacao_no_terminal,
    tem_catalogo,
)
from bootstrap.catalogo import sincronizar_catalogo
from bootstrap.demonstracao import CofreEmArquivo
from bootstrap.observabilidade import configurar_observabilidade
from contracts.canal import CanalRef
from contracts.catalogo import AutorDaPublicacao, EscopoDesconhecido, FonteIndisponivel
from contracts.provedor_de_modelo import ProvedorDeModelo
from controle.api import Diretorio, aplicar_esquema
from core.base.api import (
    ChaveDaConta,
    ChaveJaExiste,
    chave_da_conta,
    criar_chave_da_conta,
    criar_engine,
    transacao,
)
from core.conversas import api as conversas
from learning.medicao.registro import RegistroDeFatosPostgres

INTERVALO_DO_WORKER = 1.0
INTERVALO_DA_VARREDURA = 60.0
INTERVALO_DA_RETENCAO = 3600.0
INTERVALO_DO_CATALOGO = 120.0
THREADS_POR_CONTA = 6
"""worker, varredura, vigia, alertas, status e retenção. Conta com planilha tem mais uma; conta com
copiloto, mais `Montagem.turnos_do_copiloto`."""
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
    sincronia: SincroniaDosCatalogos | None = None
    turnos_do_copiloto: Mapping[str, int] = field(default_factory=dict)
    """Conta com copiloto e quantos turnos dela rodam ao mesmo tempo."""

    @property
    def contas(self) -> list[str]:
        return sorted({canal.canal.tenant_id for canal in self.canais})


def _tamanho_do_pool(contas: int, com_catalogo: int = 0, turnos_do_copiloto: int = 0) -> int:
    """Uma conexão por thread de `iniciar_trabalhadores`: cada uma faz uma transação por vez.
    `turnos_do_copiloto` é a soma de todas as contas."""
    return THREADS_POR_CONTA * contas + com_catalogo + turnos_do_copiloto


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
        CanalRef(tenant_id=c.conta, id=c.canal): ligar_copiloto(
            c.conta, c.copiloto, ambiente, baixador=ligado.chatwoot.baixador
        )
        for c, ligado in zip(configuracao.contas, canais, strict=True)
        if c.copiloto is not None
    }
    notas_paradas = NotasParadasEmArquivo(_pasta_das_notas_paradas(ambiente)) if copiloto else None
    turnos = {ref.tenant_id: configuracao.turnos_do_copiloto_por_conta for ref in copiloto}
    catalogos = [ligar_catalogo_sem_parar(c, ambiente) for c in configuracao.catalogos]
    engine = _motor_do_processo(
        _texto_da_url(_url(ambiente, "DATABASE_URL")),
        pool_size=_tamanho_do_pool(
            len(chaves), len({c.conta for c in catalogos}), sum(turnos.values())
        ),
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
        sincronia=SincroniaDosCatalogos(
            engine, catalogos, coletor=coletor, relogio=lambda: datetime.now(UTC)
        ),
        turnos_do_copiloto=turnos,
    )


def _tentar(nome: str, conta: str, etapa: Callable[[], object]) -> bool:
    try:
        etapa()
    except Exception as erro:  # noqa: BLE001 - uma etapa não derruba o processo nem as outras
        # Só o tipo: a mensagem de um erro de banco ou de rede pode trazer dado do cliente.
        saida.falha(nome, conta, type(erro).__name__)
        return False
    return True


def passo_do_worker(montagem: Montagem, conta: str, chegou: threading.Event) -> None:
    """`chegou` acorda os turnos do copiloto, que não rodam aqui: o envio não espera o modelo."""
    atendimento = montagem.atendimento
    for conversa in montagem.fila.tirar(conta):
        _tentar("leitura do aviso", conta, lambda c=conversa: atendimento.ler_conversa(c))  # type: ignore[misc]
        chegou.set()
    if conta not in montagem.turnos_do_copiloto:
        _tentar("turno", conta, lambda: atendimento.responder_turnos(conta))
    _tentar("envio", conta, lambda: atendimento.despachar(conta))


def passo_do_copiloto(montagem: Montagem, conta: str, pronto: threading.Event) -> object:
    """Um turno, numa das threads da conta; `pronto` acorda o envio.

    Se respondeu, pode haver mais gente na fila, e a próxima volta sai sem esperar (`SEM_ESPERA`).
    """
    feitos = 0

    def responder() -> None:
        nonlocal feitos
        feitos = montagem.atendimento.responder_turnos(conta)

    _tentar("turno", conta, responder)
    if not feitos:
        return None
    pronto.set()
    return SEM_ESPERA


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


def passo_do_catalogo(sincronia: SincroniaDosCatalogos, conta: str) -> None:
    """Em thread própria: a planilha lenta não atrasa a resposta de quem espera."""
    completou = True
    for ligado in sincronia.da_conta(conta):
        # Uma loja que falha não impede a leitura das outras.
        leu = _tentar("catálogo", conta, lambda lg=ligado: sincronia.sincronizar(lg))  # type: ignore[misc]
        completou = leu and completou
    _tentar("alerta direto", conta, lambda: sincronia.falhas.registrar(conta, completou))


def passo_da_vigia(montagem: Montagem, conta: str) -> None:
    completou = _tentar("vigia", conta, lambda: montagem.atendimento.vigiar(conta))
    _tentar("alerta direto", conta, lambda: montagem.falhas.registrar(conta, completou))
    _tentar("conferência da caixa", conta, lambda: montagem.atendimento.conferir_caixas(conta))
    _tentar("rotas", conta, montagem.diretorio.recarregar)
    saida.avisos(montagem.rota.contagem)


def _repetir(
    parar: threading.Event,
    intervalo: float,
    passo: Callable[[], object],
    chamado: threading.Event | None = None,
) -> None:
    """`chamado` encurta a pausa. Com ele, `parar` só é visto no fim dela: use pausa curta."""
    while not parar.is_set():
        if passo() is SEM_ESPERA:
            continue
        if chamado is None:
            parar.wait(intervalo)
        elif chamado.wait(intervalo):
            chamado.clear()  # antes do passo: o que chegar durante ele chama de novo


def iniciar_trabalhadores(montagem: Montagem, parar: threading.Event) -> list[threading.Thread]:
    threads = []
    for conta in montagem.contas:
        chegou, pronto = threading.Event(), threading.Event()
        chamados = {"worker": pronto}
        passos: list[tuple[str, float, Callable[[], object]]] = [
            (
                "worker",
                INTERVALO_DO_WORKER,
                lambda c=conta, e=chegou: passo_do_worker(montagem, c, e),  # type: ignore[misc]
            ),
            (
                "varredura",
                INTERVALO_DA_VARREDURA,
                lambda c=conta: _tentar("varredura", c, lambda: montagem.atendimento.varrer(c)),  # type: ignore[misc]
            ),
            ("vigia", INTERVALO_DA_VARREDURA, lambda c=conta: passo_da_vigia(montagem, c)),  # type: ignore[misc]
            ("alertas", INTERVALO_DO_WORKER, lambda c=conta: passo_dos_alertas(montagem, c)),  # type: ignore[misc]
            ("status", INTERVALO_DO_WORKER, lambda c=conta: passo_do_status(montagem, c)),  # type: ignore[misc]
            ("retencao", INTERVALO_DA_RETENCAO, lambda c=conta: passo_da_retencao(montagem, c)),  # type: ignore[misc]
        ]
        sincronia = montagem.sincronia
        if sincronia is not None and conta in sincronia.contas:
            passos.append(
                (
                    "catalogo",
                    INTERVALO_DO_CATALOGO,
                    lambda s=sincronia, c=conta: passo_do_catalogo(s, c),  # type: ignore[misc]
                )
            )
        for numero in range(1, montagem.turnos_do_copiloto.get(conta, 0) + 1):
            chamados[f"copiloto-{numero}"] = chegou
            passos.append(
                (
                    f"copiloto-{numero}",
                    INTERVALO_DO_WORKER,
                    lambda c=conta, e=pronto: passo_do_copiloto(montagem, c, e),  # type: ignore[misc]
                )
            )
        for nome, intervalo, passo in passos:
            thread = threading.Thread(
                target=_repetir,
                args=(parar, intervalo, passo, chamados.get(nome)),
                name=f"{nome}-{conta}",
                daemon=True,
            )
            thread.start()
            threads.append(thread)
    return threads


def _engine_dos_comandos(ambiente: Mapping[str, str]) -> Engine:
    engine = _motor_do_processo(_texto_da_url(_url(ambiente, "DATABASE_URL")))
    _conferir_papel_da_aplicacao(engine)
    return engine


def cadastrar(
    ambiente: Mapping[str, str],
    conta: str,
    *,
    empresa: str,
    marca: str,
    loja: str,
    fuso: str,
    mais_uma: bool,
) -> None:
    """Cadastra a loja e mostra os ids que vão na configuração do catálogo."""
    engine = _engine_dos_comandos(ambiente)
    try:
        ids = cadastrar_loja(
            engine, conta, empresa=empresa, marca=marca, loja=loja, fuso=fuso, mais_uma=mais_uma
        )
    except LojaJaCadastrada:
        raise SystemExit(
            "a conta já tem loja: veja com `lojas`, ou use --mais-uma para criar outra"
        ) from None
    finally:
        engine.dispose()
    saida.loja_cadastrada(conta, *ids)


def listar_lojas(ambiente: Mapping[str, str], conta: str) -> None:
    engine = _engine_dos_comandos(ambiente)
    try:
        for marca, loja in lojas_cadastradas(engine, conta):
            saida.loja_cadastrada(conta, marca, loja)
    finally:
        engine.dispose()


def sincronizar_agora(
    ambiente: Mapping[str, str],
    *,
    forcar: bool = False,
    conta: str | None = None,
    marca: str | None = None,
    loja: str | None = None,
) -> bool:
    """Lê uma vez cada planilha escolhida e mostra o resultado; `False` se alguma não entrou.

    `forcar` passa por cima de uma volta, então vale para um catálogo só. Não grava alerta: quem
    pediu está olhando.
    """
    escolhidos = [
        c
        for c in _configuracao(ambiente).catalogos
        if conta in (None, c.conta) and marca in (None, c.marca) and loja in (None, c.loja)
    ]
    if forcar and (conta is None or loja is None or len(escolhidos) > 1):
        raise SystemExit(
            "--forcar passa por cima de uma volta: diga --conta, --loja e, se a loja vende por "
            "duas marcas, --marca"
        )
    if not escolhidos:
        raise SystemExit("nenhum catálogo na configuração para esse pedido")
    catalogos = [ligar_catalogo(c, segredos_da_planilha(c, ambiente)) for c in escolhidos]
    engine = _engine_dos_comandos(ambiente)
    tudo_certo = True
    try:
        for ligado in catalogos:
            try:
                resultado = sincronizar_catalogo(engine, ligado.escopo, ligado.fonte, forcar=forcar)
            except EscopoDesconhecido:
                saida.catalogo_indisponivel(
                    ligado.conta, ligado.marca, ligado.loja, "loja-sem-cadastro"
                )
                tudo_certo = False
            except FonteIndisponivel as falha:
                saida.catalogo_indisponivel(ligado.conta, ligado.marca, ligado.loja, falha.codigo)
                tudo_certo = False
            else:
                tudo_certo = mostrar(ligado, resultado) and tudo_certo
    finally:
        engine.dispose()
    return tudo_certo


def _ha_pessoa_no_terminal() -> bool:
    """Entrada para responder e erro (onde o log sai) para ler, os dois num terminal."""
    return os.isatty(0) and os.isatty(2)


def _autor_da_publicacao(autor: str) -> AutorDaPublicacao:
    """A trilha da publicação não se apaga: fora um UUID, sequência longa de dígitos (telefone,
    documento, cartão) não entra. Nome não há como reconhecer."""
    quem = AutorDaPublicacao(tipo="pessoa", id=autor)
    try:
        e_uuid = str(uuid.UUID(autor)) == autor.lower()
    except ValueError:
        e_uuid = False
    if not e_uuid and re.search(r"\d{8}", re.sub(r"[._:-]", "", autor)):
        raise ValueError("autor com sequência longa de dígitos")
    return quem


def publicar_configuracao_do_copiloto(
    ambiente: Mapping[str, str],
    *,
    conta: str,
    canal: str | None,
    arquivo: Path,
    roteiro: Path,
    autor: str,
    ha_pessoa: Callable[[], bool] = _ha_pessoa_no_terminal,
    perguntar: Callable[[], str] = perguntar_no_terminal,
    provedor_dos_evals: Callable[[Caso], ProvedorDeModelo] | None = None,
) -> None:
    """Verifica a candidata e a publica para a loja do canal (bootstrap/README.md).

    Levanta `PublicacaoRecusada`; tudo o que dá para conferir de graça é conferido antes de chamar
    o modelo. Os três últimos parâmetros são trocados só pelos testes.
    """
    if not ha_pessoa():
        raise PublicacaoRecusada(Motivo.SEM_TERMINAL)
    try:
        quem = _autor_da_publicacao(autor)
    except ValueError:
        raise PublicacaoRecusada(Motivo.AUTOR_INVALIDO) from None
    canais = [
        (c, c.copiloto)
        for c in _configuracao(ambiente).contas
        if c.conta == conta and c.copiloto is not None and canal in (None, c.canal)
    ]
    if len(canais) != 1:
        raise PublicacaoRecusada(Motivo.CANAL)
    ligacao = ligar_copiloto(conta, canais[0][1], ambiente)
    try:
        conteudo = montar_conteudo(carregar_pedido(arquivo), ligacao)
    except (OSError, ValueError):
        raise PublicacaoRecusada(Motivo.CONFIGURACAO_INVALIDA) from None
    try:
        falas = carregar_roteiro(roteiro)
    except (OSError, ValueError):
        raise PublicacaoRecusada(Motivo.ROTEIRO_INVALIDO) from None
    engine = _engine_dos_comandos(ambiente)
    try:
        if not tem_catalogo(engine, ligacao.escopo):
            raise PublicacaoRecusada(Motivo.SEM_CATALOGO)
        publicada = publicar_copiloto(
            engine,
            ligacao,
            conteudo,
            autor=quem,
            casos=carregar_casos().casos,
            simular=simulacao_no_terminal(engine, ligacao, falas, perguntar),
            provedor_dos_evals=provedor_dos_evals,
        )
        loja = ligacao.escopo.loja.id
        saida.copiloto_publicado(
            conta, ligacao.escopo.marca.id, loja, publicada.versao, publicada.identificador
        )
        with transacao(engine, conta, somente_leitura=True) as tx:
            if not conversas.bot_autorizado(tx, ligacao.bot_id, ligacao.escopo):
                saida.copiloto_sem_cracha(conta, loja)
    finally:
        engine.dispose()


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
