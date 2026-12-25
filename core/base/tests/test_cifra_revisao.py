"""Achados da revisão de segurança do PR #37 (C0.4b) sobre a cifra por conta.

- Nenhuma chave (mestra, da conta, derivada) em traceback com variáveis locais (item 2).
- `CofreDeChaves.gravar_se_ausente` é compare-and-set: criação intercalada não sobrescreve (item 3).
- Nonce de 12 bytes aleatórios por cifragem, lido do próprio cifrado (item 4b).
- A conta entra no dado associado: chave forçada com o mesmo material em outra conta não abre (4c).
- `ChaveDaConta` sem subclasse nem construtor público; `criar_engine` esconde parâmetros (item 5).
"""

from __future__ import annotations

import os
import traceback

import pytest

from core.base.api import (
    ChaveDaConta,
    ChaveJaExiste,
    ChaveMestraInvalida,
    CifraIlegivel,
    chave_da_conta,
    chave_do_indice,
    cifrar,
    criar_chave_da_conta,
    criar_engine,
    decifrar,
)
from core.base.dominio import cifra

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"


class _Cofre:
    def __init__(self) -> None:
        self.guardadas: dict[str, bytes] = {}

    def ler(self, conta: str) -> bytes | None:
        return self.guardadas.get(conta)

    def gravar_se_ausente(self, conta: str, embrulhada: bytes) -> bool:
        if conta in self.guardadas:
            return False
        self.guardadas[conta] = embrulhada
        return True

    def apagar(self, conta: str) -> None:
        self.guardadas.pop(conta, None)


class _CofreComLeituraAtrasada(_Cofre):
    """Dois processos leem `None` antes de qualquer um gravar: só a gravação condicional decide."""

    def ler(self, conta: str) -> bytes | None:
        return None


def _material(chave: ChaveDaConta) -> bytes:
    return chave._material._valor


def _locais_do_core(erro: BaseException) -> str:
    """Variáveis locais (repr) dos quadros de `core/base` no traceback e nas exceções ligadas."""
    textos: list[str] = []
    pendentes = [traceback.TracebackException.from_exception(erro, capture_locals=True)]
    while pendentes:
        atual = pendentes.pop()
        for quadro in atual.stack:
            nome = quadro.filename.replace("\\", "/")
            if "/core/base/" in nome and "/tests/" not in nome:
                textos.extend(f"{k}={v}" for k, v in (quadro.locals or {}).items())
        pendentes.extend(e for e in (atual.__cause__, atual.__context__) if e is not None)
    return "\n".join(textos)


def _formas(chave: bytes) -> list[str]:
    return [repr(chave), chave.hex()]


def test_traceback_com_variaveis_locais_nao_mostra_chave() -> None:
    cofre, mestra = _Cofre(), os.urandom(32)
    criar_chave_da_conta(cofre, mestra, A)
    chave = chave_da_conta(cofre, mestra, A)
    material = _material(chave)
    segredos = [
        mestra,
        material,
        cifra._hkdf(material, cifra._info_do_dado(A)),
        chave_do_indice(chave),
    ]

    erros: list[BaseException] = []
    cifrado = cifrar(chave, b"dado ficticio", associado=b"")
    for estragado in (bytes([cifrado[0]]) + cifrado[1:-1] + bytes([cifrado[-1] ^ 1]), b""):
        with pytest.raises(CifraIlegivel) as erro:
            decifrar(chave, estragado, associado=b"")
        erros.append(erro.value)
    # Embrulho adulterado: a mestra percorre o caminho que falha.
    cofre.guardadas[A] = cofre.guardadas[A][:-1] + bytes([cofre.guardadas[A][-1] ^ 1])
    with pytest.raises(CifraIlegivel) as embrulho:
        chave_da_conta(cofre, mestra, A)
    erros.append(embrulho.value)
    # Mestra errada (outra chave de 32 bytes) e mestra curta.
    outra = os.urandom(32)
    segredos.append(outra)
    with pytest.raises(CifraIlegivel) as errada:
        chave_da_conta(cofre, outra, A)
    erros.append(errada.value)
    curta = os.urandom(16)
    segredos.append(curta)
    with pytest.raises(ChaveMestraInvalida) as invalida:
        criar_chave_da_conta(_Cofre(), curta, B)
    erros.append(invalida.value)

    for erro_capturado in erros:
        locais = _locais_do_core(erro_capturado)
        assert locais, "o traceback não passou por core/base: o teste não provaria nada"
        for segredo in segredos:
            for forma in _formas(segredo):
                assert forma not in locais, "chave em variável local do traceback"


