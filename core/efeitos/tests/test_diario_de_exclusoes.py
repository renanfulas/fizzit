"""Aceite parcial da C0.8: diário de exclusões fora do banco restaurável, pseudonimizado, cifrado e
só de acréscimo (ADR-53, ADR-60).

Não precisa de banco: o diário não pode depender do que o restore devolve, e o teste estrutural
abaixo garante que o módulo dele não importa banco. O armazenamento real (objetos em outra conta,
ADR-65) depende da instância da ADR-101; aqui a porta é exercida por um armazenamento em memória.

Dados fictícios: identificadores opacos, "Cliente Teste" e e-mail em `example.com`.
"""

from __future__ import annotations

import ast
import base64
import inspect
import pickle
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from core.efeitos import api
from core.efeitos.api import (
    DiarioDeExclusoes,
    DiarioIlegivel,
    DiarioIndisponivel,
    EntradaDeExclusao,
    EntradaSelada,
)
from core.efeitos.infra.diario import abrir_entrada, selar_entrada
from core.efeitos.tests.apoio import A, B
from core.efeitos.tests.apoio_restauracao import DiarioEmMemoria

EM = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)
IDENTIFICADOR = "cliente-0001@example.com"
RESTAURACAO = uuid4()


def EM_CURSO() -> UUID:
    return RESTAURACAO


OUTRO = "Cliente Teste 0002"
REFERENCIA = re.compile(r"v1:[0-9a-f]{64}")


def _guardadas(diario: DiarioEmMemoria) -> list[bytes]:
    return diario.tudo_o_que_ficou_guardado()


def _formas(texto: str) -> list[bytes]:
    bruto = texto.encode()
    return [bruto, bruto.hex().encode(), base64.b64encode(bruto), base64.urlsafe_b64encode(bruto)]


def test_referencia_e_hmac_da_conta_e_do_tipo(chaves: dict[str, Any]) -> None:
    ref = api.pseudonimizar(chaves[A], "contato", IDENTIFICADOR)

    assert REFERENCIA.fullmatch(ref)
    assert IDENTIFICADOR not in ref
    assert ref == api.pseudonimizar(chaves[A], "contato", IDENTIFICADOR)  # determinístico
    assert ref != api.pseudonimizar(chaves[B], "contato", IDENTIFICADOR)  # por conta
    assert ref != api.pseudonimizar(chaves[A], "conversa", IDENTIFICADOR)  # por tipo
    assert ref != api.pseudonimizar(chaves[A], "contato", OUTRO)  # por identificador
    assert ref != api.pseudonimizar(chaves[A], "contato", IDENTIFICADOR, versao=2)  # por versão
    for invalido in ("", "x" * 513):
        with pytest.raises(ValueError):
            api.pseudonimizar(chaves[A], "contato", invalido)
    for tipo in ("conta", "Contato", "contato-1", ""):
        with pytest.raises(ValueError):
            api.pseudonimizar(chaves[A], tipo, IDENTIFICADOR)


def test_o_diario_guarda_so_o_pseudonimo_nunca_o_dado_apagado(chaves: dict[str, Any]) -> None:
    diario = DiarioEmMemoria()
    entrada = api.registrar_exclusao(
        diario, chaves[A], tipo="contato", identificador=IDENTIFICADOR, geracao=None, em=EM
    )

    assert entrada.referencia == api.pseudonimizar(chaves[A], "contato", IDENTIFICADOR)
    assert (entrada.conta, entrada.tipo, entrada.em) == (A, "contato", EM)
    # Nem o armazenamento (que só vê o cifrado) nem a entrada aberta têm o dado: só id, conta, tipo,
    # referência pseudonimizada e data.
    [selada] = diario.ler(A, depois_de=0, limite=10)
    aberta = abrir_entrada(chaves[A], selada)
    assert aberta == entrada
    assert selar_entrada(chaves[A], entrada) != selada.selado  # nonce novo a cada selo
    claro = repr(aberta) + repr(entrada)
    for dado in (IDENTIFICADOR, OUTRO, "example.com"):
        assert dado not in claro
        for forma in _formas(dado):
            assert all(forma not in guardado for guardado in _guardadas(diario))
    assert set(inspect.signature(EntradaDeExclusao).parameters) == {
        "id",
        "conta",
        "tipo",
        "referencia",
        "em",
    }


