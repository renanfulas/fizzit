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
  com finalidades diferentes; a chave da conta nunca é usada direto. As duas levam a conta no
  `info` (a do índice também a versão, para a rotação da ADR-95): o mesmo material numa chave com a
  conta trocada deriva outras chaves e nada abre.
* **Imutável**: `ChaveDaConta` e `_Segredo` recusam atribuir e apagar atributo depois do
  `__init__` (`__slots__` sozinho não impede reatribuir `_conta`). `object.__setattr__` e a leitura
  de `_material` continuam possíveis em Python e ficam fora do modelo de ameaça (README).

Mensagens de exceção nunca trazem dado, chave nem cifrado.
"""

from __future__ import annotations

import os
from typing import NoReturn, Protocol, final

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
    um dicionário. A gravação é condicional (compare-and-set): sobrescrever a chave de uma conta
    tornaria ilegível o que já foi cifrado com ela.
    """

    def ler(self, conta: str) -> bytes | None:
        """Chave embrulhada da conta, ou `None` se não existe ou foi apagada."""
        ...

    def gravar_se_ausente(self, conta: str, embrulhada: bytes) -> bool:
        """Grava só se a conta não tem chave, de forma atômica; `False` se já tinha.

        O adaptador real usa a operação condicional do cofre (ou `INSERT ... ON CONFLICT DO
        NOTHING`, se o cofre for uma tabela); ler e depois gravar não basta.
        """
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


def _info_do_dado(conta: str) -> bytes:
    return _SEPARADOR.join((_INFO_DADO, conta.encode()))


def _imutavel(objeto: object) -> NoReturn:
    raise AttributeError(f"{type(objeto).__name__} é imutável")


def _hkdf(material: bytes, info: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=TAMANHO_DA_CHAVE, salt=None, info=info).derive(
        material
    )


@final
class _Segredo:
    """Bytes de chave, opacos: `repr` sem material, sem pickle e sem subclasse.

    Chave crua nunca fica em variável local de quadro que possa levantar exceção: um traceback com
    `capture_locals` mostraria o `repr` dos `bytes`.
    """

    __slots__ = ("_valor",)
    _valor: bytes

    def __init__(self, valor: bytes) -> None:
        object.__setattr__(self, "_valor", bytes(valor))

    def __setattr__(self, nome: str, valor: object) -> NoReturn:
        _imutavel(self)

    def __delattr__(self, nome: str) -> NoReturn:
        _imutavel(self)

    def __len__(self) -> int:
        return len(self._valor)

    def __repr__(self) -> str:
        return "<segredo>"

    __str__ = __repr__

    def __reduce__(self) -> NoReturn:
        raise TypeError("segredo não se serializa")

    def __init_subclass__(cls, **kwargs: object) -> NoReturn:
        raise TypeError("segredo não aceita subclasse")


_FABRICA = object()


@final
class ChaveDaConta:
    """Chave da conta, opaca. `repr` e `str` mostram só a conta, nunca o material.

    Sai só de `chave_da_conta`: o construtor não é público, a classe não aceita subclasse e não se
    serializa (pickle) para não parar em fila, cache ou log. Imutável depois do `__init__`: trocar a
    conta de uma chave a faria passar por `exigir_chave_da_transacao` em outra conta.
    """

    __slots__ = ("_conta", "_dado", "_material")
    _conta: str
    _dado: AESGCM
    _material: _Segredo

    def __init__(self, conta: str, material: _Segredo, *, _fabrica: object = None) -> None:
        if _fabrica is not _FABRICA or type(material) is not _Segredo:
            raise TypeError("ChaveDaConta sai só de core.base.api.chave_da_conta")
        if len(material) != TAMANHO_DA_CHAVE:
            raise CifraIlegivel("chave da conta com tamanho inválido")
        conta = validar_conta(conta)
        object.__setattr__(self, "_conta", conta)
        object.__setattr__(self, "_material", material)
        object.__setattr__(self, "_dado", AESGCM(_hkdf(material._valor, _info_do_dado(conta))))

    def __setattr__(self, nome: str, valor: object) -> NoReturn:
        _imutavel(self)

    def __delattr__(self, nome: str) -> NoReturn:
        _imutavel(self)

    @property
    def conta(self) -> str:
        return self._conta

    def __repr__(self) -> str:
        return f"ChaveDaConta(conta={self._conta!r})"

    __str__ = __repr__

    def __reduce__(self) -> NoReturn:
        raise TypeError("ChaveDaConta não se serializa")

    def __init_subclass__(cls, **kwargs: object) -> NoReturn:
        raise TypeError("ChaveDaConta não aceita subclasse")


