"""Cifra por conta: chave da conta embrulhada pela mestra, AES-GCM e chave do índice cego.

ADR-11, ADR-37, ADR-41 e ADR-95. Regra pura: sem banco, sem log, sem instrumentação (`base` fica
abaixo de `observabilidade`, ADR-85).

* **Chave da conta**: 256 bits sorteados (`os.urandom`), nunca derivados da mestra e da conta.
  Fica no cofre de segredos (`CofreDeChaves`, injetado pelo `bootstrap/`) só embrulhada pela chave
  mestra com AES-GCM, ligando o embrulho à conta pelo dado associado. Apagar a chave do cofre torna
  ilegível tudo o que foi cifrado com ela, inclusive nos backups do banco (ADR-11).
* **Dado**: AES-256-GCM com nonce aleatório de 96 bits por cifragem; a conta e um contexto opcional
  (`associado`, por exemplo tabela, linha e coluna) entram como dado associado, então o cifrado de
  uma linha copiado para outra linha ou outra conta não abre. Formato: versão (1 byte), nonce (12)
  e texto cifrado com a etiqueta (16). Qualquer falha de autenticação levanta `CifraIlegivel`;
  nunca se devolve texto parcial.
* **Separação de uso**: a chave do dado e a do índice cego saem da chave da conta por HKDF-SHA256
  com finalidades diferentes; a chave da conta nunca é usada direto. A chave do índice leva a
  conta e a versão (`chave_do_indice`), para a rotação da ADR-95.

Mensagens de exceção nunca trazem dado, chave nem cifrado.
"""

from __future__ import annotations

import os
from typing import NoReturn, Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from core.base.dominio.conta import validar_conta

TAMANHO_DA_CHAVE = 32
"""Bytes da chave mestra, da chave da conta e das chaves derivadas (256 bits)."""

_VERSAO = b"\x01"
_NONCE = 12
_ETIQUETA = 16
_MINIMO_CIFRADO = len(_VERSAO) + _NONCE + _ETIQUETA
_SEPARADOR = b"\x1f"
_VERSAO_MAXIMA_DO_INDICE = 0xFFFF

_AAD_EMBRULHO = b"fizzit/chave-da-conta/v1"
_AAD_DADO = b"fizzit/dado/v1"
_INFO_DADO = b"fizzit/hkdf/cifra-de-dado/v1"
_INFO_INDICE = b"fizzit/hkdf/indice-cego"


class CofreDeChaves(Protocol):
    """Onde a chave de cada conta fica, já embrulhada pela chave mestra.

    Em produção é o cofre de segredos, num adaptador do `bootstrap/` (tarefa futura); nos testes,
    um dicionário. O adaptador real deve gravar só se a conta ainda não tem chave (criação
    condicional): sobrescrever a chave de uma conta torna ilegível o que já foi cifrado com ela.
    """

    def ler(self, conta: str) -> bytes | None:
        """Chave embrulhada da conta, ou `None` se não existe ou foi apagada."""
        ...

    def gravar(self, conta: str, embrulhada: bytes) -> None:
        """Guarda a chave embrulhada da conta."""
        ...

    def apagar(self, conta: str) -> None:
        """Apaga a chave da conta (exclusão da conta, ADR-11)."""
        ...


class CifraIlegivel(Exception):
    """Cifrado que não abre: chave errada, outra conta, outro contexto, alterado ou truncado."""


class ChaveDaContaAusente(Exception):
    """A conta não tem chave no cofre (nunca criada ou apagada)."""


class ChaveJaExiste(Exception):
    """A conta já tem chave: criar de novo perderia o que foi cifrado com ela."""


class ChaveDeOutraConta(Exception):
    """A chave recebida não é da conta da transação; levantada antes de tocar no banco."""


class ChaveMestraInvalida(ValueError):
    """Chave mestra sem 32 bytes. O texto da exceção nunca inclui a chave."""


def _hkdf(material: bytes, info: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=TAMANHO_DA_CHAVE, salt=None, info=info).derive(
        material
    )


class ChaveDaConta:
    """Chave da conta, opaca. `repr` e `str` mostram só a conta, nunca o material.

    Sai de `chave_da_conta`; não se serializa (pickle) para não parar em fila, cache ou log.
    """

    __slots__ = ("_conta", "_dado", "_material")

    def __init__(self, conta: str, material: bytes) -> None:
        if len(material) != TAMANHO_DA_CHAVE:
            raise CifraIlegivel("chave da conta com tamanho inválido")
        self._conta = validar_conta(conta)
        self._material = bytes(material)
        self._dado = _hkdf(self._material, _INFO_DADO)

    @property
    def conta(self) -> str:
        return self._conta

    def __repr__(self) -> str:
        return f"ChaveDaConta(conta={self._conta!r})"

    __str__ = __repr__

    def __reduce__(self) -> NoReturn:
        raise TypeError("ChaveDaConta não se serializa")


