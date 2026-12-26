"""Aceite da C0.4c: diretório de rotas com uma célula e vínculos fixos (ADR-52, ADR-59, ADR-81).

Escrito antes do código (risco alto): estes testes falham até `controle.api` existir. Contrato
esperado da implementação, além do contrato de rotas v1 (`contracts/rotas.py`):

`controle.api`
- `aplicar_esquema(conexao: sqlalchemy.Connection) -> None`: cria as tabelas do schema `controle`
  numa conexão do papel dono (`fizzit_controle_dono`), em `AUTOCOMMIT`, com o schema já criado
  pelo provisionamento. O DDL vive em `controle/` (o plano de controle tem banco e papéis
  próprios, ADR-81 e ADR-94); ele não entra em `migrations/core/` nem usa a RLS por conta do core.
- `Diretorio(engine: sqlalchemy.Engine, *, celula: str)`: implementa `DiretorioDeRotas` e
  `CadastroDeVinculos` v1 para uma célula. O `engine` é do papel `fizzit_controle`.
  - Ao ser criado, carrega do banco a cópia dos vínculos da célula. `resolver` responde só dessa
    cópia em memória: nenhum comando SQL por mensagem (ADR-59). `recarregar() -> None` renova a
    cópia em lote; antes dela, um vínculo criado por outro processo ainda é `ContaDesconhecida`.
  - `vincular` grava numa transação curta e própria e atualiza a cópia local. A autoridade é o
    banco: unicidade exata de `(namespace, conexao)` (colação determinística, sem `citext` nem
    colação que ignore maiúsculas). Duas chamadas concorrentes, de processos diferentes, para a
    mesma origem com canais diferentes dão exatamente um sucesso e uma `ReatribuicaoDesabilitada`
    (nunca `IntegrityError` nem outro erro vazando); a perdedora não altera o vínculo vencedor.
  - Vínculo nasce com `geracao` 1; não há troca, remoção nem renovação de validade (F0, ADR-59).

Banco do controle: só guarda contas, células e vínculos. Cada coluna do schema `controle` tem
`COMMENT ON COLUMN ... IS 'classe:publica'` ou `'classe:interna'` (as classes de
`contracts.rotas.CLASSES_DO_DIRETORIO`); nenhuma coluna `json`, `jsonb` ou `bytea`, nenhuma tabela
ou coluna de conversa, pedido, cliente, contato, mensagem, texto, telefone, e-mail ou documento.

As fixtures (`controle/tests/conftest.py`) provisionam o schema `controle` e os papéis no Postgres
de teste e dão a cada diretório um engine próprio com pool de uma conexão.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import Engine, event, text

from contracts.canal import CanalRef
from contracts.fakes.rotas import casos_de_contrato, origem_ficticia
from contracts.rotas import (
    CLASSES_DO_DIRETORIO,
    CadastroDeVinculos,
    ContaDesconhecida,
    DiretorioDeRotas,
    OrigemAutenticada,
    OrigemNaoAutenticada,
    ReatribuicaoDesabilitada,
    RotaResolvida,
)

pytestmark = pytest.mark.banco

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
CELULA = "celula-0001"
CANAL_A = CanalRef(tenant_id=A, id="canal-0001")
OUTRO_CANAL_A = CanalRef(tenant_id=A, id="canal-0002")
CANAL_B = CanalRef(tenant_id=B, id="canal-0001")

AbrirDiretorio = Callable[..., Any]


def _contar_sql(engine: Engine) -> list[str]:
    """Registra todo comando SQL que o engine manda ao banco a partir de agora."""
    comandos: list[str] = []

    def anotar(_con: Any, _cursor: Any, sql: str, *_: Any) -> None:
        comandos.append(sql)

    event.listen(engine, "before_cursor_execute", anotar)
    return comandos


def test_celula_unica_com_vinculos_fixos_resolve_a_conta_da_origem_autenticada(
    novo_diretorio: AbrirDiretorio, engine_controle: Callable[[], Engine]
) -> None:
    from controle.api import Diretorio

    origem_a = origem_ficticia("inbox-0001")
    origem_b = origem_ficticia("inbox-0002")
    origem_c = origem_ficticia("inbox-0003")
    sem_vinculo = origem_ficticia("inbox-0009")

    provisionamento = novo_diretorio()
    assert isinstance(provisionamento, DiretorioDeRotas)
    assert isinstance(provisionamento, CadastroDeVinculos)
    rota_a = provisionamento.vincular(origem_a, CANAL_A)
    rota_b = provisionamento.vincular(origem_b, CANAL_B)
    assert isinstance(rota_a, RotaResolvida)
    assert (rota_a.origem, rota_a.tenant_id, rota_a.canal) == (origem_a, A, CANAL_A)
    assert (rota_a.celula, rota_a.geracao) == (CELULA, 1)
    assert (rota_b.tenant_id, rota_b.canal, rota_b.celula) == (B, CANAL_B, CELULA)
    assert rota_a.vinculo != rota_b.vinculo

    # Outro processo da célula (reinício): carrega os vínculos gravados no banco.
    engine = engine_controle()
    celula = Diretorio(engine, celula=CELULA)
    assert celula.resolver(origem_a) == rota_a
    assert celula.resolver(origem_b) == rota_b

    # Resolver não consulta o banco por mensagem (ADR-59): só a cópia carregada em lote.
    comandos = _contar_sql(engine)
    for _ in range(50):
        assert celula.resolver(origem_a) == rota_a
        assert celula.resolver(sem_vinculo) == ContaDesconhecida(origem=sem_vinculo)
    assert comandos == [], f"resolver consultou o banco por mensagem: {comandos[:3]}"

    # Vínculo novo criado por outro processo só aparece depois da renovação em lote.
    rota_c = provisionamento.vincular(origem_c, CANAL_A)
    assert celula.resolver(origem_c) == ContaDesconhecida(origem=origem_c)
    celula.recarregar()
    assert celula.resolver(origem_c) == rota_c
    assert celula.resolver(origem_a) == rota_a

    # Nunca conta padrão: origem sem vínculo, outro namespace ou só maiúsculas diferentes.
    for desconhecida in (
        sem_vinculo,
        origem_ficticia("inbox-0001", "chatwoot:instalacao-0002"),
        origem_ficticia("INBOX-0001"),
    ):
        assert celula.resolver(desconhecida) == ContaDesconhecida(origem=desconhecida)

    # Origem que não chegou autenticada é recusada, sem consulta.
    crua: Any = origem_a.model_dump()
    with pytest.raises(OrigemNaoAutenticada):
        celula.resolver(crua)


def test_contas_lista_so_as_da_celula_direto_do_banco(
    novo_diretorio: AbrirDiretorio, engine_controle: Callable[[], Engine]
) -> None:
    from controle.api import Diretorio

    novo_diretorio()  # limpa o banco
    assert Diretorio(engine_controle(), celula=CELULA).contas() == []

    provisionamento = novo_diretorio()
    provisionamento.vincular(origem_ficticia("inbox-0001"), CANAL_B)
    provisionamento.vincular(origem_ficticia("inbox-0002"), CANAL_A)
    provisionamento.vincular(origem_ficticia("inbox-0003"), CANAL_A)

    # Sem `recarregar()`: a restauração precisa do que está gravado, sem repetir a conta.
    assert Diretorio(engine_controle(), celula=CELULA).contas() == sorted([A, B])
    assert Diretorio(engine_controle(), celula="celula-outra").contas() == []


def test_reatribuicao_de_vinculo_desabilitada(
    novo_diretorio: AbrirDiretorio, engine_admin_controle: Engine
) -> None:
    origem = origem_ficticia("inbox-0001")
    # Processo da célula aberto antes do vínculo: a cópia dele não conhece a origem.
    atrasado = novo_diretorio()
    provisionamento = novo_diretorio()
    criada = provisionamento.vincular(origem, CANAL_A)

    for canal in (CANAL_B, OUTRO_CANAL_A):
        with pytest.raises(ReatribuicaoDesabilitada):
            provisionamento.vincular(origem, canal)
        # A autoridade é o banco, não a cópia local desatualizada.
        with pytest.raises(ReatribuicaoDesabilitada):
            atrasado.vincular(origem, canal)

    # Repetir o mesmo vínculo é idempotente, em qualquer processo, e não cria outro.
    assert provisionamento.vincular(origem, CANAL_A) == criada
    assert atrasado.vincular(origem, CANAL_A) == criada

    # A unicidade é exata: maiúscula diferente é outra origem e pode ter outro canal.
    maiuscula = origem_ficticia("INBOX-0001")
    outra = provisionamento.vincular(maiuscula, CANAL_B)
    assert outra.tenant_id == B and outra.vinculo != criada.vinculo

    reaberto = novo_diretorio()
    assert reaberto.resolver(origem) == criada
    assert reaberto.resolver(origem).geracao == 1
    assert reaberto.resolver(maiuscula) == outra
    assert _linhas_com_conexao(engine_admin_controle, origem) == 1
    assert _linhas_com_conexao(engine_admin_controle, maiuscula) == 1


def _linhas_com_conexao(admin: Engine, origem: OrigemAutenticada) -> int:
    """Quantas linhas do schema `controle` guardam exatamente esta origem (byte a byte)."""
    with admin.connect() as con:
        tabelas = [
            str(r[0])
            for r in con.execute(
                text(
                    "SELECT table_name FROM information_schema.columns "
                    "WHERE table_schema = 'controle' AND column_name = 'conexao' "
                    "AND table_name IN (SELECT table_name FROM information_schema.columns "
                    "WHERE table_schema = 'controle' AND column_name = 'namespace')"
                )
            )
        ]
        assert tabelas, "nenhuma tabela do controle tem as colunas namespace e conexao"
        total = 0
        for tabela in tabelas:
            total += int(
                con.execute(
                    text(
                        f'SELECT count(*) FROM controle."{tabela}" '
                        "WHERE namespace = :n AND conexao = :c"
                    ),
                    {"n": origem.namespace, "c": origem.conexao},
                ).scalar_one()
            )
    return total


PROIBIDOS_NO_NOME = (
    "conversa",
    "pedido",
    "cliente",
    "contato",
    "mensagem",
    "texto",
    "conteudo",
    "corpo",
    "payload",
    "telefone",
    "wa_id",
    "email",
    "endereco",
    "documento",
    "cpf",
    "cnpj",
)


def test_diretorio_nao_guarda_conversa_pedido_nem_cliente(
    engine_admin_controle: Engine, novo_diretorio: AbrirDiretorio
) -> None:
    novo_diretorio().vincular(origem_ficticia("inbox-0001"), CANAL_A)
    classes = {f"classe:{c.value}" for c in CLASSES_DO_DIRETORIO}
    with engine_admin_controle.connect() as con:
        colunas = con.execute(
            text(
                "SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), "
                "col_description(c.oid, a.attnum), co.collname, co.collisdeterministic "
                "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "JOIN pg_attribute a ON a.attrelid = c.oid "
                "LEFT JOIN pg_collation co ON co.oid = a.attcollation "
                "WHERE n.nspname = 'controle' AND c.relkind IN ('r', 'p') "
                "AND a.attnum > 0 AND NOT a.attisdropped ORDER BY 1, 2"
            )
        ).all()
    assert colunas, "o schema controle não tem tabelas"
    tabelas = {str(linha[0]) for linha in colunas}
    assert any(
        {"namespace", "conexao"} <= {str(c[1]) for c in colunas if c[0] == t} for t in tabelas
    ), "nenhuma tabela guarda o vínculo por namespace e conexao"
    for tabela, coluna, tipo, comentario, colacao, deterministica in colunas:
        lugar = f"controle.{tabela}.{coluna}"
        assert comentario in classes, f"{lugar} sem classe do diretório: {comentario!r}"
        nome = f"{tabela}.{coluna}".lower()
        assert not any(p in nome for p in PROIBIDOS_NO_NOME), f"{lugar} sugere dado de conta"
        assert tipo not in ("json", "jsonb", "bytea"), f"{lugar} do tipo {tipo} esconde conteúdo"
        assert tipo != "citext", f"{lugar} compara sem maiúsculas"
        if colacao is not None:
            assert deterministica, f"{lugar} com colação não determinística ({colacao})"


def test_diretorio_passa_nos_casos_de_contrato_das_rotas(
    novo_diretorio: AbrirDiretorio, limpar_controle: Callable[[], None]
) -> None:
    casos = casos_de_contrato()
    assert len(casos) >= 9
    falhas: list[str] = []
    for caso in casos:
        limpar_controle()
        resultado = caso.executar(novo_diretorio())
        try:
            caso.verificar(resultado)
        except AssertionError as erro:
            falhas.append(f"{caso.nome}: {erro}")
    assert falhas == [], "contrato de rotas v1 falhou em: " + "; ".join(falhas)


RODADAS = 300


def _disputar(
    primeiro: Any, segundo: Any, origem: OrigemAutenticada, canais: tuple[CanalRef, CanalRef]
) -> list[Any]:
    """Dois diretórios largam juntos e vinculam a mesma origem a canais diferentes."""
    largada = threading.Barrier(2)
    saidas: list[Any] = [None, None]

    def tentar(indice: int, diretorio: Any, canal: CanalRef) -> None:
        largada.wait()
        try:
            saidas[indice] = diretorio.vincular(origem, canal)
        except Exception as erro:  # noqa: BLE001 - o tipo do erro é o que se confere
            saidas[indice] = erro

    threads = [
        threading.Thread(target=tentar, args=(0, primeiro, canais[0])),
        threading.Thread(target=tentar, args=(1, segundo, canais[1])),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(t.is_alive() for t in threads), "disputa travou"
    return saidas


def test_vincular_concorrente_na_mesma_origem_tem_um_so_sucesso_no_banco(
    novo_diretorio: AbrirDiretorio, engine_admin_controle: Engine
) -> None:
    # Dois processos da célula, cada um com o seu engine: só o banco pode desempatar.
    primeiro, segundo = novo_diretorio(), novo_diretorio()
    disputas: list[tuple[CanalRef, CanalRef]] = [(CANAL_A, CANAL_B), (CANAL_A, OUTRO_CANAL_A)]
    vencedores: dict[OrigemAutenticada, CanalRef] = {}

    for rodada in range(RODADAS):
        origem = origem_ficticia(f"inbox-{rodada:05d}")
        canais = disputas[rodada % 2]
        saidas = _disputar(primeiro, segundo, origem, canais)

        sucessos = [s for s in saidas if isinstance(s, RotaResolvida)]
        recusas = [s for s in saidas if isinstance(s, ReatribuicaoDesabilitada)]
        assert len(sucessos) == 1 and len(recusas) == 1, f"rodada {rodada}: {saidas!r}"
        vencedora = sucessos[0]
        assert vencedora.origem == origem and vencedora.canal in canais
        assert vencedora.geracao == 1
        vencedores[origem] = vencedora.canal

    reaberto = novo_diretorio()
    for origem, canal in vencedores.items():
        rota = reaberto.resolver(origem)
        assert isinstance(rota, RotaResolvida) and rota.canal == canal, origem.conexao
    for origem in vencedores:
        assert _linhas_com_conexao(engine_admin_controle, origem) == 1, origem.conexao
