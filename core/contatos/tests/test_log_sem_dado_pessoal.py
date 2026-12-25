"""Aceite da C0.4b: dado pessoal nunca cru em log (ADR-11, ADR-37, ADR-85, ADR-95).

Escrito antes do código: falha até a C0.4b existir. Usa a `api` de `contatos` descrita no topo de
`test_indice_cego.py` e a cifra de `core.base.api` descrita em `core/base/tests/test_cifra.py`.

O que prova: com o log da aplicação em `DEBUG` e o log de SQL do SQLAlchemy ligado (que registra
cada comando com os parâmetros), registrar, buscar, ler e recusar um contato não deixa telefone,
nome, endereço nem e-mail crus em nenhum registro, nem na mensagem das exceções que sobem para
quem chama (é delas que o log e o trace tiram texto). Se a cifra ou o índice fossem calculados no
banco com o valor em claro como parâmetro, o log de SQL o mostraria. Atributo de trace já é
filtrado por lista de permissão em `core/observabilidade` (`SpanSeguro`), e evento de aprendizado
ainda não existe no core; quando existir, entra aqui.
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import Engine

from core.contatos.tests.apoio import CofreFicticio, PessoaFicticia, nova_pessoa

if TYPE_CHECKING:
    from core.base.api import ChaveDaConta

pytestmark = pytest.mark.banco

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"


def _chaves(cofre: CofreFicticio, *contas: str) -> dict[str, ChaveDaConta]:
    from core.base.api import chave_da_conta, criar_chave_da_conta

    mestra = os.urandom(32)
    for conta in contas:
        criar_chave_da_conta(cofre, mestra, conta)
    return {conta: chave_da_conta(cofre, mestra, conta) for conta in contas}


def test_dado_pessoal_nao_aparece_cru_em_log(
    engine_app: Engine,
    cofre: CofreFicticio,
    pessoa: PessoaFicticia,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from contracts.privacidade import IdentificadorInvalido
    from core.base.api import ChaveDeOutraConta, transacao
    from core.contatos.api import buscar_por_telefone, ler_contato, registrar_contato

    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.INFO, logger="sqlalchemy.engine")
    chaves = _chaves(cofre, A, B)
    erros: list[BaseException] = []

    with transacao(engine_app, A) as tx:
        contato = registrar_contato(
            tx,
            chaves[A],
            telefone=pessoa.telefone,
            nome=pessoa.nome,
            email=pessoa.email,
            endereco=pessoa.endereco,
        ).id
        assert buscar_por_telefone(tx, chaves[A], pessoa.telefone_nacional) == contato
        assert ler_contato(tx, chaves[A], contato) is not None

    # Caminhos de erro: telefone e e-mail fora do formato, chave de outra conta.
    invalido = "+" + pessoa.telefone_normalizado + "000"  # 16 dígitos: fora do E.164
    with pytest.raises(IdentificadorInvalido) as telefone_invalido, transacao(engine_app, A) as tx:
        registrar_contato(tx, chaves[A], telefone=invalido, nome=pessoa.nome)
    erros.append(telefone_invalido.value)
    email_invalido = pessoa.email.replace("@", " ")
    with pytest.raises(IdentificadorInvalido) as email_ruim, transacao(engine_app, A) as tx:
        registrar_contato(tx, chaves[A], telefone=nova_pessoa().telefone, email=email_invalido)
    erros.append(email_ruim.value)
    with pytest.raises(ChaveDeOutraConta) as outra_conta, transacao(engine_app, A) as tx:
        registrar_contato(tx, chaves[B], telefone=pessoa.telefone, endereco=pessoa.endereco)
    erros.append(outra_conta.value)

    assert any(r.name.startswith("sqlalchemy.engine") for r in caplog.records), (
        "a captura do log de SQL não pegou nada: o teste não provaria a ausência"
    )
    registros = caplog.text + "".join(r.getMessage() + repr(r.__dict__) for r in caplog.records)
    textos_dos_erros = "".join(f"{e!s}{e!r}{e.args!r}" for e in erros)
    formas = [*pessoa.formas_em_claro(), invalido, email_invalido]
    for forma in formas:
        assert forma not in registros, "dado pessoal cru no log"
        assert forma.encode().hex() not in registros, "dado pessoal em hex no log"
        assert forma not in textos_dos_erros, "dado pessoal cru na mensagem de erro"
