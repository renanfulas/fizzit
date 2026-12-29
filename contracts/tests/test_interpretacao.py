"""Contrato de interpretação v1: modelo, erro sem eco, porta, ``blindar`` e exemplos."""

from __future__ import annotations

import copy
import json
import pickle
from collections.abc import Callable
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from contracts import interpretacao
from contracts.classificacao import CHAVE_JSON_SCHEMA, ClasseDeDado, classe_do_campo
from contracts.examples import interpretacao as exemplos
from contracts.fakes.rotas import origem_ficticia
from contracts.interpretacao import (
    CAMPO_CORPO,
    CAMPOS_DA_MENSAGEM,
    ErroDeInterpretacao,
    InterpretadorDeEvento,
    MensagemInvalida,
    MensagemRecebida,
    blindar,
    resumo_para_log,
)

MARCADOR = "MARCADOR-0001"


def _cadeia(erro: BaseException) -> list[BaseException]:
    vistas: list[BaseException] = []
    atual: BaseException | None = erro
    while atual is not None and atual not in vistas:
        vistas.append(atual)
        atual = atual.__cause__ or atual.__context__
    return vistas


def _sem_eco(erro: BaseException, *valores: object) -> None:
    """Nenhuma exceção da cadeia repete os valores, e a cadeia é só a própria exceção."""
    assert type(erro) is MensagemInvalida
    assert erro.__cause__ is None and erro.__context__ is None
    for elo in _cadeia(erro):
        assert not isinstance(elo, ValidationError | UnicodeError)
        texto = repr(elo) + str(elo) + repr(elo.args) + repr(vars(elo))
        for valor in valores:
            if isinstance(valor, str) and len(valor) > 3:
                assert valor not in texto


def test_modelos_do_modulo_sao_os_esperados() -> None:
    publicados = {
        nome
        for nome, objeto in vars(interpretacao).items()
        if isinstance(objeto, type)
        and issubclass(objeto, BaseModel)
        and objeto.__module__ == interpretacao.__name__
    }
    assert publicados == {"MensagemRecebida"}


def test_classes_de_dado_dos_campos() -> None:
    esperadas = {
        "conversa": ClasseDeDado.INTERNA,
        "remetente": ClasseDeDado.PESSOAL,
        "id_mensagem": ClasseDeDado.PESSOAL,
        "texto": ClasseDeDado.PESSOAL,
        "midias": ClasseDeDado.INTERNA,
        "opcao_id": ClasseDeDado.PESSOAL,
    }
    assert tuple(MensagemRecebida.model_fields) == CAMPOS_DA_MENSAGEM
    for nome, classe in esperadas.items():
        assert classe_do_campo(MensagemRecebida, nome) is classe
    esquema = MensagemRecebida.model_json_schema()["properties"]
    for nome, classe in esperadas.items():
        assert esquema[nome][CHAVE_JSON_SCHEMA] == classe.value


@pytest.mark.parametrize(
    "dados",
    [
        exemplos.MENSAGEM,
        exemplos.MENSAGEM_SO_MIDIA,
        exemplos.MENSAGEM_COM_CARTAO,
        exemplos.MENSAGEM_SO_OPCAO,
    ],
)
def test_exemplos_validos(dados: dict[str, Any]) -> None:
    mensagem = MensagemRecebida.model_validate(dados)
    assert mensagem.model_dump() == dados
    assert MensagemRecebida(**dados) == mensagem


def test_repeticao_da_a_mesma_mensagem() -> None:
    assert MensagemRecebida.model_validate(
        exemplos.MENSAGEM_REPETIDA
    ) == MensagemRecebida.model_validate(exemplos.MENSAGEM)


def test_campos_estruturados_nao_sao_redigidos() -> None:
    mensagem = MensagemRecebida.model_validate(exemplos.MENSAGEM_COM_CARTAO)
    assert mensagem.remetente == exemplos.MENSAGEM_COM_CARTAO["remetente"]
    assert mensagem.texto == exemplos.MENSAGEM_COM_CARTAO["texto"]


def test_opcao_legada_ausente_e_texto_identico_continua_texto() -> None:
    escolha = MensagemRecebida.model_validate(exemplos.MENSAGEM_SO_OPCAO)
    digitada = MensagemRecebida.model_validate(exemplos.MENSAGEM | {"texto": escolha.opcao_id})
    assert escolha.opcao_id is not None
    assert escolha.texto is None
    assert escolha.opcao_id not in repr(escolha)
    assert digitada.texto == escolha.opcao_id
    assert digitada.opcao_id is None
    assert "opcao_id" not in digitada.model_dump()
    assert "opcao_id" not in digitada.model_dump_json()