def test_exclusao_da_conta_inteira_e_recusada_ate_a_issue_134(chaves: dict[str, Any]) -> None:
    # A entrada seria selada com a chave da própria conta, que a exclusão da conta apaga (ADR-11):
    # depois disso ela não abriria. Até haver selo de instalação (issue #134), o diário recusa.
    diario = DiarioEmMemoria()
    referencia = api.pseudonimizar(chaves[A], "contato", IDENTIFICADOR)
    for identificador, ref in ((None, None), (IDENTIFICADOR, None), (None, referencia)):
        with pytest.raises(api.ExclusaoDeContaInteiraRecusada, match="#134"):
            api.registrar_exclusao(
                diario,
                chaves[A],
                tipo=api.TIPO_CONTA_INTEIRA,
                geracao=None,
                em=EM,
                identificador=identificador,
                referencia=ref,
            )
    assert (diario.cabeca(A), diario.acrescentos) == (0, 0)  # nada chegou ao armazenamento
    # O modelo ainda descreve a entrada (só o id da conta), para quando a #134 decidir o selo.
    modelo = EntradaDeExclusao(uuid4(), A, "conta", None, EM)
    assert (modelo.conta, modelo.tipo, modelo.referencia) == (A, "conta", None)
    # Os outros tipos exigem identificador ou referência, só um dos dois.
    with pytest.raises(ValueError):
        api.registrar_exclusao(diario, chaves[A], tipo="contato", geracao=None, em=EM)
    with pytest.raises(ValueError):
        api.registrar_exclusao(
            diario,
            chaves[A],
            tipo="contato",
            geracao=None,
            em=EM,
            identificador=IDENTIFICADOR,
            referencia=api.pseudonimizar(chaves[A], "contato", OUTRO),
        )
    assert diario.cabeca(A) == 0


def test_entrada_recusa_forma_invalida() -> None:
    bom: dict[str, Any] = {
        "id": uuid4(),
        "conta": A,
        "tipo": "contato",
        "referencia": "v1:" + "a" * 64,
        "em": EM,
    }
    assert EntradaDeExclusao(**bom).tipo == "contato"
    for campo, valor in (
        ("id", "nao-e-uuid"),
        ("conta", "Empresa A"),
        ("tipo", "Contato"),
        ("referencia", IDENTIFICADOR),  # o dado em claro nunca é aceito como referência
        ("referencia", "v1:" + "a" * 63),
        ("referencia", None),  # só a conta inteira fica sem referência
        ("em", datetime(2027, 1, 4, 12, 0)),  # sem fuso
    ):
        with pytest.raises(ValueError):
            EntradaDeExclusao(**{**bom, campo: valor})
    with pytest.raises(ValueError):
        EntradaDeExclusao(**{**bom, "tipo": "conta"})  # conta inteira não leva referência


def test_so_de_acrescimo_e_idempotente_pelo_id(chaves: dict[str, Any]) -> None:
    metodos = {
        nome
        for nome, valor in vars(DiarioDeExclusoes).items()
        if inspect.isfunction(valor) and not nome.startswith("__")
    }
    # Nada que altere ou apague entrada.
    assert metodos == {"acrescentar", "ler", "geracao", "fechar"}

    diario = DiarioEmMemoria()
    id_unico = uuid4()
    primeira = api.registrar_exclusao(
        diario,
        chaves[A],
        tipo="contato",
        identificador=IDENTIFICADOR,
        geracao=None,
        em=EM,
        id=id_unico,
    )
    guardado = _guardadas(diario)
    # A publicação repetida (retry da outbox) não duplica nem troca o que já foi gravado.
    repetida = api.registrar_exclusao(
        diario,
        chaves[A],
        tipo="contato",
        identificador=IDENTIFICADOR,
        geracao=None,
        em=EM,
        id=id_unico,
    )
    assert repetida == primeira
    assert diario.cabeca(A) == 1
    assert _guardadas(diario) == guardado

    api.registrar_exclusao(
        diario, chaves[A], tipo="contato", identificador=OUTRO, geracao=None, em=EM
    )
    api.registrar_exclusao(
        diario, chaves[B], tipo="contato", identificador=OUTRO, geracao=None, em=EM
    )
    assert (diario.cabeca(A), diario.cabeca(B)) == (2, 1)
    assert [e.posicao for e in diario.ler(A, depois_de=0, limite=10)] == [1, 2]
    assert [e.posicao for e in diario.ler(A, depois_de=1, limite=10)] == [2]
    assert [e.id for e in diario.ler(B, depois_de=0, limite=10)] != [
        e.id for e in diario.ler(A, depois_de=0, limite=10)
    ]