def _nova_chave(conta: str, material: _Segredo) -> ChaveDaConta:
    return ChaveDaConta(conta, material, _fabrica=_FABRICA)


def _aead_da_mestra(mestra: object) -> AESGCM | None:
    """AES-GCM da mestra, ou `None` se ela não tem 32 bytes (quem chama levanta, sem a mestra)."""
    if not isinstance(mestra, bytes) or len(mestra) != TAMANHO_DA_CHAVE:
        return None
    return AESGCM(mestra)


def _selar(aead: AESGCM, dado: bytes, associado: bytes) -> bytes:
    nonce = os.urandom(_NONCE)
    return _VERSAO + nonce + aead.encrypt(nonce, dado, associado)


def _abrir(aead: AESGCM, cifrado: bytes, associado: bytes) -> bytes:
    """Abre ou levanta `CifraIlegivel`; nenhuma chave em variável local deste quadro."""
    if len(cifrado) >= _MINIMO_CIFRADO and cifrado[:1] == _VERSAO:
        try:
            return aead.decrypt(cifrado[1 : 1 + _NONCE], cifrado[1 + _NONCE :], associado)
        except InvalidTag:
            pass
    raise CifraIlegivel("cifrado não abre com esta chave")


def _aad_do_embrulho(conta: str) -> bytes:
    return _AAD_EMBRULHO + _SEPARADOR + conta.encode()


def criar_chave_da_conta(cofre: CofreDeChaves, mestra: bytes, conta: str) -> None:
    """Sorteia a chave da conta, embrulha com a mestra e grava no cofre se a conta não tem chave.

    Se a conta já tem chave (inclusive gravada por outro processo entre a leitura e a gravação),
    levanta `ChaveJaExiste` sem sobrescrever. Mestra sem 32 bytes: `ChaveMestraInvalida`.
    """
    aead = _aead_da_mestra(mestra)
    del mestra
    conta = validar_conta(conta)
    if aead is None:
        raise ChaveMestraInvalida(f"a chave mestra precisa de {TAMANHO_DA_CHAVE} bytes")
    if cofre.ler(conta) is not None:
        raise ChaveJaExiste("a conta já tem chave")
    embrulhada = _selar(aead, os.urandom(TAMANHO_DA_CHAVE), _aad_do_embrulho(conta))
    if not cofre.gravar_se_ausente(conta, embrulhada):
        raise ChaveJaExiste("outra chave foi gravada para a conta ao mesmo tempo")


def chave_da_conta(cofre: CofreDeChaves, mestra: bytes, conta: str) -> ChaveDaConta:
    """Lê e desembrulha a chave da conta.

    Sem chave no cofre levanta `ChaveDaContaAusente`; mestra errada ou embrulho de outra conta
    levantam `CifraIlegivel`.
    """
    aead = _aead_da_mestra(mestra)
    del mestra
    conta = validar_conta(conta)
    if aead is None:
        raise ChaveMestraInvalida(f"a chave mestra precisa de {TAMANHO_DA_CHAVE} bytes")
    embrulhada = cofre.ler(conta)
    if embrulhada is None:
        raise ChaveDaContaAusente("a conta não tem chave no cofre")
    material = _Segredo(_abrir(aead, bytes(embrulhada), _aad_do_embrulho(conta)))
    return _nova_chave(conta, material)


def _aad_do_dado(chave: ChaveDaConta, associado: bytes) -> bytes:
    return _SEPARADOR.join((_AAD_DADO, chave.conta.encode(), associado))


def cifrar(chave: ChaveDaConta, dado: bytes, *, associado: bytes = b"") -> bytes:
    """Cifra `dado` com a chave da conta (AES-GCM, nonce aleatório); resultado vai em `bytea`.

    `associado` liga o cifrado a um contexto (tabela, linha, coluna): `decifrar` precisa do mesmo.
    Código de produção sempre passa `associado`; o padrão vazio existe pelo contrato dos aceites.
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
    return _hkdf(chave._material._valor, info)
