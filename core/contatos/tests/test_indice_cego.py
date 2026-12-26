"""Aceite da C0.4b: índice cego por conta e nenhum dado pessoal em claro (ADR-11, ADR-37, ADR-95).

Escritos antes do código: falham até a C0.4b existir. Dados pessoais fictícios montados em tempo
de execução (`apoio.nova_pessoa`). Cifra, cofre e chave do índice seguem o contrato de
`core.base.api` descrito no topo de `core/base/tests/test_cifra.py`.

Contrato esperado de `core.contatos.api`:

- `registrar_contato(tx, chave: ChaveDaConta, *, telefone: str, nome: str | None = None,
  email: str | None = None, endereco: str | None = None) -> ContatoRegistrado`: grava o contato
  da conta da transação. Telefone e e-mail ganham coluna cifrada com a chave da conta (`bytea`,
  classe `pessoal`) e coluna de índice cego (`text`, classe `pessoal`, valor `v<n>:<64 hex>`)
  calculada por `contracts.privacidade.indice_cego` com `core.base.api.chave_do_indice(chave)`.
  Nome e endereço ficam só cifrados (`bytea`, classe `pessoal`): não se busca por eles. O índice é
  calculado na aplicação e vai ao banco como parâmetro; nenhum valor em claro vai ao SQL, nem como
  parâmetro. Unicidade por `(tenant_id, índice do telefone)`: registrar de novo o mesmo telefone
  (em qualquer grafia) devolve o mesmo id. Telefone ou e-mail fora do formato levantam
  `contracts.privacidade.IdentificadorInvalido`, cuja mensagem não traz o valor.
- `buscar_por_telefone(tx, chave: ChaveDaConta, telefone: str) -> uuid.UUID | None`: busca por
  igualdade do índice cego, com `tenant_id` da transação: nunca valor em claro, `LIKE`, `ILIKE`,
  `SIMILAR TO`, expressão regular, prefixo nem ordenação pelo índice. `None` se não há contato.
- `ler_contato(tx, chave: ChaveDaConta, contato_id: UUID) -> DadosDoContato | None`: decifra com a
  chave da conta. `DadosDoContato` é imutável, com `telefone` (forma de `normalizar_telefone`),
  `nome`, `email` (forma de `normalizar_email`) e `endereco`; `repr` e `str` não mostram nenhum
  deles.
- Toda função recebe a transação da etapa e nunca confirma nem desfaz (ADR-82). Chave de outra
  conta levanta `core.base.api.ChaveDeOutraConta` antes de tocar no banco.
- Tabelas com prefixo `contatos_`, `tenant_id`, RLS forçada e classe de dado em toda coluna.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import Engine

from core.contatos.tests.apoio import (
    CLASSES_PESSOAIS,
    INDICE,
    CofreFicticio,
    Comando,
    PessoaFicticia,
    colunas_do_core,
    nova_pessoa,
    sql_capturado,
    vazamentos,
)

if TYPE_CHECKING:
    from core.base.api import ChaveDaConta

pytestmark = pytest.mark.banco

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
BUSCA_FROUXA = re.compile(
    r"\b(I?LIKE|SIMILAR\s+TO)\b"
    r"|\b(STARTS_WITH|STRPOS|POSITION|LEFT|RIGHT|SUBSTR|SUBSTRING)\s*\("
    r"|~|\^@",
    re.IGNORECASE,
)


def _chaves(cofre: CofreFicticio, mestra: bytes, *contas: str) -> dict[str, ChaveDaConta]:
    from core.base.api import chave_da_conta, criar_chave_da_conta

    for conta in contas:
        criar_chave_da_conta(cofre, mestra, conta)
    return {conta: chave_da_conta(cofre, mestra, conta) for conta in contas}


def _indice_esperado(chave: ChaveDaConta, telefone: str) -> str:
    from contracts.privacidade import FinalidadeDoIndice, indice_cego
    from core.base.api import chave_do_indice

    return indice_cego(FinalidadeDoIndice.TELEFONE, telefone, chave=chave_do_indice(chave))


def _em_claro(comandos: list[Comando], pessoa: PessoaFicticia) -> list[str]:
    """Comandos em que alguma forma em claro aparece no SQL ou num parâmetro."""
    achados = []
    for comando in comandos:
        for forma in pessoa.formas_em_claro():
            if forma in comando.sql or any(
                forma in p if isinstance(p, str) else forma.encode() in p
                for p in comando.parametros
            ):
                achados.append(f"{forma!r} em {comando.sql!r}")
    return achados


def _indices_visiveis(engine: Engine, conta: str) -> set[str]:
    """Valores no formato de índice cego nas colunas pessoais de `contatos_` vistas pela conta."""
    from core.base.api import transacao

    with transacao(engine, conta) as tx:
        colunas = colunas_do_core(tx)
    return {
        v
        for c in colunas
        if c.tabela.startswith("contatos_") and c.classe in CLASSES_PESSOAIS
        for v in c.valores
        if INDICE.fullmatch(v)
    }


def test_busca_por_telefone_usa_indice_cego_e_nunca_valor_em_claro(
    engine_app: Engine, cofre: CofreFicticio, mestra: bytes, pessoa: PessoaFicticia
) -> None:
    from core.base.api import transacao
    from core.contatos.api import buscar_por_telefone, ler_contato, registrar_contato

    chaves = _chaves(cofre, mestra, A, B)
    with sql_capturado(engine_app) as gravacao, transacao(engine_app, A) as tx:
        contato = registrar_contato(
            tx,
            chaves[A],
            telefone=pessoa.telefone,
            nome=pessoa.nome,
            email=pessoa.email,
            endereco=pessoa.endereco,
        ).id
    assert _em_claro(gravacao, pessoa) == []

    esperado = _indice_esperado(chaves[A], pessoa.telefone)
    with sql_capturado(engine_app) as busca, transacao(engine_app, A) as tx:
        # Outra grafia do mesmo número: a normalização do índice cego acha o mesmo contato.
        achado = buscar_por_telefone(tx, chaves[A], pessoa.telefone_nacional)
    assert achado == contato
    assert _em_claro(busca, pessoa) == []
    assert any(esperado in c.parametros for c in busca), "a busca não usou o índice cego da conta"
    frouxas = [c.sql for c in busca if BUSCA_FROUXA.search(c.sql)]
    assert frouxas == [], "busca por índice cego é só igualdade"

    # A coluna cifrada abre com a chave da conta e devolve o dado normalizado.
    with transacao(engine_app, A) as tx:
        dados = ler_contato(tx, chaves[A], contato)
        repetido = registrar_contato(tx, chaves[A], telefone=pessoa.telefone_normalizado).id
        outro = buscar_por_telefone(tx, chaves[A], nova_pessoa().telefone)
    assert dados is not None
    assert (dados.telefone, dados.nome, dados.endereco) == (
        pessoa.telefone_normalizado,
        pessoa.nome,
        pessoa.endereco,
    )
    assert dados.email == pessoa.email
    for forma in pessoa.formas_em_claro():
        assert forma not in repr(dados) and forma not in str(dados)
    assert repetido == contato, "o mesmo telefone, em outra grafia, é o mesmo contato"
    assert outro is None


def test_mesmo_telefone_em_duas_contas_gera_indices_diferentes(
    engine_app: Engine, cofre: CofreFicticio, mestra: bytes, pessoa: PessoaFicticia
) -> None:
    from core.base.api import ChaveDeOutraConta, transacao
    from core.contatos.api import buscar_por_telefone, registrar_contato

    chaves = _chaves(cofre, mestra, A, B)
    indice_a = _indice_esperado(chaves[A], pessoa.telefone)
    indice_b = _indice_esperado(chaves[B], pessoa.telefone)
    assert INDICE.fullmatch(indice_a) and INDICE.fullmatch(indice_b)
    assert indice_a != indice_b

    with transacao(engine_app, A) as tx:
        contato_a = registrar_contato(tx, chaves[A], telefone=pessoa.telefone).id
    with transacao(engine_app, B) as tx:
        contato_b = registrar_contato(tx, chaves[B], telefone=pessoa.telefone).id
    assert contato_a != contato_b

    # Cada conta guarda o índice da própria chave, e só ele.
    vistos_a, vistos_b = _indices_visiveis(engine_app, A), _indices_visiveis(engine_app, B)
    assert indice_a in vistos_a and indice_b not in vistos_a
    assert indice_b in vistos_b and indice_a not in vistos_b

    # A busca em cada conta usa o índice da própria conta e acha o próprio contato.
    for conta, contato, proprio, alheio in (
        (A, contato_a, indice_a, indice_b),
        (B, contato_b, indice_b, indice_a),
    ):
        with sql_capturado(engine_app) as busca, transacao(engine_app, conta) as tx:
            assert buscar_por_telefone(tx, chaves[conta], pessoa.telefone) == contato
        parametros = [p for c in busca for p in c.parametros]
        assert proprio in parametros and alheio not in parametros

    # Chave de outra conta é recusada antes do banco: nada se grava nem se busca com ela.
    with sql_capturado(engine_app) as recusa:
        with pytest.raises(ChaveDeOutraConta), transacao(engine_app, A) as tx:
            registrar_contato(tx, chaves[B], telefone=nova_pessoa().telefone)
        with pytest.raises(ChaveDeOutraConta), transacao(engine_app, A) as tx:
            buscar_por_telefone(tx, chaves[B], pessoa.telefone)
    assert not any("contatos_" in c.sql for c in recusa)


def test_nenhuma_coluna_pessoal_guarda_valor_em_claro(
    engine_app: Engine, cofre: CofreFicticio, mestra: bytes, pessoa: PessoaFicticia
) -> None:
    from core.base.api import transacao
    from core.contatos.api import registrar_contato

    chaves = _chaves(cofre, mestra, A)
    with transacao(engine_app, A) as tx:
        registrar_contato(
            tx,
            chaves[A],
            telefone=pessoa.telefone,
            nome=pessoa.nome,
            email=pessoa.email,
            endereco=pessoa.endereco,
        )
    with transacao(engine_app, A) as tx:
        colunas = colunas_do_core(tx)

    # A varredura vale para todo o schema `core`, guiada pela classe de cada coluna.
    pessoais = [c for c in colunas if c.classe in CLASSES_PESSOAIS]
    em_claro = [
        f"core.{c.tabela}.{c.coluna} ({c.tipo})"
        for c in pessoais
        if c.tipo != "bytea" and not all(INDICE.fullmatch(v) for v in c.valores)
    ]
    assert em_claro == [], "coluna pessoal só guarda cifra (bytea) ou índice cego"
    indice_fora_de_classe = [
        f"core.{c.tabela}.{c.coluna} (classe {c.classe})"
        for c in colunas
        if c.classe not in CLASSES_PESSOAIS and any(INDICE.fullmatch(v) for v in c.valores)
    ]
    assert indice_fora_de_classe == [], "índice cego é dado pessoal pseudonimizado (ADR-95)"

    # O contato foi de fato gravado em colunas pessoais cifradas e indexadas, não fora delas.
    do_contato = [c for c in pessoais if c.tabela.startswith("contatos_") and c.valores]
    assert any(c.tipo == "bytea" for c in do_contato), "contatos sem coluna pessoal cifrada"
    assert _indice_esperado(chaves[A], pessoa.telefone) in {
        v for c in do_contato for v in c.valores
    }

    # Nenhuma coluna do core, de qualquer classe, guarda uma forma em claro do dado pessoal.
    assert vazamentos(colunas, pessoa.formas_em_claro()) == []