def test_reaplica_em_ordem_e_repetir_e_seguro(chaves: dict[str, Any]) -> None:
    diario = DiarioEmMemoria()
    esperadas = [
        api.registrar_exclusao(
            diario, chaves[A], tipo="contato", identificador=nome, geracao=None, em=EM
        )
        for nome in (IDENTIFICADOR, OUTRO, "terceiro-0003")
    ]
    api.registrar_exclusao(
        diario, chaves[B], tipo="contato", identificador=OUTRO, geracao=None, em=EM
    )

    vistas: list[EntradaDeExclusao] = []
    recibo = api.reaplicar_exclusoes(diario, chaves[A], vistas.append, restauracao=EM_CURSO)

    assert vistas == esperadas  # na ordem do diário, só as da conta
    assert (recibo.conta, recibo.ate, recibo.total) == (A, 3, 3)
    # Repetir a reaplicação inteira entrega tudo de novo e dá o mesmo recibo: o aplicador é que
    # precisa ser idempotente (ver `AplicadorDeExclusoes`).
    de_novo: list[EntradaDeExclusao] = []
    outro = api.reaplicar_exclusoes(diario, chaves[A], de_novo.append, restauracao=EM_CURSO)
    assert de_novo == esperadas
    assert (outro.ate, outro.total) == (3, 3)


