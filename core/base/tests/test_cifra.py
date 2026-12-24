"""Aceite da C0.4b: cifra com a chave da conta (ADR-11, ADR-37, ADR-41, ADR-95).

Escritos antes do código: falham até a C0.4b existir. Dados pessoais fictícios montados em tempo
de execução, nunca como literal.

Contrato esperado de `core.base.api` (camada 12; sem banco, sem log, sem instrumentação):

- `CofreDeChaves` (`Protocol`): onde a chave de cada conta fica guardada **já embrulhada** pela
  chave mestra (cofre de segredos em produção, injetado pelo `bootstrap/`; dicionário nos testes).
  `ler(conta: str) -> bytes | None` (`None` quando a chave não existe ou foi apagada),
  `gravar_se_ausente(conta: str, embrulhada: bytes) -> bool` (compare-and-set: `False` sem
  sobrescrever quando a conta já tem chave; revisão de segurança do PR #37, item 3) e
  `apagar(conta: str) -> None`. O `gravar` do cofre de teste só simula cópia indevida no cofre.
- `criar_chave_da_conta(cofre, mestra: bytes, conta: str) -> None`: sorteia uma chave aleatória
  de 256 bits para a conta (nunca derivada de forma determinística da mestra e da conta: apagar
  a chave precisa tornar o dado ilegível, inclusive em backup), embrulha com a `mestra` ligando o
  embrulho à conta (dado associado) e grava no cofre. Se a conta já tem chave, levanta
  `ChaveJaExiste` sem sobrescrever: sobrescrever a chave perde o dado da conta.
- `chave_da_conta(cofre, mestra: bytes, conta: str) -> ChaveDaConta`: lê e desembrulha. Sem chave
  no cofre levanta `ChaveDaContaAusente`; mestra errada ou embrulho de outra conta levantam
  `CifraIlegivel`.
- `ChaveDaConta`: objeto opaco com `conta: str`; `repr` e `str` nunca mostram o material da chave.
- `cifrar(chave: ChaveDaConta, dado: bytes, *, associado: bytes) -> bytes`: cifra autenticada
  (AEAD) com nonce aleatório; o mesmo dado cifrado duas vezes dá resultados diferentes; a conta
  da chave entra como dado associado. A coluna que guarda o resultado é `bytea`.
- `decifrar(chave: ChaveDaConta, cifrado: bytes, *, associado: bytes) -> bytes`: devolve o dado só
  com a chave da conta que cifrou. Chave de outra conta, cifrado alterado, truncado ou vazio
  levantam `CifraIlegivel`; nunca devolve texto. A mensagem da exceção não traz dado, chave nem
  cifrado.
- `chave_do_indice(chave: ChaveDaConta, *, versao: int = 1) -> bytes`: chave do índice cego da
  conta, derivada da chave da conta (HKDF), com 32 bytes ou mais; é a que se passa a
  `contracts.privacidade.indice_cego` (ADR-95). Contas diferentes têm chaves de índice diferentes.
- `ChaveDeOutraConta`: levantada pela `api` de um módulo quando a `ChaveDaConta` recebida não é da
  conta da transação (`conta_da_transacao(tx)`), antes de tocar no banco.
"""

from __future__ import annotations

import os
import re
import secrets

import pytest

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"


class _Cofre:
    """Cofre em memória; cumpre `CofreDeChaves` por estrutura."""

    def __init__(self) -> None:
        self.guardadas: dict[str, bytes] = {}

    def ler(self, conta: str) -> bytes | None:
        return self.guardadas.get(conta)

    def gravar(self, conta: str, embrulhada: bytes) -> None:
        self.guardadas[conta] = embrulhada

    def gravar_se_ausente(self, conta: str, embrulhada: bytes) -> bool:
        if conta in self.guardadas:
            return False
        self.guardadas[conta] = embrulhada
        return True

    def apagar(self, conta: str) -> None:
        self.guardadas.pop(conta, None)


def _dado_pessoal() -> bytes:
    digitos = f"{secrets.randbelow(10**8):08d}"
    telefone = "55" + "11" + "9" + digitos
    return f"Cliente Teste {digitos[:4]} | {telefone}".encode()