@pytest.mark.parametrize("conversa", exemplos.CONVERSAS_VALIDAS)
def test_ids_opacos_com_digitos_seguem_aceitos(conversa: str) -> None:
    mensagem = MensagemRecebida.model_validate(
        exemplos.MENSAGEM | {"conversa": conversa, "midias": ("anexo-0001", "123456")}
    )
    assert mensagem.conversa == conversa


@pytest.mark.parametrize("nome", sorted(exemplos.MENSAGENS_INVALIDAS))
def test_exemplos_invalidos_sem_eco(nome: str) -> None:
    dados, campo = exemplos.MENSAGENS_INVALIDAS[nome]
    validacoes: list[Callable[[], object]] = [
        lambda: MensagemRecebida.model_validate(dados),
        lambda: MensagemRecebida(**dados),
    ]
    for validar in validacoes:
        with pytest.raises(MensagemInvalida) as erro:
            validar()
        assert erro.value.campo == campo
        _sem_eco(erro.value, *dados.values())


@pytest.mark.parametrize(
    "ajuste",
    [
        {"conversa": ""},
        {"conversa": "x" * 257},
        {"conversa": "1" * 10},
        {"conversa": "55" + "11" + "9" * 9},
        {"remetente": "r" * 257},
        {"id_mensagem": "w" * 513},
        {"id_mensagem": ""},
        {"midias": ("anexo 0001",)},
        {"midias": ("s3://troque-aqui/anexo-0001",)},
        {"texto": 5},
    ],
)
def test_mensagem_fora_do_formato(ajuste: dict[str, Any]) -> None:
    with pytest.raises(MensagemInvalida) as erro:
        MensagemRecebida.model_validate(exemplos.MENSAGEM | ajuste)
    (campo,) = ajuste
    assert erro.value.campo == campo
    assert campo in str(erro.value)
    _sem_eco(erro.value, *(v for v in ajuste.values() if isinstance(v, str)))


@pytest.mark.parametrize("campo", ["texto", "remetente"])
def test_surrogate_isolado_recusado_sem_unicode_error(campo: str) -> None:
    valor = MARCADOR + "\ud83d"
    with pytest.raises(MensagemInvalida) as erro:
        MensagemRecebida.model_validate(exemplos.MENSAGEM | {campo: valor})
    assert erro.value.campo == campo
    _sem_eco(erro.value, MARCADOR)


def test_repr_e_str_sem_nenhum_campo() -> None:
    mensagem = MensagemRecebida.model_validate(
        exemplos.MENSAGEM | {"texto": MARCADOR, "midias": ("anexo-0001",)}
    )
    for texto in (repr(mensagem), str(mensagem), f"{mensagem}", f"{mensagem!r}"):
        for valor in ("conversa-0001", "5511999990000", "ficticio-0001", MARCADOR, "anexo"):
            assert valor not in texto


def test_imutavel_e_copia_validada() -> None:
    mensagem = MensagemRecebida.model_validate(exemplos.MENSAGEM)
    with pytest.raises(TypeError) as erro_de_tipo:
        setattr(mensagem, "texto", MARCADOR)  # noqa: B010 - imutabilidade
    assert not isinstance(erro_de_tipo.value, ValidationError)
    assert MARCADOR not in repr(erro_de_tipo.value) + str(erro_de_tipo.value)
    assert erro_de_tipo.value.__context__ is None
    with pytest.raises(TypeError):
        delattr(mensagem, "texto")  # noqa: B010 - imutabilidade
    assert mensagem.texto == exemplos.MENSAGEM["texto"]
    assert pickle.loads(pickle.dumps(mensagem)) == mensagem
    assert copy.deepcopy(mensagem) == mensagem
    assert mensagem.model_copy(update={"texto": None}).texto is None
    with pytest.raises(MensagemInvalida) as erro:
        mensagem.model_copy(update={"conversa": "+5511999990000"})
    _sem_eco(erro.value, "+5511999990000")
    with pytest.raises(MensagemInvalida):
        MensagemRecebida.model_construct(None, **(exemplos.MENSAGEM | {"midias": ["anexo-0001"]}))


def test_strict_do_chamador_nao_afrouxa() -> None:
    with pytest.raises(MensagemInvalida):
        MensagemRecebida.model_validate(
            exemplos.MENSAGEM | {"remetente": 5511999990000}, strict=False
        )
    with pytest.raises(MensagemInvalida):
        MensagemRecebida.model_validate(exemplos.MENSAGEM | {"extra": "x"}, extra="ignore")


def test_json_aceita_midias_em_lista() -> None:
    dados = exemplos.MENSAGEM | {"midias": ("anexo-0001", "anexo-0002")}
    corpo = json.dumps(dados | {"midias": list(dados["midias"])})
    assert MensagemRecebida.model_validate_json(corpo) == MensagemRecebida.model_validate(dados)