def test_criacao_intercalada_nao_sobrescreve_a_chave() -> None:
    cofre, mestra = _CofreComLeituraAtrasada(), os.urandom(32)
    criar_chave_da_conta(cofre, mestra, A)
    primeira = cofre.guardadas[A]
    with pytest.raises(ChaveJaExiste):
        criar_chave_da_conta(cofre, mestra, A)
    assert cofre.guardadas[A] == primeira


def test_nonce_de_12_bytes_aleatorios_por_cifragem(monkeypatch: pytest.MonkeyPatch) -> None:
    cofre, mestra = _Cofre(), os.urandom(32)
    criar_chave_da_conta(cofre, mestra, A)
    chave = chave_da_conta(cofre, mestra, A)
    pedidos: list[tuple[int, bytes]] = []
    original = os.urandom

    def _espiao(tamanho: int) -> bytes:
        valor = original(tamanho)
        pedidos.append((tamanho, valor))
        return valor

    monkeypatch.setattr(os, "urandom", _espiao)
    for _ in range(50):
        antes = len(pedidos)
        cifrado = cifrar(chave, b"dado ficticio", associado=b"")
        novos = pedidos[antes:]
        assert [t for t, _ in novos] == [12], "um sorteio de 96 bits por cifragem"
        assert cifrado[1:13] == novos[0][1], "o nonce gravado é o sorteado"
    monkeypatch.undo()
    nonces = {cifrar(chave, b"x", associado=b"")[1:13] for _ in range(500)}
    assert len(nonces) == 500 and all(len(n) == 12 for n in nonces)


def test_mesmo_material_em_outra_conta_nao_abre() -> None:
    cofre, mestra = _Cofre(), os.urandom(32)
    criar_chave_da_conta(cofre, mestra, A)
    chave_a = chave_da_conta(cofre, mestra, A)
    forcada_b = cifra._nova_chave(B, cifra._Segredo(_material(chave_a)))
    assert forcada_b.conta == B
    dado = b"dado ficticio"
    for associado in (b"", b"tabela/linha/campo"):
        cifrado = cifrar(chave_a, dado, associado=associado)
        with pytest.raises(CifraIlegivel):
            decifrar(forcada_b, cifrado, associado=associado)
    assert chave_do_indice(forcada_b) != chave_do_indice(chave_a)


def test_chave_da_conta_sem_subclasse_nem_construtor_publico() -> None:
    with pytest.raises(TypeError):
        ChaveDaConta(A, os.urandom(32))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        ChaveDaConta(A, cifra._Segredo(os.urandom(32)))
    with pytest.raises(TypeError):

        class _Falsa(ChaveDaConta):  # type: ignore[misc]
            pass


def test_segredo_opaco_nao_se_mostra_nem_se_serializa() -> None:
    import pickle

    valor = os.urandom(32)
    segredo = cifra._Segredo(valor)
    for texto in (repr(segredo), str(segredo)):
        assert valor.hex() not in texto and repr(valor) not in texto
    with pytest.raises(TypeError):
        pickle.dumps(segredo)


def test_criar_engine_esconde_parametros() -> None:
    engine = criar_engine("postgresql+psycopg://usuario:troque-aqui@localhost/exemplo_test")
    try:
        assert engine.hide_parameters is True
        with pytest.raises(ValueError):
            criar_engine(
                "postgresql+psycopg://usuario:troque-aqui@localhost/exemplo_test",
                hide_parameters=False,
            )
    finally:
        engine.dispose()