def test_dado_cifrado_com_a_chave_de_uma_conta_nao_abre_com_a_de_outra() -> None:
    from core.base.api import (
        CifraIlegivel,
        chave_da_conta,
        chave_do_indice,
        cifrar,
        criar_chave_da_conta,
        decifrar,
    )

    cofre, mestra = _Cofre(), os.urandom(32)
    criar_chave_da_conta(cofre, mestra, A)
    criar_chave_da_conta(cofre, mestra, B)
    chave_a, chave_b = chave_da_conta(cofre, mestra, A), chave_da_conta(cofre, mestra, B)
    assert (chave_a.conta, chave_b.conta) == (A, B)

    dado = _dado_pessoal()
    cifrado_a = cifrar(chave_a, dado, associado=b"")
    assert decifrar(chave_a, cifrado_a, associado=b"") == dado
    assert dado not in cifrado_a and dado.hex().encode() not in cifrado_a
    assert cifrar(chave_a, dado, associado=b"") != cifrado_a, "cifra determinística vaza igualdade"

    with pytest.raises(CifraIlegivel) as erro:
        decifrar(chave_b, cifrado_a, associado=b"")
    assert dado.decode() not in str(erro.value)
    with pytest.raises(CifraIlegivel):
        decifrar(chave_a, cifrar(chave_b, dado, associado=b""), associado=b"")

    # Cifrado alterado, truncado ou vazio não abre nem com a chave certa.
    alterado = bytes([cifrado_a[0] ^ 1]) + cifrado_a[1:]
    for estragado in (alterado, cifrado_a[:-1], b""):
        with pytest.raises(CifraIlegivel):
            decifrar(chave_a, estragado, associado=b"")

    # O embrulho da chave é ligado à conta: copiado para outra conta no cofre, não abre.
    cofre.gravar(B, cofre.guardadas[A])
    with pytest.raises(CifraIlegivel):
        chave_da_conta(cofre, mestra, B)

    # O material da chave nunca aparece no repr nem no str (nem em bytes, nem em hex, nem base64).
    for texto in (repr(chave_a), str(chave_a)):
        assert "\\x" not in texto and not re.search(r"[0-9A-Za-z+/=_-]{32,}", texto), texto

    # A chave do índice é derivada da chave da conta, por conta e com 256 bits ou mais.
    indice_a, indice_b = chave_do_indice(chave_a), chave_do_indice(chave_b)
    assert len(indice_a) >= 32 and len(indice_b) >= 32
    assert indice_a != indice_b
    assert chave_do_indice(chave_a) == indice_a, "a chave do índice é estável na mesma versão"
    assert chave_do_indice(chave_a, versao=2) != indice_a


def test_sem_chave_da_conta_o_dado_fica_ilegivel() -> None:
    from core.base.api import (
        ChaveDaContaAusente,
        ChaveJaExiste,
        CifraIlegivel,
        chave_da_conta,
        cifrar,
        criar_chave_da_conta,
        decifrar,
    )

    cofre, mestra = _Cofre(), os.urandom(32)
    criar_chave_da_conta(cofre, mestra, A)
    dado = _dado_pessoal()
    cifrado = cifrar(chave_da_conta(cofre, mestra, A), dado, associado=b"")
    embrulhada = cofre.guardadas[A]

    # Criar de novo não sobrescreve a chave em uso.
    with pytest.raises(ChaveJaExiste):
        criar_chave_da_conta(cofre, mestra, A)
    assert cofre.guardadas[A] == embrulhada

    # Mestra errada não desembrulha a chave da conta.
    with pytest.raises(CifraIlegivel):
        chave_da_conta(cofre, os.urandom(32), A)

    # Apagada a chave da conta, nada mais a abre (ADR-11).
    cofre.apagar(A)
    with pytest.raises(ChaveDaContaAusente) as erro:
        chave_da_conta(cofre, mestra, A)
    assert dado.decode() not in str(erro.value)

    # Chave nova para a mesma conta, com a mesma mestra, é outra chave: o dado antigo segue
    # ilegível. Se a chave fosse derivada de mestra e conta, apagar não protegeria o backup.
    criar_chave_da_conta(cofre, mestra, A)
    assert cofre.guardadas[A] != embrulhada
    with pytest.raises(CifraIlegivel):
        decifrar(chave_da_conta(cofre, mestra, A), cifrado, associado=b"")