@pytest.mark.parametrize(
    "corpo",
    [
        b"{" + MARCADOR.encode(),
        b"\xff" + MARCADOR.encode(),
        b"[" * 100_000 + MARCADOR.encode(),
        b"",
    ],
)
def test_json_ilegivel_da_corpo_sem_cadeia(corpo: bytes) -> None:
    with pytest.raises(MensagemInvalida) as erro:
        MensagemRecebida.model_validate_json(corpo)
    assert erro.value.campo == CAMPO_CORPO
    _sem_eco(erro.value, MARCADOR)


def test_json_com_campo_invalido_da_o_campo() -> None:
    corpo = json.dumps(exemplos.MENSAGEM | {"midias": [f"https://example.com/{MARCADOR}"]})
    with pytest.raises(MensagemInvalida) as erro:
        MensagemRecebida.model_validate_json(corpo)
    assert erro.value.campo == "midias"
    _sem_eco(erro.value, MARCADOR)


def test_dentro_de_outro_modelo_tambem_sai_sem_eco() -> None:
    class Envoltorio(BaseModel):
        mensagem: MensagemRecebida

    with pytest.raises(MensagemInvalida) as erro:
        Envoltorio.model_validate({"mensagem": exemplos.MENSAGEM | {"texto": 5}})
    _sem_eco(erro.value)


def test_mensagem_invalida_so_aceita_nome_de_campo() -> None:
    assert MensagemInvalida("texto").campo == "texto"
    assert str(MensagemInvalida("texto")) == "texto fora do formato"
    assert MensagemInvalida(CAMPO_CORPO).campo == CAMPO_CORPO
    for livre in (MARCADOR, "texto do cliente", 5, None):
        erro = MensagemInvalida(livre)  # type: ignore[arg-type]
        assert erro.campo is None
        assert str(erro) == "evento fora do formato"
        assert MARCADOR not in repr(erro)
    assert issubclass(MensagemInvalida, ErroDeInterpretacao)
    assert not issubclass(MensagemInvalida, ValueError)


class _Interpretador:
    def interpretar(self, origem: Any, corpo: bytes) -> MensagemRecebida | None:
        return None


def test_porta_e_runtime_checkable() -> None:
    assert isinstance(_Interpretador(), InterpretadorDeEvento)
    assert not isinstance(object(), InterpretadorDeEvento)


# ---------------------------------------------------------------------------------------------
# blindar
# ---------------------------------------------------------------------------------------------


def _levanta(erro: BaseException) -> Any:
    @blindar
    def interpretar(origem: Any, corpo: bytes) -> MensagemRecebida | None:
        raise erro

    return interpretar


@pytest.mark.parametrize(
    "interna",
    [
        json.JSONDecodeError("x", MARCADOR, 0),
        KeyError(MARCADOR),
        RecursionError(MARCADOR),
        ValueError(MARCADOR),
        UnicodeDecodeError("utf-8", MARCADOR.encode(), 0, 1, "x"),
        TypeError(MARCADOR),
        AttributeError(MARCADOR),
    ],
)
def test_blindar_troca_qualquer_excecao_por_mensagem_invalida_sem_cadeia(
    interna: Exception,
) -> None:
    with pytest.raises(MensagemInvalida) as erro:
        _levanta(interna)(origem_ficticia(), b"")
    assert erro.value.campo == CAMPO_CORPO
    _sem_eco(erro.value, MARCADOR)


def test_blindar_preserva_o_campo_e_tira_a_cadeia() -> None:
    def com_cadeia(origem: Any, corpo: bytes) -> MensagemRecebida | None:
        try:
            json.loads(MARCADOR)
        except ValueError:
            raise MensagemInvalida("conversa")  # noqa: B904 - o teste quer a cadeia
        return None

    with pytest.raises(MensagemInvalida) as erro:
        blindar(com_cadeia)(origem_ficticia(), b"")
    assert erro.value.campo == "conversa"
    _sem_eco(erro.value, MARCADOR)


def test_blindar_recusa_retorno_fora_do_contrato() -> None:
    @blindar
    def dicionario(origem: Any, corpo: bytes) -> Any:
        return dict(exemplos.MENSAGEM)

    with pytest.raises(MensagemInvalida) as erro:
        dicionario(origem_ficticia(), b"")
    assert erro.value.campo is None

    mensagem = MensagemRecebida.model_validate(exemplos.MENSAGEM)

    @blindar
    def certo(origem: Any, corpo: bytes) -> MensagemRecebida | None:
        return mensagem

    @blindar
    def nada(origem: Any, corpo: bytes) -> MensagemRecebida | None:
        return None

    assert certo(origem_ficticia(), b"") is mensagem
    assert nada(origem_ficticia(), b"") is None