def test_diario_vazio_da_recibo_zerado_e_o_lote_nao_perde_entrada(
    chaves: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    diario = DiarioEmMemoria()
    vazio = api.reaplicar_exclusoes(diario, chaves[A], lambda entrada: None, restauracao=EM_CURSO)
    assert (vazio.ate, vazio.total) == (0, 0)

    from core.efeitos.infra import diario as modulo

    monkeypatch.setattr(modulo, "TAMANHO_DO_LOTE", 2)
    for numero in range(5):
        api.registrar_exclusao(
            diario,
            chaves[A],
            tipo="contato",
            identificador=f"contato-{numero:04d}",
            geracao=RESTAURACAO,
            em=EM,
        )
    vistas: list[EntradaDeExclusao] = []
    recibo = api.reaplicar_exclusoes(diario, chaves[A], vistas.append, restauracao=EM_CURSO)
    assert len(vistas) == 5
    assert (recibo.ate, recibo.total) == (5, 5)


def test_falha_do_aplicador_ou_do_diario_nao_da_recibo(chaves: dict[str, Any]) -> None:
    diario = DiarioEmMemoria()
    for nome in (IDENTIFICADOR, OUTRO):
        api.registrar_exclusao(
            diario, chaves[A], tipo="contato", identificador=nome, geracao=None, em=EM
        )

    def quebra(entrada: EntradaDeExclusao) -> None:
        raise api.TipoSemAplicador("sem aplicador")

    with pytest.raises(api.TipoSemAplicador):
        api.reaplicar_exclusoes(diario, chaves[A], quebra, restauracao=EM_CURSO)

    diario.indisponivel = True
    with pytest.raises(DiarioIndisponivel):
        api.reaplicar_exclusoes(diario, chaves[A], lambda entrada: None, restauracao=EM_CURSO)
    with pytest.raises(DiarioIndisponivel):
        api.registrar_exclusao(
            diario, chaves[A], tipo="contato", identificador="contato-9999", geracao=None, em=EM
        )
    diario.indisponivel = False
    assert diario.cabeca(A) == 2  # a tentativa que falhou não gravou nada


def test_entrada_adulterada_de_outra_conta_ou_com_lacuna_nao_abre(chaves: dict[str, Any]) -> None:
    def montar() -> DiarioEmMemoria:
        diario = DiarioEmMemoria()
        for nome in (IDENTIFICADOR, OUTRO, "terceiro-0003"):
            api.registrar_exclusao(
                diario, chaves[A], tipo="contato", identificador=nome, geracao=None, em=EM
            )
        return diario

    adulterado = montar()
    adulterado.corromper(A, 2)
    vistas: list[EntradaDeExclusao] = []
    with pytest.raises(DiarioIlegivel) as erro:
        api.reaplicar_exclusoes(adulterado, chaves[A], vistas.append, restauracao=EM_CURSO)
    assert len(vistas) == 1  # parou na entrada ruim, sem pular
    assert IDENTIFICADOR not in str(erro.value)

    # Entrada de A colada no diário de B (mesmo cifrado): a chave de B não a abre.
    colado = montar()
    colado.copiar_para(A, B)
    with pytest.raises(DiarioIlegivel):
        api.reaplicar_exclusoes(colado, chaves[B], lambda entrada: None, restauracao=EM_CURSO)

    # Entrada perdida: a sequência deixa de ser contígua, e a conta não é liberada.
    com_lacuna = montar()
    com_lacuna.esquecer(A, 2)
    with pytest.raises(DiarioIlegivel):
        api.reaplicar_exclusoes(com_lacuna, chaves[A], lambda entrada: None, restauracao=EM_CURSO)


def test_entrada_que_a_leitura_nao_devolve_e_diario_incoerente(chaves: dict[str, Any]) -> None:
    class Incoerente(DiarioEmMemoria):
        def ler(self, conta: str, *, depois_de: int, limite: int) -> list[EntradaSelada]:
            return []  # diz que não há nada a ler, mas o fechamento mostra o contrário

    diario = Incoerente()
    api.registrar_exclusao(
        diario, chaves[A], tipo="contato", identificador=OUTRO, geracao=None, em=EM
    )
    with pytest.raises(DiarioIndisponivel):
        api.reaplicar_exclusoes(diario, chaves[A], lambda entrada: None, restauracao=EM_CURSO)


def test_exclusao_que_chega_depois_da_ultima_leitura_e_reaplicada_antes_do_recibo(
    chaves: dict[str, Any],
) -> None:
    # A corrida da #137: a leitura já chegou ao fim e, antes de o diário fechar, o banco antigo
    # publica mais uma exclusão. O fechamento perde a disputa e a reaplicação lê de novo.
    class NoUltimoInstante(DiarioEmMemoria):
        tardia: EntradaDeExclusao | None = None

        def fechar(self, conta: str, *, ate: int, anterior: UUID | None, geracao: UUID) -> int:
            if self.tardia is None:
                self.tardia = api.registrar_exclusao(
                    self, chaves[A], tipo="contato", identificador=OUTRO, geracao=None, em=EM
                )
            return super().fechar(conta, ate=ate, anterior=anterior, geracao=geracao)

    diario = NoUltimoInstante()
    primeira = api.registrar_exclusao(
        diario, chaves[A], tipo="contato", identificador=IDENTIFICADOR, geracao=None, em=EM
    )
    vistas: list[EntradaDeExclusao] = []
    recibo = api.reaplicar_exclusoes(diario, chaves[A], vistas.append, restauracao=EM_CURSO)

    assert vistas == [primeira, diario.tardia]
    assert (recibo.restauracao, recibo.ate, recibo.total) == (RESTAURACAO, 2, 2)


def test_depois_de_fechado_o_diario_recusa_o_banco_que_ficou_para_tras(
    chaves: dict[str, Any],
) -> None:
    diario = DiarioEmMemoria()
    id_antigo = uuid4()
    antiga = api.registrar_exclusao(
        diario, chaves[A], tipo="contato", identificador=OUTRO, geracao=None, em=EM, id=id_antigo
    )
    api.reaplicar_exclusoes(diario, chaves[A], lambda entrada: None, restauracao=EM_CURSO)

    # Exclusão nova pelo banco antigo: recusada, não registrada em silêncio nem dada como feita.
    with pytest.raises(api.GeracaoEncerrada):
        api.registrar_exclusao(
            diario, chaves[A], tipo="contato", identificador="tardio-0001", geracao=None, em=EM
        )
    assert diario.cabeca(A) == 1
    # Repetir a que já estava gravada segue seguro, mesmo com a geração antiga.
    repetida = api.registrar_exclusao(
        diario, chaves[A], tipo="contato", identificador=OUTRO, geracao=None, em=EM, id=id_antigo
    )
    assert repetida == antiga
    # A outra conta não é afetada, e o banco liberado publica com a geração nova.
    api.registrar_exclusao(
        diario, chaves[B], tipo="contato", identificador=OUTRO, geracao=None, em=EM
    )
    api.registrar_exclusao(
        diario, chaves[A], tipo="contato", identificador="novo-0001", geracao=RESTAURACAO, em=EM
    )
    assert (diario.cabeca(A), diario.cabeca(B)) == (2, 1)


def test_fechamento_atrasado_nao_devolve_o_diario_a_uma_geracao_superada(
    chaves: dict[str, Any],
) -> None:
    """Duas pessoas na mesma conta: a segunda repete o início e vai até o fim enquanto a primeira
    ainda lê. Se o fechamento da primeira valesse, o diário recusaria o banco vigente e aceitaria o
    que ficou para trás."""
    diario, vigente = DiarioEmMemoria(), uuid4()

    def lida_antes_de_a_outra_fechar() -> UUID:
        api.reaplicar_exclusoes(
            diario, chaves[A], lambda entrada: None, restauracao=lambda: vigente
        )
        return RESTAURACAO

    with pytest.raises(api.GeracaoEncerrada, match="repita"):
        api.reaplicar_exclusoes(
            diario,
            chaves[A],
            lambda entrada: None,
            restauracao=lida_antes_de_a_outra_fechar,
        )
    assert diario.geracao(A) == vigente

    # O mesmo pela rede: o fechamento da restauração anterior chega depois do da seguinte.
    with pytest.raises(api.GeracaoEncerrada):
        diario.fechar(A, ate=0, anterior=None, geracao=RESTAURACAO)
    # E com o banco de volta a uma restauração superada, sem repetir o início: `anterior` confere.
    seguinte = uuid4()
    api.reaplicar_exclusoes(diario, chaves[A], lambda entrada: None, restauracao=lambda: seguinte)
    with pytest.raises(api.GeracaoEncerrada):
        api.reaplicar_exclusoes(
            diario, chaves[A], lambda entrada: None, restauracao=lambda: vigente
        )
    assert diario.geracao(A) == seguinte
    api.registrar_exclusao(
        diario, chaves[A], tipo="contato", identificador=OUTRO, geracao=seguinte, em=EM
    )


def test_diario_que_perdeu_o_fim_no_meio_da_leitura_nao_da_recibo(chaves: dict[str, Any]) -> None:
    class PerdeOFim(DiarioEmMemoria):
        def fechar(self, conta: str, *, ate: int, anterior: UUID | None, geracao: UUID) -> int:
            self.esquecer(conta, 2)
            return super().fechar(conta, ate=ate, anterior=anterior, geracao=geracao)

    diario = PerdeOFim()
    for nome in (IDENTIFICADOR, OUTRO):
        api.registrar_exclusao(
            diario, chaves[A], tipo="contato", identificador=nome, geracao=None, em=EM
        )
    with pytest.raises(DiarioIndisponivel, match="perdeu"):
        api.reaplicar_exclusoes(diario, chaves[A], lambda entrada: None, restauracao=EM_CURSO)


def test_recibo_nao_se_monta_nem_se_altera(chaves: dict[str, Any]) -> None:
    recibo = api.reaplicar_exclusoes(
        DiarioEmMemoria(), chaves[A], lambda entrada: None, restauracao=EM_CURSO
    )
    with pytest.raises(TypeError):
        api.ExclusoesReaplicadas(A, RESTAURACAO, 0, 0)
    with pytest.raises(AttributeError):
        recibo._conta = B
    with pytest.raises(AttributeError):
        recibo.total = 9  # type: ignore[misc]
    with pytest.raises(TypeError):
        pickle.dumps(recibo)


def test_o_modulo_do_diario_nao_importa_banco() -> None:
    # O diário vive fora do banco restaurável: se dependesse dele, voltaria junto no restore.
    from core.efeitos.infra import diario

    arvore = ast.parse(Path(inspect.getfile(diario)).read_text(encoding="utf-8"))
    importados: set[str] = set()
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            importados.update(alias.name for alias in no.names)
        elif isinstance(no, ast.ImportFrom) and no.module:
            importados.add(no.module)
    proibidos = {
        "sqlalchemy",
        "psycopg",
        "psycopg_pool",
        "core.efeitos.infra.repositorio",
        "core.efeitos.infra.despacho",
        "core.efeitos.infra.alertas",
        "core.efeitos.infra.restauracao",
    }
    assert not {m for m in importados if m.split(".")[0] in proibidos or m in proibidos}, importados
    # E a porta não tem como receber uma conexão: nenhum parâmetro de transação.
    for nome in ("acrescentar", "ler", "fechar"):
        parametros = inspect.signature(getattr(DiarioDeExclusoes, nome)).parameters
        assert "tx" not in parametros and "conexao" not in parametros


def test_o_cifrado_fica_fora_do_repr() -> None:
    assert "segredo" not in repr(EntradaSelada(1, uuid4(), b"segredo"))