def _conferir_mestra(mestra: bytes) -> bytes:
    if not isinstance(mestra, bytes) or len(mestra) != TAMANHO_DA_CHAVE:
        raise ChaveMestraInvalida(f"a chave mestra precisa de {TAMANHO_DA_CHAVE} bytes")
    return mestra


def _selar(chave: bytes, dado: bytes, associado: bytes) -> bytes:
    nonce = os.urandom(_NONCE)
    return _VERSAO + nonce + AESGCM(chave).encrypt(nonce, dado, associado)


def _abrir(chave: bytes, cifrado: bytes, associado: bytes) -> bytes:
    if len(cifrado) < _MINIMO_CIFRADO or cifrado[:1] != _VERSAO:
        raise CifraIlegivel("cifrado fora do formato")
    nonce, corpo = cifrado[1 : 1 + _NONCE], cifrado[1 + _NONCE :]
    try:
        return AESGCM(chave).decrypt(nonce, corpo, associado)
    except InvalidTag:
        raise CifraIlegivel("cifrado não abre com esta chave") from None


def _aad_do_embrulho(conta: str) -> bytes:
    return _AAD_EMBRULHO + _SEPARADOR + conta.encode()


def criar_chave_da_conta(cofre: CofreDeChaves, mestra: bytes, conta: str) -> None:
    """Sorteia a chave da conta, embrulha com a mestra e grava no cofre.

    Se a conta já tem chave, levanta `ChaveJaExiste` sem sobrescrever. Depois de gravar, relê:
    se outra chave foi gravada ao mesmo tempo, também levanta `ChaveJaExiste`.
    """
    conta = validar_conta(conta)
    _conferir_mestra(mestra)
    if cofre.ler(conta) is not None:
        raise ChaveJaExiste("a conta já tem chave")
    embrulhada = _selar(mestra, os.urandom(TAMANHO_DA_CHAVE), _aad_do_embrulho(conta))
    cofre.gravar(conta, embrulhada)
    if cofre.ler(conta) != embrulhada:
        raise ChaveJaExiste("outra chave foi gravada para a conta ao mesmo tempo")


def chave_da_conta(cofre: CofreDeChaves, mestra: bytes, conta: str) -> ChaveDaConta:
    """Lê e desembrulha a chave da conta.

    Sem chave no cofre levanta `ChaveDaContaAusente`; mestra errada ou embrulho de outra conta
    levantam `CifraIlegivel`.
    """
    conta = validar_conta(conta)
    _conferir_mestra(mestra)
    embrulhada = cofre.ler(conta)
    if embrulhada is None:
        raise ChaveDaContaAusente("a conta não tem chave no cofre")
    material = _abrir(mestra, bytes(embrulhada), _aad_do_embrulho(conta))
    return ChaveDaConta(conta, material)


def _aad_do_dado(chave: ChaveDaConta, associado: bytes) -> bytes:
    return _SEPARADOR.join((_AAD_DADO, chave.conta.encode(), associado))


def cifrar(chave: ChaveDaConta, dado: bytes, *, associado: bytes = b"") -> bytes:
    """Cifra `dado` com a chave da conta (AES-GCM, nonce aleatório); resultado vai em `bytea`.

    `associado` liga o cifrado a um contexto (tabela, linha, coluna): `decifrar` precisa do mesmo.
    """
    return _selar(chave._dado, bytes(dado), _aad_do_dado(chave, bytes(associado)))


def decifrar(chave: ChaveDaConta, cifrado: bytes, *, associado: bytes = b"") -> bytes:
    """Abre o cifrado só com a chave da conta que cifrou e o mesmo `associado`.

    Chave de outra conta, contexto diferente, cifrado alterado, truncado ou vazio levantam
    `CifraIlegivel`; nunca devolve texto parcial.
    """
    return _abrir(chave._dado, bytes(cifrado), _aad_do_dado(chave, bytes(associado)))


def chave_do_indice(chave: ChaveDaConta, *, versao: int = 1) -> bytes:
    """Chave do índice cego da conta (HKDF da chave da conta, por versão), com 32 bytes.

    É a que se passa a `contracts.privacidade.indice_cego` com a mesma `versao` (ADR-95).
    """
    if isinstance(versao, bool) or not 1 <= versao <= _VERSAO_MAXIMA_DO_INDICE:
        raise ValueError(f"versão do índice vai de 1 a {_VERSAO_MAXIMA_DO_INDICE}")
    info = _SEPARADOR.join((_INFO_INDICE, versao.to_bytes(2, "big"), chave.conta.encode()))
    return _hkdf(chave._material, info)