@pytest.mark.parametrize("passa", [KeyboardInterrupt(), SystemExit(1)])
def test_blindar_deixa_passar_interrupcao(passa: BaseException) -> None:
    with pytest.raises(type(passa)):
        _levanta(passa)(origem_ficticia(), b"")


def test_blindar_em_metodo() -> None:
    class Conector:
        @blindar
        def interpretar(self, origem: Any, corpo: bytes) -> MensagemRecebida | None:
            return MensagemRecebida.model_validate_json(corpo)

    conector = Conector()
    assert isinstance(conector, InterpretadorDeEvento)
    corpo = json.dumps(exemplos.MENSAGEM | {"midias": []}).encode()
    assert conector.interpretar(origem_ficticia(), corpo) == MensagemRecebida.model_validate(
        exemplos.MENSAGEM
    )
    with pytest.raises(MensagemInvalida):
        conector.interpretar(origem_ficticia(), b"{")


@pytest.mark.parametrize("campo", [*CAMPOS_DA_MENSAGEM, CAMPO_CORPO, None])
def test_mensagem_invalida_sobrevive_ao_pickle(campo: str | None) -> None:
    original = MensagemInvalida(campo)
    copia = pickle.loads(pickle.dumps(original))
    assert type(copia) is MensagemInvalida
    assert copia.campo == original.campo
    assert str(copia) == str(original)
    assert copia.args == original.args


def test_resumo_para_log_so_tipo_e_campo_revalidado() -> None:
    assert resumo_para_log(MensagemInvalida("texto")) == "MensagemInvalida:texto"
    assert resumo_para_log(MensagemInvalida()) == "MensagemInvalida:-"

    class Forjada(MensagemInvalida):
        """Subclasse fora do contrato que guarda o corpo em ``campo`` e na mensagem."""

        def __init__(self) -> None:
            Exception.__init__(self, MARCADOR)
            self.campo = MARCADOR

    for erro in (Forjada(), ValueError(MARCADOR), KeyError(MARCADOR)):
        resumo = resumo_para_log(erro)
        assert MARCADOR not in resumo
        assert resumo.endswith(":-")


def test_lista_de_midias_so_vira_tupla_no_model_validate_json() -> None:
    corpo = json.dumps(exemplos.MENSAGEM | {"midias": ["anexo-0001"]})
    assert MensagemRecebida.model_validate_json(corpo).midias == ("anexo-0001",)
    lido = json.loads(corpo)
    with pytest.raises(MensagemInvalida) as erro:
        MensagemRecebida.model_validate(lido)
    assert erro.value.campo == "midias"
    with pytest.raises(MensagemInvalida):
        MensagemRecebida(**lido)
    assert MensagemRecebida(**(lido | {"midias": tuple(lido["midias"])})).midias == ("anexo-0001",)


def _sem_memoria_no_json(origem: Any, corpo: bytes) -> MensagemRecebida | None:
    try:
        json.loads(corpo)
    except ValueError:
        raise MemoryError() from None
    return None


def _sem_memoria_com_corpo(origem: Any, corpo: bytes) -> MensagemRecebida | None:
    raise MemoryError(corpo.decode())


@pytest.mark.parametrize("interna", [_sem_memoria_no_json, _sem_memoria_com_corpo])
def test_blindar_relanca_memory_error_novo_sem_o_corpo(
    interna: Callable[[Any, bytes], MensagemRecebida | None],
) -> None:
    import traceback

    corpo = b"{" + MARCADOR.encode()
    with pytest.raises(MemoryError) as erro:
        blindar(interna)(origem_ficticia(), corpo)
    assert type(erro.value) is MemoryError
    assert erro.value.args == ()
    assert erro.value.__cause__ is None and erro.value.__context__ is None
    formatado = "".join(traceback.format_exception(erro.value))
    assert MARCADOR not in formatado + repr(erro.value) + str(erro.value)


class _CampoQueLevanta(MensagemInvalida):
    """Subclasse fora do contrato cuja leitura de ``campo`` levanta com o corpo."""

    @property
    def campo(self) -> str | None:
        raise RuntimeError(MARCADOR)

    @campo.setter
    def campo(self, valor: str | None) -> None:
        pass


def test_resumo_para_log_nao_levanta_quando_o_campo_falha() -> None:
    erro = _CampoQueLevanta("texto")
    assert resumo_para_log(erro) == "_CampoQueLevanta:-"


def test_blindar_com_campo_que_levanta_sai_sem_cadeia() -> None:
    @blindar
    def interpretar(origem: Any, corpo: bytes) -> MensagemRecebida | None:
        raise _CampoQueLevanta("texto")

    with pytest.raises(MensagemInvalida) as erro:
        interpretar(origem_ficticia(), b"")
    assert erro.value.campo is None
    _sem_eco(erro.value, MARCADOR)
