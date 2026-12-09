"""Fixtures dos testes de `contatos`: cofre fictício, chave mestra de teste e pessoa fictícia."""

from __future__ import annotations

import os

import pytest

from core.contatos.tests.apoio import CofreFicticio, PessoaFicticia, nova_pessoa


@pytest.fixture
def cofre() -> CofreFicticio:
    return CofreFicticio()


@pytest.fixture
def mestra() -> bytes:
    """Chave mestra de teste, sorteada por teste; em produção ela vem do cofre (ADR-11)."""
    return os.urandom(32)


@pytest.fixture
def pessoa() -> PessoaFicticia:
    return nova_pessoa()
